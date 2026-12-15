"""Opt-in local OneBot v11 private chat. No inbound HTTP route or public listener."""
import asyncio
import json
import logging
import os
from dataclasses import dataclass

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .db import database
from .services.conversation_history import pending_messages
from .services.runtime import run_turn

log = logging.getLogger(__name__)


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
    if str(login["user_id"]) != account:
        raise ValueError("Wrong OneBot account")


async def handle(binding, event, client):
    incoming = binding.incoming(event)
    if not incoming:
        return
    mid, text = incoming
    key = (binding.account, binding.peer, mid)
    with database() as db:
        if not db.execute("SELECT 1 FROM active_conversations WHERE id=? AND source='local'",
                          (binding.chat,)).fetchone():
            raise ValueError("QQ conversation unavailable")
        if not db.execute("INSERT OR IGNORE INTO qq_receipts(account,peer,event_id,state) "
                          "VALUES (?,?,?,'generating')", key).rowcount:
            return

    def mark(state):
        with database() as db:
            db.execute("UPDATE qq_receipts SET state=? WHERE account=? AND peer=? AND event_id=?",
                       (state, *key))

    failure = "failed"
    try:
        # HTTP and WS may be attached to different accounts. Never send as a different user.
        if pending_messages(binding.chat):
            raise ValueError("QQ chat has pending PWA messages")
        await verify_account(client, binding.account)
        turn = await run_turn(binding.chat, text, channel="qq")
        for part in bubbles(turn.message):
            await verify_account(client, binding.account)
            if failure == "failed":
                mark("sending")
                failure = "unknown"
            receipt = result(await client.post("/send_private_msg", json={
                "user_id": int(binding.peer), "message": [{"type": "text", "data": {"text": part}}],
            }))
            if receipt.get("message_id") is None:
                raise ValueError("No delivery receipt")
        mark("sent")
    except (Exception, asyncio.CancelledError):
        mark(failure)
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
        while True:
            try:
                async with connect(f"ws://127.0.0.1:{ws_port}/", proxy=None,
                                   additional_headers={"Authorization": "Bearer " + ws}) as socket:
                    async for raw in socket:
                        try:
                            await handle(binding, json.loads(raw), client)
                        except Exception as error:
                            log.warning("QQ event failed (%s); no automatic resend", type(error).__name__)
            except (OSError, TimeoutError, WebSocketException) as error:
                log.warning("QQ disconnected (%s); retrying in 5s", type(error).__name__)
            await asyncio.sleep(5)
