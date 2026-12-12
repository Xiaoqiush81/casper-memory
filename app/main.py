from __future__ import annotations

import json
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Literal

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .config import ROOT, get_settings
from .db import database, initialize
from .memory_routes import router as memory_router
from .push_routes import deliver, router as push_router
from .models import (
    BillingUpdate,
    ChatEngineUpdate,
    ChatRequest,
    MessageEdit,
    CodexSettingsUpdate,
    ConversationCreate,
    ConversationUpdate,
    PersonalityDocument,
    ProjectCreate,
    ProjectUpdate,
    ProviderModelsRequest,
    ProviderProfileCreate,
    ProviderProfileUpdate,
    SubjectStateUpdate,
    ThemeDocument,
)
from .services.attachments import attachment_path, get_attachment, save_attachment
from .services.billing import billing_summary, set_budget
from .services.chat_engine import (
    active_chat_settings,
    active_engine,
    codex_chat_preferences,
    set_active_engine,
    set_codex_chat_preferences,
)
from .services.codex_catalog import list_codex_models
from .services.conversation_history import (
    change_message,
    conversation_page,
    message_page,
    pending_messages,
    runtime_counts,
    update_conversation_record,
    create_conversation as create_conversation_record,
)
from .services.personality import personality_payload, save_personality_file
from .services.projects import (
    create_project as create_project_record,
    delete_project as delete_project_record,
    list_projects as list_project_records,
    update_project as update_project_record,
)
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
from .services.runtime import append_user_message, run_turn, writing_chat
from .services.subject import list_subject_state, update_subject_state
from .services.theme import save_theme, theme_payload


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    yield


app = FastAPI(title="Casper Memory", version="0.1.0", lifespan=lifespan)


def require_app_token(authorization: str | None = Header(default=None)) -> None:
    expected = get_settings().app_token
    if not expected:
        return
    if authorization != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="invalid app token")


api_dependencies = [Depends(require_app_token)]
app.include_router(memory_router, dependencies=api_dependencies)
app.include_router(push_router, dependencies=api_dependencies)


def _display_model(provider: str, model: str) -> str:
    if model:
        return model
    return "Codex default" if provider == "codex-cli" else "casper-demo"


@app.get("/api/health", dependencies=api_dependencies)
def health() -> dict[str, object]:
    settings = active_chat_settings()
    return {
        "ok": True,
        "provider": settings.provider,
        "model": _display_model(settings.provider, settings.model),
        "counts": runtime_counts(),
    }


@app.get("/api/billing", dependencies=api_dependencies)
def get_billing(group: Literal["day", "model", "conversation"] | None = None) -> dict[str, object]:
    return billing_summary(group)


@app.put("/api/billing", dependencies=api_dependencies)
def put_billing(payload: BillingUpdate) -> dict[str, object]:
    return set_budget(**payload.model_dump())


@app.get("/api/provider", dependencies=api_dependencies)
def provider_status() -> dict[str, object]:
    settings = active_chat_settings()
    remote = settings.provider not in {"demo", "codex-cli"}
    return {
        "engine": active_engine(),
        "provider": settings.provider,
        "model": _display_model(settings.provider, settings.model),
        "api_base": settings.api_base if remote else None,
        "configured": not remote or bool(settings.api_key and settings.model),
        "has_api_key": bool(settings.api_key),
    }


def _provider_error(error: Exception) -> HTTPException:
    # HTTP 401 on the frontend is reserved for the local app token.
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401:
        expired = "expired" in error.response.text.lower()
        reason = "API Key 已过期" if expired else "API Key 验证失败"
        return HTTPException(422, f"模型服务返回 401，{reason}。请在「模型接口」编辑档案，更新密钥并保存。")
    return HTTPException(502, str(error))


@app.post("/api/provider/test", dependencies=api_dependencies)
async def provider_connection_test(engine: str | None = None) -> dict[str, object]:
    try:
        settings = active_chat_settings(engine=engine)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    try:
        reply = await test_provider(settings)
    except Exception as error:
        raise _provider_error(error) from error
    return {
        "ok": True,
        "provider": reply.provider,
        "model": reply.model,
        "reply": reply.content,
    }


@app.get("/api/provider-profiles", dependencies=api_dependencies)
def get_provider_profiles() -> list[dict[str, object]]:
    return list_profiles()


@app.post("/api/provider-models", dependencies=api_dependencies)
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
        raise _provider_error(error) from error
    return {"models": models}


@app.post("/api/provider-profiles", dependencies=api_dependencies)
def post_provider_profile(payload: ProviderProfileCreate) -> dict[str, object]:
    try:
        profile = create_profile(payload.model_dump())
        if profile["is_active"]:
            set_active_engine("api")
        return profile
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.patch("/api/provider-profiles/{profile_id}", dependencies=api_dependencies)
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


@app.post("/api/provider-profiles/{profile_id}/activate", dependencies=api_dependencies)
def post_activate_provider_profile(profile_id: str) -> dict[str, object]:
    try:
        profile = activate_profile(profile_id)
        set_active_engine("api")
        return profile
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error


@app.post("/api/provider-profiles/{profile_id}/test", dependencies=api_dependencies)
async def post_test_provider_profile(profile_id: str) -> dict[str, object]:
    try:
        reply = await test_provider(runtime_settings(profile_id))
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error
    except Exception as error:
        raise _provider_error(error) from error
    return {
        "ok": True,
        "provider": reply.provider,
        "model": reply.model,
        "reply": reply.content,
    }


@app.delete("/api/provider-profiles/{profile_id}", dependencies=api_dependencies)
def remove_provider_profile(profile_id: str) -> dict[str, bool]:
    try:
        delete_profile(profile_id)
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="provider profile not found"
        ) from error
    return {"ok": True}


@app.get("/api/chat-engine", dependencies=api_dependencies)
def get_chat_engine() -> dict[str, str]:
    return {"engine": active_engine()}


@app.put("/api/chat-engine", dependencies=api_dependencies)
def put_chat_engine(payload: ChatEngineUpdate) -> dict[str, str]:
    return {"engine": set_active_engine(payload.engine)}


@app.get("/api/codex-settings", dependencies=api_dependencies)
def get_codex_settings() -> dict[str, object]:
    return {**codex_chat_preferences(), "models": list_codex_models()}


@app.put("/api/codex-settings", dependencies=api_dependencies)
def put_codex_settings(payload: CodexSettingsUpdate) -> dict[str, str]:
    return set_codex_chat_preferences(payload.model, payload.reasoning_effort)


@app.get("/api/projects", dependencies=api_dependencies)
def list_projects() -> list[dict[str, object]]:
    return list_project_records()


@app.post("/api/projects", dependencies=api_dependencies)
def create_project(payload: ProjectCreate) -> dict[str, object]:
    try:
        return create_project_record(payload.name, payload.instructions)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.patch("/api/projects/{project_id}", dependencies=api_dependencies)
def patch_project(project_id: str, payload: ProjectUpdate) -> dict[str, object]:
    try:
        return update_project_record(
            project_id, name=payload.name, instructions=payload.instructions
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="project not found") from error


@app.delete("/api/projects/{project_id}", dependencies=api_dependencies)
def remove_project(project_id: str) -> dict[str, bool]:
    try:
        delete_project_record(project_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="project not found") from error
    return {"ok": True}


@app.get("/api/conversations", dependencies=api_dependencies)
def list_conversations(
    limit: int = 50,
    before: str | None = None,
    project_id: str | None = None,
    search: str = "",
) -> list[dict[str, object]]:
    return conversation_page(limit, before, project_id=project_id, search=search)


@app.post("/api/conversations", dependencies=api_dependencies)
def create_conversation(payload: ConversationCreate) -> dict[str, object]:
    return create_conversation_record(payload.title, project_id=payload.project_id)


@app.get("/api/conversations/{conversation_id}", dependencies=api_dependencies)
def get_conversation(conversation_id: str):
    with database() as db:
        row = db.execute("SELECT id,title,project_id FROM conversations WHERE id=?", (conversation_id,)).fetchone()
    if not row:
        raise HTTPException(404, "对话不存在")
    return dict(row)


@app.patch("/api/conversations/{conversation_id}", dependencies=api_dependencies)
def update_conversation(
    conversation_id: str, payload: ConversationUpdate
) -> dict[str, object]:
    try:
        return update_conversation_record(
            conversation_id,
            title=payload.title,
            project_id=payload.project_id,
            update_project="project_id" in payload.model_fields_set,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="conversation not found") from error


@app.get("/api/conversations/{conversation_id}/messages", dependencies=api_dependencies)
def list_messages(conversation_id: str, limit: int = 50, before: str | None = None) -> list[dict[str, object]]:
    return message_page(conversation_id, limit, before)


@app.post("/api/chat/pending", dependencies=api_dependencies)
async def queue_message(payload: ChatRequest):
    try:
        with writing_chat(payload.conversation_id):
            drafts = pending_messages(payload.conversation_id)
            files = {item["id"] for draft in drafts for item in draft["attachments"]}
            if len(files.union(payload.attachment_ids)) > 4:
                raise ValueError("一轮最多 4 个附件，请先生成当前消息")
            if sum(len(draft["content"]) + 2 for draft in drafts) + len(payload.message) > 100_000:
                raise ValueError("本轮累计超过 10 万字，请先生成当前消息")
            attachments = [get_attachment(key) for key in dict.fromkeys(payload.attachment_ids)]
            saved = append_user_message(payload.conversation_id, payload.message, attachments, pending=True)
            return {"id": saved["id"]}
    except KeyError as error:
        raise HTTPException(404, "找不到窗口或附件") from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.patch("/api/conversations/{chat_id}/messages/{message_id}", dependencies=api_dependencies)
@app.delete("/api/conversations/{chat_id}/messages/{message_id}", dependencies=api_dependencies)
async def modify_message(chat_id: str, message_id: str, request: Request, payload: MessageEdit | None = None):
    if request.method == "PATCH" and payload is None:
        raise HTTPException(422, "消息不能为空")
    try:
        with writing_chat(chat_id):
            change_message(chat_id, message_id, payload.message if request.method == "PATCH" else None)
        return {"ok": True}
    except KeyError as error:
        raise HTTPException(404, "找不到消息") from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.post("/api/conversations/{conversation_id}/generate", dependencies=api_dependencies)
async def generate_pending(conversation_id: str, tasks: BackgroundTasks):
    return await _chat_reply(tasks, conversation_id, None)


@app.post("/api/chat", dependencies=api_dependencies)
async def chat(payload: ChatRequest, tasks: BackgroundTasks) -> dict[str, object]:
    return await _chat_reply(tasks, payload.conversation_id, payload.message, payload.channel, payload.attachment_ids)


async def _chat_reply(tasks, conversation_id, message, channel="home", attachment_ids=None):
    try:
        result = await run_turn(conversation_id, message, channel, attachment_ids)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="conversation not found") from error
    except Exception as error:
        raise _provider_error(error) from error
    if channel == "home":
        tasks.add_task(deliver, conversation_id)
    return {
        "message": result.message,
        "user_message_id": result.user_message_id,
        "provider": result.provider,
        "model": result.model,
        "context_stats": result.context_stats,
        "usage": result.usage,
        "memories": [
            {"id": item["id"], "title": item["title"]} for item in result.memories
        ],
        "worker": {
            "used": result.worker_used,
            "thread_id": result.worker_thread_id,
        },
    }


@app.post("/api/attachments", dependencies=api_dependencies)
async def upload_attachment(file: UploadFile = File(...)) -> dict:
    try:
        return await run_in_threadpool(save_attachment, file.file, file.filename or 'attachment')
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/attachments/{identifier}", dependencies=api_dependencies)
def download_attachment(identifier: str):
    try:
        item = get_attachment(identifier)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return FileResponse(attachment_path(identifier), filename=item['name'], media_type=item['media_type'])


@app.get("/api/subject-state", dependencies=api_dependencies)
def get_subject_state() -> list[dict[str, object]]:
    return list_subject_state()


@app.patch("/api/subject-state/{key}", dependencies=api_dependencies)
def patch_subject_state(key: str, payload: SubjectStateUpdate) -> dict[str, object]:
    try:
        return update_subject_state(key, payload.value, payload.reason)
    except KeyError as error:
        raise HTTPException(
            status_code=404, detail="subject state entry not found"
        ) from error


@app.get("/api/personality", dependencies=api_dependencies)
def get_personality() -> dict[str, object]:
    return personality_payload()


@app.put("/api/personality", dependencies=api_dependencies)
def put_personality(payload: PersonalityDocument) -> dict[str, object]:
    try:
        return save_personality_file(payload)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/theme", dependencies=api_dependencies)
def get_theme() -> dict[str, object]:
    return theme_payload()


@app.put("/api/theme", dependencies=api_dependencies)
def put_theme(payload: ThemeDocument) -> dict[str, object]:
    try:
        return save_theme(payload)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


STATIC = ROOT / "app" / "static"
app.mount("/assets", StaticFiles(directory=STATIC), name="assets")


@app.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/{path:path}", include_in_schema=False)
def pwa_fallback(path: str) -> FileResponse:
    candidate = STATIC / path
    if candidate.is_file() and candidate.resolve().is_relative_to(STATIC.resolve()):
        return FileResponse(candidate)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
