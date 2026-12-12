from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from pathlib import Path
from typing import Any

# Codex can accept newly released models before model/list starts advertising them.
# Keep this narrow and remove entries once the live catalog catches up.
_CATALOG_SUPPLEMENTS = [
    {
        "id": "gpt-6.2-sol",
        "name": "GPT-6.2 Sol",
        "default_reasoning_effort": "medium",
        "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"],
    },
    {
        "id": "gpt-6.2-astra",
        "name": "GPT-6.2 Astra",
        "default_reasoning_effort": "medium",
        "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"],
    },
]


def list_codex_models() -> list[dict[str, Any]]:
    live_models = _list_live_models()
    discovered = live_models or _list_cached_models()
    return _merge_models(_CATALOG_SUPPLEMENTS, discovered)


def _merge_models(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for group in groups:
        for model in group:
            merged.setdefault(model["id"], model)
    return list(merged.values())


def _list_live_models(timeout: float = 6.0) -> list[dict[str, Any]]:
    """Ask Codex's app-server for the account's current picker catalog."""
    process: subprocess.Popen[str] | None = None
    messages: queue.Queue[dict[str, Any]] = queue.Queue()
    try:
        process = subprocess.Popen(
            ["codex", "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        assert process.stdin is not None
        assert process.stdout is not None

        def read_responses() -> None:
            assert process is not None and process.stdout is not None
            for line in process.stdout:
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(message, dict):
                    messages.put(message)

        threading.Thread(target=read_responses, daemon=True).start()
        requests = (
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {"name": "casper-memory", "version": "0.1.0"},
                    "capabilities": {},
                },
            },
            {
                "id": 2,
                "method": "model/list",
                "params": {"includeHidden": False, "limit": 100},
            },
        )
        for request in requests:
            process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()

        while True:
            message = messages.get(timeout=timeout)
            if message.get("id") != 2:
                continue
            data = (message.get("result") or {}).get("data") or []
            return [_live_model(item) for item in data if _visible_live_model(item)]
    except (OSError, queue.Empty, TypeError, ValueError):
        return []
    finally:
        if process is not None and process.poll() is None:
            process.terminate()


def _visible_live_model(item: object) -> bool:
    return (
        isinstance(item, dict)
        and not item.get("hidden", False)
        and isinstance(item.get("id"), str)
        and bool(item["id"])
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
        if not isinstance(item, dict) or item.get("visibility") != "list":
            continue
        slug = item.get("slug")
        if not isinstance(slug, str) or not slug:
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
