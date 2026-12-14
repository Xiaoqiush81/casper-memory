"""Settings for trusted, preinstalled context plugins."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictBool

from .services.activity import Activity, snapshot
from .services.reply_style import reply_style

from .db import database
from .plugins import CONTEXT_PLUGINS, allowed_plugins, enabled_plugins, proactive, set_enabled

router = APIRouter(prefix="/api/plugins")


class PluginChange(BaseModel):
    enabled: StrictBool


@router.get("")
def settings():
    allowed = allowed_plugins()
    with database() as db:
        db.execute("BEGIN")
        enabled = enabled_plugins(db)
        selected = proactive.target(db)
    return {
        "plugins": [
            {"id": name, "enabled": name in enabled, "available": name in allowed}
            for name in CONTEXT_PLUGINS
        ],
        "check_in_chat": selected[0] if selected else None,
        "activity": snapshot(selected[0] if selected else None),
        "bubbles": reply_style().bubbles,
    }


class Preferences(BaseModel):
    activity: Activity
    bubbles: int = Field(ge=1, le=4)


@router.put("")
def save_preferences(payload: Preferences):
    with database() as db:
        db.executemany("INSERT OR REPLACE INTO runtime_preferences VALUES (?, ?)", [
            ("activity", payload.activity.model_dump_json()), ("bubbles", str(payload.bubbles)),
        ])
    return settings()


@router.put("/{name}")
def update(name: str, change: PluginChange):
    if name not in CONTEXT_PLUGINS:
        raise HTTPException(404, "未找到插件")
    try:
        set_enabled(name, change.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return settings()
