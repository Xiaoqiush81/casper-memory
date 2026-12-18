"""Local time policy and durable attempt accounting. No model calls."""
import json
import os
import time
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


def _kind_count(db, now, kind: str) -> int:
    return db.execute(
        "SELECT count(*) FROM activity_attempts WHERE day = ? AND kind = ?",
        (now.date().isoformat(), kind),
    ).fetchone()[0]


def browse_count(db, now) -> int:
    return _kind_count(db, now, "browse")


def reflect_count(db, now) -> int:
    return _kind_count(db, now, "reflect")


def _kind_blocked(db, rules, now, kind: str, on: bool, limit: int, interval: int, label: str):
    if not rules.enabled or not on:
        return "已关闭"
    if kind == "reflect" and db.execute(
        "SELECT 1 FROM activity_attempts WHERE kind = 'reflect' AND outcome = 'pending' AND started > ? LIMIT 1",
        (now.timestamp() - 600,),
    ).fetchone():
        return "内部整理进行中"
    if limit and _kind_count(db, now, kind) >= limit:
        return f"今日{label}已达上限"
    if db.execute(
        "SELECT 1 FROM activity_attempts WHERE kind = ? AND started > ? LIMIT 1",
        (kind, now.timestamp() - interval * 60),
    ).fetchone():
        return f"{label}间隔内"
    return idle_blocked(db, rules, now, browsing=True)


def browse_blocked(db, rules, now):
    return _kind_blocked(db, rules, now, "browse", rules.browse, rules.browse_limit, rules.browse_interval, "静默活动")


def reflect_blocked(db, rules, now):
    return _kind_blocked(db, rules, now, "reflect", rules.reflect, rules.reflect_limit, rules.reflect_interval, "内部整理")


def recover_stale_attempts(db, *, max_age_seconds: int = 600) -> int:
    return db.execute(
        "UPDATE activity_attempts SET outcome = 'expired' WHERE outcome = 'pending' AND started < ?",
        (time.time() - max_age_seconds,),
    ).rowcount


def _parse_details(raw) -> dict:
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def list_activity_notes(status: str | None = "open", limit: int = 30) -> list[dict]:
    cap = max(1, min(limit, 100))
    where = "kind = 'reflect' AND outcome = 'saved'"
    params: list = []
    if status:
        where += " AND COALESCE(json_extract(details, '$.status'), 'open') = ?"
        params.append(status)
    params.append(cap)
    with database() as db:
        rows = db.execute(
            f"SELECT id, started, details FROM activity_attempts WHERE {where} ORDER BY started DESC LIMIT ?",
            params,
        ).fetchall()
    return [{"id": str(r["id"]), "created_at": r["started"], **_parse_details(r["details"])} for r in rows]


def update_activity_note(note_id: str, status: str) -> dict:
    if status not in ("open", "done", "dismissed"):
        raise ValueError("无效的状态")
    with database() as db:
        row = db.execute(
            "SELECT id, started, details FROM activity_attempts WHERE id = ? AND kind = 'reflect' AND outcome = 'saved'",
            (note_id,),
        ).fetchone()
        if not row:
            raise KeyError(note_id)
        data = {**_parse_details(row["details"]), "status": status, "updated_at": time.time()}
        db.execute(
            "UPDATE activity_attempts SET details = ? WHERE id = ?",
            (json.dumps(data, ensure_ascii=False), row["id"]),
        )
    return {"id": str(row["id"]), "created_at": row["started"], **data}


def list_activity_history(limit: int = 40) -> list[dict]:
    with database() as db:
        rows = db.execute(
            "SELECT id, day, started, kind, outcome, message_id, details FROM activity_attempts ORDER BY started DESC LIMIT ?",
            (max(1, min(limit, 200)),),
        ).fetchall()
    return [{**dict(r), "details": _parse_details(r["details"])} for r in rows]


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
