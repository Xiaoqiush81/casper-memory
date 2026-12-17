"""Only the authenticated home panel can create or revoke bot links."""

import asyncio
import json
import os
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..db import database
from ..services import contacts
from ..services.channels import capabilities
from ..services.codex_worker import available_write_dirs
from . import configured_bots
from .link import Link
from .transport import Discord, Telegram

router = APIRouter(prefix="/api/channels/bots")
links: dict[str, Link] = {}


def restore():
    for kind, identity in configured_bots().items():
        adapter = {"telegram": Telegram, "discord": Discord}[kind]
        secret = os.environ["CASPER_" + kind.upper() + "_TOKEN"]
        link = Link(kind, identity, adapter(secret, os.getenv("CASPER_BOT_PROXY")))
        links[kind] = link
        link.start()


def schedule():
    for link in links.values():
        try:
            link.schedule()
        except Exception as exc:  # noqa: BLE001 - keep independent adapters alive
            import logging

            logging.getLogger(__name__).warning(
                "%s check-in unavailable (%s)", link.kind, type(exc).__name__
            )


async def stop():
    await asyncio.gather(*(link.stop() for link in links.values()))
    tasks = [task for link in links.values() for task in link.queues.values()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    links.clear()


def get(kind):
    if kind not in links:
        raise HTTPException(404, "这个机器人还没有配置")
    return links[kind]


@router.get("")
async def status():
    result = []
    directories = list(map(str, available_write_dirs()))
    with database() as db:
        for kind, link in list(links.items()):
            cfg = db.execute(
                """SELECT b.*,s.peer,p.options,
                (SELECT state FROM bot_deliveries WHERE session=s.id AND state!='query'
                 ORDER BY rowid DESC LIMIT 1) AS owner_latest FROM bot_links b
                LEFT JOIN channel_sessions s ON s.id=b.owner_session AND s.account=b.account
                LEFT JOIN channel_policy p ON p.session=s.id WHERE b.account=?""",
                (link.account,),
            ).fetchone()
            groups = db.execute(
                """SELECT s.id,s.peer,s.alias,s.note,s.enabled,p.options FROM channel_sessions s
                JOIN channel_policy p ON p.session=s.id WHERE s.account=? AND scene='group'""",
                (link.account,),
            )
            latest = db.execute(
                """SELECT state,elapsed,cached,tokens,arrived,
                CASE WHEN s.id=? THEN 'owner' ELSE s.scene END AS audience,
                json_extract(metrics,'$.files') files,json_extract(metrics,'$.files_confirmed') files_confirmed,
                json_extract(metrics,'$.ms.first_ack') first_ack,json_extract(metrics,'$.ms.queue') queued_ms FROM bot_deliveries d
                JOIN channel_sessions s ON s.id=d.session WHERE account=? AND d.state!='query' ORDER BY d.rowid DESC LIMIT 1""",
                (cfg["owner_session"], link.account),
            ).fetchone()
            preferences = Options(
                enabled=bool(cfg["enabled"]),
                worker=cfg["worker"],
                write_dirs=[d for d in json.loads(cfg["write_dirs"]) if d in directories],
                media=bool(cfg["media"]),
                actions=bool(cfg["actions"]),
                progress=bool(cfg["progress"]),
                **{
                    k: v
                    for k, v in json.loads(cfg["options"] or "{}").items()
                    if k in ACTIVITY
                },
            )
            result.append(
                {
                    "kind": kind,
                    "capabilities": capabilities(kind),
                    "directories": directories if cfg["peer"] else [],
                    "id": link.bot_id,
                    "name": link.username,
                    "online": link.online,
                    "bound": (cfg["peer"] or "")[-4:],
                    "ownerLatest": cfg["owner_latest"],
                    "latest": dict(latest) if latest else None,
                    "preferences": preferences.model_dump(),
                    "groups": [
                        {
                            "id": g["id"],
                            "peer": g["peer"],
                            "alias": g["alias"],
                            "enabled": bool(g["enabled"]),
                            **contacts.policy(g).model_dump(include={"daily", "days", "media", "files"}),
                        }
                        for g in groups
                    ],
                }
            )
    return result


@router.post("/{kind}/code")
async def code(kind: str):
    link = get(kind)
    if not link.online or link.config()["owner_session"]:
        raise HTTPException(409, "请先确认机器人在线且尚未绑定")
    return {"code": link.issue()}


@router.post("/{kind}/unlink")
async def unlink(kind: str):
    link = get(kind)
    link.ticket = None
    with database() as db:
        db.execute(
            """UPDATE channel_sessions SET enabled=0 WHERE account=?""", (link.account,)
        )
        db.execute(
            """UPDATE bot_links SET owner_session=NULL, actions=0,worker='disabled',write_dirs='[]',
            revision=revision+1 WHERE account=?""",
            (link.account,),
        )
    return {"ok": True}


ACTIVITY = {"proactive", "wait_reply", "idle", "start", "end", "daily"}


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    actions: bool
    worker: Literal["disabled", "read-only", "workspace-write"]
    write_dirs: list[str] = Field(default_factory=list)
    progress: bool
    media: bool
    proactive: bool = False
    wait_reply: bool = True
    idle: int = Field(default=180, ge=15, le=1440)
    start: int = Field(default=0, ge=0, le=23)
    end: int = Field(default=24, ge=0, le=24)
    daily: int = Field(default=3, ge=1, le=30)


@router.put("/{kind}")
async def save(kind: str, data: Options):
    link = get(kind)
    if data.write_dirs and (
        data.worker != "workspace-write" or set(data.write_dirs) - set(map(str, available_write_dirs()))
    ):
        raise HTTPException(400, "只能在可修改工作区模式下选择本机已开放的目录")
    if data.proactive and data.start == data.end:
        raise HTTPException(400, "全天请填 0 到 24，起止小时不能一样")
    if not link.config()["owner_session"] and (
        data.actions or data.proactive or data.worker != "disabled"
    ):
        raise HTTPException(409, "绑定主号后才能开放操作")
    with database() as db:
        db.execute(
            """UPDATE bot_links SET enabled=:enabled,actions=:actions,worker=:worker,
            progress=:progress,media=:media,write_dirs=:write_dirs,revision=revision+1 WHERE account=:account""",
            dict(data.model_dump(), account=link.account, write_dirs=json.dumps(data.write_dirs)),
        )
        db.execute(
            """UPDATE channel_policy SET options=json_patch(options,?)
            WHERE session=(SELECT owner_session FROM bot_links WHERE account=?)""",
            (
                data.model_dump_json(include=ACTIVITY),
                link.account,
            ),
        )
    if data.enabled:
        link.start()
    else:
        await link.stop()
    return {"ok": True}


class Room(BaseModel):
    model_config = ConfigDict(extra="forbid")
    peer: str
    alias: str
    enabled: bool
    media: bool = False
    files: bool = False
    days: int = 30
    daily: int = 30


@router.delete("/{kind}/group/{sid}")
def remove_group(kind: str, sid: int):
    link = get(kind)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT id,chat FROM channel_sessions WHERE account=? AND scene='group' AND id=?",
            (link.account, sid),
        ).fetchone()
        if not row:
            raise HTTPException(404, "未找到群聊登记")
        contacts.unregister(db, row)
    return {"ok": True}


@router.put("/{kind}/group")
async def group(kind: str, data: Room):
    link = get(kind)
    if not link.config()["owner_session"]:
        raise HTTPException(409, "请先绑定主号")
    if data.peer.startswith("-") != (kind == "telegram"):
        raise HTTPException(400, "Telegram 群号以负号开头，Discord 请用频道 ID")
    try:
        contact = contacts.ChannelContact(scene="group", **data.model_dump())
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = contacts.settings(db, link.account, "group", data.peer)
            contacts.upsert(link.account, contact, row["id"] if row else None, connection=db)
            if not row or not contacts.policy(row).same_access(contact):
                db.execute("UPDATE bot_links SET revision=revision+1 WHERE account=?", (link.account,))
    except ValueError as exc:
        raise HTTPException(400, "请检查群号、名称、记忆天数和每日上限") from exc
    return {"ok": True}
