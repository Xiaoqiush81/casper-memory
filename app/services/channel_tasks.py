"""Shared delegation progress and queue inspection. No conversation copies."""
import json
import logging
import time
from datetime import datetime

from ..db import database
from .channels import DELIVERY, platform
from .recall import owner_chats
from .turn_metrics import PROGRESS


def is_query(scene, text, attachments):
    return scene == "friend" and not attachments and text.strip() == "/任务"


def delegated(text):
    return text.lstrip().split(maxsplit=1)[:1] == ["/委派"]


STAGES = {"preparing": "正在准备委派", "waiting": "正在等待工作区", "running": "正在执行",
          "command": "已运行命令", "changed": "已写入改动", "review": "正在核对结果",
          "git": "正在处理提交或推送"}
STATES = {"cancelled": "已取消等待", "sent": "回复已发出", "sending": "正在发送回复", "queued": "正在排队",
          "expired": "权限已变更或任务已过期", "skipped": "已跳过",
          "failed": "处理或发送失败，请核对结果"}


def progress_reporter(trace, record, valid, send):
    """Task state is mandatory. Chat notifications are best effort."""
    async def notify(phase):
        if not trace.should_report(phase):
            return
        if not record(phase):
            if phase == "running":
                raise ValueError("委派权限已变化")
            return
        trace.data["phase"] = phase
        if send:
            try:
                await send(PROGRESS[phase])
            except Exception as exc:  # noqa: BLE001 - a failed notice must not abort the job
                logging.getLogger(__name__).warning("Progress unavailable (%s)", type(exc).__name__)
        # The user may have recalled the request or revoked access during the network wait.
        if phase == "running":
            with database() as db:
                if not valid(db):
                    raise ValueError("委派权限已变化")

    return notify


def pending(db, sessions):
    """One scope and one definition of a job for /任务, the panel and cancellation."""
    rows = db.execute("""
        WITH scope AS (SELECT * FROM channel_sessions WHERE id IN (SELECT value FROM json_each(?)))
        SELECT s.account,d.arrived,d.state,d.phase,json_extract(d.payload,'$.event.text') body,
               s.alias,s.id session,d.rowid seq,d.remote event_id,s.peer
        FROM bot_deliveries d JOIN scope s ON s.id=d.session
        WHERE d.state='queued' OR (d.state IN ('running','sending') AND d.phase IS NOT NULL)
        UNION ALL SELECT e.account,e.arrived,r.state,json_extract(e.details,'$.phase'),NULL,
               s.alias,s.id,e.seq,e.event_id,e.peer
        FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
        JOIN scope s ON e.chat=s.chat AND e.account=s.account AND e.peer=s.peer
        WHERE r.state IN ('generating','sending') AND json_extract(e.details,'$.phase') IS NOT NULL
        UNION ALL SELECT q.account,q.arrived,'queued',NULL,q.body,s.alias,s.id,q.seq,q.event_id,q.peer FROM qq_inbox q
        JOIN scope s ON q.chat=s.chat AND q.account=s.account AND q.peer=s.peer
        ORDER BY arrived""", (json.dumps(sessions),))
    for row in rows:
        if row["state"] == "queued" and not delegated(row["body"] or ""):
            continue
        yield row


def job_status(row):
    return STATES.get(row["state"], STAGES.get(row["phase"], "正在处理"))


def active(db, sessions):
    for row in pending(db, sessions):
        elapsed = max(0, int(time.time() - row["arrived"]))
        yield {"channel": DELIVERY[platform(row["account"])].name, "arrived": row["arrived"],
                   "status": f"{job_status(row)}，已用 {elapsed // 60} 分 {elapsed % 60} 秒"}


def owner_tasks(db, caller=None):
    """Caller is a verified owner session. Only the home panel reads message bodies."""
    sessions = [r[0] for r in db.execute(
        "SELECT id FROM channel_sessions WHERE enabled AND scene='friend' AND "
        "(id=? OR chat IN (SELECT value FROM json_each(?)))", (caller, json.dumps(owner_chats(db))))]
    tasks = list(active(db, sessions))
    if caller and tasks:
        return tasks
    rows = db.execute("""
        WITH scope AS (SELECT * FROM channel_sessions WHERE id IN (SELECT value FROM json_each(?)))
        SELECT s.account,s.chat,d.state,d.arrived,json_extract(d.metrics,'$.reply_id') reply
        FROM bot_deliveries d JOIN scope s ON s.id=d.session
        WHERE d.state NOT IN ('queued','running','sending')
          AND (d.phase IS NOT NULL OR json_extract(d.metrics,'$.delegation'))
        UNION ALL SELECT e.account,e.chat,
               CASE WHEN json_extract(e.details,'$.error')='Cancelled' THEN 'cancelled' ELSE r.state END,
               e.arrived,json_extract(e.details,'$.reply_id')
        FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
        JOIN scope s ON e.chat=s.chat AND e.account=s.account AND e.peer=s.peer
        WHERE r.state NOT IN ('generating','sending') AND json_extract(e.details,'$.delegation')
        ORDER BY arrived DESC LIMIT ?""", (json.dumps(sessions), 1 if caller else 10))
    for row in rows:
        task = {"channel": DELIVERY[platform(row["account"])].name, "arrived": row["arrived"],
                    "status": STATES.get(row["state"], "结果待核对")}
        if not caller and row["reply"]:
            message = db.execute("""SELECT content FROM visible_messages WHERE id=? AND conversation_id=?
                                    AND role='assistant'""", (row["reply"], row["chat"])).fetchone()
            if message:
                task["result"] = message[0]
        tasks.append(task)
    return tasks


def summary(tasks):
    if not tasks:
        return "主号没有正在处理或排队的委派，也没有近期记录。"
    lines = [f"{t['channel']} {datetime.fromtimestamp(t['arrived']):%m-%d %H:%M} · {t['status']}"
             for t in tasks[:6]]
    if len(tasks) > len(lines):
        lines.append(f"另有 {len(tasks) - len(lines)} 项。")
    return "\n".join([*lines, "结果发回原私聊，也可在小家「渠道管理 → 主号任务」查看。"])
