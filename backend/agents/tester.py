from __future__ import annotations

import ast
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from agents.architect import ArchitectureManifest
from agents.coder import CodeBundle
from agents.runtime_support import (
    CancellationToken,
    infer_requirements,
    prepare_shared_build_env,
    resolve_python_command,
    sanitize_requirements,
    run_command,
    TaskCancelledError,
    write_files,
)
from config_store import ConfigStore


def _is_ai_app_request(user_prompt: str) -> bool:
    lowered = user_prompt.lower()
    triggers = (" ai", "ai ", "agentic", "chatbot", "assistant", "llm", "gemini", "generative")
    return any(token in f" {lowered} " for token in triggers)


def _validate_ai_gemini_usage(bundle: CodeBundle) -> list[str]:
    allowed_model = "gemini-3-flash-preview"
    discovered_models: set[str] = set()
    disallowed_models: set[str] = set()
    issues: list[str] = []

    for path, content in bundle.files.items():
        lowered = content.lower()
        if "v1beta" in lowered:
            issues.append(f"{path}: Gemini v1beta endpoint is not allowed. Use REST v1 only.")

        for model in re.findall(r"gemini-[A-Za-z0-9.\-]+", content, flags=re.IGNORECASE):
            normalized = model.lower()
            discovered_models.add(normalized)
            if normalized != allowed_model:
                disallowed_models.add(normalized)

    if disallowed_models:
        issues.append(
            "Unsupported Gemini model(s) found: "
            + ", ".join(sorted(disallowed_models))
            + ". Only gemini-3-flash-preview is permitted."
        )
    if discovered_models and allowed_model not in discovered_models:
        issues.append("Gemini integration found but exact model gemini-3-flash-preview was not used.")

    return issues


@dataclass(slots=True)
class ValidationResult:
    success: bool
    issues: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)

    def to_error_report(self) -> str:
        if not self.issues:
            return "No validation issues were found."
        return "\n".join(f"- {issue}" for issue in self.issues)


class TesterAgent:
    def __init__(self, config_store: ConfigStore) -> None:
        self.shared_build_env_dir = config_store.app_root / "build_env"

    def validate(
        self,
        manifest: ArchitectureManifest,
        bundle: CodeBundle,
        user_prompt: str,
        cancel_token: CancellationToken | None = None,
        mode: str = "moderate",
    ) -> ValidationResult:
        issues: list[str] = []
        checks: list[str] = []

        if _is_ai_app_request(user_prompt):
            ai_issues = _validate_ai_gemini_usage(bundle)
            if ai_issues:
                issues.extend(ai_issues)
                return ValidationResult(success=False, issues=issues, checks=checks)

        python_files = [path for path in bundle.files if path.endswith(".py")]

        for path, content in bundle.files.items():
            if cancel_token:
                cancel_token.raise_if_cancelled()
            if not path.endswith(".py"):
                continue

            try:
                tree = ast.parse(content, filename=path)
                compile(tree, path, "exec")
                checks.append(f"AST+compile passed for {path}.")
            except SyntaxError as exc:
                issues.append(f"{path}: syntax error on line {exc.lineno}: {exc.msg}")
            except Exception as exc:  # noqa: BLE001
                issues.append(f"{path}: compilation failed: {exc}")

        if issues:
            return ValidationResult(success=False, issues=issues, checks=checks)

        with tempfile.TemporaryDirectory(prefix="agentforge-test-") as temp_dir_string:
            temp_dir = Path(temp_dir_string)
            write_files(temp_dir, bundle.files)
            checks.append(f"Workspace materialized at {temp_dir}.")

            python_command = resolve_python_command()
            if python_files and mode != "simple":
                try:
                    run_command(
                        [*python_command, "-m", "py_compile", *python_files],
                        cwd=temp_dir,
                        timeout=120,
                        cancel_token=cancel_token,
                    )
                    checks.append("py_compile passed for all Python files.")
                except TaskCancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    issues.append(f"py_compile failed: {exc}")
                    return ValidationResult(success=False, issues=issues, checks=checks)
            elif mode == "simple":
                checks.append("Simple mode: skipped py_compile for faster turnaround.")

            declared_requirements, rejected_requirements = sanitize_requirements(
                [*manifest.dependencies, *bundle.requirements]
            )
            if rejected_requirements:
                issues.append(
                    "Unsafe dependency specifiers requested: "
                    + ", ".join(rejected_requirements)
                    + ". Use plain pip package names only."
                )
                return ValidationResult(success=False, issues=issues, checks=checks)

            requirements = infer_requirements(bundle.files, declared_requirements)
            smoke_command = python_command
            needs_virtualenv = manifest.app_type == "customtkinter" or bool(requirements)

            if needs_virtualenv:
                try:
                    venv_python = prepare_shared_build_env(
                        self.shared_build_env_dir,
                        requirements=requirements,
                        cancel_token=cancel_token,
                    )
                    smoke_command = [str(venv_python)]
                    checks.append(
                        "Validation virtualenv prepared with requirements: "
                        + (", ".join(requirements) if requirements else "none")
                    )
                except TaskCancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    issues.append(f"Dependency environment setup failed: {exc}")
                    return ValidationResult(success=False, issues=issues, checks=checks)

            try:
                self_test_output = run_command(
                    [*smoke_command, "main.py", "--self-test"],
                    cwd=temp_dir,
                    timeout=20 if mode == "simple" else 45,
                    cancel_token=cancel_token,
                )
                if "SELF_TEST: PASS" not in self_test_output:
                    issues.append(
                        "Self-test completed without the required success marker `SELF_TEST: PASS`."
                    )
                else:
                    checks.append("Self-test executed successfully.")
            except TaskCancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                issues.append(f"Runtime self-test failed: {exc}")

            try:
                if manifest.app_type == "cli":
                    run_command(
                        [*smoke_command, "main.py", "--help"],
                        cwd=temp_dir,
                        timeout=15 if mode == "simple" else 30,
                        cancel_token=cancel_token,
                    )
                    checks.append("CLI --help smoke test passed.")
                else:
                    run_command(
                        [*smoke_command, "-c", "import main"],
                        cwd=temp_dir,
                        timeout=15 if mode == "simple" else 30,
                        cancel_token=cancel_token,
                    )
                    checks.append("GUI import smoke test passed without opening a window.")
            except TaskCancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                issues.append(f"Runtime smoke test failed: {exc}")

        return ValidationResult(success=not issues, issues=issues, checks=checks)
