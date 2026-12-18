"""Local time policy and durable attempt accounting. No model calls."""
import json
import os
import time
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..db import database


class Activity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    mode: Literal["plans", "chat", "free"] = "plans"
    start: int = Field(9, ge=0, le=23)
    end: int = Field(21, ge=0, le=23)
    start_minute: int = Field(0, ge=0, le=59)
    end_minute: int = Field(0, ge=0, le=59)
    all_day: bool = False
    idle: int = Field(90, ge=15, le=1440)
    browse: bool = True
    browse_interval: int = Field(15, ge=15, le=1440)
    browse_limit: int = Field(0, ge=0, strict=True)
    reflect: bool = False
    reflect_interval: int = Field(180, ge=15, le=1440)
    reflect_limit: int = Field(2, ge=0, strict=True)
    cooldown: int = Field(90, ge=15, le=1440)
    limit: int = Field(1, ge=0, strict=True)
    wait_reply: bool = True
    paused_until: float = Field(0, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_hours(self):
        if not self.all_day and self.start == self.end and self.start_minute == self.end_minute:
            raise ValueError("开始和结束时间不能相同")
        return self

    def quiet(self, now):
        if now.timestamp() < self.paused_until:
            return True
        if self.all_day:
            return False
        start = self.start * 60 + self.start_minute
        end = self.end * 60 + self.end_minute
        current = now.hour * 60 + now.minute
        return (current - start) % 1440 >= (end - start) % 1440


def policy(db):
    row = db.execute("SELECT value FROM runtime_preferences WHERE key='activity'").fetchone()
    return Activity.model_validate_json(row[0]) if row else Activity()


def counts(db, now):
    day = now.date().isoformat()
    attempts, sent = db.execute(
        "SELECT count(*),count(message_id) FROM activity_attempts WHERE day=? AND kind='greeting'", (day,)
    ).fetchone()
    legacy = db.execute("SELECT 1 FROM runtime_preferences WHERE key='proactive_attempt' AND value=?", (day,))
    return attempts + int(legacy.fetchone() is not None), sent


def recent_web_greeting(db, now):
    return bool(db.execute("""SELECT 1 FROM activity_attempts
        WHERE kind='greeting' AND outcome IN ('pending','sent') AND started>? LIMIT 1""",
        (now.timestamp()-900,)).fetchone())


def idle_blocked(db, rules, now, *, browsing=False):
    if not rules.enabled:
        return "已关闭"
    if rules.quiet(now):
        return "暂停中" if now.timestamp() < rules.paused_until else "安静时段"
    # Channel sessions also have source=local. Only greetings need cross-channel quiet.
    scope = "web_conversations" if browsing else "active_conversations"
    if db.execute(f"SELECT 1 FROM {scope} WHERE source='local' AND updated_at>? LIMIT 1",
                  (now.timestamp() - rules.idle * 60,)).fetchone():
        return "等待聊天空闲"
    return ""


def browse_count(db, now):
    return db.execute("SELECT count(*) FROM activity_attempts WHERE day=? AND kind='browse'",
                      (now.date().isoformat(),)).fetchone()[0]


def browse_blocked(db, rules, now):
    if not rules.enabled or not rules.browse:
        return "已关闭"
    if rules.browse_limit and browse_count(db, now) >= rules.browse_limit:
        return "今日静默活动已达上限"
    if db.execute("SELECT 1 FROM activity_attempts WHERE kind='browse' AND started>? LIMIT 1",
                  (now.timestamp() - rules.browse_interval * 60,)).fetchone():
        return "静默活动间隔内"
    return idle_blocked(db, rules, now, browsing=True)


def reflect_count(db, now):
    return db.execute("SELECT count(*) FROM activity_attempts WHERE day=? AND kind='reflect'",
                      (now.date().isoformat(),)).fetchone()[0]


def reflect_blocked(db, rules, now):
    if not rules.enabled or not rules.reflect:
        return "已关闭"
    if db.execute("SELECT 1 FROM activity_attempts WHERE kind='reflect' AND outcome='pending' AND started>? LIMIT 1",
                  (now.timestamp() - 600,)).fetchone():
        return "内部整理进行中"
    if rules.reflect_limit and reflect_count(db, now) >= rules.reflect_limit:
        return "今日内部整理已达上限"
    if db.execute("SELECT 1 FROM activity_attempts WHERE kind='reflect' AND started>? LIMIT 1",
                  (now.timestamp() - rules.reflect_interval * 60,)).fetchone():
        return "内部整理间隔内"
    return idle_blocked(db, rules, now, browsing=True)


def recover_stale_attempts(db, *, max_age_seconds: int = 600) -> int:
    """Mark crashed/interrupted pending activity runs as expired on restart so they never replay."""
    cur = db.execute(
        "UPDATE activity_attempts SET outcome='expired' WHERE outcome='pending' AND started < ?",
        (time.time() - max_age_seconds,),
    )
    return cur.rowcount


def save_activity_note(db, kind: str, content: str, *, conversation_id: str | None = None, source_ids: list[str] = ()) -> dict:
    now = time.time()
    note = {
        "id": str(uuid.uuid4()),
        "kind": kind if kind in ("thought", "todo", "topic") else "thought",
        "conversation_id": conversation_id,
        "content": content.strip()[:400],
        "status": "open",
        "source_ids_json": json.dumps(list(dict.fromkeys(source_ids)), ensure_ascii=False),
        "created_at": now,
        "updated_at": now,
    }
    db.execute(
        """INSERT INTO activity_notes(id, kind, conversation_id, content, status, source_ids_json, created_at, updated_at)
           VALUES (:id, :kind, :conversation_id, :content, :status, :source_ids_json, :created_at, :updated_at)""",
        note,
    )
    return {**note, "source_ids": json.loads(note["source_ids_json"])}


def list_activity_notes(status: str | None = "open", limit: int = 30) -> list[dict]:
    query = "SELECT * FROM activity_notes"
    params: list[object] = []
    if status:
        query += " WHERE status = ?"
        params.append(status)
    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(max(1, min(limit, 100)))
    with database() as db:
        rows = db.execute(query, params).fetchall()
    return [
        {**dict(r), "source_ids": json.loads(r["source_ids_json"] or "[]")}
        for r in rows
    ]


def update_activity_note(note_id: str, status: str) -> dict:
    if status not in ("open", "done", "dismissed"):
        raise ValueError("无效的状态")
    with database() as db:
        cur = db.execute(
            "UPDATE activity_notes SET status=?, updated_at=? WHERE id=?",
            (status, time.time(), note_id),
        )
        if not cur.rowcount:
            raise KeyError(note_id)
        row = db.execute("SELECT * FROM activity_notes WHERE id=?", (note_id,)).fetchone()
    return {**dict(row), "source_ids": json.loads(row["source_ids_json"] or "[]")}


def list_activity_history(limit: int = 40) -> list[dict]:
    with database() as db:
        rows = db.execute(
            """SELECT id, day, started, kind, outcome, message_id, details
               FROM activity_attempts ORDER BY started DESC LIMIT ?""",
            (max(1, min(limit, 200)),),
        ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        try:
            item["details"] = json.loads(item["details"]) if item.get("details") else {}
        except ValueError:
            item["details"] = {}
        result.append(item)
    return result


def blocked(db, rules, now, chat, *, publishing=False):
    if not rules.enabled:
        return "已关闭"
    if not chat:
        return "未指定对话"
    if db.execute("""SELECT 1 FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
            WHERE e.chat=? AND e.event_id LIKE 'idle:%' AND r.state!='failed'
            AND e.arrived>? LIMIT 1""",
            (os.getenv("CASPER_QQ_CHAT"), now.timestamp()-900)).fetchone():
        return "QQ 刚刚主动联系"
    if not publishing:
        if rules.limit and counts(db, now)[0] >= rules.limit:
            return "今日尝试已达上限"
        if db.execute("SELECT 1 FROM activity_attempts WHERE kind='greeting' AND started>? LIMIT 1",
                      (now.timestamp() - rules.cooldown * 60,)).fetchone():
            return "联系间隔内"
    if reason := idle_blocked(db, rules, now):
        return reason
    if rules.wait_reply:
        row = db.execute("""SELECT json_extract(metadata_json, '$.proactive') FROM visible_messages
            WHERE conversation_id=? AND role IN ('assistant','user') ORDER BY created_at DESC,id DESC LIMIT 1""",
                         (chat,)).fetchone()
        if row and row[0]:
            return "等待你回复"
    return ""


def snapshot(chat):
    with database() as db:
        now = datetime.now()
        rules = policy(db)
        attempts, sent = counts(db, now)
        usage = db.execute("""SELECT kind,provider,model,calls,input_tokens,cached_tokens,output_tokens
            FROM activity_usage WHERE day=? ORDER BY kind,provider,model""", (now.date().isoformat(),))
        return {"usage": [dict(r) for r in usage], "rules": rules.model_dump(), "attempts": attempts, "sent": sent,
                "browsed": browse_count(db, now), "browse_status": browse_blocked(db, rules, now),
                "reflected": reflect_count(db, now), "reflect_status": reflect_blocked(db, rules, now),
                "zone": now.astimezone().strftime("UTC%z"),
                "status": blocked(db, rules, now, chat) or "等待下次检查"}
