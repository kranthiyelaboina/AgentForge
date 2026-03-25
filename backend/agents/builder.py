from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from agents.architect import ArchitectureManifest
from agents.coder import CodeBundle
from agents.runtime_support import (
    CancellationToken,
    infer_requirements,
    prepare_shared_build_env,
    sanitize_requirements,
    write_files,
)
from config_store import ConfigStore


@dataclass(frozen=True, slots=True)
class BuildResult:
    workspace_dir: Path
    artifact_dir: Path
    requirements: list[str]
    venv_python: Path


class BuilderAgent:
    def __init__(self, config_store: ConfigStore) -> None:
        self.config_store = config_store
        self.shared_build_env_dir = self.config_store.app_root / "build_env"

    def build(
        self,
        task_id: str,
        manifest: ArchitectureManifest,
        bundle: CodeBundle,
        cancel_token: CancellationToken | None = None,
    ) -> BuildResult:
        workspace_dir = self.config_store.temp_root / task_id
        artifact_dir = self.config_store.get_task_artifact_dir(task_id)

        if workspace_dir.exists():
            shutil.rmtree(workspace_dir)
        workspace_dir.mkdir(parents=True, exist_ok=True)

        write_files(workspace_dir, bundle.files)

        declared_requirements, _ = sanitize_requirements([*manifest.dependencies, *bundle.requirements])
        requirements = infer_requirements(bundle.files, declared_requirements)
        requirements_path = workspace_dir / "requirements.txt"
        requirements_text = "\n".join(requirements)
        requirements_path.write_text(
            f"{requirements_text}\n" if requirements_text else "",
            encoding="utf-8",
            newline="\n",
        )

        (artifact_dir / "manifest.json").write_text(
            json.dumps(manifest.to_dict(), indent=2),
            encoding="utf-8",
        )
        (artifact_dir / "generated_files.json").write_text(
            json.dumps(bundle.to_dict(), indent=2),
            encoding="utf-8",
        )

        venv_python = prepare_shared_build_env(
            self.shared_build_env_dir,
            requirements=requirements,
            cancel_token=cancel_token,
        )

        return BuildResult(
            workspace_dir=workspace_dir,
            artifact_dir=artifact_dir,
            requirements=requirements,
            venv_python=venv_python,
        )
