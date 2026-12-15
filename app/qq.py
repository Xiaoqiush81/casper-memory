"""Opt-in local OneBot v11 private chat. No inbound HTTP route or public listener."""
import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .db import database
from .services import turn_metrics
from .services.context_budget import InputTooLong
from .services.conversation_history import pending_messages
from .services.runtime import run_turn

log = logging.getLogger(__name__)
status = {"connected": False, "checked": None, "matched": None}


@dataclass(frozen=True)
class Binding:
    account: str
    peer: str
    chat: str

    def incoming(self, event) -> tuple[str, str] | None:
        if not isinstance(event, dict) or (
            event.get("post_type") != "message" or event.get("message_type") != "private"
            or event.get("sub_type") != "friend" or str(event.get("self_id")) != self.account
            or str(event.get("user_id")) != self.peer
        ):
            return
        mid, parts = event.get("message_id"), event.get("message")
        if type(mid) not in (str, int) or not str(mid).strip() or not isinstance(parts, list):
            return
        text = []
        for part in parts:
            if not isinstance(part, dict) or part.get("type") != "text":
                return
            data = part.get("data")
            if not isinstance(data, dict) or not isinstance(data.get("text"), str):
                return
            text.append(data["text"])
        body = "".join(text).strip()
        if 0 < len(body) <= 100_000:
            return str(mid), body


def enabled():
    return os.getenv("CASPER_QQ_ENABLED") == "1"


def owner():
    return Binding(*(os.getenv("CASPER_QQ_" + key, "").strip() for key in ("ACCOUNT", "PEER", "CHAT")))


def bind_owner():
    binding = owner()
    if not all((binding.account, binding.peer, binding.chat)):
        return False
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM active_conversations WHERE id=? AND source='local'",
                          (binding.chat,)).fetchone():
            return False
        if pending_messages(binding.chat) or db.execute(
            "SELECT 1 FROM runtime_preferences WHERE key='proactive_chat' AND value=?", (binding.chat,)
        ).fetchone():
            log.warning("QQ binding deferred: resolve web drafts or proactive target first")
            return False
        db.execute("""INSERT OR IGNORE INTO channel_sessions(account,scene,peer,chat,alias,enabled)
                      VALUES (?,'friend',?,?,'主号',1)""", (binding.account, binding.peer, binding.chat))
        return bool(db.execute("""SELECT 1 FROM channel_sessions WHERE account=? AND scene='friend'
                                  AND peer=? AND chat=?""", (binding.account, binding.peer, binding.chat)).fetchone())


def bubbles(message):
    # The PWA's break offsets count UTF-16 code units, including emoji pairs.
    body = message["content"].encode("utf-16-le")
    start = 0
    for end in message["breaks"]:
        yield body[start:end * 2].decode("utf-16-le")
        start = (end + 2) * 2
    yield body[start:].decode("utf-16-le")


def result(response):
    data = response.raise_for_status().json()
    if data["status"] != "ok" or data["retcode"] != 0:
        raise ValueError("OneBot request failed")
    return data["data"]


async def verify_account(client, account):
    login = result(await client.post("/get_login_info", json={}))
    status.update(checked=time.time(), matched=str(login["user_id"]) == account)
    if not status["matched"]:
        raise ValueError("Wrong OneBot account")


async def send_part(client, binding, text):
    await verify_account(client, binding.account)
    receipt = result(await client.post("/send_private_msg", json={
        "user_id": int(binding.peer), "message": [{"type": "text", "data": {"text": text}}],
    }))
    if receipt.get("message_id") is None:
        raise ValueError("No delivery receipt")
    return receipt["message_id"]


def enqueue(binding, incoming):
    mid, text = incoming
    key = binding.account, binding.peer, mid
    with database() as db:
        db.execute("""INSERT OR IGNORE INTO qq_inbox(account,peer,event_id,chat,body,arrived)
                      SELECT ?,?,?,?,?,? WHERE NOT EXISTS
                      (SELECT 1 FROM qq_receipts WHERE account=? AND peer=? AND event_id=?)""",
                   (*key, binding.chat, text, time.time(), *key))


async def handle(binding, incoming, client, *, arrived=None):
    mid, text = incoming
    key = (binding.account, binding.peer, mid)
    arrived = arrived or time.time()
    trace = turn_metrics.Metrics(max(0, round((time.time()-arrived)*1000)))
    with database() as db:
        if not db.execute("SELECT 1 FROM active_conversations WHERE id=? AND source='local'",
                          (binding.chat,)).fetchone():
            raise ValueError("QQ conversation unavailable")
        db.execute("DELETE FROM qq_inbox WHERE account=? AND peer=? AND event_id=?", key)
        if not db.execute("INSERT OR IGNORE INTO qq_receipts(account,peer,event_id,state) "
                          "VALUES (?,?,?,'generating')", key).rowcount:
            return

        db.execute("INSERT INTO qq_events(account,peer,event_id,chat,arrived) VALUES(?,?,?,?,?)",
                   (*key, binding.chat, arrived))

    def mark(state, *, delivered=None):
        with database() as db:
            db.execute("UPDATE qq_events SET details=? WHERE account=? AND peer=? AND event_id=?",
                       (json.dumps(trace.data), *key))
            if delivered:
                db.execute("DELETE FROM delivery_progress WHERE message_id=?", (delivered,))
            db.execute("UPDATE qq_receipts SET state=? WHERE account=? AND peer=? AND event_id=?",
                       (state, *key))

    token = turn_metrics.current.set(trace)
    failure = "failed"
    try:
        # HTTP and WS may be attached to different accounts. Never send as a different user.
        if pending_messages(binding.chat):
            await send_part(client, binding, "小家这个窗口还有待回复的消息，请先处理。这条没有执行。")
            mark("failed")
            return
        await verify_account(client, binding.account)
        try:
            turn = await run_turn(binding.chat, text, channel="qq")
        except InputTooLong:
            await send_part(client, binding, "这条消息太长了，原文已保存在小家，还没执行。请拆成几条再发。")
            mark("failed")
            return

        mark("sending")
        failure = "unknown"
        confirmed = 0
        for part in bubbles(turn.message):
            ack = await send_part(client, binding, part)
            trace.data.setdefault("acks", []).append(ack)
            trace.stamp("first_ack")
            # SQLite substr counts code points, including one per emoji.
            confirmed += len(part) + (2 if confirmed else 0)
            if confirmed < len(turn.message["content"]):
                with database() as db:
                    db.execute("UPDATE delivery_progress SET confirmed_chars=? WHERE message_id=?",
                               (confirmed, turn.message["id"]))
        trace.stamp("sent")
        mark("sent", delivered=turn.message["id"])
    except (Exception, asyncio.CancelledError) as exc:
        trace.data["error"] = type(exc).__name__
        trace.stamp("error")
        mark(failure)
        raise
    finally:
        turn_metrics.current.reset(token)


async def consume(binding, signal, client):
    while True:
        signal.clear()
        with database() as db:
            row = db.execute("""SELECT event_id,body,arrived FROM qq_inbox
                WHERE account=? AND peer=? AND chat=? ORDER BY seq LIMIT 1""",
                (binding.account, binding.peer, binding.chat)).fetchone()
        if not row:
            await signal.wait()
            continue
        try:
            await handle(binding, (row[0], row[1]), client, arrived=row[2])
        except Exception as error:
            log.warning("QQ event failed (%s); no automatic resend", type(error).__name__)
            with database() as db:
                if db.execute("SELECT 1 FROM qq_inbox WHERE account=? AND peer=? AND event_id=?",
                              (binding.account, binding.peer, row[0])).fetchone():
                    raise


async def listen(*, http_port=3000, ws_port=3001):
    account, peer, chat, http, ws = (os.getenv("CASPER_QQ_" + k, "").strip()
                                    for k in ("ACCOUNT", "PEER", "CHAT", "HTTP_TOKEN", "WS_TOKEN"))
    valid_ids = all(n.isascii() and n.isdecimal() and not n.startswith("0") for n in (account, peer))
    if not (valid_ids and account != peer and chat and http and ws):
        log.error("QQ disabled: check the local account, peer, conversation and tokens")
        return
    binding = Binding(account, peer, chat)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{http_port}", trust_env=False,
                                 headers={"Authorization": "Bearer " + http}) as client:
        # Drain the socket during long jobs. One consumer preserves the conversation order.
        inbox = asyncio.Event()
        with database() as db:
            db.execute("DELETE FROM qq_events WHERE arrived < unixepoch()-30*86400")
            db.execute("UPDATE qq_receipts SET state='unknown' WHERE state IN ('sending','generating')")
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(consume(binding, inbox, client))
            while True:
                try:
                    async with connect(f"ws://127.0.0.1:{ws_port}/", proxy=None,
                                       additional_headers={"Authorization": "Bearer " + ws}) as socket:
                        status.update(connected=True, checked=None, matched=None)
                        async for raw in socket:
                            try:
                                incoming = binding.incoming(json.loads(raw))
                            except (ValueError, RecursionError):
                                continue
                            if incoming:
                                enqueue(binding, incoming)
                                inbox.set()
                except (OSError, TimeoutError, WebSocketException) as error:
                    log.warning("QQ disconnected (%s); retrying in 5s", type(error).__name__)
                finally:
                    status.update(connected=False)
                await asyncio.sleep(5)
