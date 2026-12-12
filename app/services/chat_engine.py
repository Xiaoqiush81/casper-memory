from __future__ import annotations

import os
from dataclasses import replace

from ..config import Settings
from ..db import database
from .provider_profiles import runtime_settings

_ENGINES = {"api", "codex"}


def active_engine() -> str:
    with database() as connection:
        row = connection.execute(
            "SELECT value FROM runtime_preferences WHERE key = 'chat_engine'"
        ).fetchone()
    return row["value"] if row and row["value"] in _ENGINES else "api"


def set_active_engine(engine: str) -> str:
    if engine not in _ENGINES:
        raise ValueError(f"未知聊天引擎：{engine}")
    with database() as connection:
        connection.execute(
            """
            INSERT INTO runtime_preferences(key, value) VALUES ('chat_engine', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (engine,),
        )
    return engine


def codex_chat_preferences() -> dict[str, str]:
    with database() as connection:
        rows = connection.execute(
            "SELECT key, value FROM runtime_preferences WHERE key IN (?, ?)",
            ("codex_chat_model", "codex_chat_reasoning_effort"),
        ).fetchall()
    values = {row["key"]: row["value"] for row in rows}
    return {
        "model": values.get("codex_chat_model", os.getenv("CASPER_CODEX_CHAT_MODEL", "").strip()),
        "reasoning_effort": values.get(
            "codex_chat_reasoning_effort",
            os.getenv("CASPER_CODEX_CHAT_EFFORT", "").strip(),
        ),
    }


def set_codex_chat_preferences(model: str, reasoning_effort: str) -> dict[str, str]:
    with database() as connection:
        connection.executemany(
            """
            INSERT INTO runtime_preferences(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            [
                ("codex_chat_model", model.strip()),
                ("codex_chat_reasoning_effort", reasoning_effort.strip()),
            ],
        )
    return codex_chat_preferences()


def active_chat_settings(
    profile_id: str | None = None,
    engine: str | None = None,
) -> Settings:
    settings = runtime_settings(profile_id)
    selected = engine or active_engine()
    if selected not in _ENGINES:
        raise ValueError(f"未知聊天引擎：{selected}")
    if profile_id is not None or selected == "api":
        return settings
    codex = codex_chat_preferences()
    return replace(
        settings,
        provider="codex-cli",
        model=codex["model"],
        api_base="",
        api_key="",
        reasoning_effort=codex["reasoning_effort"],
    )
