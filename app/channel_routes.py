"""Authenticated, read-only channel diagnostics. Never return raw events."""
import json
import time

from fastapi import APIRouter, Query

from . import qq
from .db import database
from .services.codex_worker import configured_worker_mode

router = APIRouter(prefix="/api/channels/qq")


@router.get("")
def snapshot():
    binding = qq.owner()
    with database() as db:
        last = db.execute("SELECT max(received_at) FROM qq_receipts WHERE account=? AND state='sent'",
                          (binding.account,)).fetchone()[0]
        queued = db.execute("SELECT count(*) FROM qq_inbox WHERE account=?", (binding.account,)).fetchone()[0]
        busy = db.execute("""SELECT count(*) FROM qq_receipts WHERE account=?
                             AND state IN ('generating','sending')""", (binding.account,)).fetchone()[0]
        contacts = db.execute("""SELECT id,scene,peer,alias,note,enabled,chat FROM channel_sessions
                                 WHERE account=? ORDER BY id""", (binding.account,)).fetchall()
    return dict(qq.status, enabled=qq.enabled(), mode=configured_worker_mode("qq"), last=last,
                queued=queued, busy=busy, contacts=[
                    dict(id=r["id"], scene=r["scene"], alias=r["alias"], note=r["note"],
                         enabled=bool(r["enabled"]), owner=r["chat"] == binding.chat,
                         suffix=r["peer"][-4:]) for r in contacts])


@router.get("/events")
def events(q: str = Query("", max_length=80), state: str = "", contact: int = 0,
           before: int = 0, hours: int = 0, slow: int = 0, worker: bool = False):
    sql = """SELECT e.seq,e.arrived,e.details,r.state,s.alias
             FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
             JOIN channel_sessions s ON s.chat=e.chat
             WHERE e.account=? AND (?=0 OR e.seq<?) AND (?='' OR r.state=?)
             AND (?=0 OR s.id=?) AND e.arrived>=?
             AND (?=0 OR json_extract(e.details,'$.worker')=1)
             AND (?=0 OR json_extract(e.details,'$.ms.sent')>=?)
             AND instr(lower(s.alias || ' ' || r.state || ' ' ||
                   coalesce(json_extract(e.details,'$.model'),'') || ' ' ||
                   coalesce(json_extract(e.details,'$.error'),'')),lower(?))>0
             ORDER BY e.seq DESC LIMIT 31"""
    since = time.time() - min(720, hours or 720)*3600
    with database() as db:
        rows = db.execute(sql, (qq.owner().account,before,before,state,state,contact,contact,since,
                                worker,slow,slow*1000,q.strip())).fetchall()
    items = []
    for row in rows[:30]:
        data = json.loads(row["details"])
        items.append(dict(seq=row["seq"], arrived=row["arrived"], alias=row["alias"],
                          state=row["state"], parts=len(data.get("acks", [])),
                          **{k:data[k] for k in ("ms","calls","model","plugins","worker","estimated","error")
                             if k in data}))
    return {"items":items, "next":items[-1]["seq"] if len(rows)>30 else None}
