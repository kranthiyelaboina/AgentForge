from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping, Sequence


MODULE_PACKAGE_MAP = {
    "PIL": "Pillow",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "Crypto": "pycryptodome",
    "dotenv": "python-dotenv",
    "googlesearch": "googlesearch-python",
    "google": "google-genai",
    "sklearn": "scikit-learn",
    "yaml": "PyYAML",
}

DEPRECATED_PACKAGE_ALIASES = {
    "google-generativeai": "google-genai",
    "google.generativeai": "google-genai",
}

BASE_BUILD_PACKAGES = ("pyinstaller", "customtkinter", "requests", "google-genai")


class TaskCancelledError(RuntimeError):
    pass


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = "Task cancelled by user."
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen[str]] = set()

    @property
    def reason(self) -> str:
        return self._reason

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self, reason: str = "Task cancelled by user.") -> None:
        self._reason = reason
        self._event.set()
        with self._lock:
            processes = list(self._processes)
        for process in processes:
            _terminate_process_tree(process)

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise TaskCancelledError(self._reason)

    def register_process(self, process: subprocess.Popen[str]) -> None:
        self.raise_if_cancelled()
        with self._lock:
            self._processes.add(process)
        if self._event.is_set():
            self.unregister_process(process)
            _terminate_process_tree(process)
            raise TaskCancelledError(self._reason)

    def unregister_process(self, process: subprocess.Popen[str]) -> None:
        with self._lock:
            self._processes.discard(process)


def normalize_relative_path(raw_path: str) -> str:
    cleaned = raw_path.replace("\\", "/").strip()
    path = PurePosixPath(cleaned)
    if not cleaned or path.is_absolute():
        raise ValueError(f"Invalid file path: {raw_path!r}")
    if any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"File paths must stay inside the workspace: {raw_path!r}")
    return str(path)


def write_files(base_dir: Path, files: Mapping[str, str]) -> None:
    for relative_path, content in files.items():
        normalized = normalize_relative_path(relative_path)
        target_path = base_dir / normalized
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(content, encoding="utf-8", newline="\n")


def slugify_name(raw_name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", raw_name.strip()).strip("_").lower()
    return slug or "generated_app"


def resolve_python_command() -> list[str]:
    explicit = os.getenv("AGENTFORGE_PYTHON_EXE")
    if explicit:
        explicit_path = Path(explicit)
        if explicit_path.exists():
            return [str(explicit_path)]

    if not getattr(sys, "frozen", False):
        return [sys.executable]

    python_on_path = shutil.which("python")
    if python_on_path:
        return [python_on_path]

    py_launcher = shutil.which("py")
    if py_launcher:
        return [py_launcher, "-3"]

    raise RuntimeError(
        "AgentForge could not locate a usable Python interpreter for validation and packaging. "
        "Set AGENTFORGE_PYTHON_EXE or install Python on the host machine."
    )


def _terminate_process_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return

    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/pid", str(process.pid), "/t", "/f"],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
        else:
            process.terminate()
            process.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            process.kill()
        except Exception:  # noqa: BLE001
            pass


def run_command(
    command: Sequence[str | os.PathLike[str]],
    *,
    cwd: Path,
    timeout: int = 120,
    env: Mapping[str, str] | None = None,
    cancel_token: CancellationToken | None = None,
) -> str:
    rendered_command = [str(item) for item in command]
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    started_at = time.monotonic()
    process = subprocess.Popen(
        rendered_command,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=dict(os.environ) | dict(env or {}),
        creationflags=creationflags,
    )

    if cancel_token:
        cancel_token.register_process(process)

    stdout = ""
    stderr = ""
    try:
        while True:
            if cancel_token:
                cancel_token.raise_if_cancelled()

            remaining = timeout - (time.monotonic() - started_at)
            if remaining <= 0:
                _terminate_process_tree(process)
                raise RuntimeError(f"Command timed out after {timeout}s: {' '.join(rendered_command)}")

            try:
                stdout, stderr = process.communicate(timeout=min(0.25, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
    except TaskCancelledError:
        _terminate_process_tree(process)
        raise
    finally:
        if cancel_token:
            cancel_token.unregister_process(process)

    combined_output = "\n".join(part.strip() for part in (stdout, stderr) if part and part.strip())
    if process.returncode != 0:
        tail = combined_output[-4000:] if combined_output else "<no output>"
        raise RuntimeError(
            f"Command failed with exit code {process.returncode}: {' '.join(rendered_command)}\n{tail}"
        )
    return combined_output


def summarize_output(raw_output: str, *, max_chars: int = 1200) -> str:
    cleaned = raw_output.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[-max_chars:]


def _venv_python_path(venv_dir: Path) -> Path:
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _environment_cache_key(requirements: Sequence[str], install_pyinstaller: bool) -> str:
    payload = "\n".join(
        [
            sys.version.split()[0],
            str(install_pyinstaller),
            *sorted(requirements),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _wait_for_cached_environment(
    env_dir: Path,
    ready_marker: Path,
    venv_python: Path,
    *,
    lock_dir: Path,
    cancel_token: CancellationToken | None,
    timeout: int,
) -> Path | None:
    started_at = time.monotonic()
    while True:
        if ready_marker.exists() and venv_python.exists():
            return venv_python
        if not lock_dir.exists():
            return None
        if cancel_token:
            cancel_token.raise_if_cancelled()
        if time.monotonic() - started_at >= timeout:
            raise RuntimeError(f"Timed out waiting for cached environment: {env_dir}")
        time.sleep(0.25)


def _prepare_cached_virtualenv(
    cache_root: Path,
    *,
    requirements: Sequence[str],
    install_pyinstaller: bool,
    cancel_token: CancellationToken | None,
) -> Path:
    cache_root.mkdir(parents=True, exist_ok=True)
    env_name = _environment_cache_key(requirements, install_pyinstaller)
    env_dir = cache_root / env_name
    ready_marker = env_dir / ".ready"
    venv_python = _venv_python_path(env_dir)

    if ready_marker.exists() and venv_python.exists():
        return venv_python

    lock_dir = cache_root / f"{env_name}.lock"
    while True:
        try:
            lock_dir.mkdir()
            break
        except FileExistsError:
            cached_python = _wait_for_cached_environment(
                env_dir,
                ready_marker,
                venv_python,
                lock_dir=lock_dir,
                cancel_token=cancel_token,
                timeout=1800,
            )
            if cached_python is not None:
                return cached_python

    temp_env_dir = cache_root / f"{env_name}.tmp"
    try:
        if ready_marker.exists() and venv_python.exists():
            return venv_python

        if temp_env_dir.exists():
            shutil.rmtree(temp_env_dir, ignore_errors=True)

        base_python = resolve_python_command()
        run_command(
            [*base_python, "-m", "venv", str(temp_env_dir)],
            cwd=cache_root,
            timeout=300,
            cancel_token=cancel_token,
        )
        temp_python = _venv_python_path(temp_env_dir)

        run_command(
            [
                str(temp_python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--upgrade",
                "pip",
                "setuptools",
                "wheel",
            ],
            cwd=cache_root,
            timeout=600,
            cancel_token=cancel_token,
        )

        install_targets: list[str] = list(requirements)
        if install_pyinstaller:
            install_targets.append("pyinstaller")

        if install_targets:
            run_command(
                [
                    str(temp_python),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    *install_targets,
                ],
                cwd=cache_root,
                timeout=1800,
                cancel_token=cancel_token,
            )

        if env_dir.exists():
            shutil.rmtree(env_dir, ignore_errors=True)
        temp_env_dir.replace(env_dir)
        ready_marker.write_text(
            "\n".join(sorted({*requirements, *(["pyinstaller"] if install_pyinstaller else [])})),
            encoding="utf-8",
            newline="\n",
        )
        return _venv_python_path(env_dir)
    except Exception:  # noqa: BLE001
        if temp_env_dir.exists():
            shutil.rmtree(temp_env_dir, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(lock_dir, ignore_errors=True)


def prepare_virtualenv(
    workspace_dir: Path,
    *,
    requirements: Sequence[str],
    install_pyinstaller: bool,
    cache_root: Path | None = None,
    cancel_token: CancellationToken | None = None,
) -> Path:
    if cache_root is not None:
        return _prepare_cached_virtualenv(
            cache_root,
            requirements=requirements,
            install_pyinstaller=install_pyinstaller,
            cancel_token=cancel_token,
        )

    venv_dir = workspace_dir / ".venv"
    base_python = resolve_python_command()

    if venv_dir.exists():
        shutil.rmtree(venv_dir)

    run_command(
        [*base_python, "-m", "venv", str(venv_dir)],
        cwd=workspace_dir,
        timeout=300,
        cancel_token=cancel_token,
    )
    venv_python = _venv_python_path(venv_dir)

    run_command(
        [
            str(venv_python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--upgrade",
            "pip",
            "setuptools",
            "wheel",
        ],
        cwd=workspace_dir,
        timeout=600,
        cancel_token=cancel_token,
    )

    install_targets: list[str] = list(requirements)
    if install_pyinstaller:
        install_targets.append("pyinstaller")

    if install_targets:
        run_command(
            [str(venv_python), "-m", "pip", "install", "--disable-pip-version-check", *install_targets],
            cwd=workspace_dir,
            timeout=1800,
            cancel_token=cancel_token,
        )

    return venv_python


def sanitize_requirements(requirements: Iterable[str]) -> tuple[list[str], list[str]]:
    normalized: list[str] = []
    rejected: list[str] = []
    seen_normalized: set[str] = set()
    seen_rejected: set[str] = set()

    for requirement in requirements:
        cleaned = str(requirement).strip()
        if not cleaned:
            continue

        # Disallow pip option injection and direct URL/path style specifiers.
        if cleaned.startswith("-") or any(token in cleaned for token in ("@", "://", "\\", "/")):
            if cleaned not in seen_rejected:
                rejected.append(cleaned)
                seen_rejected.add(cleaned)
            continue

        # Normalize markers/specifiers such as google-generativeai>=0.8.5 to package names.
        package_token = re.split(r"[<>=!~\[\]\s]", cleaned, maxsplit=1)[0].strip()
        package = MODULE_PACKAGE_MAP.get(package_token, package_token)
        package = DEPRECATED_PACKAGE_ALIASES.get(package, package)

        # Accept any normal pip package name so new modules can be installed.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", package):
            if package not in seen_rejected:
                rejected.append(package)
                seen_rejected.add(package)
            continue

        normalized_package = package.lower()
        if normalized_package not in seen_normalized:
            normalized.append(normalized_package)
            seen_normalized.add(normalized_package)

    return sorted(normalized), sorted(rejected)


def _load_shared_env_metadata(metadata_path: Path) -> dict[str, object]:
    if not metadata_path.exists():
        return {}
    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(payload, dict):
        return {}
    return payload


def _write_shared_env_metadata(metadata_path: Path, packages: Iterable[str]) -> None:
    metadata_path.write_text(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "packages": sorted({str(item).strip() for item in packages if str(item).strip()}),
            },
            indent=2,
            ensure_ascii=True,
        ),
        encoding="utf-8",
        newline="\n",
    )


def _wait_for_shared_environment(
    env_dir: Path,
    metadata_path: Path,
    venv_python: Path,
    *,
    lock_dir: Path,
    cancel_token: CancellationToken | None,
    timeout: int,
) -> Path | None:
    started_at = time.monotonic()
    while True:
        metadata = _load_shared_env_metadata(metadata_path)
        installed = metadata.get("packages")
        if (
            venv_python.exists()
            and isinstance(installed, list)
            and metadata.get("python") == sys.version.split()[0]
        ):
            return venv_python
        if not lock_dir.exists():
            return None
        if cancel_token:
            cancel_token.raise_if_cancelled()
        if time.monotonic() - started_at >= timeout:
            raise RuntimeError(f"Timed out waiting for shared build environment: {env_dir}")
        time.sleep(0.25)


def prepare_shared_build_env(
    env_dir: Path,
    *,
    requirements: Sequence[str] = (),
    cancel_token: CancellationToken | None = None,
) -> Path:
    env_dir.parent.mkdir(parents=True, exist_ok=True)
    venv_python = _venv_python_path(env_dir)
    metadata_path = env_dir / ".packages.json"
    lock_dir = env_dir.with_name(f"{env_dir.name}.lock")
    normalized_requirements, _ = sanitize_requirements(requirements)
    desired_packages = sorted({*BASE_BUILD_PACKAGES, *normalized_requirements})

    metadata = _load_shared_env_metadata(metadata_path)
    installed = metadata.get("packages")
    if (
        venv_python.exists()
        and isinstance(installed, list)
        and metadata.get("python") == sys.version.split()[0]
        and set(desired_packages).issubset({str(item) for item in installed})
    ):
        return venv_python

    while True:
        try:
            lock_dir.mkdir()
            break
        except FileExistsError:
            cached_python = _wait_for_shared_environment(
                env_dir,
                metadata_path,
                venv_python,
                lock_dir=lock_dir,
                cancel_token=cancel_token,
                timeout=1800,
            )
            if cached_python is not None:
                return cached_python

    try:
        metadata = _load_shared_env_metadata(metadata_path)
        installed = metadata.get("packages")
        if not isinstance(installed, list):
            installed = []

        if not venv_python.exists() or metadata.get("python") != sys.version.split()[0]:
            if env_dir.exists():
                shutil.rmtree(env_dir, ignore_errors=True)
            base_python = resolve_python_command()
            run_command(
                [*base_python, "-m", "venv", str(env_dir)],
                cwd=env_dir.parent,
                timeout=300,
                cancel_token=cancel_token,
            )
            venv_python = _venv_python_path(env_dir)
            run_command(
                [
                    str(venv_python),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--upgrade",
                    "pip",
                    "setuptools",
                    "wheel",
                ],
                cwd=env_dir.parent,
                timeout=600,
                cancel_token=cancel_token,
            )
            installed = []

        installed_set = {str(item) for item in installed}
        if "google-genai" in desired_packages and "google-generativeai" in installed_set:
            run_command(
                [
                    str(venv_python),
                    "-m",
                    "pip",
                    "uninstall",
                    "-y",
                    "google-generativeai",
                ],
                cwd=env_dir.parent,
                timeout=600,
                cancel_token=cancel_token,
            )
            installed_set.discard("google-generativeai")
            installed = sorted(installed_set)

        missing_packages = [package for package in desired_packages if package not in {str(item) for item in installed}]
        if missing_packages:
            run_command(
                [
                    str(venv_python),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    *missing_packages,
                ],
                cwd=env_dir.parent,
                timeout=1800,
                cancel_token=cancel_token,
            )
            installed = sorted({*{str(item) for item in installed}, *missing_packages})

        _write_shared_env_metadata(metadata_path, installed)
        return venv_python
    finally:
        shutil.rmtree(lock_dir, ignore_errors=True)


def infer_requirements(files: Mapping[str, str], declared_dependencies: Iterable[str]) -> list[str]:
    local_roots = _local_module_roots(files)
    dependencies = {dep.strip() for dep in declared_dependencies if dep and dep.strip()}
    stdlib_modules = getattr(sys, "stdlib_module_names", set())

    for path, content in files.items():
        if not path.endswith(".py"):
            continue

        try:
            tree = ast.parse(content)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".", 1)[0]
                    _add_dependency(root, dependencies, local_roots, stdlib_modules)
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".", 1)[0]
                _add_dependency(root, dependencies, local_roots, stdlib_modules)

    sanitized, _ = sanitize_requirements(dependencies)
    return sanitized


def _add_dependency(
    module_name: str | None,
    dependencies: set[str],
    local_roots: set[str],
    stdlib_modules: Iterable[str],
) -> None:
    if not module_name or module_name in local_roots or module_name in stdlib_modules:
        return
    dependencies.add(MODULE_PACKAGE_MAP.get(module_name, module_name))


def _local_module_roots(files: Mapping[str, str]) -> set[str]:
    module_roots: set[str] = set()
    for relative_path in files:
        normalized = normalize_relative_path(relative_path)
        path = PurePosixPath(normalized)
        if len(path.parts) > 1:
            module_roots.add(path.parts[0])
        if path.suffix == ".py":
            module_roots.add(path.stem)
    return module_roots
