from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from agents.architect import ArchitectureManifest
from agents.builder import BuildResult
from agents.runtime_support import CancellationToken, run_command, slugify_name
from config_store import ConfigStore


@dataclass(frozen=True, slots=True)
class PackageResult:
    artifact_path: Path
    download_name: str
    build_output: str


class PackagerAgent:
    def __init__(self, config_store: ConfigStore) -> None:
        self.cache_root = config_store.app_root / "pyinstaller-cache"

    def package(
        self,
        manifest: ArchitectureManifest,
        build_result: BuildResult,
        cancel_token: CancellationToken | None = None,
    ) -> PackageResult:
        app_slug = slugify_name(manifest.app_name)
        package_root = self.cache_root / app_slug
        source_dir = package_root / "src"
        entrypoint = source_dir / manifest.entrypoint
        dist_dir = package_root / "dist"
        work_dir = package_root / "build"
        spec_dir = package_root / "spec"
        spec_path = spec_dir / f"{app_slug}.spec"
        spec_state_path = spec_dir / f"{app_slug}.json"

        self.cache_root.mkdir(parents=True, exist_ok=True)
        if source_dir.exists():
            shutil.rmtree(source_dir, ignore_errors=True)
        shutil.copytree(
            build_result.workspace_dir,
            source_dir,
            ignore=shutil.ignore_patterns("dist", "build", "spec", "__pycache__", ".venv"),
        )
        if dist_dir.exists():
            shutil.rmtree(dist_dir, ignore_errors=True)
        dist_dir.mkdir(parents=True, exist_ok=True)
        work_dir.mkdir(parents=True, exist_ok=True)
        spec_dir.mkdir(parents=True, exist_ok=True)

        spec_signature = {
            "app_type": manifest.app_type,
            "console": manifest.packaging.console,
            "entrypoint": manifest.entrypoint,
            "bundle_mode": "onefile",
        }
        existing_signature: dict[str, object] = {}
        if spec_state_path.exists():
            try:
                raw_signature = json.loads(spec_state_path.read_text(encoding="utf-8"))
                if isinstance(raw_signature, dict):
                    existing_signature = raw_signature
            except Exception:  # noqa: BLE001
                existing_signature = {}

        build_output_chunks: list[str] = []
        if not spec_path.exists() or existing_signature != spec_signature:
            if spec_path.exists():
                spec_path.unlink()
            makespec_command = [
                str(build_result.venv_python),
                "-m",
                "PyInstaller.utils.cliutils.makespec",
                "--name",
                app_slug,
                "--onefile",
                "--specpath",
                str(spec_dir),
            ]
            if manifest.packaging.console:
                makespec_command.append("--console")
            else:
                makespec_command.append("--noconsole")
            if manifest.app_type == "customtkinter":
                makespec_command.extend(["--collect-all", "customtkinter"])
            makespec_command.append(str(entrypoint))
            build_output_chunks.append(
                run_command(
                    makespec_command,
                    cwd=source_dir,
                    timeout=600,
                    cancel_token=cancel_token,
                )
            )
            spec_state_path.write_text(
                json.dumps(spec_signature, indent=2, ensure_ascii=True),
                encoding="utf-8",
                newline="\n",
            )

        command = [
            str(build_result.venv_python),
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(work_dir),
        ]
        command.append(str(spec_path))
        build_output_chunks.append(
            run_command(
                command,
                cwd=source_dir,
                timeout=2700,
                cancel_token=cancel_token,
            )
        )

        executable_path = dist_dir / f"{app_slug}.exe"
        if not executable_path.exists():
            direct_matches = list(dist_dir.glob("*.exe"))
            if direct_matches:
                executable_path = direct_matches[0]
            else:
                bundle_dir = dist_dir / app_slug
                if not bundle_dir.exists():
                    matches = [path for path in dist_dir.iterdir() if path.is_dir()]
                    if not matches:
                        raise RuntimeError("PyInstaller finished without producing an executable artifact.")
                    bundle_dir = matches[0]

                candidate = bundle_dir / f"{app_slug}.exe"
                if candidate.exists():
                    executable_path = candidate
                else:
                    executable_matches = list(bundle_dir.glob("*.exe"))
                    if not executable_matches:
                        raise RuntimeError("PyInstaller finished without producing an executable artifact.")
                    executable_path = executable_matches[0]

        final_executable_path = build_result.artifact_dir / f"{app_slug}.exe"
        if final_executable_path.exists():
            final_executable_path.unlink()
        shutil.copy2(executable_path, final_executable_path)

        return PackageResult(
            artifact_path=final_executable_path,
            download_name=final_executable_path.name,
            build_output="\n\n".join(chunk for chunk in build_output_chunks if chunk.strip()),
        )
