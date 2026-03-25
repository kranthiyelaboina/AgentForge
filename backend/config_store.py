from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _split_key_string(raw_value: str | None) -> list[str]:
    if not raw_value:
        return []

    parts: list[str] = []
    for block in raw_value.replace("\r", "\n").split("\n"):
        for item in block.split(","):
            cleaned = item.strip()
            if cleaned:
                parts.append(cleaned)
    return parts


def _normalize_key_list(values: Sequence[str] | str | None) -> list[str]:
    if values is None:
        return []

    if isinstance(values, str):
        raw_items = _split_key_string(values)
    else:
        raw_items = []
        for item in values:
            raw_items.extend(_split_key_string(str(item)))

    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if item not in seen:
            normalized.append(item)
            seen.add(item)
    return normalized


def _mask_key(value: str) -> str:
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


@dataclass(frozen=True, slots=True)
class CredentialSnapshot:
    gemini_api_keys: tuple[str, ...] = ()
    groq_api_keys: tuple[str, ...] = ()

    @property
    def gemini_api_key(self) -> str | None:
        return self.gemini_api_keys[0] if self.gemini_api_keys else None

    @property
    def groq_api_key(self) -> str | None:
        return self.groq_api_keys[0] if self.groq_api_keys else None

    def has_any_key(self) -> bool:
        return bool(self.gemini_api_keys or self.groq_api_keys)

    def as_dict(self) -> dict[str, list[str] | str | None]:
        return {
            "gemini_api_keys": list(self.gemini_api_keys),
            "groq_api_keys": list(self.groq_api_keys),
            "gemini_api_key": self.gemini_api_key,
            "groq_api_key": self.groq_api_key,
        }


class ConfigStore:
    def __init__(self) -> None:
        appdata_root = Path(os.getenv("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        self.app_root = appdata_root / "AgentForge"
        self.settings_path = self.app_root / "settings.json"
        self.artifacts_root = self.app_root / "artifacts"
        self.temp_root = self.app_root / "temp"

        self.app_root.mkdir(parents=True, exist_ok=True)
        self.artifacts_root.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)

    def load_settings(self) -> dict[str, Any]:
        if not self.settings_path.exists():
            return {}

        try:
            raw_payload = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}

        if not isinstance(raw_payload, dict):
            return {}

        gemini_keys = self._coerce_provider_keys(raw_payload, provider="gemini")
        groq_keys = self._coerce_provider_keys(raw_payload, provider="groq")

        return {
            "gemini_api_keys": gemini_keys,
            "groq_api_keys": groq_keys,
            "updated_at": raw_payload.get("updated_at"),
        }

    def save_api_keys(
        self,
        *,
        gemini_api_keys: Sequence[str] | str | None = None,
        groq_api_keys: Sequence[str] | str | None = None,
    ) -> CredentialSnapshot:
        settings = self.load_settings()

        if gemini_api_keys is not None:
            settings["gemini_api_keys"] = _normalize_key_list(gemini_api_keys)
        if groq_api_keys is not None:
            settings["groq_api_keys"] = _normalize_key_list(groq_api_keys)

        settings["updated_at"] = _utcnow()
        self.settings_path.write_text(
            json.dumps(settings, indent=2, ensure_ascii=True),
            encoding="utf-8",
            newline="\n",
        )

        self.apply_to_env()
        return self.snapshot_credentials()

    def clear_provider_keys(self, provider: str) -> CredentialSnapshot:
        provider_name = provider.strip().lower()
        if provider_name not in {"gemini", "groq"}:
            raise ValueError(f"Unsupported provider: {provider}")

        settings = self.load_settings()
        settings[f"{provider_name}_api_keys"] = []
        settings["updated_at"] = _utcnow()
        self.settings_path.write_text(
            json.dumps(settings, indent=2, ensure_ascii=True),
            encoding="utf-8",
            newline="\n",
        )
        self.apply_to_env()
        return self.snapshot_credentials()

    def remove_provider_key_at(self, provider: str, index: int) -> CredentialSnapshot:
        provider_name = provider.strip().lower()
        if provider_name not in {"gemini", "groq"}:
            raise ValueError(f"Unsupported provider: {provider}")
        if index < 0:
            raise IndexError("Key index must be zero or greater.")

        settings = self.load_settings()
        key_name = f"{provider_name}_api_keys"
        keys = _normalize_key_list(settings.get(key_name))
        if index >= len(keys):
            raise IndexError(f"Key index out of range for {provider_name}: {index}")

        del keys[index]
        settings[key_name] = keys
        settings["updated_at"] = _utcnow()
        self.settings_path.write_text(
            json.dumps(settings, indent=2, ensure_ascii=True),
            encoding="utf-8",
            newline="\n",
        )
        self.apply_to_env()
        return self.snapshot_credentials()

    def snapshot_credentials(self) -> CredentialSnapshot:
        settings = self.load_settings()
        gemini_keys = settings.get("gemini_api_keys") or self._env_provider_keys("gemini")
        groq_keys = settings.get("groq_api_keys") or self._env_provider_keys("groq")
        return CredentialSnapshot(
            gemini_api_keys=tuple(_normalize_key_list(gemini_keys)),
            groq_api_keys=tuple(_normalize_key_list(groq_keys)),
        )

    def apply_to_env(self) -> None:
        snapshot = self.snapshot_credentials()
        self._set_env_provider_keys("gemini", snapshot.gemini_api_keys)
        self._set_env_provider_keys("groq", snapshot.groq_api_keys)

    def get_masked_api_key_status(self) -> dict[str, Any]:
        snapshot = self.snapshot_credentials()
        gemini_previews = [_mask_key(item) for item in snapshot.gemini_api_keys]
        groq_previews = [_mask_key(item) for item in snapshot.groq_api_keys]

        return {
            "provider_priority": ["gemini", "groq"],
            "has_gemini_key": bool(snapshot.gemini_api_keys),
            "has_groq_key": bool(snapshot.groq_api_keys),
            "gemini_key_count": len(snapshot.gemini_api_keys),
            "groq_key_count": len(snapshot.groq_api_keys),
            "gemini_key_preview": gemini_previews[0] if gemini_previews else "",
            "groq_key_preview": groq_previews[0] if groq_previews else "",
            "gemini_key_previews": gemini_previews,
            "groq_key_previews": groq_previews,
            "settings_path": str(self.settings_path),
        }

    def get_task_artifact_dir(self, task_id: str) -> Path:
        artifact_dir = self.artifacts_root / task_id
        artifact_dir.mkdir(parents=True, exist_ok=True)
        return artifact_dir

    def _coerce_provider_keys(self, payload: dict[str, Any], *, provider: str) -> list[str]:
        plural_key = f"{provider}_api_keys"
        singular_key = f"{provider}_api_key"

        if plural_key in payload:
            return _normalize_key_list(payload.get(plural_key))
        return _normalize_key_list(payload.get(singular_key))

    def _env_provider_keys(self, provider: str) -> list[str]:
        plural_env = f"{provider.upper()}_API_KEYS"
        singular_env = f"{provider.upper()}_API_KEY"
        return _normalize_key_list(os.getenv(plural_env) or os.getenv(singular_env))

    def _set_env_provider_keys(self, provider: str, keys: Iterable[str]) -> None:
        normalized = _normalize_key_list(list(keys))
        plural_env = f"{provider.upper()}_API_KEYS"
        singular_env = f"{provider.upper()}_API_KEY"

        if normalized:
            os.environ[plural_env] = "\n".join(normalized)
            os.environ[singular_env] = normalized[0]
        else:
            os.environ.pop(plural_env, None)
            os.environ.pop(singular_env, None)
