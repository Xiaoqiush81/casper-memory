from __future__ import annotations

import json
import logging
import sqlite3
import traceback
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


def provider_error(error: Exception, stage="连接测试") -> HTTPException:
    stage = getattr(error, "__notes__", [stage])[-1]
    status = 502
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        # Only a local app-token failure should reopen the login prompt.
        if code == 401:
            status = 422
        reason = {
            400: "请求参数被拒绝，检查模型和推理设置",
            401: "API Key 已过期" if "expired" in error.response.text.lower() else "API Key 验证失败",
            403: "没有访问权限，检查模型授权",
            404: "接口或模型不存在，检查 API 地址和模型名",
            413: "请求过大，减少附件或本轮内容",
            429: "请求受限，检查额度和调用频率",
        }.get(code, "上游服务异常" if code >= 500 else "请求未被接受")
        message = f"模型服务返回 HTTP {code}，{reason}"
    elif isinstance(error, (httpx.TimeoutException, TimeoutError)):
        status, message = 504, f"等待超时（{type(error).__name__}），尚未确认执行结果"
    elif isinstance(error, httpx.RequestError):
        message = f"未能完成网络请求（{type(error).__name__}），请检查接口地址和网络"
    elif isinstance(error, json.JSONDecodeError):
        message = "上游没有返回有效 JSON，请检查接口地址和协议"
    elif isinstance(error, sqlite3.Error):
        status, message = 500, f"本地数据库操作失败（{getattr(error, 'sqlite_errorname', type(error).__name__)}）"
    elif isinstance(error, ValueError):
        status, message = 400, str(error)
    elif isinstance(error, RuntimeError) and str(error).startswith("Codex"):
        message = str(error).split("：", 1)[0]
    else:
        status, message = 500, f"内部错误（{type(error).__name__}）"
    frames = traceback.extract_tb(error.__traceback__)
    if frames:
        frame = frames[-1]
        logging.getLogger(__name__).warning("%s %s %s:%d %s", stage, type(error).__name__,
                                            frame.filename, frame.lineno, frame.name)
    return HTTPException(status, f"【{stage}】{message}")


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
        raise provider_error(error, "获取模型列表") from error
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
