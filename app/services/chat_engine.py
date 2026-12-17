from __future__ import annotations

import os
from dataclasses import replace

from ..config import Settings, get_settings
from ..db import database
from .provider_profiles import runtime_settings

_ENGINES = {"api", "codex"}


def _preferences():
    with database() as db:
        return dict(db.execute("""
            SELECT key, value FROM runtime_preferences
            WHERE key IN ('chat_engine', 'codex_chat_model', 'codex_chat_reasoning_effort')
        """))


def _save(values):
    with database() as db:
        db.executemany("""
            INSERT INTO runtime_preferences(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, values.items())


def _engine(prefs):
    return "codex" if prefs.get("chat_engine") == "codex" else "api"


def active_engine() -> str:
    return _engine(_preferences())


def set_active_engine(engine: str) -> str:
    if engine not in _ENGINES:
        raise ValueError(f"未知聊天引擎：{engine}")
    _save({"chat_engine": engine})
    return engine


def _codex(prefs):
    return {
        "model": prefs.get("codex_chat_model", os.getenv("CASPER_CODEX_CHAT_MODEL", "").strip()),
        "reasoning_effort": prefs.get("codex_chat_reasoning_effort", os.getenv("CASPER_CODEX_CHAT_EFFORT", "").strip()),
    }


def codex_chat_preferences() -> dict[str, str]:
    return _codex(_preferences())


def set_codex_chat_preferences(model: str, reasoning_effort: str) -> dict[str, str]:
    values = {"codex_chat_model": model.strip(), "codex_chat_reasoning_effort": reasoning_effort.strip()}
    _save(values)
    return _codex(values)


def active_chat_settings(profile_id: str | None = None, engine: str | None = None) -> Settings:
    if engine and engine not in _ENGINES:
        raise ValueError(f"未知聊天引擎：{engine}")
    if profile_id is not None or engine == "api":
        return runtime_settings(profile_id)
    prefs = _preferences()
    if (engine or _engine(prefs)) == "api":
        return runtime_settings()
    # Local Codex never needs to load or decrypt a saved API profile.
    return replace(get_settings(), provider="codex-cli", api_base="", api_key="", **_codex(prefs))
