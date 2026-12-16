"""Device-independent choices for the bound QQ account."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .db import database

router = APIRouter(prefix="/api/channels/qq")


AUDIENCES = {"auto": "聊天仅小猪，自主发布可加已授权好友", "owner": "小猪主号", "friends": "QQ 好友", "public": "所有人"}


class Controls(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    progress: bool = True
    space: bool = True
    audience: Literal["auto", "owner", "friends", "public"] = "auto"
    profile: bool = True
    stickers: bool = True
    messaging: bool = True
    social: bool = True
    playful: bool = True
    auto_collect: bool = False
    auto_look: bool = True
    choose_look: bool = False
    illustrate: bool = False
    inspiration: str = Field(default="", max_length=240)
    decisions: int = Field(default=3, ge=1, le=12)
    posts: int = Field(default=1, ge=1, le=12)
    gap: int = Field(default=240, ge=30, le=1440)


def read(account, db=None):
    if db is None:
        with database() as connection:
            return read(account, connection)
    row = db.execute(
        "SELECT value FROM runtime_preferences WHERE key=?", ("qq.controls:" + account,)
    ).fetchone()
    return Controls.model_validate_json(row[0]) if row else Controls()


@router.get("/controls")
def current():
    from .qq import owner

    return read(owner().account)


@router.put("/controls")
def save(options: Controls):
    from .qq import owner

    if options.posts > options.decisions:
        from fastapi import HTTPException

        raise HTTPException(400, "发布条数不能超过考虑次数")
    with database() as db:
        db.execute(
            "INSERT OR REPLACE INTO runtime_preferences VALUES (?,?)",
            ("qq.controls:" + owner().account, options.model_dump_json()),
        )
    return options
