from __future__ import annotations

import asyncio
import multiprocessing
import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import uvicorn

from agents.architect import ArchitectAgent
from agents.builder import BuilderAgent
from agents.coder import CoderAgent
from agents.packager import PackagerAgent
from agents.tester import TesterAgent
from config_store import ConfigStore
from llm_manager import LLMManager
from orchestrator import AgentOrchestrator


BuildMode = Literal["simple", "moderate", "complex"]

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

config_store = ConfigStore()
config_store.apply_to_env()
llm_manager = LLMManager()
orchestrator = AgentOrchestrator(
    architect=ArchitectAgent(llm_manager),
    coder=CoderAgent(llm_manager),
    tester=TesterAgent(config_store),
    builder=BuilderAgent(config_store),
    packager=PackagerAgent(config_store),
)


app = FastAPI(title="AgentForge Backend", version="1.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=1)
    mode: BuildMode = "moderate"


class SaveApiKeysRequest(BaseModel):
    groq_api_keys: list[str] | None = None
    gemini_api_keys: list[str] | None = None
    groq_api_key: str | None = None
    gemini_api_key: str | None = None


def _payload_keys(payload: SaveApiKeysRequest, provider: str) -> list[str] | None:
    plural = getattr(payload, f"{provider}_api_keys")
    singular = getattr(payload, f"{provider}_api_key")

    if plural is not None:
        return plural
    if singular is not None:
        return [singular] if singular.strip() else []
    return None


@app.get("/api/health")
async def health_check() -> dict[str, object]:
    return {
        "ready": True,
        "provider_priority": ["gemini", "groq"],
        "supported_modes": ["simple", "moderate", "complex"],
        "supported_app_types": ["cli", "tkinter", "customtkinter"],
        "keys": config_store.get_masked_api_key_status(),
    }


@app.get("/api/settings/api-keys")
async def get_api_keys() -> dict[str, object]:
    return config_store.get_masked_api_key_status()


@app.post("/api/settings/api-keys")
async def save_api_keys(payload: SaveApiKeysRequest) -> dict[str, object]:
    snapshot = config_store.save_api_keys(
        groq_api_keys=_payload_keys(payload, "groq"),
        gemini_api_keys=_payload_keys(payload, "gemini"),
    )
    return {
        **config_store.get_masked_api_key_status(),
        "saved": snapshot.has_any_key(),
    }


@app.delete("/api/settings/api-keys/{provider}")
async def clear_provider_api_keys(provider: str) -> dict[str, object]:
    try:
        snapshot = config_store.clear_provider_keys(provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        **config_store.get_masked_api_key_status(),
        "saved": snapshot.has_any_key(),
    }


@app.delete("/api/settings/api-keys/{provider}/{key_index}")
async def remove_provider_api_key(provider: str, key_index: int) -> dict[str, object]:
    try:
        snapshot = config_store.remove_provider_key_at(provider, key_index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except IndexError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return {
        **config_store.get_masked_api_key_status(),
        "saved": snapshot.has_any_key(),
    }


@app.post("/api/settings/test-llm")
async def test_llm_connection() -> dict[str, object]:
    snapshot = config_store.snapshot_credentials()
    if not snapshot.has_any_key():
        raise HTTPException(status_code=400, detail="Add at least one API key before testing the connection.")

    try:
        result = await llm_manager.test_connection(snapshot)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"ok": True, **result}


@app.post("/api/generate")
async def generate_application(payload: GenerateRequest) -> dict[str, str]:
    snapshot = config_store.snapshot_credentials()
    if not snapshot.has_any_key():
        raise HTTPException(status_code=400, detail="At least one API key is required to generate an application.")

    prompt = payload.prompt.strip()
    task_id = await orchestrator.create_task(prompt, payload.mode)
    asyncio.create_task(orchestrator.run_task(task_id, prompt, snapshot, payload.mode))
    return {"task_id": task_id}


@app.get("/api/status/{task_id}")
async def get_status(task_id: str) -> dict[str, object]:
    status = await orchestrator.get_status(task_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    return status


@app.post("/api/cancel/{task_id}")
async def cancel_task(task_id: str) -> dict[str, object]:
    status = await orchestrator.cancel_task(task_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    return status


@app.get("/api/download/{task_id}")
async def download_artifact(task_id: str) -> FileResponse:
    status = await orchestrator.get_status(task_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    if status["stage"] != "done" or not status.get("artifact_path"):
        raise HTTPException(status_code=409, detail="The build bundle is not ready for download yet.")

    artifact_path = Path(str(status["artifact_path"]))
    if not artifact_path.exists():
        raise HTTPException(status_code=404, detail="Generated build bundle could not be found.")

    return FileResponse(
        path=str(artifact_path),
        filename=str(status.get("download_name") or artifact_path.name),
        media_type="application/octet-stream",
    )


if __name__ == "__main__":
    multiprocessing.freeze_support()
    port = int(os.getenv("AGENTFORGE_PORT", "8000"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
