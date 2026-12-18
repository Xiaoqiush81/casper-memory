from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from ..config import Settings
from ..db import database

# Standard short-context prices per million tokens. Unknown models remain
# unpriced instead of silently borrowing the wrong rate.
MODEL_PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6.2-astra": (8.0, 0.4, 40.0),
    "gpt-6.2-sol": (2.0, 0.1, 10.0),
    "gpt-6-astra": (10.0, 1.0, 50.0),
    "gpt-6.1-sol": (2.0, 0.1, 10.0),
    "gpt-6.1-terra": (1.0, 0.05, 5.0),
    "gpt-6-luna": (0.05, 0.005, 0.25),
    "gpt-5.6": (4.0, 0.4, 20.0),
    "gpt-5.6-sol": (4.0, 0.4, 20.0),
}


def estimate_cost(
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int,
    rates: tuple[float, float, float] | None,
) -> float | None:
    if rates is None:
        return None
    uncached = max(0, input_tokens - cached_tokens)
    return (
        uncached * rates[0] + cached_tokens * rates[1] + output_tokens * rates[2]
    ) / 1_000_000


def estimate_saved_cost(cached_tokens: int, rates: tuple[float, float, float] | None) -> float | None:
    return None if rates is None else max(0.0, max(0, cached_tokens) * (rates[0] - rates[1]) / 1_000_000)


def reply_fields(reply) -> tuple[str, str, int, int, int]:
    """Unpack provider/model/token counts from a ProviderReply for record_usage."""
    return (
        reply.provider,
        reply.model,
        reply.input_tokens,
        reply.output_tokens,
        reply.cached_input_tokens,
    )


def record_usage(
    conversation_id: str | None,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    *,
    settings: Settings,
    activity: str = "",
) -> tuple[float | None, float | None]:
    if activity:
        with database() as db:
            db.execute("""INSERT INTO activity_usage VALUES(date('now','localtime'),?,?,?,1,?,?,?)
                ON CONFLICT(day,kind,provider,model) DO UPDATE SET calls=calls+1,
                  input_tokens=input_tokens+excluded.input_tokens,
                  cached_tokens=cached_tokens+excluded.cached_tokens,
                  output_tokens=output_tokens+excluded.output_tokens""",
                (activity, provider, model, input_tokens, cached_tokens, output_tokens))
    if provider == "codex-cli" or (input_tokens <= 0 and output_tokens <= 0):
        return None, None
    with database() as connection:
        rates = (settings.input_price, settings.cached_input_price, settings.output_price)
        if all(r is None for r in rates):
            rates = MODEL_PRICES.get(model) if urlsplit(settings.api_base).hostname == "api.openai.com" and settings.currency == "USD" else None
        elif any(r is None for r in rates):
            rates = None
        cost, saved = estimate_cost(input_tokens, output_tokens, cached_tokens, rates), estimate_saved_cost(cached_tokens, rates)
        currency = settings.currency
        connection.execute(
            """INSERT INTO api_usage(
                id, conversation_id, provider, model, input_tokens, output_tokens,
                cached_input_tokens, estimated_cost_usd, saved_cost_usd, currency, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                conversation_id,
                provider,
                model,
                input_tokens,
                output_tokens,
                cached_tokens,
                cost,
                saved,
                currency,
                time.time(),
            ),
        )
    return cost, saved


class TurnUsage:
    """Account for each provider response once, including intermediate requests."""

    def __init__(self, conversation_id, settings, trace):
        self.chat = conversation_id
        self.settings = settings
        self.trace = trace
        self.totals = None

    def track(self, reply):
        if self.trace:
            self.trace.usage("chat", vars(reply))
        if not (reply.input_tokens or reply.output_tokens):
            return
        cost, saved = record_usage(
            self.chat, reply.provider, reply.model, reply.input_tokens,
            reply.output_tokens, reply.cached_input_tokens, settings=self.settings,
        )
        if self.totals is None:
            self.totals = {
                "requests": 0, "input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0,
                "currency": self.settings.currency, "estimated_cost": 0,
            }
        totals = self.totals
        if reply.provider == "codex-cli":
            totals["provider"] = reply.provider
        totals["requests"] += 1
        totals["input_tokens"] += reply.input_tokens
        totals["output_tokens"] += reply.output_tokens
        totals["cached_input_tokens"] += reply.cached_input_tokens
        previous = totals["estimated_cost"]
        totals["estimated_cost"] = None if cost is None or previous is None else previous + cost
        if saved is not None and totals["estimated_cost"] is not None:
            totals["saved_cost"] = (totals.get("saved_cost") or 0.0) + saved
            totals["cache_hit_rate"] = (
                round(totals["cached_input_tokens"] / totals["input_tokens"], 4)
                if totals["input_tokens"] else 0.0
            )


def _budget_period(connection):
    prefs = dict(connection.execute("SELECT key, value FROM runtime_preferences WHERE key LIKE 'api_budget_%'"))
    monthly = prefs.get("api_budget_monthly") == "1"
    start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() if monthly else 0
    budget = float(prefs["api_budget_usd"]) if prefs.get("api_budget_usd") else None
    return budget, monthly, start, prefs.get("api_budget_stop") == "1"


def billing_summary(group: str | None = None) -> dict[str, Any]:
    with database() as connection:
        budget, monthly, start, stop = _budget_period(connection)
        totals = """COUNT(*) requests, COALESCE(SUM(input_tokens), 0) input_tokens,
                      COALESCE(SUM(output_tokens), 0) output_tokens,
                      COALESCE(SUM(cached_input_tokens), 0) cached_input_tokens,
                      COALESCE(SUM(CASE WHEN currency = 'USD' THEN estimated_cost_usd ELSE 0 END), 0) estimated_cost_usd,
                      COALESCE(SUM(CASE WHEN currency = 'CNY' THEN estimated_cost_usd ELSE 0 END), 0) estimated_cost_cny,
                      COALESCE(SUM(CASE WHEN currency = 'USD' THEN saved_cost_usd ELSE 0 END), 0) saved_cost_usd,
                      COALESCE(SUM(CASE WHEN currency = 'CNY' THEN saved_cost_usd ELSE 0 END), 0) saved_cost_cny,
                      COUNT(*) - COUNT(estimated_cost_usd) unpriced_requests"""
        row = connection.execute(
            f"SELECT {totals} FROM api_usage WHERE created_at >= ?", (start,)
        ).fetchone()
        groups = []
        if group:
            key = {
                "model": "model",
                "day": "date(created_at, 'unixepoch', 'localtime')",
                "conversation": "conversation_id",
            }[group]
            label = key if group != "conversation" else (
                "COALESCE((SELECT title FROM conversations WHERE id=api_usage.conversation_id), '测试或已删除会话')"
            )
            groups = []
            for item in connection.execute(
                f"""SELECT {label} AS label, {totals} FROM api_usage
                    WHERE created_at >= ? GROUP BY {key} ORDER BY MAX(created_at) DESC""", (start,)
            ):
                entry = dict(item)
                entry["cache_hit_rate"] = (
                    entry["cached_input_tokens"] / entry["input_tokens"]
                    if entry["input_tokens"] else 0.0
                )
                groups.append(entry)
    result = dict(row, groups=groups)
    result.update(monthly=monthly, stop_at_budget=stop)
    result["model_prices"] = MODEL_PRICES
    result["budget_usd"] = budget
    result["remaining_usd"] = (
        max(0.0, budget - result["estimated_cost_usd"]) if budget is not None else None
    )
    result["cache_hit_rate"] = (
        result["cached_input_tokens"] / result["input_tokens"]
        if result["input_tokens"]
        else 0.0
    )
    return result


def check_budget(settings: Settings) -> None:
    if settings.provider not in {"openai-compatible", "openai-responses"} or settings.currency != "USD":
        return
    with database() as connection:
        budget, _, start, stop = _budget_period(connection)
        if not stop or budget is None:
            return
        spent = connection.execute(
            "SELECT TOTAL(estimated_cost_usd) FROM api_usage WHERE currency='USD' AND created_at >= ?", (start,)
        ).fetchone()[0]
    if spent >= budget:
        raise ValueError("本地美元预算已用完，请在模型接口中调整预算。")


def set_budget(value: float | None, monthly: bool = False, stop_at_budget: bool = False) -> dict[str, Any]:
    with database() as connection:
        connection.executemany(
            "INSERT INTO runtime_preferences(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [("api_budget_monthly", str(int(monthly))), ("api_budget_stop", str(int(stop_at_budget)))],
        )
        if value is None:
            connection.execute(
                "DELETE FROM runtime_preferences WHERE key = 'api_budget_usd'"
            )
        else:
            connection.execute(
                """INSERT INTO runtime_preferences(key, value) VALUES ('api_budget_usd', ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                (str(value),),
            )
    return billing_summary()
