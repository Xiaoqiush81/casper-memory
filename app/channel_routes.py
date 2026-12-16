"""Authenticated channel controls. Never return raw protocol events."""

import json
import os
import socket
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, StrictBool

from . import qq
from .config import ROOT
from .db import database
from .plugins import group_glance
from .services.channels import capabilities
from .services import contacts as directory
from .services.codex_worker import configured_worker_mode
from .services.social import suggestion

router = APIRouter(prefix="/api/channels/qq")


def background_state():
    if os.name != "nt" or not os.getenv("CASPER_QQ_CLIENT_DIR"):
        return None
    # The launcher waits for the entire client lifetime. Its marker alone is not readiness.
    if qq.status["connected"]:
        return "running"
    config = Path(os.environ["CASPER_QQ_CLIENT_DIR"]) / "config/runtime.json"
    try:
        port = int(json.loads(config.read_text(encoding="utf-8-sig"))["webuiPort"])
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return "running"
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        pass
    marker = ROOT / "data/runtime/qq-start.txt"
    try:
        state = marker.read_text(encoding="ascii")
        if state == "starting":
            return "starting" if time.time() - marker.stat().st_mtime < 45 else "check"
    except (OSError, UnicodeError):
        return "ready"
    return state if state == "exited" else "check"


@router.post("/background/start")
def start_background():
    # Only the local operator chooses the client. Do not pass service credentials to it.
    if not qq.enabled() or background_state() not in {"ready", "check", "exited"}:
        raise HTTPException(409, "当前无需启动或尚未配置后台")
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "PATH",
            "PATHEXT",
            "COMSPEC",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "HOMEDRIVE",
            "HOMEPATH",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "PROGRAMDATA",
            "USERNAME",
            "COMPUTERNAME",
            "USERDOMAIN",
            "SYSTEMDRIVE",
            "PUBLIC",
        }
    }
    subprocess.Popen(
        [
            ROOT / ".venv/Scripts/pythonw.exe",
            ROOT / "tools/qq_background.py",
            os.environ["CASPER_QQ_CLIENT_DIR"],
        ],
        cwd=ROOT,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return {"ok": True}


class ConnectionChoice(BaseModel):
    connect: StrictBool


@router.put("/connection")
async def set_connection(choice: ConnectionChoice):
    from .qq_account import changing

    if changing.locked():
        raise HTTPException(409, "正在发送附件或修改资料，请稍后再试")
    try:
        await qq.connection.change(choice.connect)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"listening": qq.connection.active}


@router.get("")
def snapshot():
    from datetime import datetime

    from .qq_space_activity import today, usage

    binding = qq.owner()
    with database() as db:
        space_today = today(db, binding.account)
        space_usage = usage(db,binding.account,datetime.now())
        last = db.execute(
            "SELECT max(received_at) FROM qq_receipts WHERE account=? AND state='sent'",
            (binding.account,),
        ).fetchone()[0]
        queued = db.execute(
            "SELECT count(*) FROM qq_inbox WHERE account=?", (binding.account,)
        ).fetchone()[0]
        busy = db.execute(
            """SELECT count(*) FROM qq_receipts WHERE account=?
                             AND state IN ('generating','sending')""",
            (binding.account,),
        ).fetchone()[0]
        contacts = db.execute(
            """SELECT s.*,coalesce(p.options,'{}') options,g.seen,g.interested,
                                 EXISTS(SELECT 1 FROM person_accounts WHERE session=s.id) linked
                                 FROM channel_sessions s
                                 LEFT JOIN channel_policy p ON p.session=s.id
                                 LEFT JOIN group_observation g ON g.session=s.id WHERE account=? ORDER BY s.id""",
            (binding.account,),
        ).fetchall()
        totals = {
            r["chat"]: dict(r)
            for r in db.execute(
                """
            SELECT chat,count(DISTINCT e.seq) rounds,
                count(DISTINCT e.seq) FILTER (WHERE e.event_id LIKE 'idle:%') greetings,
                count(DISTINCT e.seq) FILTER (WHERE r.state='sent') sent,
                count(DISTINCT e.seq) FILTER (WHERE r.state='failed' AND
                    coalesce(json_extract(e.details,'$.error'),'') NOT IN ('Skipped','Draft')) failed,
                sum(json_extract(j.value,'$.input_tokens')) inputs,
                CASE WHEN count(json_extract(j.value,'$.cached_input_tokens'))=count(j.value)
                     THEN sum(json_extract(j.value,'$.cached_input_tokens')) END cached,
                sum(json_extract(j.value,'$.output_tokens')) outputs
            FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
            LEFT JOIN json_each(e.details,'$.calls') j
            WHERE account=? AND arrived>=unixepoch('now','localtime','start of day','utc')
            GROUP BY chat""",
                (binding.account,),
            )
        }
    return dict(
        qq.status,
        background=background_state(),
        capabilities=capabilities("qq"),
        workspaces=sorted(directory.workspaces()),
        enabled=qq.enabled(),
        listening=qq.connection.active,
        mode=configured_worker_mode("qq"),
        space_today=space_today,
        space_usage=space_usage,
        last=last,
        queued=queued,
        busy=busy,
        contacts=[
            {
                "id": r["id"],
                "scene": r["scene"],
                "alias": r["alias"],
                "note": r["note"],
                "enabled": bool(r["enabled"]),
                "owner": r["chat"] == binding.chat,
                "linked": bool(r["linked"]),
                "observation": {"seen": r["seen"] or 0, "interested": r["interested"] or 0},
                "usage": {k: v for k, v in totals.get(r["chat"], {}).items() if k != "chat"},
                "suffix": r["peer"][-4:],
                "options": json.loads(r["options"]),
            }
            for r in contacts
        ],
    )


@router.get("/events")
def events(
    q: str = Query("", max_length=80),
    state: str = "",
    contact: int = 0,
    before: int = 0,
    hours: int = 0,
    slow: int = 0,
    worker: bool = False,
):
    sql = """SELECT e.seq,e.arrived,e.details,r.state,s.alias
             FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
             JOIN channel_sessions s ON s.chat=e.chat
             WHERE e.account=? AND (?=0 OR e.seq<?) AND (?='' OR CASE WHEN json_extract(e.details,'$.error')='Skipped'
             THEN 'skipped' WHEN json_extract(e.details,'$.error')='Draft' THEN 'draft' ELSE r.state END=?)
             AND (?=0 OR s.id=?) AND e.arrived>=?
             AND (?=0 OR json_extract(e.details,'$.worker')=1)
             AND (?=0 OR json_extract(e.details,'$.ms.sent')>=?)
             AND instr(lower(s.alias || ' ' || r.state || ' ' ||
                   coalesce(json_extract(e.details,'$.model'),'') || ' ' ||
                   coalesce(json_extract(e.details,'$.error'),'')),lower(?))>0
             ORDER BY e.seq DESC LIMIT 31"""
    since = time.time() - min(720, hours or 720) * 3600
    with database() as db:
        rows = db.execute(
            sql,
            (
                qq.owner().account,
                before,
                before,
                state,
                state,
                contact,
                contact,
                since,
                worker,
                slow,
                slow * 1000,
                q.strip(),
            ),
        ).fetchall()
    items = []
    for row in rows[:30]:
        data = json.loads(row["details"])
        items.append(
            dict(
                seq=row["seq"],
                arrived=row["arrived"],
                alias=row["alias"],
                state={"Skipped":"skipped","Draft":"draft"}.get(data.get("error"),row["state"]),
                parts=len(data.get("acks", [])),
                **{
                    k: data[k]
                    for k in (
                        "ms",
                        "calls",
                        "model",
                        "plugins",
                        "worker",
                        "files",
                        "files_confirmed",
                        "estimated",
                        "omitted",
                        "excerpt",
                        "error",
                    )
                    if k in data
                },
            )
        )
    return {"items": items, "next": items[-1]["seq"] if len(rows) > 30 else None}


def guest(sid):
    owner = qq.owner()
    with database() as db:
        row = db.execute(
            "SELECT * FROM channel_sessions WHERE id=? AND account=?",
            (sid, owner.account),
        ).fetchone()
    if (
        not row
        or row["chat"] == owner.chat
        or (row["scene"] == "friend" and row["peer"] == owner.peer)
    ):
        raise HTTPException(404, "未找到可编辑联系人")
    return row


@router.post("/contacts")
def add_contact(payload: directory.NewContact):
    binding = qq.owner()
    if not binding.account or (payload.scene == "friend" and payload.peer == binding.peer):
        raise HTTPException(400, "请先配置主号，不能重复添加主号")
    try:
        return {"id": directory.upsert(binding.account, payload)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/contacts/{sid}")
def edit_contact(sid: int, payload: directory.Policy):
    try:
        row = guest(sid)
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM person_accounts WHERE session=?", (sid,)).fetchone():
                current = directory.settings(db, row["account"], row["scene"], row["peer"])
                shared = directory.policy(current).model_dump(include=set(directory.Collaboration.model_fields))
                payload = payload.model_copy(update=shared)
            directory.upsert(row["account"], payload, sid, connection=db)
        group_glance.discard(sid)
        return {"id": sid}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/contacts/{sid}")
def remove_contact(sid: int):
    row = guest(sid)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM channel_sessions WHERE id=? AND chat=?", (sid, row["chat"])).fetchone():
            raise HTTPException(409, "登记已变化，请刷新")
        directory.unregister(db, row)
    group_glance.discard(sid)
    return {"ok": True}


@router.get("/contacts/{sid}/history")
def contact_history(sid: int):
    row = guest(sid)
    with database() as db:
        settings = directory.settings(db, row["account"], row["scene"], row["peer"])
        return [
            {
                **{k: r[k] for k in ("id", "speaker", "body", "created", "revision")},
                "suggestion": suggestion(r["speaker"], r["body"]),
            }
            for r in directory.history(db, sid, directory.policy(settings).days, 50)
        ]


@router.get("/contacts/{sid}/notes")
def contact_notes(sid: int):
    row = guest(sid)
    with database() as db:
        settings = directory.settings(db, row["account"], row["scene"], row["peer"])
        return [dict(r) for r in directory.notes(db, sid, directory.policy(settings).days)]


@router.put("/contacts/{sid}/notes/{source}")
def review_note(sid: int, source: int, payload: directory.Note):
    row = guest(sid)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        settings = directory.settings(db, row["account"], row["scene"], row["peer"])
        try:
            directory.review(db, settings, source, payload)
        except directory.NoteConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.delete("/contacts/{sid}/history")
def forget_contact(sid: int):
    guest(sid)
    with database() as db:
        db.execute("DELETE FROM channel_history WHERE session=?", (sid,))
        db.execute("DELETE FROM group_observation WHERE session=?", (sid,))
    group_glance.discard(sid)
    return {"ok": True}


@router.put("/owner/activity")
def owner_activity(payload: directory.Policy):
    binding = qq.owner()
    with database() as db:
        row = directory.settings(db, binding.account, "friend", binding.peer)
        if not row or row["chat"] != binding.chat:
            raise HTTPException(409, "主号未绑定")
    options = directory.Policy(
        alias=row["alias"],
        enabled=True,
        space=payload.space,
        propose_space=payload.propose_space and payload.proactive,
        auto_space=payload.auto_space,
        proactive=payload.proactive,
        idle=payload.idle,
        start=payload.start,
        end=payload.end,
        wait_reply=payload.wait_reply,
        daily=payload.daily,
    )
    directory.upsert(binding.account, options, row["id"])
    return {"ok": True}


def qq_routers():
    from .qq_account import router as account_router
    from .qq_jobs import router as jobs_router
    from .qq_space import router as space_router
    from .qq_space_actions import router as space_actions
    from .qq_controls import router as controls_router
    from .qq_stickers import router as stickers_router

    return (router, account_router, jobs_router, space_router, space_actions, controls_router, stickers_router)
