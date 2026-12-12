from __future__ import annotations

from typing import Any

import httpx

from ..config import Settings


async def list_available_models(settings: Settings) -> list[str]:
    if not settings.api_key:
        raise ValueError("请先填写 API Key")
    if not settings.api_base:
        raise ValueError("请先填写 API 地址")

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            f"{settings.api_base.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {settings.api_key}"},
        )
        response.raise_for_status()
        payload = response.json()

    models = _model_ids(payload)
    if not models:
        raise ValueError("接口没有返回可选模型")
    return models


def _model_ids(payload: Any) -> list[str]:
    if isinstance(payload, dict):
        items = payload.get("data", payload.get("models", []))
    elif isinstance(payload, list):
        items = payload
    else:
        return []

    values: set[str] = set()
    for item in items if isinstance(items, list) else []:
        value = item.get("id") or item.get("name") if isinstance(item, dict) else item
        if isinstance(value, str) and value.strip():
            values.add(value.strip())
    return sorted(values, key=str.casefold)
