from __future__ import annotations

import json
from typing import Any


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if not cleaned.startswith("```"):
        return cleaned

    lines = cleaned.splitlines()
    if not lines:
        return cleaned

    if lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _extract_first_json_candidate(text: str) -> str:
    starts = []
    for token in ("{", "["):
        idx = text.find(token)
        if idx >= 0:
            starts.append(idx)
    if not starts:
        return text.strip()

    start = min(starts)
    for end in range(len(text), start, -1):
        candidate = text[start:end].strip()
        if not candidate:
            continue
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            continue
    return text[start:].strip()


def parse_raw_json(text: str, *, label: str) -> Any:
    candidate = _extract_first_json_candidate(_strip_code_fences(text))
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} did not return valid JSON: {exc}") from exc


def to_pretty_json(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=True)
