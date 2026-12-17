from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, suppress

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import HAS_QQ
from .bots import routes as bots
from .config import ROOT, get_settings
from .db import database, initialize
from .memory_routes import router as memory_router
from .models import (
    ChatRequest,
    ConversationCreate,
    ConversationUpdate,
    MessageEdit,
    PersonalityDocument,
    ProjectCreate,
    ProjectUpdate,
    SubjectStateUpdate,
    ThemeDocument,
)
from .people import router as people_router
from .plugin_routes import router as plugin_router
from .plugins import proactive
from .provider_routes import display_model, provider_error
from .provider_routes import router as provider_router
from .push_routes import deliver
from .push_routes import router as push_router
from .services import contacts
from .services.attachments import attachment_path, get_attachment, save_attachment
from .services.chat_engine import active_chat_settings
from .services.continuity import selection
from .services.conversation_history import (
    append_user_message,
    change_message,
    conversation_page,
    delete_conversation_record,
    is_channel_chat,
    message_page,
    pending_messages,
    runtime_counts,
    update_conversation_record,
)
from .services.conversation_history import (
    create_conversation as create_conversation_record,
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
from .services.recall import reply_sources
from .services.channels import DELIVERY
from .services.runtime import run_turn, writing_chat
from .services.streaming import drain_turns, run_in_background, stream_reply
from .services.subject import list_subject_state, update_subject_state
from .services.theme import save_theme, theme_payload


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    tasks = [asyncio.create_task(proactive.run(deliver, contacts.maintain, bots.schedule))]
    if HAS_QQ:
        qq.connection.restore()
    bots.restore()
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        await bots.stop()
        if HAS_QQ:
            await qq.connection.stop()
        await drain_turns()


app = FastAPI(title="Casper Memory", version="0.1.0", lifespan=lifespan)


def require_app_token(authorization: str | None = Header(default=None)) -> None:
    expected = get_settings().app_token
    if not expected:
        return
    if authorization != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="invalid app token")


api_dependencies = [Depends(require_app_token)]
app.include_router(memory_router, dependencies=api_dependencies)
app.include_router(provider_router, dependencies=api_dependencies)
app.include_router(push_router, dependencies=api_dependencies)
app.include_router(plugin_router, dependencies=api_dependencies)
app.include_router(bots.router, dependencies=api_dependencies)
app.include_router(people_router, dependencies=api_dependencies)


if HAS_QQ:
    from . import qq
    from .channel_routes import qq_routers

    for router in qq_routers():
        app.include_router(router, dependencies=api_dependencies)


@app.get("/api/channels/logs", dependencies=api_dependencies)
def channel_logs(q: str = Query("", max_length=80), source: str = "", state: str = "",
                 contact: int = 0, hours: int = 0, slow: int = 0, worker: bool = False,
                 before: str = ""):
    from .services.channel_log import read_logs
    cursor = None
    if before:
        try:
            stamp, origin, seq = before.split(":")
            cursor = (float(stamp), origin, int(seq))
        except ValueError:
            raise HTTPException(400, "日志位置无效，请刷新。") from None
    data = read_logs(qq.owner().account if HAS_QQ else "", q=q, source=source, state=state,
                     contact=contact, hours=hours, slow=slow, worker=worker, cursor=cursor)
    data["online"] = {kind: link.online for kind, link in bots.links.items()}
    if HAS_QQ:
        data["online"]["qq"] = bool(qq.status["connected"] and qq.status["matched"])
    return data


@app.get("/api/health", dependencies=api_dependencies)
def health() -> dict[str, object]:
    settings = active_chat_settings()
    return {
        "ok": True,
        "qq_installed": HAS_QQ,
        "max_files": DELIVERY["home"].max_files,
        "provider": settings.provider,
        "model": display_model(settings.provider, settings.model),
        "counts": runtime_counts(),
    }


@app.get("/api/projects", dependencies=api_dependencies)
def list_projects() -> list[dict[str, object]]:
    return list_project_records()


@app.post("/api/projects", dependencies=api_dependencies)
def create_project(payload: ProjectCreate) -> dict[str, object]:
    try:
        return create_project_record(**payload.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.patch("/api/projects/{project_id}", dependencies=api_dependencies)
def patch_project(project_id: str, payload: ProjectUpdate) -> dict[str, object]:
    try:
        return update_project_record(
            project_id, **payload.model_dump(exclude_unset=True)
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


def require_web_chat(chat):
    if is_channel_chat(chat):
        raise HTTPException(404, "对话不存在")


@app.get("/api/conversations/{conversation_id}", dependencies=api_dependencies)
def get_conversation(conversation_id: str):
    with database() as db:
        row = db.execute("SELECT id,title,project_id,cross_recall FROM web_conversations WHERE id=?", (conversation_id,)).fetchone()
    if not row:
        raise HTTPException(404, "对话不存在")
    return dict(row)


@app.delete("/api/conversations/{conversation_id}", dependencies=api_dependencies)
async def delete_conversation(conversation_id: str):
    require_web_chat(conversation_id)
    try:
        with writing_chat(conversation_id):
            if not delete_conversation_record(conversation_id):
                raise HTTPException(404, "找不到对话")
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return {"ok": True}


@app.patch("/api/conversations/{conversation_id}", dependencies=api_dependencies)
def update_conversation(
    conversation_id: str, payload: ConversationUpdate
) -> dict[str, object]:
    require_web_chat(conversation_id)
    try:
        return update_conversation_record(
            conversation_id,
            title=payload.title,
            cross_recall=payload.cross_recall,
            project_id=payload.project_id,
            update_project="project_id" in payload.model_fields_set,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="conversation not found") from error


@app.get("/api/conversations/{conversation_id}/handoff", dependencies=api_dependencies)
def handoff_options(conversation_id: str):
    get_conversation(conversation_id)
    return selection(conversation_id)


@app.put("/api/conversations/{conversation_id}/handoff", dependencies=api_dependencies)
def set_handoff(conversation_id: str, anchor: str | None = None, daily: bool | None = None):
    get_conversation(conversation_id)
    try:
        return selection(conversation_id, anchor, daily=daily)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@app.get("/api/conversations/{conversation_id}/messages", dependencies=api_dependencies)
def list_messages(conversation_id: str, limit: int = 50, before: str | None = None) -> list[dict[str, object]]:
    require_web_chat(conversation_id)
    return message_page(conversation_id, limit, before)


@app.get("/api/conversations/{chat_id}/messages/{message_id}/sources", dependencies=api_dependencies)
def get_reply_sources(chat_id: str, message_id: str):
    require_web_chat(chat_id)
    return reply_sources(chat_id, message_id)


@app.post("/api/chat/pending", dependencies=api_dependencies)
async def queue_message(payload: ChatRequest):
    require_web_chat(payload.conversation_id)
    try:
        with writing_chat(payload.conversation_id):
            drafts = pending_messages(payload.conversation_id)
            files = {item["id"] for draft in drafts for item in draft["attachments"]}
            limit = DELIVERY["home"].max_files
            if len(files.union(payload.attachment_ids)) > limit:
                raise ValueError(f"一轮最多 {limit} 个附件，请先生成当前消息")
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
    require_web_chat(chat_id)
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
async def generate_pending(conversation_id: str, stream: bool = False):
    require_web_chat(conversation_id)
    if stream:
        return stream_reply(_chat_reply, conversation_id, None)
    return await _chat_reply(conversation_id, None)


@app.post("/api/chat", dependencies=api_dependencies)
async def chat(payload: ChatRequest, stream: bool = False):
    require_web_chat(payload.conversation_id)
    if stream:
        return stream_reply(_chat_reply, payload.conversation_id, payload.message, payload.channel, payload.attachment_ids)
    return await _chat_reply(payload.conversation_id, payload.message, payload.channel, payload.attachment_ids)


async def _chat_reply(conversation_id, message, channel="home", attachment_ids=None):
    try:
        result = await run_turn(conversation_id, message, channel, attachment_ids)
    except Exception as error:
        if isinstance(error, KeyError) and not hasattr(error, "__notes__"):
            raise HTTPException(404, "【读取对话】对话或附件不存在") from error
        raise provider_error(error, "准备消息") from error
    if channel == "home":
        run_in_background(asyncio.to_thread(deliver, conversation_id, message=result.message, caption=result.caption))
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
async def upload_attachment(file: UploadFile) -> dict:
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
