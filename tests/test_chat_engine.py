from __future__ import annotations

from pathlib import Path

import pytest

from app import db
from app.config import Settings
from app.services import chat_engine


def _settings() -> Settings:
    return Settings(
        data_dir=Path("data"),
        personality_path=Path("personality.json"),
        provider="openai-responses",
        model="api-model",
        api_base="https://example.test/v1",
        api_key="secret",
        app_token="",
    )


def test_chat_engine_switches_without_changing_api_profile(tmp_path, monkeypatch):
    database_path = tmp_path / "test.db"
    db.initialize(database_path)
    monkeypatch.setattr(chat_engine, "database", lambda: db.database(database_path))
    monkeypatch.setattr(chat_engine, "runtime_settings", lambda profile_id=None: _settings())
    monkeypatch.setenv("CASPER_CODEX_CHAT_MODEL", "gpt-codex-test")

    assert chat_engine.active_engine() == "api"
    chat_engine.set_active_engine("codex")

    with monkeypatch.context() as local:
        local.setattr(chat_engine, "get_settings", _settings)
        local.setattr(chat_engine, "runtime_settings", lambda: pytest.fail("loaded remote API profile"))
        settings = chat_engine.active_chat_settings()
    assert not settings.api_key and not settings.api_base
    assert settings.provider == "codex-cli"
    assert settings.model == "gpt-codex-test"
    assert chat_engine.active_chat_settings(engine="api").provider == "openai-responses"


def test_codex_chat_preferences_are_runtime_owned(tmp_path, monkeypatch):
    database_path = tmp_path / "test.db"
    db.initialize(database_path)
    monkeypatch.setattr(chat_engine, "database", lambda: db.database(database_path))

    saved = chat_engine.set_codex_chat_preferences("gpt-test", "high")

    assert saved == {"model": "gpt-test", "reasoning_effort": "high"}
    assert chat_engine.codex_chat_preferences() == saved
