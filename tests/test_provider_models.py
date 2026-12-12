import asyncio
from pathlib import Path

from app.config import Settings
from app.services import provider_models
from app.services.provider_models import _model_ids


def test_model_ids_accept_common_openai_compatible_shapes() -> None:
    assert _model_ids({"data": [{"id": "gpt-b"}, {"id": "gpt-a"}, {"id": "gpt-a"}]}) == [
        "gpt-a",
        "gpt-b",
    ]
    assert _model_ids({"models": [{"name": "deepseek-chat"}]}) == ["deepseek-chat"]


def test_available_models_uses_standard_models_endpoint(monkeypatch) -> None:
    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self):
            return {"data": [{"id": "model-b"}, {"id": "model-a"}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            assert url == "https://example.test/v1/models"
            assert headers["Authorization"] == "Bearer secret"
            return Response()

    monkeypatch.setattr(provider_models.httpx, "AsyncClient", lambda timeout: Client())
    settings = Settings(
        data_dir=Path("data"),
        personality_path=Path("personality.json"),
        provider="openai-compatible",
        model="",
        api_base="https://example.test/v1",
        api_key="secret",
        app_token="",
    )

    assert asyncio.run(provider_models.list_available_models(settings)) == [
        "model-a",
        "model-b",
    ]
