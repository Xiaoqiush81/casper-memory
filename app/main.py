from __future__ import annotations

import json
import zipfile
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Literal

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from ijson.common import JSONError
from starlette.concurrency import run_in_threadpool

from .config import ROOT, get_settings
from .db import initialize
from .models import (
    BillingUpdate,
    ChatEngineUpdate,
    ChatRequest,
    CodexSettingsUpdate,
    ConversationCreate,
    ConversationUpdate,
    MemoryCreate,
    MemoryUpdate,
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
    conversation_page,
    message_page,
    runtime_counts,
    update_conversation_record,
)
from .services.conversation_history import (
    create_conversation as create_conversation_record,
)
from .services.import_chatgpt import import_export
from .services.memory_extraction import extract_candidates
from .services.memory import (
    archive_memory as archive_memory_record,
)
from .services.memory import (
    create_memory as create_memory_record,
)
from .services.memory import (
    list_memories as list_memory_records,
)
from .services.memory import (
    update_memory as update_memory_record,
)
from .services.personality import personality_payload, save_personality_file
from .services.projects import (
    create_project as create_project_record,
)
from .services.projects import (
    delete_project as delete_project_record,
)
from .services.projects import (
    list_projects as list_project_records,
)
from .services.projects import (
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
from .services.runtime import run_turn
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


@app.post("/api/provider/test", dependencies=api_dependencies)
async def provider_connection_test(engine: str | None = None) -> dict[str, object]:
    try:
        settings = active_chat_settings(engine=engine)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    try:
        reply = await test_provider(settings)
    except Exception as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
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
        raise HTTPException(status_code=502, detail=str(error)) from error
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
        raise HTTPException(status_code=502, detail=str(error)) from error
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
) -> list[dict[str, object]]:
    return conversation_page(limit, before, project_id=project_id)


@app.post("/api/conversations", dependencies=api_dependencies)
def create_conversation(payload: ConversationCreate) -> dict[str, object]:
    return create_conversation_record(payload.title, project_id=payload.project_id)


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


@app.post("/api/chat", dependencies=api_dependencies)
async def chat(payload: ChatRequest) -> dict[str, object]:
    try:
        result = await run_turn(
            payload.conversation_id, payload.message, payload.channel, payload.attachment_ids
        )
    except KeyError as error:
        raise HTTPException(status_code=404, detail="conversation not found") from error
    except Exception as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return {
        "message": result.message,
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


@app.post("/api/import/chatgpt", dependencies=api_dependencies)
async def import_chatgpt(file: UploadFile = File(...)) -> dict[str, object]:
    filename = file.filename or "conversations.json"
    if not filename.lower().endswith((".json", ".zip")):
        raise HTTPException(status_code=400, detail="仅支持 ChatGPT JSON 或 ZIP 导出包")
    try:
        result = await run_in_threadpool(import_export, file.file, filename)
    except (ValueError, JSONError, zipfile.BadZipFile, UnicodeDecodeError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"导入文件读取失败：{error}") from error
    return {"ok": True, **result}


@app.get("/api/memories", dependencies=api_dependencies)
def list_memories(
    status: str | None = None, limit: int = 100
) -> list[dict[str, object]]:
    return list_memory_records(status, limit)


@app.post("/api/conversations/{conversation_id}/extract", dependencies=api_dependencies)
async def extract_memories(conversation_id: str, before: str | None = None) -> dict:
    try:
        return await extract_candidates(conversation_id, before)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/memories", dependencies=api_dependencies)
def create_memory(payload: MemoryCreate) -> dict[str, object]:
    return create_memory_record(payload.model_dump())


@app.patch("/api/memories/{memory_id}", dependencies=api_dependencies)
def update_memory(memory_id: str, payload: MemoryUpdate) -> dict[str, object]:
    changes = payload.model_dump(exclude_none=True, exclude={"reason"})
    try:
        return update_memory_record(memory_id, changes, payload.reason)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="memory not found") from error


@app.delete("/api/memories/{memory_id}", dependencies=api_dependencies)
def archive_memory(memory_id: str) -> dict[str, object]:
    try:
        return archive_memory_record(memory_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="memory not found") from error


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


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/{path:path}", include_in_schema=False)
def pwa_fallback(path: str) -> FileResponse:
    candidate = STATIC / path
    if candidate.is_file() and candidate.resolve().is_relative_to(STATIC.resolve()):
        return FileResponse(candidate)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
