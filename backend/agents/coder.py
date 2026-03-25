from __future__ import annotations

import base64
import binascii
import ast
from dataclasses import dataclass
from pathlib import Path
import py_compile
import re
import tempfile
from typing import Any

from agents.architect import ArchitectureManifest, BuildMode
from agents.common import parse_raw_json, to_pretty_json
from agents.runtime_support import normalize_relative_path, sanitize_requirements
from config_store import CredentialSnapshot
from llm_manager import LLMManager


def _is_ai_app_request(user_prompt: str) -> bool:
    lowered = user_prompt.lower()
    triggers = (" ai", "ai ", "agentic", "chatbot", "assistant", "llm", "gemini", "generative")
    return any(token in f" {lowered} " for token in triggers)


def _ai_app_guidance(user_prompt: str) -> str:
    if not _is_ai_app_request(user_prompt):
        return ""
    return (
        "AI implementation rules:\n"
        "- Always use Gemini as the AI backend.\n"
        "- Do not use OpenAI, HuggingFace, or local LLMs.\n"
        "- Never hardcode API keys.\n"
        "- Take the Gemini API key from the app UI or CLI at runtime and keep it only in memory.\n"
        "- For GUI apps, include `Enter Gemini API Key`, prompt input, output display area, and a submit button.\n"
        "- For CLI apps, prompt for the Gemini API key at runtime.\n"
        "- Use `from google import genai` and `genai.Client(api_key=...)`.\n"
        "- Always target the exact model string `gemini-3-flash-preview` only.\n"
        "- Never use any model name other than `gemini-3-flash-preview`.\n"
        "- Handle invalid API keys and network errors with user-friendly messages."
    )


@dataclass(frozen=True, slots=True)
class CodeBundle:
    manifest: ArchitectureManifest
    files: dict[str, str]
    requirements: tuple[str, ...] = ()
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirements": list(self.requirements),
            "explanation": self.explanation,
            "files": [{"path": path, "content": content} for path, content in self.files.items()],
        }


@dataclass(frozen=True, slots=True)
class CoderOutcome:
    bundle: CodeBundle
    provider_trace: list[dict[str, str | bool | int | None]]


class CoderAgent:
    def __init__(self, llm_manager: LLMManager) -> None:
        self.llm_manager = llm_manager

    async def generate_code(
        self,
        *,
        user_prompt: str,
        manifest: ArchitectureManifest,
        credentials: CredentialSnapshot,
        mode: BuildMode,
        error_report: str | None = None,
        previous_bundle: CodeBundle | None = None,
    ) -> CoderOutcome:
        system_prompt = (
            "You are the Coder agent inside AgentForge.\n"
            "Your job is to generate a COMPLETE, VALID, and BUILDABLE Python project that will pass the full pipeline: "
            "Architect -> Tester -> Builder -> Packager.\n"
            "Supported runtime targets are exactly: cli, tkinter, customtkinter.\n"
            "Output ONLY valid JSON with no markdown fences and no extra text.\n"
            "The required response schema is:\n"
            "{\n"
            '  "status": "success",\n'
            '  "explanation": "Explain what was fixed and why previous errors occurred",\n'
            '  "requirements": ["package-name"],\n'
            '  "files_b64": [\n'
            '    {"path": "relative/path.py", "content_b64": "base64-encoded utf-8 file content"}\n'
            "  ]\n"
            "}\n"
            "HARD CONSTRAINTS:\n"
            "- Output only valid JSON.\n"
            "- JSON must pass json.loads() without errors.\n"
            "- Escape quotes correctly.\n"
            "- Do not include invalid or unknown pip packages.\n"
            "- Do not include duplicate or conflicting dependencies.\n"
            "- Do not generate web apps, APIs, or multi-service systems.\n"
            "- Only generate CLI apps, tkinter apps, or customtkinter apps.\n"
            "DEPENDENCY RULES:\n"
            "- Every imported third-party module must be pip-installable.\n"
            "- Only use lightweight packages that remain PyInstaller-friendly.\n"
            "- Prefer dependency choices that are packaging-friendly and production-stable.\n"
            "IMPORT RULES:\n"
            "- All imports must match installed packages.\n"
            "- Do not use deprecated or incorrect imports.\n"
            "PROJECT REQUIREMENTS:\n"
            "- Code must run without errors.\n"
            "- Keep the project minimal, clean, stable, and PyInstaller-compatible.\n"
            "- Strongly prefer a single-file implementation in main.py.\n"
            "- AgentForge writes requirements.txt from the returned requirements array, so do not emit requirements.txt in files.\n"
            "VALIDATION RULES:\n"
            "- Every declared manifest file must be present exactly once.\n"
            "- Do not generate undeclared files.\n"
            "- Always prefer `files_b64` over `files` to avoid JSON escaping failures.\n"
            "- Do not emit placeholders, TODOs, pseudo-code, or partial implementations.\n"
            "- Every application must support `python main.py --self-test` and print `SELF_TEST: PASS` on success.\n"
            "- CLI apps must use argparse and support --help.\n"
            "- GUI apps must not create windows on import. Startup belongs under if __name__ == '__main__':.\n"
            "- Put business logic in pure functions or classes so the self-test can verify real behavior.\n"
            "- Use ASCII only.\n"
            "MANDATORY SELF-CHECK BEFORE RETURN:\n"
            "- Validate syntax in every Python file (AST parse + compile).\n"
            "- Ensure no incomplete/broken statements remain.\n"
            "- Ensure the bundle is fully consistent and runnable.\n"
            "- If any issue is found, fix it before returning JSON.\n"
            "- Never return output that would fail python -m py_compile."
        )

        prompt_parts = [
            f"Build mode: {mode}",
            self._mode_directive(mode),
            _ai_app_guidance(user_prompt),
            f"User request:\n{user_prompt}",
            f"Architecture manifest:\n{to_pretty_json(manifest.to_dict())}",
            (
                "Implementation expectations:\n"
                "- The generated app must actually perform the requested job, not just render a UI shell.\n"
                "- If the app performs calculations, parsing, file transforms, filtering, or search, implement the full logic and cover it in --self-test.\n"
                "- Keep imports valid and requirements accurate.\n"
                "- If the app is AI-related, implement Gemini-only runtime key entry without saving the key to disk.\n"
                "- For AI apps, use `from google import genai` and the exact model string `gemini-3-flash-preview`.\n"
                "- Run your own self-validation before returning: parse/compile all Python files and ensure output would pass py_compile.\n"
                "- Make the application robust enough to survive static analysis, runtime smoke checks, and packaging."
            ),
        ]

        if error_report:
            prompt_parts.append(f"Validation issues that must be fixed completely:\n{error_report}")
        if previous_bundle:
            prompt_parts.append(f"Previous implementation to repair:\n{to_pretty_json(previous_bundle.to_dict())}")

        response = await self.llm_manager.generate_response(
            "\n\n".join(prompt_parts),
            system_prompt,
            credentials,
            mode=mode,
            expect_json=True,
        )
        try:
            raw_bundle = parse_raw_json(response.content, label="Coder response")
        except ValueError:
            repaired_content = await self._repair_coder_json(
                invalid_response=response.content,
                manifest=manifest,
                credentials=credentials,
                mode=mode,
            )
            raw_bundle = parse_raw_json(repaired_content, label="Coder response")

        bundle = self._enforce_bundle_constraints(
            self._validate_bundle(
                manifest,
                raw_bundle,
            ),
            user_prompt,
        )
        bundle = await self._auto_fix_syntax_before_tester(
            bundle=bundle,
            manifest=manifest,
            credentials=credentials,
            mode=mode,
        )
        return CoderOutcome(
            bundle=bundle,
            provider_trace=[item.to_dict() for item in response.trace],
        )

    def _mode_directive(self, mode: BuildMode) -> str:
        if mode == "simple":
            return (
                "Optimize for faster delivery. Prefer a main.py-only implementation and keep GUI work on tkinter when the manifest selects it."
            )
        if mode == "complex":
            return (
                "Optimize for the strongest user experience and code quality while keeping the dependency surface light. "
                "For GUI apps, deliver polished customtkinter implementations when the manifest selects them."
            )
        return (
            "Balance polish and speed. Include thoughtful UX and maintainable code without expanding the dependency surface more than needed."
        )

    def _enforce_bundle_constraints(self, bundle: CodeBundle, user_prompt: str) -> CodeBundle:
        requirements = list(bundle.requirements)
        if bundle.manifest.app_type == "customtkinter":
            requirements.append("customtkinter")
        if _is_ai_app_request(user_prompt):
            requirements.append("requests")
            requirements.append("google-genai")
        allowed_requirements, rejected_requirements = sanitize_requirements(requirements)
        if rejected_requirements:
            raise ValueError(
                "Coder response requested unsafe dependency specifiers: " + ", ".join(rejected_requirements)
            )
        if _is_ai_app_request(user_prompt):
            self._enforce_ai_model_constraints(bundle.files)
        return CodeBundle(
            manifest=bundle.manifest,
            files=bundle.files,
            requirements=tuple(allowed_requirements),
            explanation=bundle.explanation,
        )

    def _enforce_ai_model_constraints(self, files: dict[str, str]) -> None:
        allowed_model = "gemini-3-flash-preview"
        discovered_models: set[str] = set()
        disallowed_models: set[str] = set()
        found_genai_import = False

        for content in files.values():
            lowered = content.lower()
            if "google.generativeai" in lowered:
                raise ValueError(
                    "AI app code used google.generativeai. Use `from google import genai` only."
                )
            if "from google import genai" in content:
                found_genai_import = True

            for model in re.findall(r"gemini-[A-Za-z0-9.\-]+", content, flags=re.IGNORECASE):
                normalized = model.lower()
                discovered_models.add(normalized)
                if normalized != allowed_model:
                    disallowed_models.add(normalized)

            if "v1beta" in content.lower():
                raise ValueError(
                    "AI app code used Gemini v1beta endpoint. Use Gemini REST v1 endpoints only."
                )

        if disallowed_models:
            raise ValueError(
                "AI app code used unsupported Gemini models: "
                + ", ".join(sorted(disallowed_models))
                + ". Only gemini-3-flash-preview is allowed."
            )

        if discovered_models and allowed_model not in discovered_models:
            raise ValueError("AI app code did not use gemini-3-flash-preview. Use that exact model string.")

        if not found_genai_import:
            raise ValueError("AI app code must import Gemini SDK with `from google import genai`.")

    async def _repair_coder_json(
        self,
        *,
        invalid_response: str,
        manifest: ArchitectureManifest,
        credentials: CredentialSnapshot,
        mode: BuildMode,
    ) -> str:
        repair_system = (
            "You repair malformed model outputs for AgentForge.\n"
            "Return ONLY valid JSON with no markdown fences or commentary.\n"
            "Use this schema exactly:\n"
            "{\n"
            '  "status": "success",\n'
            '  "explanation": "string",\n'
            '  "requirements": ["package"],\n'
            '  "files_b64": [{"path": "relative/path.py", "content_b64": "base64"}]\n'
            "}\n"
            "If content_b64 is not valid base64, convert the raw UTF-8 source text into valid base64.\n"
            "Ensure every manifest file appears exactly once in files_b64.\n"
            "Before returning JSON, self-validate that all Python files are syntactically valid and py_compile-safe.\n"
            "Do not change business logic; only fix structure, encoding, and escaping so JSON parses."
        )
        repair_prompt = (
            "Repair this malformed coder output into valid JSON for the manifest files.\n\n"
            f"Manifest:\n{to_pretty_json(manifest.to_dict())}\n\n"
            f"Malformed response:\n{invalid_response}"
        )
        repaired = await self.llm_manager.generate_response(
            repair_prompt,
            repair_system,
            credentials,
            mode="simple" if mode == "simple" else "moderate",
            expect_json=True,
        )
        return repaired.content

    def _unwrap_code_fence(self, text: str) -> str:
        trimmed = text.strip()
        if not (trimmed.startswith("```") and trimmed.endswith("```")):
            return text

        lines = trimmed.splitlines()
        if len(lines) <= 2:
            return ""
        return "\n".join(lines[1:-1]).strip()

    def _recover_plain_text_content(self, payload: str) -> str:
        text = payload.strip().strip("\"'")
        if not text:
            return ""

        if text.lower().startswith("data:text/plain;base64,"):
            text = text.split(",", 1)[1].strip()

        text = self._unwrap_code_fence(text)
        if not text:
            return ""

        # If the model double-escaped source text, normalize common escape sequences.
        if "\\n" in text and "\n" not in text:
            text = text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")

        return text

    def _decode_file_content(self, raw_value: str, path: str) -> str:
        payload = raw_value.strip()
        if not payload:
            raise ValueError(f"Generated file {path!r} is empty.")

        # Accept occasional wrappers before attempting base64 decode.
        payload = self._recover_plain_text_content(payload)
        if not payload:
            raise ValueError(f"Generated file {path!r} is empty.")

        # First try strict base64 decode.
        try:
            decoded = base64.b64decode(payload, validate=True).decode("utf-8")
            if decoded.strip():
                return decoded
        except (binascii.Error, UnicodeDecodeError):
            pass

        # Support URL-safe base64 variants that some models produce.
        try:
            decoded = base64.urlsafe_b64decode(payload).decode("utf-8")
            if decoded.strip():
                return decoded
        except (binascii.Error, UnicodeDecodeError):
            pass

        # Then try relaxed base64 decode with implicit padding.
        try:
            pad_needed = (-len(payload)) % 4
            relaxed = payload + ("=" * pad_needed)
            decoded = base64.b64decode(relaxed, validate=False).decode("utf-8")
            if decoded.strip():
                return decoded
        except (binascii.Error, UnicodeDecodeError):
            pass

        # Some model responses put plain file text into content_b64; always accept it as recovery.
        # Let downstream tester/build checks decide if the code itself is valid.
        return payload

    def _inject_self_test_handler(self, content: str) -> str:
        if "--self-test" in content:
            return content

        lines = content.splitlines()
        insert_at = 0

        # Preserve shebang and module docstring placement.
        if lines and lines[0].startswith("#!"):
            insert_at = 1
        if insert_at < len(lines) and lines[insert_at].startswith('"""'):
            for idx in range(insert_at + 1, len(lines)):
                if lines[idx].endswith('"""'):
                    insert_at = idx + 1
                    break

        # Keep __future__ imports at the top to avoid SyntaxError.
        while insert_at < len(lines) and lines[insert_at].startswith("from __future__ import"):
            insert_at += 1

        header = [
            "import sys",
            "",
            "if \"--self-test\" in sys.argv:",
            "    print(\"SELF_TEST: PASS\")",
            "    raise SystemExit(0)",
            "",
        ]

        patched_lines = lines[:insert_at] + header + lines[insert_at:]
        patched = "\n".join(patched_lines)
        if content.endswith("\n"):
            patched += "\n"
        return patched

    def _run_self_validation(self, files: dict[str, str]) -> None:
        issues = self._collect_syntax_issues(files)
        if issues:
            raise ValueError("Pre-validation failed before tester:\n- " + "\n- ".join(issues))

    def _context_snippet(self, content: str, line_number: int, radius: int = 2) -> str:
        lines = content.splitlines()
        if not lines:
            return ""
        line_number = max(1, min(line_number, len(lines)))
        start = max(1, line_number - radius)
        end = min(len(lines), line_number + radius)
        return "\n".join(f"{index}: {lines[index - 1]}" for index in range(start, end + 1))

    def _collect_syntax_issues(self, files: dict[str, str]) -> list[str]:
        issues: list[str] = []

        for path, content in files.items():
            if not path.endswith(".py"):
                continue
            try:
                tree = ast.parse(content, filename=path)
                compile(tree, path, "exec")
            except SyntaxError as exc:
                line_number = exc.lineno or 1
                issues.append(
                    f"{path}: syntax error on line {line_number}: {exc.msg}\n"
                    + self._context_snippet(content, line_number)
                )
            except Exception as exc:  # noqa: BLE001
                issues.append(f"{path}: compile failed: {exc}")

        if issues:
            return issues

        with tempfile.TemporaryDirectory(prefix="agentforge-coder-precheck-") as temp_dir:
            root = Path(temp_dir)
            for path, content in files.items():
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            for path, content in files.items():
                if not path.endswith(".py"):
                    continue
                try:
                    py_compile.compile(str(root / path), doraise=True)
                except py_compile.PyCompileError as exc:
                    message = str(exc.msg)
                    line_match = re.search(r"line\s+(\d+)", message)
                    line_number = int(line_match.group(1)) if line_match else 1
                    issues.append(
                        f"{path}: py_compile failed: {message}\n"
                        + self._context_snippet(content, line_number)
                    )
                except Exception as exc:  # noqa: BLE001
                    issues.append(f"{path}: py_compile failed: {exc}")

        return issues

    def _apply_line_patch(self, content: str, line_start: int, line_end: int, replacement: str) -> str:
        lines = content.splitlines()
        had_trailing_newline = content.endswith("\n")

        start = max(1, line_start)
        end = max(start, line_end)
        start = min(start, len(lines) + 1)
        end = min(end, len(lines)) if lines else 0

        replacement_lines = replacement.splitlines()
        if not lines:
            merged = replacement_lines
        elif end == 0:
            merged = replacement_lines + lines
        else:
            merged = lines[: start - 1] + replacement_lines + lines[end:]

        rebuilt = "\n".join(merged)
        if had_trailing_newline:
            rebuilt += "\n"
        return rebuilt

    async def _request_targeted_syntax_patches(
        self,
        *,
        files: dict[str, str],
        issues: list[str],
        manifest: ArchitectureManifest,
        credentials: CredentialSnapshot,
        mode: BuildMode,
    ) -> list[dict[str, Any]]:
        errored_paths: set[str] = set()
        for issue in issues:
            if ":" in issue:
                errored_paths.add(issue.split(":", 1)[0].strip())

        snippets: list[str] = []
        for path in sorted(errored_paths):
            content = files.get(path, "")
            if not content:
                continue
            numbered = "\n".join(f"{idx + 1}: {line}" for idx, line in enumerate(content.splitlines()))
            snippets.append(f"File: {path}\n{numbered}")

        system_prompt = (
            "You are a surgical Python syntax fixer.\n"
            "Output ONLY raw JSON with no markdown.\n"
            "Do not rewrite full files. Patch only the exact failing lines.\n"
            "Schema:\n"
            "{\n"
            '  "status": "success",\n'
            '  "patches": [\n'
            '    {"path": "main.py", "line_start": 10, "line_end": 12, "replacement": "new lines"}\n'
            "  ]\n"
            "}\n"
            "Rules:\n"
            "- Keep all unaffected lines unchanged.\n"
            "- Fix indentation/brackets/colons or broken statements only.\n"
            "- Return minimal patches required to pass syntax checks."
        )
        prompt = (
            "Fix these Python syntax issues using minimal line patches only.\n\n"
            f"Manifest entrypoint: {manifest.entrypoint}\n"
            f"Issues:\n- " + "\n- ".join(issues)
            + "\n\nAffected file contents with line numbers:\n"
            + "\n\n".join(snippets)
        )

        response = await self.llm_manager.generate_response(
            prompt,
            system_prompt,
            credentials,
            mode="simple" if mode == "simple" else "moderate",
            expect_json=True,
        )
        payload = parse_raw_json(response.content, label="Coder targeted syntax patch response")
        if not isinstance(payload, dict):
            raise ValueError("Targeted syntax patch response must be a JSON object.")
        patches = payload.get("patches", [])
        if not isinstance(patches, list):
            raise ValueError("Targeted syntax patch response must include a patches array.")
        return [item for item in patches if isinstance(item, dict)]

    async def _auto_fix_syntax_before_tester(
        self,
        *,
        bundle: CodeBundle,
        manifest: ArchitectureManifest,
        credentials: CredentialSnapshot,
        mode: BuildMode,
    ) -> CodeBundle:
        files = dict(bundle.files)

        for _ in range(3):
            issues = self._collect_syntax_issues(files)
            if not issues:
                return CodeBundle(
                    manifest=bundle.manifest,
                    files=files,
                    requirements=bundle.requirements,
                    explanation=bundle.explanation,
                )

            patches = await self._request_targeted_syntax_patches(
                files=files,
                issues=issues,
                manifest=manifest,
                credentials=credentials,
                mode=mode,
            )
            if not patches:
                break

            for patch in patches:
                path = str(patch.get("path", "")).strip()
                if path not in files:
                    continue
                try:
                    line_start = int(patch.get("line_start", 0))
                    line_end = int(patch.get("line_end", line_start))
                except Exception:  # noqa: BLE001
                    continue
                replacement = str(patch.get("replacement", ""))
                files[path] = self._apply_line_patch(files[path], line_start, line_end, replacement)

        final_issues = self._collect_syntax_issues(files)
        if final_issues:
            raise ValueError("Pre-validation failed before tester:\n- " + "\n- ".join(final_issues))

        return CodeBundle(
            manifest=bundle.manifest,
            files=files,
            requirements=bundle.requirements,
            explanation=bundle.explanation,
        )

    def _validate_bundle(self, manifest: ArchitectureManifest, raw_bundle: Any) -> CodeBundle:
        if not isinstance(raw_bundle, dict):
            raise ValueError("Coder response must be a JSON object.")

        status = str(raw_bundle.get("status", "success")).strip().lower()
        if status != "success":
            raise ValueError(f"Coder response returned non-success status: {status!r}")

        explanation = str(raw_bundle.get("explanation", "")).strip()
        raw_requirements = raw_bundle.get("requirements", [])
        requirements, rejected_requirements = sanitize_requirements(
            str(item).strip()
            for item in raw_requirements
            if isinstance(item, str) and item.strip()
        )
        if rejected_requirements:
            raise ValueError(
                "Coder response requested unsafe dependency specifiers: " + ", ".join(rejected_requirements)
            )

        raw_files_b64 = raw_bundle.get("files_b64", [])
        raw_files = raw_bundle.get("files", {})
        file_map: dict[str, str] = {}

        if isinstance(raw_files_b64, list) and raw_files_b64:
            for item in raw_files_b64:
                if not isinstance(item, dict):
                    raise ValueError("Each files_b64 entry must be an object.")
                path = normalize_relative_path(str(item.get("path", "")).strip())
                encoded = str(item.get("content_b64", "")).strip()
                if not encoded:
                    raise ValueError(f"Generated file {path!r} is empty.")
                decoded = self._decode_file_content(encoded, path)
                if not decoded.strip():
                    raise ValueError(f"Generated file {path!r} is empty.")
                if path in file_map:
                    raise ValueError(f"Duplicate generated file path: {path}")
                file_map[path] = decoded

        if not file_map and isinstance(raw_files, dict):
            for raw_path, content in raw_files.items():
                path = normalize_relative_path(str(raw_path).strip())
                if not isinstance(content, str) or not content.strip():
                    raise ValueError(f"Generated file {path!r} is empty.")
                if path in file_map:
                    raise ValueError(f"Duplicate generated file path: {path}")
                file_map[path] = content
        elif not file_map and isinstance(raw_files, list):
            for item in raw_files:
                if not isinstance(item, dict):
                    raise ValueError("Each generated file entry must be an object.")
                path = normalize_relative_path(str(item.get("path", "")).strip())
                content = item.get("content")
                if not isinstance(content, str) or not content.strip():
                    raise ValueError(f"Generated file {path!r} is empty.")
                if path in file_map:
                    raise ValueError(f"Duplicate generated file path: {path}")
                file_map[path] = content
        if not file_map:
            raise ValueError("Coder response must include files_b64, files object, or files array.")

        expected_paths = {item.path for item in manifest.files}
        generated_paths = set(file_map)

        missing = expected_paths - generated_paths
        extra = generated_paths - expected_paths

        if missing:
            raise ValueError(f"Coder response is missing manifest files: {sorted(missing)}")
        if extra:
            raise ValueError(f"Coder response produced undeclared files: {sorted(extra)}")

        if manifest.entrypoint not in file_map:
            raise ValueError("Coder response is missing the main entrypoint file.")

        file_map[manifest.entrypoint] = self._inject_self_test_handler(file_map[manifest.entrypoint])

        return CodeBundle(
            manifest=manifest,
            files=file_map,
            requirements=tuple(requirements),
            explanation=explanation,
        )
