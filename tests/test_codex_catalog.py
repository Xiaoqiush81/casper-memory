import json

from app.services import codex_catalog


def test_codex_catalog_uses_visible_cached_models(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(codex_catalog, "_list_live_models", lambda: [])
    (tmp_path / "models_cache.json").write_text(
        json.dumps({
            "models": [
                {
                    "slug": "visible-model",
                    "display_name": "Visible Model",
                    "visibility": "list",
                    "default_reasoning_level": "medium",
                    "supported_reasoning_levels": [
                        {"effort": "low"},
                        {"effort": "medium"},
                    ],
                },
                {"slug": "hidden-model", "visibility": "hide"},
            ]
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))

    assert codex_catalog.list_codex_models()[-1] == {
        "id": "visible-model",
        "name": "Visible Model",
        "default_reasoning_effort": "medium",
        "reasoning_efforts": ["low", "medium"],
    }


def test_codex_catalog_prefers_live_account_models(monkeypatch) -> None:
    live = [{
        "id": "account-model",
        "name": "Account Model",
        "default_reasoning_effort": "medium",
        "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"],
    }]
    monkeypatch.setattr(codex_catalog, "_list_live_models", lambda: live)
    monkeypatch.setattr(
        codex_catalog,
        "_list_cached_models",
        lambda: (_ for _ in ()).throw(AssertionError("cache should not be read")),
    )

    models = codex_catalog.list_codex_models()
    assert models[0]["id"] == "gpt-6.2-sol"
    assert models[-1] == live[0]


def test_codex_catalog_deduplicates_supplemented_live_models(monkeypatch) -> None:
    monkeypatch.setattr(
        codex_catalog,
        "_list_live_models",
        lambda: [{**codex_catalog._CATALOG_SUPPLEMENTS[0], "name": "duplicate"}],
    )

    models = codex_catalog.list_codex_models()

    assert [model["id"] for model in models].count("gpt-6.2-sol") == 1
    assert models[0]["name"] == "GPT-6.2 Sol"
