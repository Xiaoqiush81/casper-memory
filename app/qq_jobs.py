"""Explicit guest delegations share the listener queue, receipts and workspace locks."""

from hashlib import sha256

from fastapi import APIRouter, HTTPException

from . import qq
from .db import database
from .services.channel_tasks import delegated

router = APIRouter(prefix="/api/channels/qq/jobs")


def waiting(db):
    owner = qq.owner()
    rows = db.execute(
        """
        SELECT q.seq,q.event_id,q.peer,q.arrived,q.body,s.alias,s.id FROM qq_inbox q
        JOIN channel_sessions s ON q.chat=s.chat AND q.account=s.account AND q.peer=s.peer
        JOIN channel_policy p ON s.id=p.session
        WHERE s.account=? AND s.scene='friend' AND s.enabled
        AND (s.chat=? OR json_extract(p.options,'$.workspace')!='') ORDER BY q.seq""",
        (owner.account, owner.chat),
    )
    for r in rows:
        if delegated(r["body"]):
            identity = f"{owner.account}:{r['id']}:{r['event_id']}:{r['arrived']}"
            yield sha256(identity.encode()).hexdigest(), r


@router.get("")
def jobs():
    with database() as db:
        active = db.execute(
            """SELECT e.seq,e.arrived,s.alias,json_extract(e.details,'$.phase') phase
            FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
            JOIN channel_sessions s ON e.chat=s.chat
            WHERE e.account=? AND r.state='generating'
              AND json_extract(e.details,'$.phase') IN ('preparing','waiting','running','command','changed','review','git') ORDER BY e.seq""",
            (qq.owner().account,),
        )
        result = [{**dict(r), "key": "job-" + str(r["seq"])} for r in active]
        result.extend(
            {
                "key": token,
                "alias": r["alias"],
                "arrived": r["arrived"],
                "phase": "queued",
            }
            for token, r in waiting(db)
        )
        for row in db.execute("""SELECT d.rowid,d.arrived,d.phase,d.state,s.alias,s.account,d.payload
            FROM bot_deliveries d JOIN channel_sessions s ON s.id=d.session
            WHERE d.state IN ('queued','running') AND s.scene='friend'"""):
            if row["state"] == "queued":
                import json

                if not delegated(
                    (json.loads(row["payload"])["event"] or {}).get("text", "")
                ):
                    continue
            elif not row["phase"]:
                continue
            result.append(
                {
                    "key": f"bot-{row['rowid']}",
                    "alias": row["account"].split(":")[0] + " · " + row["alias"],
                    "arrived": row["arrived"],
                    "phase": row["phase"] or "queued",
                }
            )
    return result


@router.delete("/{token}")
def cancel(token: str):
    account = qq.owner().account
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if token.startswith("bot-") and token[4:].isdigit():
            if db.execute(
                """UPDATE bot_deliveries SET state='skipped',payload=NULL,phase=NULL
                WHERE rowid=? AND ((state='queued' AND json_extract(payload,'$.event.text') LIKE '/委派%')
                OR (state='running' AND phase='waiting'))""",
                (token[4:],),
            ).rowcount:
                return {"ok": True}
        elif token.startswith("job-") and token[4:].isascii() and token[4:].isdigit():
            row = db.execute(
                """SELECT peer,event_id FROM qq_events WHERE account=? AND seq=?
                AND json_extract(details,'$.phase')='waiting'""",
                (account, token[4:]),
            ).fetchone()
            if (
                row
                and db.execute(
                    """UPDATE qq_receipts SET state='failed'
                WHERE account=? AND peer=? AND event_id=? AND state='generating'""",
                    (account, row["peer"], row["event_id"]),
                ).rowcount
            ):
                db.execute(
                    """UPDATE qq_events SET details=json_set(details,'$.error','Cancelled')
                    WHERE seq=?""",
                    (token[4:],),
                )
                return {"ok": True}
        else:
            for key, row in waiting(db):
                if token == key:
                    db.execute("DELETE FROM qq_inbox WHERE seq=?", (row["seq"],))
                    db.execute(
                        """INSERT OR IGNORE INTO qq_receipts(account,peer,event_id,state)
                        VALUES (?,?,?,'failed')""",
                        (account, row["peer"], row["event_id"]),
                    )
                    return {"ok": True}
    raise HTTPException(409, "任务已开始或已结束，无法取消等待")
