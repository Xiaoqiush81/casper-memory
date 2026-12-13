from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .codex_server import app_server

# Still usable through Codex exec although omitted from the default picker.
_SHOW_HIDDEN = {"gpt-5.6-sol"}


def list_codex_models() -> list[dict[str, Any]]:
    return _list_live_models() or _list_cached_models()


def _list_live_models(timeout: float = 6.0) -> list[dict[str, Any]]:
    """Ask Codex's app-server for the account's current picker catalog."""
    try:
        with app_server(timeout=timeout) as rpc:
            data = rpc.request(2, "model/list", {"includeHidden": True, "limit": 100})["data"]
            return [_live_model(item) for item in data if _visible_live_model(item)]
    except (OSError, RuntimeError, TypeError, ValueError, KeyError):
        return []


def _visible_live_model(item: object) -> bool:
    return (
        isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and bool(item["id"])
        and (not item.get("hidden") or item["id"] in _SHOW_HIDDEN)
    )


def _live_model(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "name": item.get("displayName") or item["id"],
        "default_reasoning_effort": item.get("defaultReasoningEffort") or "",
        "reasoning_efforts": [
            option["reasoningEffort"]
            for option in item.get("supportedReasoningEfforts", [])
            if isinstance(option, dict)
            and isinstance(option.get("reasoningEffort"), str)
        ],
    }


def _list_cached_models() -> list[dict[str, Any]]:
    codex_dir = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    cache_path = codex_dir / "models_cache.json"
    if not cache_path.is_file():
        return []
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    models = []
    for item in payload.get("models", []):
        if not isinstance(item, dict):
            continue
        slug = item.get("slug")
        if not isinstance(slug, str) or not slug:
            continue
        if item.get("visibility") != "list" and slug not in _SHOW_HIDDEN:
            continue
        efforts = [
            level["effort"]
            for level in item.get("supported_reasoning_levels", [])
            if isinstance(level, dict) and isinstance(level.get("effort"), str)
        ]
        models.append({
            "id": slug,
            "name": item.get("display_name") or slug,
            "default_reasoning_effort": item.get("default_reasoning_level") or "",
            "reasoning_efforts": efforts,
        })
    return models
