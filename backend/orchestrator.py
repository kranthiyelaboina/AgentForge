from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from agents.architect import ArchitectAgent, BuildMode
from agents.builder import BuilderAgent
from agents.coder import CoderAgent
from agents.packager import PackagerAgent
from agents.runtime_support import CancellationToken, TaskCancelledError, summarize_output
from agents.tester import TesterAgent
from config_store import CredentialSnapshot


PIPELINE_ORDER = ["architecting", "coding", "testing", "building", "packaging"]


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _display_timestamp() -> str:
    return datetime.now().strftime("%H:%M:%S")


@dataclass(slots=True)
class TaskEvent:
    timestamp: str
    display_time: str
    stage: str
    agent: str
    level: str
    message: str
    detail: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "timestamp": self.timestamp,
            "display_time": self.display_time,
            "stage": self.stage,
            "agent": self.agent,
            "level": self.level,
            "message": self.message,
            "detail": self.detail,
        }

    def to_log_line(self) -> str:
        suffix = f" | {self.detail}" if self.detail else ""
        return f"{self.display_time} | {self.agent.upper()} | {self.message}{suffix}"


@dataclass(slots=True)
class TaskRecord:
    task_id: str
    prompt: str
    mode: BuildMode
    stage: str = "queued"
    active_stage: str = "queued"
    progress_percent: int = 0
    progress_label: str = "Queued"
    logs: list[str] = field(default_factory=list)
    events: list[TaskEvent] = field(default_factory=list)
    attempt: int = 0
    provider_history: list[dict[str, Any]] = field(default_factory=list)
    artifact_path: str | None = None
    download_name: str | None = None
    error: str | None = None
    cancel_requested: bool = False
    created_at: str = field(default_factory=_utcnow)
    updated_at: str = field(default_factory=_utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "prompt": self.prompt,
            "mode": self.mode,
            "stage": self.stage,
            "active_stage": self.active_stage,
            "progress_percent": self.progress_percent,
            "progress_label": self.progress_label,
            "logs": self.logs,
            "events": [event.to_dict() for event in self.events],
            "attempt": self.attempt,
            "provider_history": self.provider_history,
            "artifact_path": self.artifact_path,
            "download_name": self.download_name,
            "download_ready": bool(self.artifact_path and Path(self.artifact_path).exists()),
            "error": self.error,
            "cancel_requested": self.cancel_requested,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class AgentOrchestrator:
    def __init__(
        self,
        *,
        architect: ArchitectAgent,
        coder: CoderAgent,
        tester: TesterAgent,
        builder: BuilderAgent,
        packager: PackagerAgent,
    ) -> None:
        self.architect = architect
        self.coder = coder
        self.tester = tester
        self.builder = builder
        self.packager = packager
        self._tasks: dict[str, TaskRecord] = {}
        self._cancellations: dict[str, CancellationToken] = {}
        self._lock = asyncio.Lock()

    async def create_task(self, prompt: str, mode: BuildMode) -> str:
        task_id = uuid4().hex
        record = TaskRecord(task_id=task_id, prompt=prompt, mode=mode)
        async with self._lock:
            self._tasks[task_id] = record
            self._cancellations[task_id] = CancellationToken()
        await self.emit_event(
            task_id,
            stage="queued",
            agent="system",
            message="Task accepted and queued.",
            detail=f"Mode: {mode}",
        )
        return task_id

    async def get_status(self, task_id: str) -> dict[str, Any] | None:
        async with self._lock:
            record = self._tasks.get(task_id)
            return record.to_dict() if record else None

    async def cancel_task(self, task_id: str) -> dict[str, Any] | None:
        async with self._lock:
            record = self._tasks.get(task_id)
            token = self._cancellations.get(task_id)
            if record is None or token is None:
                return None
            if record.stage in {"done", "failed", "cancelled"}:
                return record.to_dict()

            record.cancel_requested = True
            record.progress_label = "Stopping build..."
            record.updated_at = _utcnow()

        token.cancel()
        await self.emit_event(
            task_id,
            stage=self._current_stage_name(task_id),
            agent="system",
            level="warning",
            message="Cancellation requested.",
            detail="AgentForge is stopping the active task and terminating running subprocesses.",
        )
        return await self.get_status(task_id)

    async def run_task(self, task_id: str, prompt: str, credentials: CredentialSnapshot, mode: BuildMode) -> None:
        cancel_token = self._cancellations.get(task_id)
        if cancel_token is None:
            return
        try:
            max_attempts = self._max_validation_attempts(mode)
            self._raise_if_cancelled(cancel_token)
            await self.set_stage(task_id, "architecting", label="Designing the build plan")
            await self.emit_event(
                task_id,
                stage="architecting",
                agent="architect",
                message="Interpreting the app brief.",
                detail=f"Prompt length: {len(prompt)} characters. Mode: {mode}.",
            )
            architect_result = await self.architect.design_application(prompt, credentials, mode=mode)
            self._raise_if_cancelled(cancel_token)
            await self.extend_provider_history(task_id, architect_result.provider_trace, agent="architect")
            manifest = architect_result.manifest
            await self.emit_event(
                task_id,
                stage="architecting",
                agent="architect",
                level="success",
                message="Architecture manifest finalized.",
                detail=(
                    f"Type: {manifest.app_type}. Files: {len(manifest.files)}. "
                    f"Dependencies: {', '.join(manifest.dependencies) if manifest.dependencies else 'none'}."
                ),
            )
            await self.emit_event(
                task_id,
                stage="architecting",
                agent="architect",
                level="trace",
                message="Declared workspace layout.",
                detail="; ".join(f"{item.path} ({item.purpose})" for item in manifest.files),
            )

            await self.set_stage(task_id, "coding", label="Generating the source tree")
            await self.emit_event(
                task_id,
                stage="coding",
                agent="coder",
                message="Starting autonomous generate-and-repair loop.",
                detail=("Max attempts: unlimited until success/cancel. Declared files: " + ", ".join(item.path for item in manifest.files)),
            )

            validation_result = None
            bundle = None
            repair_report: str | None = None
            attempt = 0
            while True:
                attempt += 1
                await self.set_attempt(task_id, attempt)
                await self.set_stage(task_id, "coding", label=f"Generating/repairing source pass {attempt}")
                await self.emit_event(
                    task_id,
                    stage="coding",
                    agent="coder",
                    message="Generating candidate implementation.",
                    detail=(repair_report[:1200] if repair_report else "Using manifest and user prompt constraints."),
                )
                try:
                    coder_result = await self.coder.generate_code(
                        user_prompt=prompt,
                        manifest=manifest,
                        credentials=credentials,
                        mode=mode,
                        error_report=repair_report,
                        previous_bundle=bundle,
                    )
                except Exception as coder_exc:  # noqa: BLE001
                    repair_report = (
                        "Coder generation failed. Produce strict raw JSON and fix all issues.\n"
                        f"Failure detail:\n{coder_exc}"
                    )
                    await self.emit_event(
                        task_id,
                        stage="coding",
                        agent="coder",
                        level="warning",
                        message="Generation failed. Retrying with automatic repair feedback.",
                        detail=str(coder_exc)[:1200],
                    )
                    continue

                self._raise_if_cancelled(cancel_token)
                await self.extend_provider_history(task_id, coder_result.provider_trace, agent="coder")
                bundle = coder_result.bundle
                await self.emit_event(
                    task_id,
                    stage="coding",
                    agent="coder",
                    level="success",
                    message="Code bundle generated.",
                    detail=(
                        f"Files: {len(bundle.files)}. "
                        f"Declared requirements: {', '.join(bundle.requirements) if bundle.requirements else 'none'}."
                    ),
                )
                if bundle.explanation:
                    await self.emit_event(
                        task_id,
                        stage="coding",
                        agent="coder",
                        level="trace",
                        message="Coder implementation notes.",
                        detail=bundle.explanation[:1200],
                    )

                await self.set_stage(task_id, "testing", label=f"Running validation pass {attempt}")
                await self.emit_event(
                    task_id,
                    stage="testing",
                    agent="tester",
                    message="Executing validation suite.",
                    detail="Checks: AST parse, compile, py_compile, self-test, smoke run.",
                )
                validation_result = await asyncio.to_thread(
                    self.tester.validate,
                    manifest,
                    bundle,
                    prompt,
                    cancel_token,
                    mode,
                )
                self._raise_if_cancelled(cancel_token)

                for check in validation_result.checks:
                    await self.emit_event(
                        task_id,
                        stage="testing",
                        agent="tester",
                        level="trace",
                        message=check,
                    )

                if validation_result.success:
                    await self.emit_event(
                        task_id,
                        stage="testing",
                        agent="tester",
                        level="success",
                        message="Validation passed.",
                        detail=f"Attempt {attempt} succeeded.",
                    )
                    break

                repair_report = validation_result.to_error_report()
                await self.emit_event(
                    task_id,
                    stage="testing",
                    agent="tester",
                    level="warning",
                    message="Validation failed.",
                    detail=repair_report,
                )

                await self.emit_event(
                    task_id,
                    stage="coding",
                    agent="coder",
                    message="Preparing autonomous repair pass.",
                    detail=f"Attempt {attempt + 1} will address tester findings.",
                )

            if bundle is None:
                raise RuntimeError("Autonomous generation loop exhausted without producing a valid code bundle.")

            await self.set_stage(task_id, "building", label="Preparing build workspace with global AgentForge/build_env")
            await self.emit_event(
                task_id,
                stage="building",
                agent="builder",
                message="Writing files and resolving dependencies in shared build environment.",
            )
            build_result = await asyncio.to_thread(
                self.builder.build,
                task_id,
                manifest,
                bundle,
                cancel_token,
            )
            self._raise_if_cancelled(cancel_token)
            await self.emit_event(
                task_id,
                stage="building",
                agent="builder",
                level="success",
                message="Workspace assembled.",
                detail=(
                    f"Workspace: {build_result.workspace_dir}. Artifact dir: {build_result.artifact_dir}. "
                    f"Requirements: {', '.join(build_result.requirements) if build_result.requirements else 'none'}."
                ),
            )

            await self.set_stage(task_id, "packaging", label="Assembling the Windows build bundle")
            await self.emit_event(
                task_id,
                stage="packaging",
                agent="packager",
                message="Launching PyInstaller onedir build.",
                detail=f"Entrypoint: {manifest.entrypoint}. Console: {manifest.packaging.console}.",
            )
            package_result = await asyncio.to_thread(
                self.packager.package,
                manifest,
                build_result,
                cancel_token,
            )
            self._raise_if_cancelled(cancel_token)
            if package_result.build_output.strip():
                await self.emit_event(
                    task_id,
                    stage="packaging",
                    agent="packager",
                    level="trace",
                    message="PyInstaller output tail.",
                    detail=summarize_output(package_result.build_output),
                )
            await self.mark_done(
                task_id,
                artifact_path=str(package_result.artifact_path),
                download_name=package_result.download_name,
            )
            await self.emit_event(
                task_id,
                stage="done",
                agent="packager",
                level="success",
                message="Packaging complete.",
                detail=f"Build bundle ready: {package_result.download_name}",
            )
        except TaskCancelledError as exc:
            await self.mark_cancelled(task_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            await self.mark_failed(task_id, str(exc))

    async def set_stage(self, task_id: str, stage: str, *, label: str | None = None) -> None:
        async with self._lock:
            record = self._require_record(task_id)
            record.stage = stage
            if stage not in {"done", "failed"}:
                record.active_stage = stage
            record.progress_percent = self._calculate_progress(stage, record.attempt)
            if label:
                record.progress_label = label
            record.updated_at = _utcnow()

    async def set_attempt(self, task_id: str, attempt: int) -> None:
        async with self._lock:
            record = self._require_record(task_id)
            record.attempt = attempt
            record.progress_percent = self._calculate_progress(record.stage, attempt)
            record.updated_at = _utcnow()

    async def emit_event(
        self,
        task_id: str,
        *,
        stage: str,
        agent: str,
        message: str,
        detail: str | None = None,
        level: str = "info",
    ) -> None:
        event = TaskEvent(
            timestamp=_utcnow(),
            display_time=_display_timestamp(),
            stage=stage,
            agent=agent,
            level=level,
            message=message,
            detail=detail,
        )
        async with self._lock:
            record = self._require_record(task_id)
            record.events.append(event)
            record.logs.append(event.to_log_line())
            if level != "trace" or stage in {"done", "failed"}:
                record.progress_label = message
            record.updated_at = _utcnow()

    async def extend_provider_history(
        self,
        task_id: str,
        trace: list[dict[str, Any]],
        *,
        agent: str,
    ) -> None:
        async with self._lock:
            record = self._require_record(task_id)
            for item in trace:
                record.provider_history.append({"agent": agent, **item})
            record.updated_at = _utcnow()

        for item in trace:
            message = (
                f"Provider attempt {item.get('provider')}::{item.get('model')} "
                f"(key #{item.get('key_slot') or '-'})"
            )
            detail = (
                f"{'success' if item.get('success') else 'failed'} in {item.get('latency_ms', 0)} ms"
                + (f" | {item.get('error')}" if item.get("error") else "")
            )
            await self.emit_event(
                task_id,
                stage=self._current_stage_name(task_id),
                agent=agent,
                level="trace" if item.get("success") else "warning",
                message=message,
                detail=detail,
            )

    async def mark_done(self, task_id: str, *, artifact_path: str, download_name: str) -> None:
        async with self._lock:
            record = self._require_record(task_id)
            record.stage = "done"
            record.active_stage = "packaging"
            record.progress_percent = 100
            record.progress_label = "Build complete"
            record.artifact_path = artifact_path
            record.download_name = download_name
            record.error = None
            record.updated_at = _utcnow()

    async def mark_failed(self, task_id: str, error: str) -> None:
        async with self._lock:
            record = self._require_record(task_id)
            record.stage = "failed"
            record.active_stage = record.active_stage or record.stage
            record.progress_label = "Build failed"
            record.error = error
            record.updated_at = _utcnow()

        await self.emit_event(
            task_id,
            stage="failed",
            agent="system",
            level="error",
            message="Task failed.",
            detail=error,
        )

    async def mark_cancelled(self, task_id: str, reason: str) -> None:
        async with self._lock:
            record = self._require_record(task_id)
            record.stage = "cancelled"
            record.progress_label = "Build cancelled"
            record.error = reason
            record.cancel_requested = True
            record.updated_at = _utcnow()

        await self.emit_event(
            task_id,
            stage="cancelled",
            agent="system",
            level="warning",
            message="Task cancelled.",
            detail=reason,
        )

    def _current_stage_name(self, task_id: str) -> str:
        record = self._tasks.get(task_id)
        return record.stage if record else "queued"

    def _calculate_progress(self, stage: str, attempt: int) -> int:
        if stage == "queued":
            return 3
        if stage == "architecting":
            return 14
        if stage == "coding":
            return 34
        if stage == "testing":
            return min(62, 48 + max(1, attempt) * 6)
        if stage == "building":
            return 78
        if stage == "packaging":
            return 92
        if stage == "done":
            return 100
        if stage == "cancelled":
            return 0
        return 0

    def _max_validation_attempts(self, mode: BuildMode) -> int:
        raw_value = os.getenv("AGENTFORGE_MAX_AUTOFIX_ATTEMPTS", "")
        if raw_value.strip().isdigit():
            return max(1, int(raw_value.strip()))
        return 999999

    def _simple_mode_timeout_seconds(self) -> int:
        raw_value = os.getenv("AGENTFORGE_SIMPLE_MODE_TIMEOUT_SECONDS", "")
        if raw_value.strip().isdigit():
            return max(30, int(raw_value.strip()))
        return 60

    def _raise_if_simple_deadline_exceeded(self, mode: BuildMode, started_at: float) -> None:
        _ = (mode, started_at)
        return

    def _raise_if_cancelled(self, cancel_token: CancellationToken) -> None:
        cancel_token.raise_if_cancelled()

    def _require_record(self, task_id: str) -> TaskRecord:
        record = self._tasks.get(task_id)
        if not record:
            raise KeyError(f"Unknown task_id: {task_id}")
        return record
