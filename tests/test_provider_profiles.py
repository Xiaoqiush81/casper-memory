from __future__ import annotations

from app import db
from app.services import provider_profiles


def test_provider_profiles_keep_secret_out_of_sqlite(tmp_path, monkeypatch):
    database_path = tmp_path / "test.db"
    env_path = tmp_path / ".env"
    env_path.write_text("CASPER_PROVIDER=demo\n", encoding="utf-8")
    db.initialize(database_path)
    monkeypatch.setattr(provider_profiles, "ROOT", tmp_path)
    monkeypatch.setattr(
        provider_profiles,
        "database",
        lambda: db.database(database_path),
    )

    created = provider_profiles.create_profile({
        "name": "DeepSeek",
        "provider": "openai-compatible",
        "model": "deepseek-chat",
        "api_base": "https://api.deepseek.com/v1/",
        "api_key": "sk-private-test",
        "reasoning_effort": "high",
        "activate": True,
    })

    assert created["has_api_key"] is True
    assert "api_key" not in created
    assert "sk-private-test" not in env_path.read_text(encoding="utf-8")
    runtime = provider_profiles.runtime_settings(created["id"])
    assert runtime.api_key == "sk-private-test"
    assert runtime.api_base == "https://api.deepseek.com/v1"
    assert runtime.reasoning_effort == "high"

    with db.database(database_path) as connection:
        stored = dict(connection.execute(
            "SELECT * FROM provider_profiles WHERE id = ?", (created["id"],)
        ).fetchone())
    assert "api_key" not in stored

    import pytest
    with pytest.raises(ValueError, match="新站点"):
        provider_profiles.update_profile(created["id"], {"api_base": "https://other.invalid/v1"})
    assert provider_profiles.runtime_settings(created["id"]).api_base == runtime.api_base
    provider_profiles.delete_profile(created["id"])
    assert "CASPER_PROVIDER_KEY_" not in env_path.read_text(encoding="utf-8")
