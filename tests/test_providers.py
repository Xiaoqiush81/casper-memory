from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import app.services.providers as provider_service
from app.config import Settings
from app.services.codex_runner import CodexResult


def settings(provider: str, reasoning_effort: str = "") -> Settings:
    return Settings(
        data_dir=Path("data"),
        personality_path=Path("personality.json"),
        provider=provider,
        model="test-model",
        api_base="https://example.test/v1",
        api_key="secret",
        app_token="",
        reasoning_effort=reasoning_effort,
    )


def test_openai_compatible_maps_neutral_context(monkeypatch):
    captured = {}

    async def fake_post(current, path, payload):
        captured.update(path=path, payload=payload)
        return {
            "model": "resolved-model",
            "choices": [{"message": {"content": "咪"}}],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "prompt_cache_hit_tokens": 60,
            },
        }

    monkeypatch.setattr(provider_service, "_post_json", fake_post)
    reply = asyncio.run(
        provider_service.generate_reply(
            settings("openai-compatible"),
            [{"role": "user", "content": "你好"}],
            "人格与记忆",
        )
    )

    assert captured["path"] == "/chat/completions"
    assert captured["payload"]["messages"][0] == {
        "role": "system",
        "content": "人格与记忆",
    }
    assert reply.content == "咪"
    assert reply.model == "resolved-model"
    assert (reply.input_tokens, reply.cached_input_tokens, reply.output_tokens) == (
        100,
        60,
        20,
    )


def test_openai_responses_extracts_output_text(monkeypatch):
    async def fake_post(current, path, payload):
        assert path == "/responses"
        assert payload["store"] is False
        assert payload["input"][0] == {"role": "developer", "content": "人格与记忆"}
        return {
            "model": "test-model",
            "usage": {
                "input_tokens": 80,
                "output_tokens": 12,
                "input_tokens_details": {"cached_tokens": 48},
            },
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "接通惹"}],
                }
            ],
        }

    monkeypatch.setattr(provider_service, "_post_json", fake_post)
    reply = asyncio.run(
        provider_service.generate_reply(
            settings("openai-responses"),
            [{"role": "user", "content": "测试"}],
            "人格与记忆",
        )
    )

    assert reply.content == "接通惹"
    assert (reply.input_tokens, reply.cached_input_tokens, reply.output_tokens) == (
        80,
        48,
        12,
    )


def test_reasoning_effort_uses_provider_specific_payload_shape(monkeypatch):
    captured = []

    async def fake_post(current, path, payload):
        captured.append((path, payload))
        if path == "/responses":
            return {"model": "test-model", "output_text": "OK"}
        return {"model": "test-model", "choices": [{"message": {"content": "OK"}}]}

    monkeypatch.setattr(provider_service, "_post_json", fake_post)
    asyncio.run(
        provider_service.generate_reply(settings("openai-responses", "high"), [], "ctx")
    )
    asyncio.run(
        provider_service.generate_reply(settings("openai-compatible", "low"), [], "ctx")
    )

    assert captured[0][1]["reasoning"] == {"effort": "high"}
    assert captured[1][1]["reasoning_effort"] == "low"


def test_provider_requires_model_and_key():
    incomplete = settings("openai-responses")
    incomplete = Settings(**{**incomplete.__dict__, "api_key": ""})
    with pytest.raises(provider_service.ProviderConfigurationError):
        asyncio.run(provider_service.get_provider(incomplete).generate([], ""))


def test_codex_chat_provider_uses_shared_runner_without_worker_actions():
    class RunnerStub:
        def __init__(self):
            self.calls = []

        def run(self, prompt, *, sandbox, model="", reasoning_effort="", search=None):
            assert search is None
            self.calls.append((prompt, sandbox, model, reasoning_effort))
            return CodexResult("今晚继续咪")

    runner = RunnerStub()
    provider = provider_service.CodexChatProvider(settings("codex-cli"), runner)
    reply = asyncio.run(
        provider.generate(
            [{"role": "user", "content": "今晚做什么"}],
            "已审核人格与记忆",
        )
    )

    assert reply.content == "今晚继续咪"
    assert reply.provider == "codex-cli"
    assert runner.calls[0][1:] == ("read-only", "test-model", "")
    assert "do not inspect files" in runner.calls[0][0]
    assert "已审核人格与记忆" in runner.calls[0][0]


def test_codex_display_summary_is_separate(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from app.services import codex_server

    events = iter([
        ("item/reasoning/textDelta", {"delta": "private"}),
        ("item/reasoning/summaryTextDelta", {"delta": "检查"}),
        ("item/reasoning/summaryTextDelta", {"delta": "完成"}),
        ("item/completed", {"item": {"type": "reasoning", "id": "extra",
                                     "summary": ["已验证"], "content": ["private"]}}),
        ("item/completed", {"item": {"type": "agentMessage", "text": "回复"}}),
        ("turn/completed", {"turn": {"status": "completed"}}),
    ])

    def receive():
        method, data = next(events)
        return {"method": method, "params": dict(data, threadId="test")}

    rpc = SimpleNamespace(request=lambda *args: {"thread": {"id": "test"}}, receive=receive)
    monkeypatch.setattr(codex_server, "app_server", lambda *a, **kw: nullcontext(rpc))
    runner = SimpleNamespace(timeout=10, workdir=".", executable="codex")
    result = codex_server.stream_codex("test", runner, settings("codex-cli"), "disabled", print)
    assert result.content == "回复"
    assert result.reasoning_summary == "检查完成\n\n已验证"


def test_responses_only_uses_public_summary(monkeypatch):
    async def fake_post(*args):
        return {"output_text": "回复", "output": [
            {"type": "reasoning", "content": "private", "summary": [
                {"type": "summary_text", "text": "核对完毕"},
                {"type": "unknown", "text": "private"},
            ]}
        ]}
    monkeypatch.setattr(provider_service, "_post_json", fake_post)
    reply = asyncio.run(provider_service.get_provider(settings("openai-responses")).generate([], ""))
    assert reply.reasoning_summary == "核对完毕"
