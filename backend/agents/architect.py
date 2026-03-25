from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Literal

from agents.common import parse_raw_json
from agents.runtime_support import normalize_relative_path, sanitize_requirements
from config_store import CredentialSnapshot
from llm_manager import LLMManager


AppType = Literal["cli", "tkinter", "customtkinter"]
BuildMode = Literal["simple", "moderate", "complex"]


def _is_ai_app_request(user_prompt: str) -> bool:
    lowered = user_prompt.lower()
    triggers = (" ai", "ai ", "agentic", "chatbot", "assistant", "llm", "gemini", "generative")
    return any(token in f" {lowered} " for token in triggers)


def _ai_app_guidance(user_prompt: str) -> str:
    if not _is_ai_app_request(user_prompt):
        return ""
    return (
        "AI app rules:\n"
        "- For AI, agentic, chatbot, assistant, summarizer, generator, or research apps, always use Gemini as the AI provider.\n"
        "- Do not plan OpenAI, HuggingFace, or local LLM integrations.\n"
        "- The app must take the Gemini API key from the app UI or CLI input at runtime and keep it in memory only.\n"
        "- For GUI apps, include an `Enter Gemini API Key` input plus prompt input, output display area, and submit action.\n"
        "- For CLI apps, prompt for the Gemini API key at runtime.\n"
        "- Use `from google import genai` for Gemini calls.\n"
        "- Always target the exact model string `gemini-3-flash-preview` only.\n"
        "- Never use any model name other than `gemini-3-flash-preview`.\n"
        "- Plan for user-friendly invalid-key and network-error handling."
    )


@dataclass(frozen=True, slots=True)
class ManifestFile:
    path: str
    purpose: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "purpose": self.purpose}


@dataclass(frozen=True, slots=True)
class PackagingConfig:
    console: bool

    def to_dict(self) -> dict[str, bool]:
        return {"console": self.console}


@dataclass(frozen=True, slots=True)
class ArchitectureManifest:
    app_name: str
    app_type: AppType
    entrypoint: str
    files: list[ManifestFile]
    dependencies: list[str]
    packaging: PackagingConfig

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_name": self.app_name,
            "app_type": self.app_type,
            "entrypoint": self.entrypoint,
            "files": [item.to_dict() for item in self.files],
            "dependencies": self.dependencies,
            "packaging": self.packaging.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class ArchitectOutcome:
    manifest: ArchitectureManifest
    provider_trace: list[dict[str, str | bool | int | None]]


class ArchitectAgent:
    def __init__(self, llm_manager: LLMManager) -> None:
        self.llm_manager = llm_manager

    async def design_application(
        self,
        user_prompt: str,
        credentials: CredentialSnapshot,
        *,
        mode: BuildMode,
    ) -> ArchitectOutcome:
        if mode == "simple":
            return ArchitectOutcome(
                manifest=self._build_fast_manifest(user_prompt),
                provider_trace=[],
            )

        system_prompt = (
            "You are the Architect agent inside AgentForge.\n"
            "Design a Python application that can be packaged into a Windows desktop build.\n"
            "Supported app_type values are exactly: cli, tkinter, customtkinter.\n"
            "Always keep the entrypoint as main.py.\n"
            "Every generated application must expose a non-interactive self-test through `python main.py --self-test`.\n"
            "All business logic must live in importable functions or classes so the tester can validate behavior without opening a UI.\n"
            "Return raw JSON only, with no markdown and no commentary.\n"
            "The response schema must be:\n"
            "{\n"
            '  "app_name": "string",\n'
            '  "app_type": "cli|tkinter|customtkinter",\n'
            '  "entrypoint": "main.py",\n'
            '  "files": [{"path": "relative/path.py", "purpose": "why this file exists"}],\n'
            '  "dependencies": ["package-name"],\n'
            '  "packaging": {"console": true}\n'
            "}\n"
            "Only include files that are necessary.\n"
            "Prefer a single-file project with main.py unless one extra logic module is clearly justified.\n"
            "Keep dependencies lightweight and pip-installable.\n"
            "Do not include requirements.txt because AgentForge creates it during build."
        )

        mode_directive = self._build_mode_directive(mode)
        prompt = (
            f"Build mode: {mode}\n"
            f"{mode_directive}\n\n"
            f"{_ai_app_guidance(user_prompt)}\n\n"
            f"User request:\n{user_prompt}\n\n"
            "Decision rules:\n"
            "- Prefer cli only when the request is clearly command-line oriented.\n"
            "- For GUI requests in simple mode, use tkinter.\n"
            "- For GUI requests in moderate or complex mode, use customtkinter unless the user explicitly asks for tkinter.\n"
            "- Ensure main.py supports both normal launch and --self-test.\n"
            "- Include a dedicated logic module when the app performs calculations, parsing, validation, or transformations.\n"
            "- If the app includes AI features, plan for runtime Gemini API key entry inside the app itself with no file persistence for the key.\n"
            "- Keep folder structure shallow and Windows-friendly."
        )

        response = await self.llm_manager.generate_response(
            prompt,
            system_prompt,
            credentials,
            mode=mode,
            expect_json=True,
        )
        manifest = self._enforce_manifest_constraints(
            self._validate_manifest(parse_raw_json(response.content, label="Architect response")),
            user_prompt,
            mode,
        )
        return ArchitectOutcome(
            manifest=manifest,
            provider_trace=[item.to_dict() for item in response.trace],
        )

    def _build_mode_directive(self, mode: BuildMode) -> str:
        if mode == "simple":
            return (
                "Optimize for speed and reliability. Keep the file set minimal, the feature set focused, "
                "and default GUI work to tkinter so the build stays lightweight."
            )
        if mode == "complex":
            return (
                "Optimize for polish and feature depth while keeping packaging practical. "
                "For GUI work, favor a refined customtkinter experience."
            )
        return (
            "Balance speed, maintainability, and polish. For GUI work, prefer customtkinter with a clean, "
            "buildable structure and no unnecessary dependencies."
        )

    def _build_fast_manifest(self, user_prompt: str) -> ArchitectureManifest:
        app_type = self._infer_simple_app_type(user_prompt)
        dependencies: list[str] = []
        if _is_ai_app_request(user_prompt):
            dependencies.append("requests")
        dependencies, _ = sanitize_requirements(dependencies)
        return ArchitectureManifest(
            app_name=self._derive_app_name(user_prompt),
            app_type=app_type,
            entrypoint="main.py",
            files=[ManifestFile(path="main.py", purpose="Application entrypoint, UI or CLI flow, and self-test.")],
            dependencies=dependencies,
            packaging=PackagingConfig(console=app_type == "cli"),
        )

    def _infer_simple_app_type(self, user_prompt: str) -> AppType:
        lowered = user_prompt.lower()
        cli_tokens = (" cli", "command line", "terminal", "console", "shell script", "argparse")
        if any(token in f" {lowered} " for token in cli_tokens):
            return "cli"
        return "tkinter"

    def _derive_app_name(self, user_prompt: str) -> str:
        words = [item.capitalize() for item in re.findall(r"[A-Za-z0-9]+", user_prompt) if len(item) > 2][:4]
        if not words:
            return "AgentForge App"
        candidate = " ".join(words)
        return candidate if candidate.lower().endswith("app") else f"{candidate} App"

    def _enforce_manifest_constraints(
        self,
        manifest: ArchitectureManifest,
        user_prompt: str,
        mode: BuildMode,
    ) -> ArchitectureManifest:
        lowered = user_prompt.lower()
        explicit_tkinter = "tkinter" in lowered and "customtkinter" not in lowered
        app_type = manifest.app_type
        if mode == "simple" and app_type != "cli":
            app_type = "tkinter"
        elif mode in {"moderate", "complex"} and app_type != "cli" and not explicit_tkinter:
            app_type = "customtkinter"

        dependencies = list(manifest.dependencies)
        if app_type == "customtkinter":
            dependencies.append("customtkinter")
        if _is_ai_app_request(user_prompt):
            dependencies.append("requests")
            dependencies.append("google-genai")
        dependencies, rejected = sanitize_requirements(dependencies)
        # Never hard-stop the pipeline for dependency drift from the model;
        # keep only the allowed dependency set and continue.

        return ArchitectureManifest(
            app_name=manifest.app_name,
            app_type=app_type,
            entrypoint=manifest.entrypoint,
            files=manifest.files,
            dependencies=dependencies,
            packaging=PackagingConfig(console=app_type == "cli" and manifest.packaging.console),
        )

    def _validate_manifest(self, raw_manifest: Any) -> ArchitectureManifest:
        if not isinstance(raw_manifest, dict):
            raise ValueError(f"Architect response must be a JSON object, got: {type(raw_manifest).__name__}")

        app_name = str(raw_manifest.get("app_name", "")).strip()
        if not app_name:
            raise ValueError("Architect response is missing app_name.")

        app_type = str(raw_manifest.get("app_type", "")).strip().lower()
        if app_type not in {"cli", "tkinter", "customtkinter"}:
            raise ValueError(f"Unsupported app_type from architect: {app_type!r}")

        entrypoint = "main.py"
        raw_files = raw_manifest.get("files", [])
        if not isinstance(raw_files, list) or not raw_files:
            raise ValueError("Architect response must include a non-empty files array.")

        files: list[ManifestFile] = []
        seen_paths: set[str] = set()
        for item in raw_files:
            if not isinstance(item, dict):
                raise ValueError("Each file entry must be an object.")
            path = normalize_relative_path(str(item.get("path", "")).strip())
            purpose = str(item.get("purpose", "")).strip()
            if not purpose:
                raise ValueError(f"File {path!r} is missing a purpose.")
            if path in seen_paths:
                raise ValueError(f"Duplicate file path from architect: {path}")
            seen_paths.add(path)
            files.append(ManifestFile(path=path, purpose=purpose))

        if entrypoint not in seen_paths:
            files.insert(0, ManifestFile(path=entrypoint, purpose="Application entrypoint and startup logic."))

        raw_dependencies = raw_manifest.get("dependencies", [])
        dependencies = sorted(
            {
                str(item).strip()
                for item in raw_dependencies
                if isinstance(item, str) and item.strip()
            }
        )
        dependencies, rejected = sanitize_requirements(dependencies)
        # Drop unsupported dependencies instead of failing early; downstream stages
        # infer and validate the final allowed dependency set.
        if app_type == "customtkinter":
            dependencies = sorted({*dependencies, "customtkinter"})

        packaging_value = raw_manifest.get("packaging", {})
        packaging_console = bool(packaging_value.get("console")) if isinstance(packaging_value, dict) else False
        if app_type != "cli":
            packaging_console = False

        return ArchitectureManifest(
            app_name=app_name,
            app_type=app_type,  # type: ignore[arg-type]
            entrypoint=entrypoint,
            files=files,
            dependencies=dependencies,
            packaging=PackagingConfig(console=packaging_console),
        )
