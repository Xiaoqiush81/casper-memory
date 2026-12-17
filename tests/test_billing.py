import pytest
from dataclasses import replace
from app.config import get_settings

SETTINGS = replace(get_settings(), api_base="https://api.openai.com/v1", currency="USD", input_price=None, cached_input_price=None, output_price=None)

from app.db import initialize
from app.services import billing


def test_billing_records_estimated_cost_and_budget(tmp_path, monkeypatch):
    path = tmp_path / "casper.db"
    initialize(path)
    monkeypatch.setattr(
        billing,
        "database",
        lambda: __import__("app.db", fromlist=["database"]).database(path),
    )

    billing.record_usage(None, "openai-responses", "gpt-6.2-sol", 1_000_000, 100_000, settings=SETTINGS)
    summary = billing.set_budget(10)

    assert summary["estimated_cost_usd"] == pytest.approx(3.0)
    assert summary["remaining_usd"] == pytest.approx(7.0)
    assert summary["input_tokens"] == 1_000_000


def test_budget_period_and_stop(tmp_path, monkeypatch):
    from app.db import database
    path = tmp_path / "ledger.db"
    initialize(path)
    monkeypatch.setattr(billing, "database", lambda: database(path))
    settings = replace(SETTINGS, provider="openai-compatible")
    billing.record_usage(None, settings.provider, "gpt-5.6-sol", 1_000_000, 0, settings=settings)
    billing.set_budget(4, stop_at_budget=True)
    with pytest.raises(ValueError, match="预算"):
        billing.check_budget(settings)
    billing.check_budget(replace(settings, provider="codex-cli"))
    with database(path) as db:
        db.execute("UPDATE api_usage SET created_at=1")
    assert billing.set_budget(4, monthly=True, stop_at_budget=True)["requests"] == 0
    billing.check_budget(settings)
    assert billing.set_budget(4)["requests"] == 1


def test_multi_call_turn_cost_matches_ledger(tmp_path, monkeypatch):
    import asyncio
    from app.services import runtime, providers
    from app.services.orchestration import SupervisedReply
    from app.services.conversation_history import create_conversation

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    initialize(tmp_path / "casper.db")
    settings = replace(SETTINGS, provider="openai-compatible")
    monkeypatch.setattr(runtime, "active_chat_settings", lambda: settings)

    async def generate(*args, on_reply, **kwargs):
        reply = providers.ProviderReply("ok", settings.provider, "gpt-5.6-sol", 100, 20, 50)
        on_reply(reply)
        on_reply(reply)
        return SupervisedReply(reply)

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    turn = asyncio.run(runtime.run_turn(create_conversation("test")["id"], "test"))
    assert turn.usage["requests"] == 2
    assert turn.usage["estimated_cost"] == pytest.approx(0.00124)
    for group in ("conversation", "day", "model"):
        row, = billing.billing_summary(group)["groups"]
        assert row["estimated_cost_usd"] == turn.usage["estimated_cost"]
        assert row["cached_input_tokens"] == 100


def test_missing_token_counts_still_trace_exactly_once(tmp_path, monkeypatch):
    import asyncio

    from app.services import orchestration, providers, runtime, turn_metrics
    from app.services.conversation_history import create_conversation

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_CODEX_MODE", "disabled")
    initialize()

    async def generate(*args):
        return providers.ProviderReply("ok", "demo", "demo")

    async def check():
        trace = turn_metrics.Metrics(0)
        turn_metrics.current.set(trace)
        turn = await runtime.run_turn(create_conversation()["id"], "test")
        assert turn.usage is None
        assert len(trace.data["calls"]) == 1

    monkeypatch.setattr(orchestration, "generate_reply", generate)
    asyncio.run(check())


def test_unknown_model_is_visible_as_unpriced(tmp_path, monkeypatch):
    path = tmp_path / "casper.db"
    initialize(path)
    monkeypatch.setattr(
        billing,
        "database",
        lambda: __import__("app.db", fromlist=["database"]).database(path),
    )

    billing.record_usage(None, "custom", "mystery-model", 20, 10, settings=SETTINGS)

    assert billing.billing_summary()["unpriced_requests"] == 1


def test_cached_input_uses_discounted_rate(tmp_path, monkeypatch):
    path = tmp_path / "casper.db"
    initialize(path)
    monkeypatch.setattr(
        billing,
        "database",
        lambda: __import__("app.db", fromlist=["database"]).database(path),
    )

    billing.record_usage(None, "openai-responses", "gpt-5.6-sol", 1_000_000, 0, 750_000, settings=SETTINGS)
    summary = billing.billing_summary()

    assert summary["estimated_cost_usd"] == pytest.approx(1.3)
    assert summary["cache_hit_rate"] == pytest.approx(0.75)


def test_request_snapshot_and_third_party_prices(tmp_path, monkeypatch):
    from app.db import database
    path = tmp_path / "billing.db"
    initialize(path)
    monkeypatch.setattr(billing, "database", lambda: database(path))
    snapshot = replace(SETTINGS, api_base="https://example.test/v1", currency="CNY",
                       input_price=2, cached_input_price=1, output_price=4)
    billing.record_usage(None, "openai-compatible", "returned-alias", 1_000_000, 0,
                         500_000, settings=snapshot)
    # A familiar model ID on another service must not borrow OpenAI's tariff.
    billing.record_usage(None, "openai-compatible", "gpt-5.6-sol", 100, 20,
                         settings=replace(SETTINGS, api_base="https://example.test/v1"))
    result = billing.billing_summary()
    assert result["estimated_cost_cny"] == pytest.approx(1.5)
    assert result["estimated_cost_usd"] == 0
    assert result["unpriced_requests"] == 1


def test_connection_probe_records_usage(tmp_path, monkeypatch):
    import asyncio
    from app.db import database
    from app.services import providers
    path = tmp_path / "probe.db"
    initialize(path)
    monkeypatch.setattr(billing, "database", lambda: database(path))
    class Stub:
        async def generate(self, history, system_context):
            return providers.ProviderReply("OK", "openai-responses", "gpt-5.6-sol", 100, 5, 50)
    monkeypatch.setattr(providers, "get_provider", lambda settings: Stub())
    asyncio.run(providers.test_provider(SETTINGS))
    result = billing.billing_summary()
    assert result["requests"] == 1
    assert result["input_tokens"] == 100
    assert result["cached_input_tokens"] == 50
