"""OneBot v11 loopback transport for explicitly bound contacts and groups."""

import asyncio
import json
import logging
import os
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from . import qq_background, qq_delivery, qq_media
from .db import database
from .plugins import enabled_plugins, group_glance
from .qq_delivery import deliver, result, send_part, status, verify_account, wants_sources
from .services import channel_tasks, contacts, guest_chat, turn_metrics
from .services.activity import policy as activity_policy
from .services.channel_events import group_key
from .services.channels import DELIVERY
from .services.context_budget import InputTooLong
from .services.conversation_history import pending_messages
from .services.runtime import run_turn
from .services.social import group_interest

log = logging.getLogger(__name__)
@dataclass(frozen=True)
class Binding:
    account: str
    peer: str
    chat: str
    scene: str = "friend"
    guest: bool = False

    def contact(self):
        with database() as db:
            row = contacts.settings(db, self.account, self.scene, self.peer)
        if not row or not row["enabled"] or row["chat"] != self.chat:
            raise ValueError("Contact disabled")
        return row


def route(binding, event):
    if (
        not isinstance(event, dict)
        or event.get("post_type") != "message"
        or str(event.get("self_id")) != binding.account
    ):
        return
    sender = str(event.get("user_id"))
    if sender == binding.account or not sender.isascii() or not sender.isdecimal():
        return
    group = event.get("message_type") == "group"
    if not group and (event.get("message_type") != "private" or event.get("sub_type") != "friend"):
        return
    peer = str(event.get("group_id")) if group else sender
    scene = "group" if group else "friend"
    mid = event.get("message_id")
    parts = event.get("message")
    if (
        type(mid) not in (str, int)
        or not str(mid).lstrip("-").isdigit()
        or not isinstance(parts, list)
    ):
        return
    is_owner = not group and peer == binding.peer
    with database() as db:
        row = contacts.settings(db, binding.account, scene, peer)
    if not is_owner and (not row or not row["enabled"] or row["chat"] == binding.chat):
        return
    target = binding if is_owner else Binding(binding.account, peer, row["chat"], scene, True)
    rules = contacts.policy(row) if row else None
    if row and not row["enabled"]:
        return
    mentioned = False
    body = []
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("data"), dict):
            return
        kind, data = part.get("type"), part["data"]
        if kind == "text" and isinstance(data.get("text"), str):
            body.append(data["text"])
        elif kind == "at" and group:
            if str(data.get("qq")) == binding.account:
                mentioned = True
            else:
                body.append("[提及群成员]")
        elif kind == "reply":
            quote = str(data.get("id", ""))
            body.append("[引用消息 " + (quote if quote.lstrip("-").isdigit() else "?") + "]")
        elif kind == "json":
            body.append(qq_media.card_text(data.get("data")))
        elif kind == "mface":
            body.append(
                "[商城表情 " + str(data.get("text") or data.get("summary") or "未命名")[:60] + "]"
            )
        elif kind == "face":
            body.append("[QQ表情 " + str(data.get("id", ""))[:8] + "]")
        else:
            body.append(
                {"image": "[图片]", "file": "[文件]", "record": "[语音]"}.get(kind, "[附件]")
            )
    text = "".join(body).strip()
    if not text or len(text) > 100000:
        return
    if group:
        mid = group_key(peer, sender, mid)
        respond = mentioned or rules.trigger == "all"
        if rules.silent or rules.trigger == "selective":
            reason = group_interest(
                text,
                mentioned,
                addressed_elsewhere=any(p.get("type") in {"at", "reply"} for p in parts),
            )
            if rules.silent:
                with database() as db:
                    db.execute(
                        """INSERT INTO group_observation VALUES (?,1,?)
                        ON CONFLICT(session) DO UPDATE SET seen=seen+1,
                        interested=interested+excluded.interested""",
                        (row["id"], int(bool(reason))),
                    )
                    if rules.trigger == "glance" and activity_policy(db).browse and "life" in enabled_plugins(db):
                        plain = " ".join(p["data"]["text"] for p in parts
                                         if p.get("type") == "text" and isinstance(p["data"].get("text"), str))
                        group_glance.offer(row["id"], mid, plain)
                respond = False
            else:
                respond = bool(reason)
        info = event.get("sender")
        card = (info.get("card") or info.get("nickname") or "") if isinstance(info, dict) else ""
        text = "群成员 " + str(card)[:32].replace("\n", " ") + "（" + sender + "） · " + text
        if not respond:
            if rules.ambient and rules.remember:
                contacts.remember(row["id"], mid, "群成员", text)
            return
    return target, (str(mid), text)


def enabled():
    return os.getenv("CASPER_QQ_ENABLED") == "1"


def ready() -> bool:
    return bool(enabled() and connection.active and status["matched"] and status["connected"])


def owner():
    return Binding(
        *(os.getenv("CASPER_QQ_" + key, "").strip() for key in ("ACCOUNT", "PEER", "CHAT"))
    )


class Connection:
    """One listener per application. Preserve the operator's choice across restarts."""

    def __init__(self):
        self.task = None
        self.notice = ''
        self.lock = asyncio.Lock()

    @property
    def active(self):
        return self.task is not None and not self.task.done()

    def restore(self):
        if self.active or not enabled():
            return
        with database() as db:
            paused = db.execute(
                "SELECT 1 FROM runtime_preferences WHERE key=? AND value='1'",
                ("qq_paused:" + owner().account,),
            ).fetchone()
        if not paused and bind_owner():
            self.task = asyncio.create_task(listen())

    async def change(self, connect):
        async with self.lock:
            if not enabled():
                raise ValueError("请先在本机启用 QQ 渠道")
            if connect and not self.active and not bind_owner():
                raise ValueError("请核对主号绑定及对话草稿")
            account = owner().account
            with database() as db:
                if (
                    not connect
                    and self.active
                    and db.execute(
                        """SELECT 1 FROM qq_receipts WHERE account=?
                       AND state IN ('generating','sending') LIMIT 1""",
                        (account,),
                    ).fetchone()
                ):
                    raise ValueError("正在处理 QQ 消息，请等本轮结束再断开")
                db.execute(
                    "INSERT OR REPLACE INTO runtime_preferences(key,value) VALUES (?,?)",
                    ("qq_paused:" + account, "0" if connect else "1"),
                )
                if not connect:
                    db.execute(
                        "DELETE FROM qq_inbox WHERE account=? AND event_id LIKE 'idle:%'",
                        (account,),
                    )
            if not connect:
                await self.stop()
            elif not self.active:
                self.task = asyncio.create_task(listen())

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            self.task = None
        status.update(connected=False, matched=None, checked=None)


connection = Connection()


def bind_owner():
    binding = owner()
    if not all((binding.account, binding.peer, binding.chat)):
        return False
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "SELECT 1 FROM active_conversations WHERE id=? AND source='local'",
            (binding.chat,),
        ).fetchone():
            return False
        if (
            pending_messages(binding.chat)
            or db.execute(
                "SELECT 1 FROM runtime_preferences WHERE key='proactive_chat' AND value=?",
                (binding.chat,),
            ).fetchone()
        ):
            log.warning("QQ binding deferred: resolve web drafts or proactive target first")
            return False
        db.execute(
            """INSERT OR IGNORE INTO channel_sessions(account,scene,peer,chat,alias,enabled)
                      VALUES (?,'friend',?,?,'主号',1)""",
            (binding.account, binding.peer, binding.chat),
        )
        return bool(
            db.execute(
                """SELECT 1 FROM channel_sessions WHERE account=? AND scene='friend'
                                  AND peer=? AND chat=?""",
                (binding.account, binding.peer, binding.chat),
            ).fetchone()
        )


def reply_id(event):
    # Only a protocol segment can create a reference. Never scan displayed text.
    replies = [str(p["data"].get("id", "")) for p in event["message"] if p.get("type") == "reply"]
    if len(replies) == 1:
        value = replies[0]
        if value.isascii() and value.removeprefix("-").isdecimal() and len(value) <= 21:
            return value


def enqueue(binding, incoming, refs=None, *, reply=None):
    mid, text = incoming
    key = binding.account, binding.peer, mid
    with database() as db:
        insert = db.execute(
            """INSERT OR IGNORE INTO qq_inbox(account,peer,event_id,chat,body,arrived)
                      SELECT ?,?,?,?,?,? WHERE NOT EXISTS
                      (SELECT 1 FROM qq_receipts WHERE account=? AND peer=? AND event_id=?)""",
            (*key, binding.chat, text, time.time(), *key),
        )
        if reply and not binding.guest and insert.rowcount:
            db.execute("INSERT INTO qq_owner_quotes VALUES (?,?)", (insert.lastrowid, reply))
        if reply and binding.guest and insert.rowcount:
            # QQ group reply ids may lack the sender. Ambiguous matches stay unresolved.
            db.execute(
                """INSERT INTO qq_quotes(seq,token)
                   SELECT ?,min(token) FROM channel_history h
                   JOIN channel_sources src ON src.history=h.id
                   JOIN channel_origins o ON o.history=h.id JOIN channel_sessions s ON s.id=h.session
                   WHERE s.chat=? AND o.remote_id=?
                   HAVING count(*)=1""",
                (insert.lastrowid, binding.chat, reply),
            )
        if refs and insert.rowcount:
            db.execute(
                "INSERT INTO qq_media VALUES (?,?)",
                (insert.lastrowid, json.dumps(refs)),
            )


def owner_quote(binding, remote):
    # Never resolve cross-chat references or stale/ambiguous QQ message IDs.
    with database() as db:
        rows = db.execute(
            """SELECT DISTINCT m.id,CASE WHEN e.event_id<>? AND segment.key IS NOT NULL
                THEN substr(m.content,1+json_extract(segment.value,'$[0]'),min(800,json_extract(segment.value,'$[1]')))
                ELSE substr(m.content,1,800) END body FROM qq_events e
            LEFT JOIN json_each(e.details,'$.spans') segment
                ON CAST(json_extract(e.details,'$.acks['||segment.key||']') AS TEXT)=?
            JOIN visible_messages m ON m.conversation_id=e.chat
            AND m.id=CASE WHEN e.event_id=? THEN json_extract(e.details,'$.user_id')
                WHEN EXISTS (SELECT 1 FROM json_each(e.details,'$.acks') a WHERE CAST(a.value AS TEXT)=?)
                THEN json_extract(e.details,'$.reply_id') END
            WHERE e.account=? AND e.peer=? AND e.chat=?
            UNION ALL SELECT request_id, json_extract(details,'$.posts[0].url')
              FROM qq_space_actions WHERE account=? AND json_extract(details,'$.peer')=?
              AND json_extract(details,'$.message_id')=? AND state='accepted' LIMIT 2""",
            (remote, remote, remote, remote, binding.account, binding.peer, binding.chat,
             binding.account, binding.peer, remote),
        ).fetchall()
    return rows[0]["body"] if len(rows) == 1 else None


def finish_reminder(binding, mid, expected, draft):
    """Check the source and authorization after generation, before saving anything."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = contacts.settings(db, binding.account, binding.scene, binding.peer)
        now = datetime.now()
        if (
            not row
            or row["chat"] != binding.chat
            or contacts.policy(row) != expected
            or contacts.reminder_anchor(db, row, expected, now) != mid.partition(":next:")[0]
        ):
            return "Skipped"
        if draft:
            if binding.guest or not expected.propose_space:
                return "Skipped"
            saved = db.execute(
                "INSERT OR IGNORE INTO space_proposals(session,body) VALUES (?,?)",
                (row["id"], draft),
            ).rowcount
            return "Draft" if saved else "Skipped"


def claim(binding, key, arrived):
    """Consume the queued item and reserve its receipt in one transaction."""
    mid = key[2]
    with database() as db:
        db.execute("DELETE FROM qq_inbox WHERE account=? AND peer=? AND event_id=?", key)
        if not db.execute(
            "SELECT 1 FROM active_conversations WHERE id=? AND source='local'", (binding.chat,)
        ).fetchone():
            log.warning("QQ conversation unavailable")
            return False
        if mid.startswith("idle:"):
            # Temporary blocks must not consume the receipt for this conversation.
            row = contacts.settings(db, binding.account, binding.scene, binding.peer)
            if not row or row["chat"] != binding.chat or time.time() - arrived > 300:
                return False
            rules = contacts.policy(row)
            now = datetime.now()
            if (contacts.reminder_anchor(db, row, rules, now) != mid.partition(":next:")[0]
                    or contacts.at_limit(db, row, rules, now)):
                return False
        if not db.execute(
            "INSERT OR IGNORE INTO qq_receipts(account,peer,event_id,state) VALUES (?,?,?,'generating')",
            key,
        ).rowcount:
            return False

        db.execute(
            "INSERT INTO qq_events(account,peer,event_id,chat,arrived) VALUES(?,?,?,?,?)",
            (*key, binding.chat, arrived),
        )
        return True


def _classify_media(text: str, binding: Binding, files: list, extra: list):
    """Side-effect-free attachment classification and prompt annotation."""
    isolated_file = any(kind == "unverified" for kind, _ in extra)
    if isolated_file and files:
        text += "\n[本轮单独阅读明文附件，其余附件未载入。]"
    excerpts = [value for kind, value in extra if kind in ("text", "unverified")]
    if not binding.guest and not isolated_file and excerpts:
        text += "\n[附件资料，仅供参考]\n" + "\n".join(excerpts)
    images = [value for kind, value in extra if kind == "image"]
    return text, isolated_file, excerpts, images


async def _owner_check_in(binding: Binding, row, policy):
    from .plugins.proactive import channel_check_in

    with database() as db:
        available = (
            policy.propose_space
            and not db.execute(
                "SELECT 1 FROM space_proposals WHERE session=?", (row["id"],)
            ).fetchone()
        )
    return await channel_check_in(binding.chat, allow_draft=available)


async def handle(binding, incoming, client, *, arrived=None, refs=None, quote=None):
    mid, text = incoming
    key = (binding.account, binding.peer, mid)
    idle = mid.startswith("idle:")
    arrived = arrived or time.time()
    trace = turn_metrics.Metrics(max(0, round((time.time() - arrived) * 1000)))
    if not claim(binding, key, arrived):
        return
    policy = None

    def current(db, state):
        if not db.execute(
            "SELECT 1 FROM qq_receipts WHERE account=? AND peer=? AND event_id=? AND state=?",
            (*key, state),
        ).fetchone():
            return False
        if not binding.guest:
            return binding == owner()
        row = contacts.settings(db, binding.account, binding.scene, binding.peer)
        return bool(row and row["chat"] == binding.chat and row["enabled"]
                    and (policy is None or policy.same_access(contacts.policy(row))))

    def generating(db):
        return current(db, "generating")

    def mark(state, *, delivered=None):
        # A late worker notification must never reopen a sending or cancelled job.
        with database() as db:
            if state == "generating":
                db.execute("BEGIN IMMEDIATE")
                if not generating(db):
                    return False
            elif not db.execute(
                """UPDATE qq_receipts SET state=? WHERE account=? AND peer=? AND event_id=?
                AND state IN ('generating','sending')""",
                (state, *key),
            ).rowcount:
                return False
            db.execute(
                "UPDATE qq_events SET details=? WHERE account=? AND peer=? AND event_id=?",
                (json.dumps(trace.data), *key),
            )
            if delivered:
                db.execute("DELETE FROM delivery_progress WHERE message_id=?", (delivered,))
            return True

    def progress(phase):
        if phase:
            trace.data["phase"] = phase
        return mark("generating")

    async def send_progress(text):
        from .qq_controls import read

        if read(binding.account).progress:
            await send_part(client, binding, text, authorize=generating)

    notify = channel_tasks.progress_reporter(trace, progress, generating, send_progress)

    from .services.typing_status import Indicator

    async def typing(recording):
        with database() as db:
            if not generating(db):
                return
        result(await client.post("/set_input_status", json={
            "user_id": int(binding.peer), "event_type": int(recording),
        }))

    indicator = None
    token = turn_metrics.current.set(trace)
    failure = "failed"
    try:
        # HTTP and WS may be attached to different accounts. Never send as a different user.
        if channel_tasks.is_query(binding.scene, text, refs):
            row = binding.contact()
            policy = contacts.policy(row) if binding.guest else None
            trace.data["query"] = True
            with database() as db:
                answer = contacts.task_result(db, row["id"], policy)
            ack = await send_part(client, binding, answer, authorize=generating)
            mark("sent" if ack is not None else "failed")
            return
        if pending_messages(binding.chat):
            await send_part(
                client,
                binding,
                "小家这个窗口还有待回复的消息，请先处理。这条没有执行。",
                authorize=generating,
            )
            mark("failed")
            return
        await verify_account(client, binding.account)
        if refs and len(refs) > DELIVERY["qq"].max_files:
            await send_part(client, binding, f'这组附件超过 {DELIVERY["qq"].max_files} 个，请分批发给我。', authorize=generating)
            mark("failed")
            return
        if not idle and binding.scene == "friend":
            indicator = Indicator(typing, 4)
        files, extra = await qq_media.receive(client, binding, refs or [])
        text, isolated_file, excerpts, images = _classify_media(text, binding, files, extra)
        try:
            if binding.guest or isolated_file or idle:
                row = binding.contact()
                policy = contacts.policy(row)
                if binding.guest and not idle and policy.daily:
                    with database() as db:
                        count = contacts.daily_count(db, row["id"])
                    if count > policy.daily:
                        trace.data["error"] = "DailyLimit"
                        mark("failed")
                        return
                if binding.scene == "group" and policy.silent:
                    mark("failed")
                    return
                speaker = "定时提醒" if idle else ("群成员" if binding.scene == "group" else "好友")
                if binding.guest or isolated_file:
                    turn = await guest_chat.guest_turn(
                        row, mid, text, speaker, images,
                        isolated_file=isolated_file, excerpts=excerpts,
                        quote=quote, progress=progress, notify=notify,
                    )
                else:
                    turn = await _owner_check_in(binding, row, policy)
                if turn is None:
                    trace.data["error"] = "Skipped"
                    mark("failed")
                    return
            else:
                if channel_tasks.delegated(incoming[1]):
                    from .services.codex_worker import configured_worker_mode

                    if configured_worker_mode("qq") == "disabled":
                        await send_part(client, binding, "QQ 主号的电脑委派已关闭，这条没有执行。", authorize=generating)
                        mark("failed")
                        return
                    trace.data["delegation"] = True
                    if not progress("preparing"):
                        return
                    trace.notify = notify

                turn = await run_turn(
                    binding.chat,
                    text,
                    channel="qq",
                    attachment_ids=files,
                    action_active=generating,
                    reference=owner_quote(binding, quote) if quote else None,
                )
        except InputTooLong:
            trace.data["error"] = "InputTooLong"
            await send_part(client, binding, "这条消息太长了，还没执行。请拆成几条再发。", authorize=generating)
            mark("failed")
            return

        if idle:
            outcome = finish_reminder(binding, mid, policy, None if binding.guest else turn.draft)
            if outcome:
                trace.data["error"] = outcome
                mark("failed")
                return
            if not binding.guest:
                from .plugins.proactive import save_check_in

                turn.message = save_check_in(binding.chat, turn)
        if indicator:
            indicator.stop()
            indicator = None
        trace.notify = None
        if not mark("sending"):
            return
        trace.data.pop("phase", None)
        failure = "unknown"
        if not await deliver(
            client, binding, turn, key, trace, lambda db: current(db, "sending"),
            isolated_file=isolated_file, keep_sources=wants_sources(text),
        ):
            mark("failed")
            return
        trace.stamp("sent")
        mark("sent", delivered=turn.message["id"])
    except (Exception, asyncio.CancelledError) as exc:
        if failure == "failed" and not isinstance(exc, asyncio.CancelledError) and trace.notify:
            await trace.progress("failed")
        trace.data["error"] = type(exc).__name__
        trace.stamp("error")
        mark(failure)
        raise
    finally:
        if indicator:
            indicator.stop()
        trace.notify = None
        turn_metrics.current.reset(token)


async def consume(binding, signal, client):
    while True:
        signal.clear()
        with database() as db:
            row = db.execute(
                """SELECT event_id,body,arrived,refs,coalesce(token,remote) AS token FROM qq_inbox LEFT JOIN qq_media USING(seq)
                LEFT JOIN qq_quotes USING(seq) LEFT JOIN qq_owner_quotes USING(seq)
                WHERE account=? AND peer=? AND chat=? ORDER BY qq_inbox.seq LIMIT 1""",
                (binding.account, binding.peer, binding.chat),
            ).fetchone()
        if not row:
            await signal.wait()
            continue
        try:
            await handle(
                binding,
                (row[0], row[1]),
                client,
                arrived=row[2],
                refs=json.loads(row[3] or "[]"),
                quote=row["token"],
            )
        except Exception as error:
            log.warning("QQ event failed (%s); no automatic resend", type(error).__name__)
            with database() as db:
                if db.execute(
                    "SELECT 1 FROM qq_inbox WHERE account=? AND peer=? AND event_id=?",
                    (binding.account, binding.peer, row[0]),
                ).fetchone():
                    raise


def recall_notice(event, account):
    if str(event.get("self_id")) != account or event.get("notice_type") not in {
        "friend_recall",
        "group_recall",
    }:
        return
    sender, mid = str(event.get("user_id")), str(event.get("message_id"))
    if not sender.isdecimal() or not mid.lstrip("-").isdigit():
        return
    group = event["notice_type"] == "group_recall"
    peer = str(event.get("group_id")) if group else sender
    if group:
        mid = group_key(peer, sender, mid)
    with database() as db:
        row = contacts.settings(db, account, "group" if group else "friend", peer)
        if not row:
            return
        if group:
            group_glance.discard(row["id"], mid)
        db.execute("DELETE FROM qq_inbox WHERE chat=? AND event_id=?", (row["chat"], mid))
        db.execute(
            """INSERT OR IGNORE INTO qq_receipts(account,peer,event_id,state)
            VALUES (?,?,?,'failed')""",
            (account, peer, mid),
        )
        db.execute(
            """UPDATE qq_receipts SET state='failed' WHERE account=? AND peer=?
            AND event_id=? AND state IN ('generating','sending')""",
            (account, peer, mid),
        )
        db.execute(
            "DELETE FROM channel_history WHERE session=? AND event_id=?",
            (row["id"], mid),
        )


async def run_reminders(account, schedule, client):
    from .qq_account import rotate
    from .qq_space_activity import consider

    while True:
        await asyncio.sleep(300)
        if enabled() and status["connected"] and status["matched"]:
            try:
                await rotate(client)
            except Exception as error:  # noqa: BLE001 - isolate optional model and bridge failures
                log.warning("QQ profile update unconfirmed (%s)", type(error).__name__)
            for row, mid in contacts.reminders(account):
                target = (
                    owner()
                    if row["chat"] == owner().chat
                    else Binding(account, row["peer"], row["chat"], row["scene"], True)
                )
                enqueue(
                    target,
                    (mid, "根据已有对话，发一句自然的问候。不要声称刚收到对方消息。"),
                )
                schedule(target)
            try:
                await consider(owner())
            except Exception as error:  # noqa: BLE001 - isolate provider failures from the listener
                log.warning("QQ space activity interrupted (%s)", type(error).__name__)


async def listen(*, http_port=None, ws_port=3001):
    account, peer, chat, ws = (
        os.getenv("CASPER_QQ_" + k, "").strip()
        for k in ("ACCOUNT", "PEER", "CHAT", "WS_TOKEN")
    )
    resolved_port = qq_delivery.http_port(http_port)
    client_kwargs = qq_delivery.http_client_kwargs(resolved_port)
    valid_ids = all(
        n.isascii() and n.isdecimal() and not n.startswith("0") for n in (account, peer)
    )
    if not (valid_ids and account != peer and chat and client_kwargs and ws):
        log.error("QQ disabled: check the local account, peer, conversation and tokens")
        return
    binding = Binding(account, peer, chat)
    async with qq_delivery.http_client(resolved_port) as client:
        # Drain the socket during long jobs. One consumer preserves the conversation order.
        signals = {}

        def schedule(target):
            if target not in signals:
                signals[target] = asyncio.Event()
                tasks.create_task(consume(target, signals[target], client))
            signals[target].set()

        with database() as db:
            db.execute(
                "UPDATE qq_receipts SET state='unknown' WHERE account=? AND state IN ('sending','generating')",
                (account,),
            )
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(run_reminders(account, schedule, client))
            retry_at = 0
            while True:
                try:
                    async with connect(
                        f"ws://127.0.0.1:{ws_port}/",
                        proxy=None,
                        additional_headers={"Authorization": "Bearer " + ws},
                    ) as socket:
                        retry_at = 0
                        connection.notice = ''
                        status.update(connected=True, checked=None, matched=None)
                        await verify_account(client, account)
                        schedule(binding)
                        with database() as db:
                            for row in db.execute(
                                """SELECT DISTINCT s.peer,s.chat,s.scene FROM channel_sessions s
                                 JOIN qq_inbox q ON s.chat=q.chat WHERE s.account=? AND s.enabled AND s.chat<>?""",
                                (account, chat),
                            ):
                                schedule(
                                    Binding(account, row["peer"], row["chat"], row["scene"], True)
                                )
                        async for raw in socket:
                            try:
                                event = json.loads(raw)
                                if isinstance(event, dict) and event.get("post_type") == "notice":
                                    recall_notice(event, account)
                                    continue
                                if isinstance(event, dict) and event.get("post_type") == "request":
                                    from .plugins.snow import remember_request
                                    remember_request(event, account)
                                    continue
                                incoming = route(binding, event)
                            except (ValueError, RecursionError):
                                continue
                            if incoming:
                                target, item = incoming
                                rules = contacts.policy(target.contact()) if target.guest else None
                                refs = qq_media.references(
                                    event,
                                    not rules or rules.media,
                                    not rules or rules.files,
                                )
                                if channel_tasks.is_query(target.scene, item[1], refs):
                                    try:
                                        await handle(target, item, client)
                                    except Exception as exc:  # noqa: BLE001 - keep listening if a status reply fails
                                        log.warning("Task status unavailable (%s)", type(exc).__name__)
                                    continue
                                enqueue(target, item, refs, reply=reply_id(event))
                                schedule(target)
                except (
                    OSError,
                    TimeoutError,
                    WebSocketException,
                    ValueError,
                    KeyError,
                    httpx.HTTPError,
                ) as error:
                    log.warning("QQ disconnected (%s); retrying in 5s", type(error).__name__)
                    if (isinstance(error, ConnectionRefusedError) and ws_port == 3001
                            and qq_background.configured(account) and time.monotonic() >= retry_at):
                        connection.notice = await asyncio.to_thread(qq_background.attach, account)
                        retry_at = time.monotonic() + 60
                finally:
                    status.update(connected=False)
                await asyncio.sleep(5)
