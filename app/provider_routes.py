from __future__ import annotations

from dataclasses import replace
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException

from .config import Settings, get_settings
from .models import (
    BillingUpdate,
    ChatEngineUpdate,
    CodexSettingsUpdate,
    ProviderModelsRequest,
    ProviderProfileCreate,
    ProviderProfileUpdate,
)
from .services.billing import billing_summary, set_budget
from .services.chat_engine import (
    active_chat_settings,
    active_engine,
    codex_chat_preferences,
    set_active_engine,
    set_codex_chat_preferences,
)
from .services.codex_catalog import list_codex_models
from .services.provider_models import list_available_models
from .services.provider_profiles import (
    activate_profile,
    create_profile,
    delete_profile,
    list_profiles,
    runtime_settings,
    update_profile,
)
from .services.providers import test_provider

router = APIRouter(prefix="/api")


def display_model(provider: str, model: str) -> str:
    if model:
        return model
    return "Codex default" if provider == "codex-cli" else "casper-demo"


@router.get("/billing")
def get_billing(group: Literal["day", "model", "conversation"] | None = None) -> dict[str, object]:
    return billing_summary(group)


@router.put("/billing")
def put_billing(payload: BillingUpdate) -> dict[str, object]:
    return set_budget(**payload.model_dump())


@router.get("/provider")
def provider_status() -> dict[str, object]:
    settings = active_chat_settings()
    remote = settings.provider not in {"demo", "codex-cli"}
    return {
        "engine": active_engine(),
        "provider": settings.provider,
        "model": display_model(settings.provider, settings.model),
        "api_base": settings.api_base if remote else None,
        "configured": not remote or bool(settings.api_key and settings.model),
        "has_api_key": bool(settings.api_key),
    }


def provider_error(error: Exception) -> HTTPException:
    # HTTP 401 on the frontend is reserved for the local app token.
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401:
        expired = "expired" in error.response.text.lower()
        reason = "API Key 已过期" if expired else "API Key 验证失败"
        return HTTPException(422, f"模型服务返回 401，{reason}。请在「模型接口」编辑档案，更新密钥并保存。")
    return HTTPException(502, str(error))


@router.post("/provider/test")
async def provider_connection_test(engine: str | None = None) -> dict[str, object]:
    try:
        settings = active_chat_settings(engine=engine)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return await _test_connection(settings)


async def _test_connection(settings: Settings) -> dict[str, object]:
    try:
        reply = await test_provider(settings)
    except Exception as error:
        raise provider_error(error) from error
    return {
        "ok": True,
        "provider": reply.provider,
        "model": reply.model,
        "reply": reply.content,
    }


@router.get("/provider-profiles")
def get_provider_profiles() -> list[dict[str, object]]:
    return list_profiles()


@router.post("/provider-models")
async def get_provider_models(payload: ProviderModelsRequest) -> dict[str, object]:
    try:
        if payload.profile_id:
            settings = runtime_settings(payload.profile_id)
        else:
            if not payload.provider or not payload.api_base or not payload.api_key:
                raise ValueError("请先填写接口类型、API 地址和 API Key")
            settings = replace(
                get_settings(),
                provider=payload.provider,
                api_base=payload.api_base.rstrip("/"),
                api_key=payload.api_key,
            )
        models = await list_available_models(settings)
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error
    except Exception as error:
        raise provider_error(error) from error
    return {"models": models}


@router.post("/provider-profiles")
def post_provider_profile(payload: ProviderProfileCreate) -> dict[str, object]:
    try:
        profile = create_profile(payload.model_dump())
        if profile["is_active"]:
            set_active_engine("api")
        return profile
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.patch("/provider-profiles/{profile_id}")
def patch_provider_profile(
    profile_id: str, payload: ProviderProfileUpdate
) -> dict[str, object]:
    try:
        return update_profile(profile_id, payload.model_dump(exclude_none=True))
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/provider-profiles/{profile_id}/activate")
def post_activate_provider_profile(profile_id: str) -> dict[str, object]:
    try:
        profile = activate_profile(profile_id)
        set_active_engine("api")
        return profile
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error


@router.post("/provider-profiles/{profile_id}/test")
async def post_test_provider_profile(profile_id: str) -> dict[str, object]:
    try:
        settings = runtime_settings(profile_id)
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error
    except Exception as error:
        raise provider_error(error) from error
    return await _test_connection(settings)


@router.delete("/provider-profiles/{profile_id}")
def remove_provider_profile(profile_id: str) -> dict[str, bool]:
    try:
        delete_profile(profile_id)
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error
    return {"ok": True}


@router.get("/chat-engine")
def get_chat_engine() -> dict[str, str]:
    return {"engine": active_engine()}


@router.put("/chat-engine")
def put_chat_engine(payload: ChatEngineUpdate) -> dict[str, str]:
    return {"engine": set_active_engine(payload.engine)}


@router.get("/codex-settings")
def get_codex_settings() -> dict[str, object]:
    return {**codex_chat_preferences(), "models": list_codex_models()}


@router.put("/codex-settings")
def put_codex_settings(payload: CodexSettingsUpdate) -> dict[str, str]:
    return set_codex_chat_preferences(payload.model, payload.reasoning_effort)
