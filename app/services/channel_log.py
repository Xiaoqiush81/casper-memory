"""Read a timeline of existing receipts, without copying chats or server logs."""
import json
import time
from contextlib import contextmanager

from .. import bots
from ..db import database


@contextmanager
def observation(account, kind, label, *, autonomous=False):
    started = time.time()
    trace = {"account": account, "label": label, "autonomous": autonomous}
    outcome = "failed"
    try:
        yield trace
        outcome = "empty" if trace.get("count") == 0 else "read"
    finally:
        outcome = trace.get("result", outcome)
        trace["elapsed"] = round((time.time() - started) * 1000)
        with database() as db:
            db.execute("""INSERT INTO activity_attempts(day,started,kind,outcome,details)
                          VALUES (date(?,'unixepoch','localtime'),?,?,?,?)""",
                       (started, started, kind, outcome, json.dumps(trace, ensure_ascii=False)))
            db.execute("DELETE FROM activity_attempts WHERE kind IN ('group_read','space_read','qq_tool') AND started<?",
                       (started - 30 * 86400,))


# Only local runtime metadata, never message text, transport payloads or tool arguments.
QQ = """
    SELECT 'qq' source,e.seq seq,e.arrived arrived,s.id contact,s.alias alias,
           CASE json_extract(e.details,'$.error') WHEN 'Skipped' THEN 'skipped'
             WHEN 'Draft' THEN 'draft' WHEN 'Cancelled' THEN 'cancelled' ELSE r.state END state,e.details info,NULL elapsed
    FROM qq_events e JOIN qq_receipts r USING(account,peer,event_id)
    JOIN channel_sessions s ON s.chat=e.chat AND s.account=e.account
    WHERE e.account=:account AND e.arrived>=:since
"""

OTHER = """
    SELECT substr(s.account,1,instr(s.account,':')-1),d.rowid,d.arrived,s.id,s.alias,
           d.state,coalesce(d.metrics,'{}'),d.elapsed
    FROM bot_deliveries d JOIN channel_sessions s ON s.id=d.session
    WHERE d.arrived>=:since AND s.account IN (SELECT value FROM json_each(:bots))
    UNION ALL
    SELECT 'home',m.rowid,m.created_at,0,
           CASE WHEN json_extract(m.metadata_json,'$.proactive') THEN '主动问候' ELSE '聊天回复' END,
           'sent', json_object('model',json_extract(m.metadata_json,'$.model'),
             'calls',json_array(json_extract(m.metadata_json,'$.usage')),
             'plugins',json_extract(m.metadata_json,'$.context_stats.plugins'),
             'estimated',json_extract(m.metadata_json,'$.context_stats.estimated_text_tokens'),
             'worker',json_extract(m.metadata_json,'$.context_stats.worker_usage') IS NOT NULL),NULL
    FROM messages m JOIN web_conversations c ON m.conversation_id=c.id
    WHERE c.source='local' AND m.role='assistant' AND m.created_at>=:since
      AND json_valid(m.metadata_json) AND json_extract(m.metadata_json,'$.usage') IS NOT NULL
      AND EXISTS (SELECT 1 FROM visible_messages v WHERE v.id=m.id)
    UNION ALL
    SELECT CASE WHEN kind='space_read' THEN 'space' ELSE 'activity' END,
           CASE WHEN kind='space_read' THEN -id ELSE id END,started,coalesce(json_extract(details,'$.session'),0),
           coalesce(json_extract(details,'$.label'),CASE kind WHEN 'browse' THEN '浏览群聊' ELSE '主动问候' END),
           outcome,details,json_extract(details,'$.elapsed')
    FROM activity_attempts WHERE started>=:since AND message_id IS NULL
      AND coalesce(json_extract(details,'$.account'),:account)=:account
    UNION ALL
    SELECT 'space',rowid,created,0,CASE WHEN request_id GLOB 'auto:*' THEN '自主活动' ELSE '空间操作' END,
           state,json_set(details,'$.action',action,'$.autonomous',request_id GLOB 'auto:*'),
           json_extract(details,'$.elapsed') FROM qq_space_actions
    WHERE account=:account AND created>=:since
"""


def read_logs(account, *, q="", state="", contact=0, hours=0, slow=0, worker=False,
              source="", cursor=None, qq_before=None):
    # The older QQ endpoint uses sequence numbers alone. Other sources can have
    # identical timestamps, so the unified feed uses a stable three-part cursor.
    legacy = qq_before is not None
    sources = QQ if legacy else QQ + " UNION ALL " + OTHER
    order = "seq DESC" if legacy else "arrived DESC,source DESC,seq DESC"
    params = {"account": account, "since": time.time()-min(hours or 720, 720)*3600,
                  "bots": json.dumps([f"{k}:{v}" for k, v in bots.configured_bots().items()])}
    tests = []
    for column, value in (("source", source), ("state", state), ("contact", contact)):
        if value:
            if column == "source" and value == "activity":
                tests.append("(source='activity' OR (source='space' AND json_extract(info,'$.autonomous')))")
            else:
                tests.append(f"{column}=:{column}")
            params[column] = value
    if qq_before:
        tests.append("seq<:before")
        params["before"] = qq_before
    if cursor:
        tests.append("(arrived,source,seq)<(:at,:origin,:seq)")
        params["at"], params["origin"], params["seq"] = cursor
    if worker:
        tests.append("(json_extract(info,'$.worker') OR json_extract(info,'$.delegation'))")
    if slow:
        tests.append("coalesce(elapsed,json_extract(info,'$.ms.sent'),json_extract(info,'$.ms.error'))>=:ms")
        params["ms"] = slow*1000
    if q.strip():
        tests.append("""instr(lower(alias||' '||source||' '||state||' '||
            coalesce(json_extract(info,'$.model'),'')||' '||coalesce(json_extract(info,'$.error'),'')||
            ' '||coalesce(json_extract(info,'$.action'),'')||' '||coalesce(json_extract(info,'$.verb'),'')||
            ' '||coalesce(json_extract(info,'$.posts'),'')),lower(:q))>0""")
        params["q"] = q.strip()
    where = " AND ".join(tests) or "1"
    with database() as db:
        rows = db.execute(f"""WITH log AS ({sources}) SELECT * FROM log
            WHERE {where} ORDER BY {order} LIMIT 31""", params).fetchall()
    items = []
    for r in rows[:30]:
        data = json.loads(r["info"])
        item = {k: r[k] for k in ("source","seq","arrived","alias","state")}
        for key in ("ms", "model", "plugins", "worker", "files", "files_confirmed", "file_acks",
                    "estimated", "omitted", "excerpt", "error", "action"):
            if data.get(key) is not None:
                item[key] = data[key]
        if r["source"] in ("activity", "space"):
            for key in ("count", "posts", "autonomous", "verb", "verified", "recipient", "message_id"):
                if key in data:
                    item[key] = data[key]
        if data.get("calls"):
            item["calls"] = [{k: v for k, v in call.items() if k in
                ("kind","input_tokens","output_tokens","cached_input_tokens")}
                for call in data["calls"] if isinstance(call, dict)]
        if r["source"] in ("qq", "telegram", "discord"):
            item["parts"] = len(data.get("acks", []))
        if r["elapsed"] is not None:
            item["elapsed"] = r["elapsed"]
        items.append(item)
    next_page = None
    if len(rows)>30:
        last = items[-1]
        next_page = last["seq"] if legacy else f"{last['arrived']}:{last['source']}:{last['seq']}"
    return {"items": items, "next": next_page}
