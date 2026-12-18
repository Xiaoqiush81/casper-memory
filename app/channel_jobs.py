"""Inspect and cancel queued delegations without exposing message bodies."""

from hashlib import sha256

from fastapi import APIRouter, HTTPException

from . import HAS_QQ
from .db import database
from .services.channel_tasks import job_status, pending
from .services.channels import DELIVERY, platform

router = APIRouter()


def _jobs(db):
    account = chat = None
    if HAS_QQ:
        from .qq import owner

        binding = owner()
        account, chat = binding.account, binding.chat
    sessions = [row[0] for row in db.execute("""
        SELECT s.id FROM channel_sessions s LEFT JOIN channel_policy p ON p.session=s.id
        WHERE s.enabled AND s.scene='friend' AND (s.account IN (SELECT account FROM bot_links) OR
              (s.account=? AND (s.chat=? OR json_extract(p.options,'$.trusted')
                                OR json_extract(p.options,'$.workspace')!='')))""", (account, chat))]
    for row in pending(db, sessions):
        # A rowid alone can be reused after the previous job has been removed.
        identity = f"{row['account']}:{row['session']}:{row['event_id']}:{row['arrived']}"
        prefix = "bot-" if platform(row["account"]) != "qq" else "job-"
        yield prefix + sha256(identity.encode()).hexdigest(), row


def can_cancel(row):
    return row["state"] == "queued" or (row["state"] in ("running", "generating") and row["phase"] == "waiting")


@router.get("/jobs")
def jobs():
    with database() as db:
        return [
            {"key": key, "alias": DELIVERY[platform(row["account"])].name + " · " + row["alias"],
             "arrived": row["arrived"], "phase": "sending" if row["state"] == "sending" else row["phase"] or "queued",
             "status": job_status(row), "can_cancel": can_cancel(row)}
            for key, row in _jobs(db)
        ]


@router.delete("/jobs/{token}")
def cancel(token: str):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = next((r for key, r in _jobs(db) if key == token), None)
        if not row or not can_cancel(row):
            raise HTTPException(409, "任务已开始或已结束，无法取消等待")
        if platform(row["account"]) != "qq":
            db.execute("""UPDATE bot_deliveries SET state='cancelled',payload=NULL,phase=NULL,
                          metrics=json_set(coalesce(metrics,'{}'),'$.delegation',1) WHERE rowid=?""",
                       (row["seq"],))
        elif row["state"] == "queued":
            db.execute("""INSERT INTO qq_receipts(account,peer,event_id,state)
                          VALUES (?,?,?,'failed')""", (row["account"], row["peer"], row["event_id"]))
            db.execute("""INSERT INTO qq_events(account,peer,event_id,chat,arrived,details)
                          SELECT account,peer,event_id,chat,arrived,json_object('error','Cancelled','delegation',1)
                          FROM qq_inbox WHERE seq=?""", (row["seq"],))
            db.execute("DELETE FROM qq_inbox WHERE seq=?", (row["seq"],))
        else:
            db.execute("""UPDATE qq_receipts SET state='failed' WHERE account=? AND peer=? AND event_id=?""",
                       (row["account"], row["peer"], row["event_id"]))
            db.execute("UPDATE qq_events SET details=json_set(details,'$.error','Cancelled') WHERE seq=?",
                       (row["seq"],))
    return {"ok": True}
