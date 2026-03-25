from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from google import genai

from config_store import CredentialSnapshot


BuildMode = str
ENFORCED_GEMINI_MODEL = "gemini-3-flash-preview"


def _split_env_items(raw_value: str | None, fallback: Sequence[str]) -> list[str]:
    if not raw_value:
        return list(fallback)

    values: list[str] = []
    for block in raw_value.replace("\r", "\n").split("\n"):
        for item in block.split(","):
            cleaned = item.strip()
            if cleaned:
                values.append(cleaned)
    return values or list(fallback)


@dataclass(frozen=True, slots=True)
class ProviderAttempt:
    provider: str
    model: str
    success: bool
    key_slot: int
    latency_ms: int
    error: str | None = None

    def to_dict(self) -> dict[str, str | bool | int | None]:
        return {
            "provider": self.provider,
            "model": self.model,
            "success": self.success,
            "key_slot": self.key_slot,
            "latency_ms": self.latency_ms,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class LLMResponse:
    content: str
    provider: str
    model: str
    trace: list[ProviderAttempt]


class LLMProviderError(RuntimeError):
    def __init__(self, message: str, trace: list[ProviderAttempt]) -> None:
        super().__init__(message)
        self.trace = trace


class LLMManager:
    def __init__(self) -> None:
        # Keep the backend chain pinned to one known-stable Gemini model.
        self.gemini_models = [ENFORCED_GEMINI_MODEL]

    async def generate_response(
        self,
        prompt: str,
        system_prompt: str,
        credentials: CredentialSnapshot | Mapping[str, Any] | None = None,
        *,
        mode: BuildMode = "moderate",
        expect_json: bool = False,
    ) -> LLMResponse:
        snapshot = self._coerce_credentials(credentials)
        trace: list[ProviderAttempt] = []

        provider_plan = [
            ("gemini", list(snapshot.gemini_api_keys), self.gemini_models),
        ]

        for provider_name, api_keys, models in provider_plan:
            if not api_keys:
                trace.append(
                    ProviderAttempt(
                        provider=provider_name,
                        model=models[0],
                        success=False,
                        key_slot=0,
                        latency_ms=0,
                        error=f"Missing {provider_name.upper()} API keys.",
                    )
                )
                continue

            for key_slot, api_key in enumerate(api_keys, start=1):
                for model in models:
                    started_at = time.perf_counter()
                    try:
                        if provider_name == "gemini":
                            content = await asyncio.to_thread(
                                self._call_gemini_sync,
                                prompt,
                                system_prompt,
                                api_key,
                                model,
                                mode,
                                expect_json,
                            )
                        else:
                            raise RuntimeError("Only Gemini provider is allowed in this pipeline.")
                    except Exception as exc:  # noqa: BLE001
                        trace.append(
                            ProviderAttempt(
                                provider=provider_name,
                                model=model,
                                success=False,
                                key_slot=key_slot,
                                latency_ms=int((time.perf_counter() - started_at) * 1000),
                                error=str(exc),
                            )
                        )
                        continue

                    trace.append(
                        ProviderAttempt(
                            provider=provider_name,
                            model=model,
                            success=True,
                            key_slot=key_slot,
                            latency_ms=int((time.perf_counter() - started_at) * 1000),
                        )
                    )
                    return LLMResponse(
                        content=content,
                        provider=provider_name,
                        model=model,
                        trace=trace,
                    )

        failure_lines = [
            f"{item.provider} key#{item.key_slot or '-'} ({item.model}): {item.error or 'unknown failure'}"
            for item in trace
        ]
        raise LLMProviderError(
            "All configured LLM provider chains failed.\n" + "\n".join(failure_lines),
            trace,
        )

    async def test_connection(
        self,
        credentials: CredentialSnapshot | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = await self.generate_response(
            prompt="Return the single word READY.",
            system_prompt="You are running a health check for AgentForge. Respond with READY only.",
            credentials=credentials,
            mode="simple",
        )
        return {
            "provider": response.provider,
            "model": response.model,
            "trace": [item.to_dict() for item in response.trace],
            "response_preview": response.content.strip()[:120],
        }

    def _coerce_credentials(self, credentials: CredentialSnapshot | Mapping[str, Any] | None) -> CredentialSnapshot:
        if isinstance(credentials, CredentialSnapshot):
            return credentials

        if credentials is None:
            return CredentialSnapshot(
                gemini_api_keys=tuple(self._coerce_key_list(os.getenv("GEMINI_API_KEYS") or os.getenv("GEMINI_API_KEY"))),
                groq_api_keys=tuple(self._coerce_key_list(os.getenv("GROQ_API_KEYS") or os.getenv("GROQ_API_KEY"))),
            )

        gemini_keys = credentials.get("gemini_api_keys")
        if gemini_keys is None:
            gemini_keys = credentials.get("gemini_api_key") or credentials.get("GEMINI_API_KEYS") or credentials.get("GEMINI_API_KEY")

        groq_keys = credentials.get("groq_api_keys")
        if groq_keys is None:
            groq_keys = credentials.get("groq_api_key") or credentials.get("GROQ_API_KEYS") or credentials.get("GROQ_API_KEY")

        return CredentialSnapshot(
            gemini_api_keys=tuple(self._coerce_key_list(gemini_keys)),
            groq_api_keys=tuple(self._coerce_key_list(groq_keys)),
        )

    def _coerce_key_list(self, raw_value: Sequence[str] | str | None) -> list[str]:
        if raw_value is None:
            return []
        if isinstance(raw_value, str):
            values = _split_env_items(raw_value, [])
        else:
            values = []
            for item in raw_value:
                values.extend(_split_env_items(str(item), []))

        deduped: list[str] = []
        seen: set[str] = set()
        for item in values:
            if item not in seen:
                deduped.append(item)
                seen.add(item)
        return deduped

    def _call_gemini_sync(
        self,
        prompt: str,
        system_prompt: str,
        api_key: str,
        model: str,
        mode: BuildMode,
        expect_json: bool,
    ) -> str:
        # Keep Gemini calls on the modern google.genai client.
        client = genai.Client(api_key=api_key)
        config: dict[str, Any] = {"system_instruction": system_prompt}
        if expect_json:
            config["response_mime_type"] = "application/json"
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=config,
        )
        content = self._extract_gemini_text(response)
        if not content:
            raise RuntimeError("Gemini returned an empty response.")
        return content

    def _extract_gemini_text(self, response: Any) -> str:
        direct_text = getattr(response, "text", None)
        if isinstance(direct_text, str) and direct_text.strip():
            return direct_text

        candidates = getattr(response, "candidates", None)
        if not candidates:
            return ""

        chunks: list[str] = []
        for candidate in candidates:
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", None) if content is not None else None
            if not parts:
                continue
            for part in parts:
                text = getattr(part, "text", None)
                if isinstance(text, str) and text.strip():
                    chunks.append(text)

        return "\n".join(chunks).strip()
