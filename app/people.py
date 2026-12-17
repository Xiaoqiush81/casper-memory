"""Only explicit panel links connect external friend accounts. Owners never join."""

import asyncio
import subprocess
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import HAS_QQ
from .bots import routes
from .db import database
from .services import channel_tasks, checkouts, contacts, github_repos
from .services.channels import capabilities, platform

router = APIRouter(prefix="/api/channels/people")


class AttachmentAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    media: bool = False
    files: bool = False


class Person(contacts.Collaboration):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = ""
    alias: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)
    accounts: dict[str, str] = Field(min_length=1, max_length=3)
    attachments: dict[Literal["telegram", "discord"], AttachmentAccess] = Field(default_factory=dict)
    enabled: bool = False
    remember: bool = True
    shared: bool = False
    daily: int = Field(default=30, ge=0, le=500)
    days: int = Field(default=30, ge=1, le=365)


def endpoints(db):
    result = {}
    if HAS_QQ:
        from .qq import owner
        binding = owner()
        if binding.account and binding.peer:
            result["qq"] = (binding.account, binding.peer)
    for kind, link in routes.links.items():
        row = db.execute(
            "SELECT peer FROM bot_links JOIN channel_sessions ON owner_session=id WHERE bot_links.account=?",
            (link.account,),
        ).fetchone()
        if row:
            result[kind] = (link.account, row[0])
    return result


@router.get("")
def people():
    with database() as db:
        sources = endpoints(db)
        kinds = {account: kind for kind, (account, _) in sources.items()}
        result = {}
        for (
            row
        ) in db.execute("""SELECT s.*,p.options,a.person,a.shared FROM person_accounts a
            JOIN channel_sessions s ON s.id=a.session JOIN channel_policy p ON p.session=s.id"""):
            kind = kinds.get(row["account"])
            person = result.setdefault(
                row["person"],
                dict(
                    id=row["person"],
                    accounts={},
                    attachments={},
                    shared=bool(row["shared"]),
                    **contacts.policy(row).model_dump(
                        include=set(Person.model_fields) - {"id", "shared", "accounts"}
                    ),
                ),
            )
            if kind:
                person["accounts"][kind] = row["peer"]
                if kind in ("telegram", "discord"):
                    person["attachments"][kind] = contacts.policy(row).model_dump(include={"media", "files"})
            else:
                person["offline"] = True
            person["enabled"] &= bool(row["enabled"])
        return {
            "channels": list(sources),
            "capabilities": {kind: capabilities(kind) for kind in sources},
            "people": list(result.values()),
            "workspaces": list(contacts.workspaces()),
        }


@router.get("/repositories")
def repositories():
    try:
        return github_repos.catalog()
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise HTTPException(502, "读取仓库失败，请检查本机 gh 登录和网络。") from exc


@router.post("/repositories/{name}")
def prepare_repository(name: str):
    try:
        github_repos.prepare(name)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(502, "下载失败，请检查 GitHub 权限、网络和本机空间。") from exc
    return {"workspace": name}


@router.get("/tasks")
def tasks():
    with database() as db:
        return channel_tasks.owner_tasks(db)


@router.get("/{person}/history")
def history(person: str, before: int = 0):
    """Owner-only inspection. Sharing between model contexts stays independent."""
    with database() as db:
        rows = db.execute(
            """SELECT h.id,h.created,h.speaker,h.body,s.account FROM person_accounts a
            JOIN channel_sessions s ON s.id=a.session JOIN channel_policy p ON p.session=s.id
            JOIN channel_history h ON h.session=s.id
            WHERE a.person=? AND s.scene='friend' AND (?=0 OR h.id<?)
            AND json_extract(p.options,'$.remember')
            AND h.created>=unixepoch()-86400*json_extract(p.options,'$.days')
            ORDER BY h.id DESC LIMIT 51""", (person, before, before)
        ).fetchall()
    return {
        "items": [
            {**{k: r[k] for k in ("id", "created", "speaker", "body")},
             "channel": platform(r["account"])}
            for r in reversed(rows[:50])
        ],
        "more": len(rows) > 50,
    }


@router.put("")
def save(data: Person):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        sources = endpoints(db)
        person = data.id or uuid4().hex
        old = {
            r["id"]: r
            for r in db.execute(
                """SELECT s.*,a.shared FROM person_accounts a
            JOIN channel_sessions s ON s.id=a.session WHERE a.person=?""",
                (person,),
            )
        }
        if data.id and not old:
            raise HTTPException(409, "人物已变化，请刷新")
        used = set()
        for kind, peer in data.accounts.items():
            if kind not in sources:
                raise HTTPException(409, "请先绑定渠道主号")
            account, owner = sources[kind]
            if (
                peer in (owner, account.split(":")[-1])
                or not peer.isascii()
                or not peer.isdecimal()
            ):
                raise HTTPException(400, "请使用好友的数字账号，不能填写主号或机器人")
            row = contacts.settings(db, account, "friend", peer)
            if (
                row
                and row["id"] not in old
                and (
                    kind != "qq"
                    or db.execute(
                        "SELECT 1 FROM person_accounts WHERE session=?", (row["id"],)
                    ).fetchone()
                )
            ):
                raise HTTPException(409, "该账号已被使用，不能重复关联")
            try:
                previous = contacts.policy(row) if row else None
                base = previous.model_dump() if previous else {}
                base.update(data.model_dump(exclude={"id", "shared", "accounts", "attachments"}))
                if kind in data.attachments:
                    base.update(data.attachments[kind].model_dump())
                cls = contacts.NewContact if kind == "qq" else contacts.ChannelContact
                contact = cls(scene="friend", peer=peer, **base)
                sid = contacts.upsert(account, contact, row["id"] if row else None, connection=db)
            except ValueError as exc:
                raise HTTPException(
                    400, "请核对好友 ID、模型名、协作副本和记忆设置"
                ) from exc
            db.execute(
                "INSERT OR REPLACE INTO person_accounts VALUES(?,?,?)",
                (sid, person, data.shared and data.remember),
            )
            if (sid not in old or old[sid]["shared"] != (data.shared and data.remember)
                    or not previous.same_access(contact)):
                db.execute("UPDATE bot_links SET revision=revision+1 WHERE account=?", (account,))
            used.add(sid)
        if set(old) - used:
            raise HTTPException(
                409, "已关联账号不能直接替换，请先暂停人物，避免历史记录混到别人名下"
            )
    return {"id": person}


@router.delete("/{person}")
def disable(person: str):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """UPDATE channel_sessions SET enabled=0 WHERE id IN
          (SELECT session FROM person_accounts WHERE person=?)""",
            (person,),
        )
        db.execute(
            """UPDATE bot_links SET revision=revision+1 WHERE account IN
          (SELECT account FROM channel_sessions JOIN person_accounts ON id=session WHERE person=?)""",
            (person,),
        )
    return {"ok": True}


@router.delete("/{person}/registration")
def unregister(person: str):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            """SELECT s.* FROM channel_sessions s JOIN person_accounts a
               ON s.id=a.session WHERE a.person=?""", (person,)
        ).fetchall()
        if not rows:
            raise HTTPException(404, "人物已移除")
        owners = set(endpoints(db).values())
        if any((r["account"], r["peer"]) in owners for r in rows):
            raise HTTPException(409, "不能移除主号")
        for row in rows:
            contacts.unregister(db, row)
    return {"ok": True}


@router.get("/changes/{name}")
async def preview(name: str):
    path = contacts.workspaces().get(name)
    if not path:
        raise HTTPException(404, "未找到协作副本")
    try:
        async with checkouts.lock(path):
            body, digest = await asyncio.to_thread(checkouts.changes, path)
            target = checkouts.destination(name)
            sync = await asyncio.to_thread(checkouts.compatible, path, target)
    except (subprocess.SubprocessError, ValueError) as exc:
        raise HTTPException(409, "无法读取改动，或补丁超过 8 MB") from exc
    import base64

    return {
        "diff": body[:32000].decode(errors="replace"),
        "digest": digest,
        "patch": base64.b64encode(body).decode(),
        "sync": sync,
        "different_base": bool(target and not sync),
    }


@router.post("/changes/{name}/{digest}")
async def apply_patch(name: str, digest: str):
    path = contacts.workspaces().get(name)
    target = checkouts.destination(name)
    if not path or not target or path == target:
        raise HTTPException(409, "没有配置对应的本机项目")
    try:
        async with checkouts.lock(path), checkouts.lock(target):
            await asyncio.to_thread(checkouts.transfer, path, target, digest)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except subprocess.SubprocessError as exc:
        raise HTTPException(409, "无法合并补丁，请在电脑上检查") from exc
    return {"ok": True}
