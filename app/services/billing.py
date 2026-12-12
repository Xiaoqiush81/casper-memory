from __future__ import annotations

import time
import uuid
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


def record_usage(
    conversation_id: str | None,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    *,
    settings: Settings,
) -> None:
    if input_tokens <= 0 and output_tokens <= 0:
        return
    with database() as connection:
        rates = (settings.input_price, settings.cached_input_price, settings.output_price)
        if all(rate is None for rate in rates):
            rates = MODEL_PRICES.get(model) if (
                urlsplit(settings.api_base).hostname == "api.openai.com"
                and settings.currency == "USD"
            ) else None
        elif any(rate is None for rate in rates):
            rates = None
        cost = estimate_cost(input_tokens, output_tokens, cached_tokens, rates)
        currency = settings.currency
        connection.execute(
            """INSERT INTO api_usage(
                id, conversation_id, provider, model, input_tokens, output_tokens,
                cached_input_tokens, estimated_cost_usd, currency, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                conversation_id,
                provider,
                model,
                input_tokens,
                output_tokens,
                cached_tokens,
                cost,
                currency,
                time.time(),
            ),
        )


def billing_summary() -> dict[str, Any]:
    with database() as connection:
        row = connection.execute(
            """SELECT COUNT(*) requests, COALESCE(SUM(input_tokens), 0) input_tokens,
                      COALESCE(SUM(output_tokens), 0) output_tokens,
                      COALESCE(SUM(cached_input_tokens), 0) cached_input_tokens,
                      COALESCE(SUM(CASE WHEN currency = 'USD' THEN estimated_cost_usd ELSE 0 END), 0) estimated_cost_usd,
                      COALESCE(SUM(CASE WHEN currency = 'CNY' THEN estimated_cost_usd ELSE 0 END), 0) estimated_cost_cny,
                      SUM(CASE WHEN estimated_cost_usd IS NULL THEN 1 ELSE 0 END) unpriced_requests
               FROM api_usage"""
        ).fetchone()
        budget_row = connection.execute(
            "SELECT value FROM runtime_preferences WHERE key = 'api_budget_usd'"
        ).fetchone()
    budget = float(budget_row[0]) if budget_row and budget_row[0] else None
    result = dict(row)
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


def set_budget(value: float | None) -> dict[str, Any]:
    with database() as connection:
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
