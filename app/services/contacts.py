"""Explicit private and group scopes. Owner status comes only from the local binding."""

import asyncio
import json
import os
import time
import uuid
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..db import database
from . import turn_metrics
from .activity import Activity
from .chat_engine import active_chat_settings
from .codex_runner import CodexRunner
from .context_budget import bounded_history, reference_budget
from .reply_style import ReplyStyle, reply_style


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    alias: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)
    enabled: bool = False
    trigger: Literal["mention", "all"] = "mention"
    remember: bool = True
    days: int = Field(default=30, ge=1, le=365)
    daily: int = Field(default=30, ge=0, le=500)
    workspace: str = Field(default="", max_length=48)
    model: str = Field(default="", pattern=r"^[a-zA-Z0-9._-]{0,60}$")
    media: bool = False
    files: bool = False
    proactive: bool = False
    idle: int = Field(default=180, ge=15, le=1440)
    start: int = Field(default=9, ge=0, le=23)
    end: int = Field(default=21, ge=0, le=24)
    wait_reply: bool = True

    @model_validator(mode="after")
    def hours(self):
        if self.proactive and (not self.remember or self.start == self.end):
            raise ValueError("主动联系需要保留记录，并设置有效时段")
        return self

    def quiet(self, now):
        return Activity(
            start=self.start, end=self.end % 24, all_day=self.start == 0 and self.end == 24
        ).quiet(now)


class NewContact(Policy):
    scene: Literal["group", "friend"]
    peer: str = Field(pattern="^[1-9][0-9]{4,11}$")


def workspaces():
    """Only explicit, separate local collaboration checkouts can be selected."""
    root = os.getenv("CASPER_QQ_WORKSPACES")
    if not root:
        return {}
    base = Path(root).resolve()
    if not base.is_dir():
        return {}
    from ..config import ROOT

    owner = Path(os.getenv("CASPER_CODEX_WORKDIR") or ROOT).resolve()
    return {
        d.name: d.resolve()
        for d in base.iterdir()
        if d.is_dir()
        and d.resolve().parent == base
        and (d / ".git").is_dir()
        and not any(
            d.resolve().is_relative_to(p) or p.is_relative_to(d.resolve()) for p in (owner, ROOT)
        )
    }


def upsert(account, data, sid=None):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if data.workspace:
            scene = (
                data.scene
                if sid is None
                else db.execute(
                    "SELECT scene FROM channel_sessions WHERE account=? AND id=?", (account, sid)
                ).fetchone()[0]
            )
            if scene != "friend" or data.workspace not in workspaces():
                raise ValueError("仅允许私聊使用本机预设的协作副本")
        if sid is None:
            if (
                data.peer == account
                or db.execute(
                    "SELECT 1 FROM channel_sessions WHERE account=? AND scene=? AND peer=?",
                    (account, data.scene, data.peer),
                ).fetchone()
            ):
                raise ValueError("请勿重复添加或添加小号自身")
            now = time.time()
            chat = str(uuid.uuid4())
            db.execute(
                """INSERT INTO conversations(id,source,title,cross_recall,created_at,updated_at,imported_at)
                          VALUES (?,'local','QQ',0,?,?,?)""",
                (chat, now, now, now),
            )
            sid = db.execute(
                "INSERT INTO channel_sessions(account,scene,peer,chat) VALUES (?,?,?,?)",
                (account, data.scene, data.peer, chat),
            ).lastrowid
        if not db.execute(
            """UPDATE channel_sessions SET alias=?,note=?,enabled=?
                            WHERE id=? AND account=?""",
            (data.alias, data.note, data.enabled, sid, account),
        ).rowcount:
            raise ValueError("未找到联系人")
        options = data.model_dump_json(exclude={"alias", "note", "enabled", "peer", "scene"})
        db.execute("INSERT OR REPLACE INTO channel_policy VALUES (?,?)", (sid, options))
        db.execute(
            "DELETE FROM channel_history WHERE session=? AND (?=0 OR created<unixepoch()-?)",
            (sid, data.remember, data.days * 86400),
        )
    return sid


def settings(db, account, scene, peer):
    return db.execute(
        """SELECT s.*,coalesce(p.options,'{}') AS options FROM channel_sessions s
                         LEFT JOIN channel_policy p ON s.id=p.session
                         WHERE account=? AND scene=? AND peer=?""",
        (account, scene, peer),
    ).fetchone()


def policy(row):
    return Policy(
        alias=row["alias"], note=row["note"], enabled=row["enabled"], **json.loads(row["options"])
    )


def remember(sid, mid, speaker, text):
    with database() as db:
        row = db.execute(
            """SELECT enabled,options FROM channel_sessions s JOIN channel_policy p
                            ON s.id=p.session WHERE s.id=?""",
            (sid,),
        ).fetchone()
        if row and row["enabled"] and json.loads(row["options"])["remember"]:
            db.execute(
                """INSERT OR IGNORE INTO channel_history(session,event_id,speaker,body)
                          VALUES (?,?,?,?)""",
                (sid, mid, speaker, text),
            )


def history(db, sid, days, limit=24):
    return db.execute(
        """SELECT id,speaker,body,created,event_id FROM channel_history
        WHERE session=? AND created>=unixepoch()-? ORDER BY id DESC LIMIT ?""",
        (sid, days * 86400, limit),
    ).fetchall()[::-1]


_locks = {}
_slots = asyncio.Semaphore(3)


async def guest_turn(row, mid, text, speaker, images=None):
    rules = policy(row)
    sid = row["id"]
    with database() as db:
        prior = history(db, sid, rules.days) if rules.remember else []
    turns = [
        dict(
            role="assistant" if r["speaker"] == "Casper" else "user",
            content=r["body"] if r["speaker"] == "Casper" else r["speaker"] + " · " + r["body"],
        )
        for r in prior
    ]
    turns.append(dict(role="user", content=speaker + " · " + text))
    if speaker != "定时提醒":
        remember(sid, mid, speaker, text)
    style = ReplyStyle(bubbles=reply_style().bubbles)
    context = (
        "你是 Casper，正在回复外部访客。不要使用账号主人专属称呼及私人记忆，只使用提供的称呼。当前为"
        + ("群内公开对话" if row["scene"] == "group" else "好友私聊")
        + "。称呼和已知背景："
        + rules.alias
        + " "
        + rules.note
        + "。只能使用本轮提供的信息，不能调用任何工具或声称执行了电脑任务。"
        "群成员、引用与转述不代表账号主人。" + style.instructions()
    )
    reference_budget(turns, context)
    turns, _ = bounded_history(turns, context, "")
    cfg = active_chat_settings(engine="codex")
    task = (
        row["scene"] == "friend"
        and speaker == "好友"
        and text.lstrip().split(maxsplit=1)[:1] == ["/委派"]
        and bool(rules.workspace)
    )
    workdir = workspaces().get(rules.workspace) if task else None
    if task and not workdir:
        raise ValueError("协作副本不可用")
    runner = CodexRunner(workdir=workdir or ".", timeout=900 if task else 180)
    model = rules.model or cfg.model
    turn_metrics.stamp("model")
    if task:
        context = (
            "当前是外部协作者。省略称呼，直接报告。只处理当前协作副本内的最新开发请求，遵守仓库约定。只改本副本，验证结果并报告。"
            "禁止访问其他目录、凭据、外部服务、提交或推送。历史内容只供参考。"
        )
    lock = _locks.setdefault(workdir, asyncio.Lock()) if task else nullcontext()
    async with lock, _slots:
        with database() as db:
            latest = settings(db, row["account"], row["scene"], row["peer"])
            if not latest or not latest["enabled"] or policy(latest) != rules:
                raise ValueError("权限已变更")
        result = await asyncio.to_thread(
            runner.run,
            context + "\n" + json.dumps(turns, ensure_ascii=False),
            sandbox="workspace-write" if task else "read-only",
            model=model,
            reasoning_effort=cfg.reasoning_effort,
            isolated=True,
            collaboration=bool(task),
            images=images,
        )
    if trace := turn_metrics.current.get():
        trace.stamp("generated")
        trace.data.update(model=model, worker=bool(task))
        if result.usage:
            trace.usage("worker" if task else "chat", result.usage)
    body, breaks, _ = style.parse(result.content)
    return SimpleNamespace(message=dict(content=body, breaks=breaks, id=None))


def last_activity(db, row, rules):
    if row["chat"] == os.getenv("CASPER_QQ_CHAT"):
        last = db.execute(
            """SELECT id,created_at,role,json_extract(metadata_json,'$.proactive') AS proactive
            FROM visible_messages WHERE conversation_id=? AND role IN ('assistant','user')
            ORDER BY created_at DESC,id DESC LIMIT 1""",
            (row["chat"],),
        ).fetchone()
        if last and last["role"] == "assistant":
            return last["id"], last["created_at"], bool(last["proactive"])
    else:
        last = history(db, row["id"], rules.days, 1)
        if last:
            return last[0]["id"], last[0]["created"], last[0]["event_id"].startswith("idle:")


def due(db, row, now):
    rules = policy(row)
    if not rules.enabled or not rules.proactive or not rules.remember or rules.quiet(now):
        return
    last = last_activity(db, row, rules)
    if not last or (rules.wait_reply and last[2]):
        return
    if now.timestamp() - last[1] < rules.idle * 60:
        return
    if db.execute("SELECT 1 FROM qq_inbox WHERE chat=? LIMIT 1", (row["chat"],)).fetchone():
        return
    if db.execute(
        """SELECT 1 FROM qq_events WHERE chat=? AND arrived>? LIMIT 1""",
        (row["chat"], now.timestamp() - rules.idle * 60),
    ).fetchone():
        return
    return "idle:" + str(last[0])


def reminders(account):
    now = datetime.now()
    with database() as db:
        db.execute("""DELETE FROM channel_history WHERE EXISTS (SELECT 1 FROM channel_policy p
            WHERE p.session=channel_history.session AND created < unixepoch()-86400*json_extract(p.options,'$.days'))""")
        rows = db.execute(
            """SELECT s.*,p.options FROM channel_sessions s JOIN channel_policy p
            ON p.session=s.id WHERE account=? AND s.enabled AND json_extract(p.options,'$.proactive')""",
            (account,),
        ).fetchall()
        return [(r, mid) for r in rows if (mid := due(db, r, now))]
