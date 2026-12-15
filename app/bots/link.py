"""One delivery queue per conversation. Never replay an uncertain external write."""

import asyncio
import json
import logging
import secrets
import time
from dataclasses import asdict

import aiohttp

from ..db import database
from ..services import contacts, runtime, turn_metrics
from ..services.reply_style import bubbles
from .transport import Incoming, store_media

log = logging.getLogger(__name__)


def parts(message, limit):
    # A non-BMP character uses two UTF-16 units on the wire.
    for bubble in bubbles(message):
        start = units = 0
        for i, char in enumerate(bubble):
            size = 1 + (ord(char) > 65535)
            if units + size > limit:
                yield bubble[start:i]
                start = i
                units = 0
            units += size
        if bubble[start:]:
            yield bubble[start:]


class Link:
    def __init__(self, kind, bot_id, adapter):
        self.kind = kind
        self.bot_id = bot_id
        self.account = kind + ":" + bot_id
        self.adapter = adapter
        self.username = ""
        self.online = False
        self.error = ""
        self.ticket = None
        self.task = None
        self.queues = {}
        with database() as db:
            db.execute(
                "INSERT OR IGNORE INTO bot_links(account) VALUES (?)", (self.account,)
            )
            db.execute(
                """UPDATE bot_deliveries SET state='unknown',payload=NULL
                WHERE session IN (SELECT id FROM channel_sessions WHERE account=?)
                AND state IN ('running','sending')""",
                (self.account,),
            )
            db.execute(
                "DELETE FROM bot_deliveries WHERE arrived<unixepoch()-2592000 AND state<>'queued'"
            )

    def config(self):
        with database() as db:
            return db.execute(
                "SELECT * FROM bot_links WHERE account=?", (self.account,)
            ).fetchone()

    def start(self):
        if self.config()["enabled"] and (not self.task or self.task.done()):
            self.task = asyncio.create_task(self.listen())

    async def stop(self):
        self.ticket = None
        self.online = False
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.online = False

    async def listen(self):
        delay = 2
        while self.config()["enabled"]:
            try:
                await self.adapter.run(self)
            except Exception as exc:  # noqa: BLE001 - isolate transport failures without logging credentials
                self.error = type(exc).__name__
                log.warning("%s offline (%s)", self.kind, self.error)
            finally:
                if self.online:
                    delay = 2
                self.online = False
            await asyncio.sleep(delay)
            delay = min(60, delay * 2)

    def ready(self, bot_id, name):
        if bot_id != self.bot_id:
            raise ValueError("Wrong bot account")
        self.username = name
        self.error = ""
        self.online = True
        with database() as db:
            for row in db.execute(
                """SELECT DISTINCT session FROM bot_deliveries
                JOIN channel_sessions ON id=session WHERE account=? AND state='queued'""",
                (self.account,),
            ):
                self.wake(row[0])
        return self.config()["cursor"]

    def issue(self):
        code = secrets.token_urlsafe(15)
        self.ticket = (code, time.monotonic() + 600)
        return "/start " + code

    def pair(self, event):
        if not self.ticket or event.group or event.file or event.sender != event.peer:
            return False
        code, until = self.ticket
        if time.monotonic() >= until or not secrets.compare_digest(
            event.text.strip().encode(), ("/start " + code).encode()
        ):
            return False
        self.ticket = None
        config = self.config()
        if not config["enabled"] or config["owner_session"]:
            return False
        with database() as db:
            existing = contacts.settings(db, self.account, "friend", event.peer)
            if (
                existing
                and db.execute(
                    "SELECT 1 FROM person_accounts WHERE session=?", (existing["id"],)
                ).fetchone()
            ):
                return False
        data = contacts.ChannelContact(
            scene="friend", peer=event.peer, alias="主号", enabled=True
        )
        sid = contacts.upsert(self.account, data, existing["id"] if existing else None)
        with database() as db:
            db.execute(
                "UPDATE bot_links SET owner_session=?, revision=revision+1 WHERE account=?",
                (sid, self.account),
            )
        return True

    async def receive(self, event, offset=None):
        if not self.online:
            return
        paired = event and self.pair(event)
        sid = None
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if offset is not None:
                db.execute(
                    "UPDATE bot_links SET cursor=? WHERE account=?",
                    (offset, self.account),
                )
            if (
                not event
                or (event.text.startswith("/start ") and not paired)
                or (not event.group and event.peer != event.sender)
            ):
                return
            row = contacts.settings(
                db, self.account, "group" if event.group else "friend", event.peer
            )
            if not row or not row["enabled"]:
                return
            config = db.execute(
                "SELECT * FROM bot_links WHERE account=?", (self.account,)
            ).fetchone()
            owner = config["owner_session"] == row["id"]
            if not config["enabled"] or not config["owner_session"]:
                return
            if (
                not event.group
                and not owner
                and not db.execute(
                    "SELECT 1 FROM person_accounts WHERE session=?", (row["id"],)
                ).fetchone()
            ):
                return
            sid = row["id"]
            if not owner:
                daily = contacts.policy(row).daily
                if daily and contacts.daily_count(db, sid) >= daily:
                    return
            payload = {
                "revision": config["revision"],
                "event": None if paired else asdict(event),
            }
            if not db.execute(
                "INSERT OR IGNORE INTO bot_deliveries(session,remote,payload) VALUES(?,?,?)",
                (sid, event.remote, json.dumps(payload)),
            ).rowcount:
                return
        self.wake(sid)

    def wake(self, sid):
        if sid not in self.queues:
            self.queues[sid] = asyncio.create_task(self.drain(sid))

    async def drain(self, sid):
        try:
            while self.online:
                with database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    job = db.execute(
                        """SELECT d.*,s.peer,s.scene FROM bot_deliveries d
                        JOIN channel_sessions s ON s.id=d.session WHERE d.session=? AND d.state='queued'
                        ORDER BY d.rowid LIMIT 1""",
                        (sid,),
                    ).fetchone()
                    if not job:
                        return
                    db.execute(
                        "UPDATE bot_deliveries SET state='running',payload=NULL WHERE session=? AND remote=?",
                        (sid, job["remote"]),
                    )
                start = time.monotonic()
                state = "failed"
                usage = {}
                try:
                    state, usage = await self.deliver(job)
                except aiohttp.ClientConnectorError as exc:
                    log.warning(
                        "%s connection failed (%s)", self.kind, type(exc).__name__
                    )
                    state = "failed"
                except Exception as exc:  # noqa: BLE001 - isolate transport failures without logging credentials
                    log.warning(
                        "%s delivery interrupted (%s)", self.kind, type(exc).__name__
                    )
                    state = "unknown"
                finally:
                    with database() as db:
                        db.execute(
                            """UPDATE bot_deliveries SET state=?,elapsed=?,cached=?,tokens=?
                            WHERE session=? AND remote=?""",
                            (
                                state,
                                int((time.monotonic() - start) * 1000),
                                usage.get("cached_input_tokens"),
                                usage.get("input_tokens"),
                                sid,
                                job["remote"],
                            ),
                        )
        finally:
            self.queues.pop(sid, None)

    async def send(self, peer, text, group, valid, *, attachment=None):
        # Only retry while opening a connection. A lost response may already be delivered.
        for attempt in range(3):
            with database() as db:
                if not self.online or not valid(db):
                    raise ValueError("Binding changed")
            try:
                if attachment:
                    if group:
                        raise ValueError("附件仅限私聊")
                    return await self.adapter.upload(peer, attachment)
                return await self.adapter.send(peer, text, group)
            except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
                raise
            except aiohttp.ClientConnectorError:
                if attempt == 2:
                    raise
                await asyncio.sleep(0.5 * 2**attempt)

    async def deliver(self, job):
        sid, peer, remote = job["session"], job["peer"], job["remote"]
        group = job["scene"] == "group"
        payload = json.loads(job["payload"])
        cfg = self.config()
        guest = sid != cfg["owner_session"]

        def valid(db):
            return (
                self.online
                and db.execute(
                    """SELECT 1 FROM bot_links b JOIN channel_sessions s USING(account)
                WHERE account=? AND s.id=? AND s.enabled AND b.enabled AND b.revision=?
                AND b.owner_session IS NOT NULL AND (s.scene='group' OR b.owner_session=s.id
                OR EXISTS (SELECT 1 FROM person_accounts WHERE session=s.id))""",
                    (self.account, sid, payload["revision"]),
                ).fetchone()
            )

        async def send(text):
            return await self.send(peer, text, group, valid)

        with database() as db:
            if not valid(db) or time.time() - job["arrived"] > 900:
                return "expired", {}
            row = contacts.settings(db, self.account, job["scene"], peer)
        if not payload["event"]:
            await send("绑定好啦。这里可以直接跟爸爸聊天了。")
            return "sent", {}
        event = Incoming(**payload["event"])
        files = []
        if event.file:
            if guest or not cfg["media"]:
                await send("这里暂时只接收文字。")
                return "skipped", {}
            try:
                files = [await store_media(self.adapter, event)]
            except (
                TimeoutError,
                ValueError,
                OSError,
                RuntimeError,
                KeyError,
                TypeError,
            ):
                await send("这次没读到附件。请单发一张图片或一个文本文件，最大 16 MB。")
                return "failed", {}
        text = event.text.strip() or "请看看这份附件。"
        trace = turn_metrics.Metrics(
            max(0, round((time.time() - job["arrived"]) * 1000))
        )
        trace.loop = asyncio.get_running_loop()

        async def notify(phase):
            if (
                phase in ("command", "changed", "review")
                and time.time() - job["arrived"] < 15
            ):
                return
            if phase in ("command", "changed") and trace.data.get("phase") != "running":
                return
            trace.data["phase"] = phase
            if cfg["progress"]:
                try:
                    await send(turn_metrics.PROGRESS[phase])
                except Exception:  # noqa: BLE001 - progress is best effort
                    log.warning("%s progress unavailable", self.kind)

        token = turn_metrics.current.set(trace)
        try:
            if group:
                key = f"group:{peer}:{event.sender}:{remote}"
                turn = await contacts.guest_turn(
                    row, key, text, "群成员 " + event.sender
                )
            elif guest:
                rules = contacts.policy(row)
                if contacts.delegated(text):
                    if not rules.workspace:
                        await send("还没为这个账号指定协作项目。")
                        return "skipped", {}
                    trace.notify = notify

                def phase(value):
                    with database() as db:
                        return (
                            valid(db)
                            and db.execute(
                                "UPDATE bot_deliveries SET phase=? WHERE session=? AND remote=? AND state='running'",
                                (value, sid, remote),
                            ).rowcount
                        )

                turn = await contacts.guest_turn(
                    row, "dm:" + remote, text, "好友", progress=phase
                )
                if turn is None:
                    return "skipped", {}
            else:
                delegate = contacts.delegated(text)
                if delegate and cfg["worker"] == "disabled":
                    await send("这个账号的电脑委派还没开，可以在小家渠道管理里设置。")
                    return "skipped", {}
                if delegate:
                    trace.notify = notify
                turn = await runtime.run_turn(
                    row["chat"],
                    text,
                    self.kind,
                    files,
                    allow_media=bool(cfg["media"]),
                    action_active=valid if cfg["actions"] else None,
                    worker_mode=cfg["worker"] if delegate else "disabled",
                )
        except Exception as exc:  # noqa: BLE001 - isolate transport failures without logging credentials
            log.warning("%s generation interrupted (%s)", self.kind, type(exc).__name__)
            await send("这次处理没完成。如果涉及外部操作，请先核对结果，避免重复。")
            return "failed", {}
        finally:
            trace.notify = None
            turn_metrics.current.reset(token)
        usage = getattr(turn, "usage", None) or {}
        with database() as db:
            db.execute(
                "UPDATE bot_deliveries SET state='sending' WHERE session=? AND remote=?",
                (sid, remote),
            )
        confirmed = 0
        only_sticker = getattr(turn, "sticker", None) and turn.message["content"] == "[表情]"
        for i, part in enumerate(() if only_sticker else parts(turn.message, self.adapter.limit)):
            await send(part)
            trace.stamp("first_ack")
            if guest:
                contacts.remember(sid, f"reply:{remote}:{i}", "Casper", part)
            else:
                confirmed = turn.message["content"].index(part, confirmed) + len(part)
                with database() as db:
                    db.execute(
                        "UPDATE delivery_progress SET confirmed_chars=? WHERE message_id=?",
                        (confirmed, turn.message["id"]),
                    )
        if not guest:
            if cfg["media"]:
                for item in turn.message.get("attachments", []):
                    await self.send(peer, "", False, valid, attachment=item)
            with database() as db:
                db.execute(
                    "DELETE FROM delivery_progress WHERE message_id=?",
                    (turn.message["id"],),
                )
        trace.stamp("sent")
        with database() as db:
            db.execute(
                "UPDATE bot_deliveries SET metrics=?,phase=NULL WHERE session=? AND remote=?",
                (json.dumps(trace.data), sid, remote),
            )
        return "sent", usage
