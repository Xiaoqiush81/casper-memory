from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, suppress

from fastapi import (
    APIRouter,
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
from .api_errors import api_errors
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
from .services import contacts, projects
from .services.attachments import attachment_path, get_attachment, save_attachment
from .services.channels import DELIVERY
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
from .services.recall import reply_sources
from .services.runtime import run_turn, writing_chat
from .services.streaming import drain_turns, run_in_background, stream_reply
from .services.subject import list_subject_state, update_subject_state
from .services.theme import save_theme, theme_payload


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    activity = asyncio.create_task(proactive.run(deliver, contacts.maintain, bots.schedule))
    if HAS_QQ:
        qq.connection.restore()
    bots.restore()
    try:
        yield
    finally:
        activity.cancel()
        with suppress(asyncio.CancelledError):
            await activity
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


api = APIRouter(dependencies=[Depends(require_app_token)])
for router in (memory_router, provider_router, push_router, plugin_router, bots.router, people_router):
    api.include_router(router)


if HAS_QQ:
    from . import qq
    from .channel_routes import qq_routers

    for router in qq_routers():
        api.include_router(router)


@api.get("/api/channels/logs")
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


@api.get("/api/health")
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


@api.get("/api/projects")
def list_projects() -> list[dict[str, object]]:
    return projects.list_projects()


@api.post("/api/projects")
def create_project(payload: ProjectCreate) -> dict[str, object]:
    with api_errors(invalid=400):
        return projects.create_project(**payload.model_dump())


@api.patch("/api/projects/{project_id}")
def patch_project(project_id: str, payload: ProjectUpdate) -> dict[str, object]:
    with api_errors(invalid=400, missing="project not found"):
        return projects.update_project(
            project_id, **payload.model_dump(exclude_unset=True)
        )


@api.delete("/api/projects/{project_id}")
def remove_project(project_id: str) -> dict[str, bool]:
    with api_errors(missing="project not found"):
        projects.delete_project(project_id)
    return {"ok": True}


@api.get("/api/conversations")
def list_conversations(
    limit: int = 50,
    before: str | None = None,
    project_id: str | None = None,
    search: str = "",
) -> list[dict[str, object]]:
    return conversation_page(limit, before, project_id=project_id, search=search)


@api.post("/api/conversations")
def create_conversation(payload: ConversationCreate) -> dict[str, object]:
    return create_conversation_record(payload.title, project_id=payload.project_id)


def require_web_chat(chat):
    if is_channel_chat(chat):
        raise HTTPException(404, "对话不存在")


@api.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str):
    with database() as db:
        row = db.execute("SELECT id,title,project_id,cross_recall FROM web_conversations WHERE id=?", (conversation_id,)).fetchone()
    if not row:
        raise HTTPException(404, "对话不存在")
    return dict(row)


@api.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    require_web_chat(conversation_id)
    with api_errors(invalid=409), writing_chat(conversation_id):
        if not delete_conversation_record(conversation_id):
            raise HTTPException(404, "找不到对话")
    return {"ok": True}


@api.patch("/api/conversations/{conversation_id}")
def update_conversation(
    conversation_id: str, payload: ConversationUpdate
) -> dict[str, object]:
    require_web_chat(conversation_id)
    with api_errors(invalid=400, missing="conversation not found"):
        return update_conversation_record(
            conversation_id,
            title=payload.title,
            cross_recall=payload.cross_recall,
            project_id=payload.project_id,
            update_project="project_id" in payload.model_fields_set,
        )


@api.get("/api/conversations/{conversation_id}/handoff")
def handoff_options(conversation_id: str):
    get_conversation(conversation_id)
    return selection(conversation_id)


@api.put("/api/conversations/{conversation_id}/handoff")
def set_handoff(conversation_id: str, anchor: str | None = None, daily: bool | None = None):
    get_conversation(conversation_id)
    with api_errors(invalid=409):
        return selection(conversation_id, anchor, daily=daily)


@api.get("/api/conversations/{conversation_id}/messages")
def list_messages(conversation_id: str, limit: int = 50, before: str | None = None) -> list[dict[str, object]]:
    require_web_chat(conversation_id)
    return message_page(conversation_id, limit, before)


@api.get("/api/conversations/{chat_id}/messages/{message_id}/sources")
def get_reply_sources(chat_id: str, message_id: str):
    require_web_chat(chat_id)
    return reply_sources(chat_id, message_id)


@api.post("/api/chat/pending")
async def queue_message(payload: ChatRequest):
    require_web_chat(payload.conversation_id)
    with api_errors(missing="找不到窗口或附件", invalid=400), writing_chat(payload.conversation_id):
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


@api.patch("/api/conversations/{chat_id}/messages/{message_id}")
@api.delete("/api/conversations/{chat_id}/messages/{message_id}")
async def modify_message(chat_id: str, message_id: str, request: Request, payload: MessageEdit | None = None):
    require_web_chat(chat_id)
    if request.method == "PATCH" and payload is None:
        raise HTTPException(422, "消息不能为空")
    with api_errors(missing="找不到消息", invalid=400):
        with writing_chat(chat_id):
            change_message(chat_id, message_id, payload.message if request.method == "PATCH" else None)
        return {"ok": True}


@api.post("/api/conversations/{conversation_id}/generate")
async def generate_pending(conversation_id: str, stream: bool = False):
    require_web_chat(conversation_id)
    if stream:
        return stream_reply(_chat_reply, conversation_id, None)
    return await _chat_reply(conversation_id, None)


@api.post("/api/chat")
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


@api.post("/api/attachments")
async def upload_attachment(file: UploadFile) -> dict:
    with api_errors(invalid=400):
        return await run_in_threadpool(save_attachment, file.file, file.filename or 'attachment')


@api.get("/api/attachments/{identifier}")
def download_attachment(identifier: str):
    with api_errors(invalid=404):
        item = get_attachment(identifier)
    return FileResponse(attachment_path(identifier), filename=item['name'], media_type=item['media_type'])


@api.get("/api/subject-state")
def get_subject_state() -> list[dict[str, object]]:
    return list_subject_state()


@api.patch("/api/subject-state/{key}")
def patch_subject_state(key: str, payload: SubjectStateUpdate) -> dict[str, object]:
    with api_errors(missing="subject state entry not found"):
        return update_subject_state(key, payload.value, payload.reason)


@api.get("/api/personality")
def get_personality() -> dict[str, object]:
    return personality_payload()


@api.put("/api/personality")
def put_personality(payload: PersonalityDocument) -> dict[str, object]:
    try:
        return save_personality_file(payload)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@api.get("/api/theme")
def get_theme() -> dict[str, object]:
    return theme_payload()


@api.put("/api/theme")
def put_theme(payload: ThemeDocument) -> dict[str, object]:
    try:
        return save_theme(payload)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


STATIC = ROOT / "app" / "static"
app.include_router(api)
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
