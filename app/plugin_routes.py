"""Settings for trusted, preinstalled context plugins."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictBool

from .api_errors import api_errors
from .db import database
from .plugins import (
    ACTION_PLUGINS,
    CONTEXT_PLUGINS,
    allowed_plugins,
    enabled_plugins,
    group_glance,
    proactive,
    set_enabled,
    voice,
)
from .services.activity import (
    Activity,
    list_activity_history,
    list_activity_notes,
    snapshot,
    update_activity_note,
)
from .services.chat_engine import active_engine
from .services.reply_style import reply_style

router = APIRouter(prefix="/api/plugins")


class PluginChange(BaseModel):
    enabled: StrictBool


@router.get("")
def settings():
    allowed = allowed_plugins()
    with database() as db:
        db.execute("BEGIN")
        enabled = enabled_plugins(db) | enabled_plugins(db, tools=True)
        allowed |= allowed_plugins(tools=True)
        selected = proactive.target(db)
        audio = db.execute(
            "SELECT 1 FROM provider_profiles WHERE is_active AND native_audio AND provider='openai-compatible'"
        ).fetchone()
    return {
        "native_audio": bool(audio) and active_engine() == "api",
        "voice": voice.settings(),
        "plugins": [
            {"id": name, "enabled": name in enabled, "available": name in allowed}
            for name in CONTEXT_PLUGINS
        ],
        "tools": [
            {"id": name, "enabled": name in enabled, "available": name in allowed}
            for name in ACTION_PLUGINS
        ],
        "check_in_chat": selected[0] if selected else None,
        "activity": snapshot(selected[0] if selected else None),
        "bubbles": reply_style().bubbles,
    }


class Preferences(BaseModel):
    activity: Activity
    bubbles: int = Field(ge=0, le=12)


@router.put("")
def save_preferences(payload: Preferences):
    with database() as db:
        db.executemany(
            "INSERT OR REPLACE INTO runtime_preferences VALUES (?, ?)",
            [
                ("activity", payload.activity.model_dump_json()),
                ("bubbles", str(payload.bubbles)),
            ],
        )
    if not payload.activity.enabled or not payload.activity.browse:
        group_glance.discard()
    return settings()


class NoteStatus(BaseModel):
    status: str


@router.get("/activity/notes")
def activity_notes(status: str | None = "open", limit: int = 30):
    return {"items": list_activity_notes(status=status, limit=limit)}


@router.patch("/activity/notes/{note_id}")
def patch_activity_note(note_id: str, payload: NoteStatus):
    with api_errors(invalid=400, missing=404):
        return update_activity_note(note_id, payload.status)


@router.get("/activity/history")
def activity_history(limit: int = 40):
    return {"items": list_activity_history(limit=limit)}


@router.put("/voice/settings")
def save_voice(payload: voice.Setup):
    if any(len(value) > 500 or not value.isascii() or any(c.isspace() for c in value)
           for value in (payload.eleven, payload.mini)):
        raise HTTPException(400, "请检查语音密钥是否完整，不能含空格。")
    voice.configure(payload)
    return settings()


@router.put("/{name}")
def update(name: str, change: PluginChange):
    if name not in CONTEXT_PLUGINS and name not in ACTION_PLUGINS:
        raise HTTPException(404, "未找到插件")
    with api_errors(invalid=400):
        set_enabled(name, change.enabled)
        if name == "life" and not change.enabled:
            group_glance.discard()
    return settings()
