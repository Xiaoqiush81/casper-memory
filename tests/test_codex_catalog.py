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
                {"slug": "gpt-5.6-sol", "visibility": "hide"},
                {"slug": "hidden-model", "visibility": "hide"},
            ]
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))

    models = codex_catalog.list_codex_models()
    assert [m["id"] for m in models] == ["visible-model", "gpt-5.6-sol"]
    assert models[0] == {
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
    assert models == live


def test_only_requested_hidden_model_is_visible():
    assert codex_catalog._visible_live_model({"id": "gpt-5.6-sol", "hidden": True})
    assert not codex_catalog._visible_live_model({"id": "internal", "hidden": True})
