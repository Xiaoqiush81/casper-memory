"""One delivery queue per conversation. Never replay an uncertain external write."""

import asyncio
import json
import logging
import secrets
import time
from dataclasses import asdict
from datetime import datetime

import aiohttp

from ..db import database
from ..services import channel_tasks, contacts, guest_chat, runtime, turn_metrics
from ..services.channel_delivery import deliver_reply
from ..services.channels import DELIVERY
from ..services.context_budget import InputTooLong
from .transport import Incoming, guest_content, guest_media_type, store_media

log = logging.getLogger(__name__)


def idle_anchor(db, row, claimed=""):
    rules = contacts.policy(row)
    last = contacts.last_owner_reply(db, row["chat"])
    now = datetime.now()
    if not contacts.idle_ready(rules, last, now):
        return
    if db.execute(
        """SELECT 1 FROM bot_deliveries WHERE session=? AND remote<>? AND
        (state IN ('queued','running','sending') OR arrived>?)""",
        (row["id"], "idle:" + claimed, now.timestamp() - rules.idle * 60),
    ).fetchone():
        return
    count = db.execute(
        """SELECT count(*) FROM bot_deliveries WHERE session=? AND remote LIKE 'idle:%'
        AND remote<>? AND arrived>=?""",
        (row["id"], "idle:" + claimed, now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()),
    ).fetchone()[0]
    if count < rules.daily:
        return last[0]


class BindingChanged(ValueError):
    """The current job can no longer send to its original destination."""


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
        if not self.ticket or event.group or event.media or event.sender != event.peer:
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
            scene="friend",
            peer=event.peer,
            alias="主号",
            enabled=True,
            daily=3,
            start=0,
            end=24,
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
            query = channel_tasks.is_query(row["scene"], event.text, event.media)
            if not owner and not query:
                daily = contacts.policy(row).daily
                if daily and contacts.daily_count(db, sid) >= daily:
                    return
            payload = {
                "revision": config["revision"],
                "event": None if paired else asdict(event),
            }
            if not db.execute(
                "INSERT OR IGNORE INTO bot_deliveries(session,remote,payload,state) VALUES(?,?,?,?)",
                (sid, event.remote, None if query else json.dumps(payload), "query" if query else "queued"),
            ).rowcount:
                return
            if query:
                rules = contacts.policy(row)
                answer = contacts.task_result(db, sid, None if owner else rules)
        if not query:
            return self.wake(sid)

        def valid(db):
            latest = contacts.settings(db, self.account, "friend", event.peer)
            return (latest and latest["id"] == sid and rules.same_access(contacts.policy(latest))
                    and db.execute("""SELECT 1 FROM bot_links WHERE account=? AND enabled
                        AND revision=? AND owner_session IS NOT NULL""",
                        (self.account, config["revision"])).fetchone())

        try:
            await self.send(event.peer, answer[:self.adapter.limit], False, valid)
        except Exception as exc:  # noqa: BLE001 - keep listening if a status reply fails
            log.warning("Task status unavailable (%s)", type(exc).__name__)

    def schedule(self):
        if not self.online:
            return
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            cfg = db.execute(
                "SELECT * FROM bot_links WHERE account=?", (self.account,)
            ).fetchone()
            sid = cfg["owner_session"]
            if not cfg["enabled"] or not sid:
                return
            row = db.execute(
                """SELECT s.*,p.options FROM channel_sessions s JOIN channel_policy p
                ON p.session=s.id WHERE s.id=? AND s.enabled AND json_extract(p.options,'$.proactive')""",
                (sid,),
            ).fetchone()
            if not row:
                return
            anchor = idle_anchor(db, row)
            if not anchor:
                return
            payload = json.dumps(
                {"revision": cfg["revision"], "event": None, "anchor": anchor}
            )
            if not db.execute(
                "INSERT OR IGNORE INTO bot_deliveries(session,remote,payload) VALUES(?,?,?)",
                (sid, "idle:" + anchor, payload),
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
                trace = turn_metrics.Metrics(max(0, round((time.time() - job["arrived"]) * 1000)))
                state = "unknown"
                try:
                    state = await self.deliver(job, trace)
                except BindingChanged:
                    state = "expired"
                except asyncio.CancelledError:
                    trace.data["error"] = "CancelledError"
                    raise
                except Exception as exc:  # noqa: BLE001 - never replay a possibly delivered write
                    if isinstance(exc, aiohttp.ClientConnectorError):
                        state = "failed"
                    trace.data["error"] = type(exc).__name__
                    log.warning("%s delivery interrupted (%s)", self.kind, type(exc).__name__)
                finally:
                    if state == "sent":
                        trace.data.pop("phase", None)
                    with database() as db:
                        updated = db.execute(
                            """UPDATE bot_deliveries SET state=?,elapsed=?,metrics=?,
                                   phase=CASE WHEN ?='sent' THEN NULL ELSE phase END
                               WHERE session=? AND remote=? AND state IN ('running','sending')""",
                            (state, round((time.monotonic() - trace.start) * 1000), json.dumps(trace.data),
                             state, sid, job["remote"]),
                        )
                        if updated.rowcount and state == "sent" and trace.data.get("reply_id"):
                            db.execute("DELETE FROM delivery_progress WHERE message_id=?", (trace.data["reply_id"],))
        finally:
            self.queues.pop(sid, None)

    async def send(self, peer, text, group, valid, *, attachment=None):
        # Only retry while opening a connection. A lost response may already be delivered.
        for attempt in range(3):
            with database() as db:
                if not self.online or not valid(db):
                    raise BindingChanged("Binding changed")
            try:
                if attachment:
                    if group:
                        raise ValueError("附件仅限私聊")
                    ack = await self.adapter.upload(peer, attachment)
                else:
                    ack = await self.adapter.send(peer, text, group)
                if type(ack) is not int or ack <= 0:
                    raise ValueError("Missing message receipt")
                return ack
            except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
                raise
            except aiohttp.ClientConnectorError:
                if attempt == 2:
                    raise
                await asyncio.sleep(0.5 * 2**attempt)

    async def deliver(self, job, trace):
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
                JOIN bot_deliveries d ON d.session=s.id AND d.remote=?
                WHERE account=? AND s.id=? AND s.enabled AND b.enabled AND b.revision=?
                AND d.state IN ('running','sending') AND b.owner_session IS NOT NULL AND (s.scene='group' OR b.owner_session=s.id
                OR EXISTS (SELECT 1 FROM person_accounts WHERE session=s.id))""",
                    (remote, self.account, sid, payload["revision"]),
                ).fetchone()
            )

        async def send(text):
            return await self.send(peer, text, group, valid)

        with database() as db:
            if not valid(db) or time.time() - job["arrived"] > 900:
                return "expired"
            row = contacts.settings(db, self.account, job["scene"], peer)
            anchor = payload.get("anchor")
            if anchor and (
                guest
                or remote != "idle:" + anchor
                or idle_anchor(db, row, anchor) != anchor
            ):
                return "expired"
        event = Incoming.restore(payload["event"]) if payload["event"] else None
        if not event and not anchor:
            await send("绑定好啦。这里可以直接跟爸爸聊天了。")
            return "sent"
        files, images, excerpts = [], [], []
        if event and event.media:
            if not guest and not cfg["media"]:
                await send("这里暂时只接收文字。")
                return "skipped"
            if len(event.media) > DELIVERY[self.kind].max_files:
                await send(f'这组附件超过 {DELIVERY[self.kind].max_files} 个，请分批发给我。')
                return "skipped"
            if guest:
                access = contacts.policy(row)
                try:
                    image_flags = [guest_media_type(item, access) for item in event.media]
                except PermissionError as exc:
                    await send(str(exc))
                    return "skipped"
                except ValueError:
                    await send("请发图片、语音或文本附件，每个最大 16 MB。")
                    return "skipped"
            try:
                for i, item in enumerate(event.media):
                    with database() as db:
                        if not valid(db):
                            return "skipped"
                    if guest:
                        stream = await self.adapter.download(item)
                        from pathlib import Path

                        from ..services.attachments import AUDIO
                        if Path(item.name).suffix.lower() in AUDIO:
                            from ..plugins.voice import transcribe
                            excerpts.append("[语音转写] " + await transcribe(stream.read(), item.name))
                            continue
                        value = await asyncio.to_thread(guest_content, stream, image_flags[i])
                        (images if image_flags[i] else excerpts).append(value)
                    else:
                        files.append(await store_media(self.adapter, item))
            except (
                aiohttp.ClientError,
                TimeoutError,
                ValueError,
                OSError,
                RuntimeError,
                KeyError,
                TypeError,
            ):
                await send("这组附件没读全，暂时没交给模型。请检查附件格式、语音转写设置和大小，每个最大 16 MB。")
                return "failed"
        text = (event.text.strip() or "请看看这些附件。") if event else ""
        guest_files = {"images": images, "excerpts": excerpts} if images or excerpts else {}

        def record_phase(value):
            with database() as db:
                return (
                    valid(db)
                    and db.execute(
                        "UPDATE bot_deliveries SET phase=? WHERE session=? AND remote=? AND state='running'",
                        (value, sid, remote),
                    ).rowcount
                )

        notify = channel_tasks.progress_reporter(trace, record_phase, valid, send if cfg["progress"] else None)

        from ..services.typing_status import Indicator

        async def typing(recording):
            with database() as db:
                if not self.online or not valid(db):
                    return
            await self.adapter.typing(peer, group, recording)

        indicator = None
        if not anchor and hasattr(self.adapter, "typing"):
            indicator = Indicator(typing, self.adapter.typing_interval)
        token = turn_metrics.current.set(trace)
        try:
            if anchor:
                from ..plugins.proactive import channel_check_in, save_check_in

                with runtime.writing_chat(row["chat"]):
                    turn = await channel_check_in(
                        row["chat"], allow_media=bool(cfg["media"])
                    )
                    with database() as db:
                        if (
                            not turn
                            or not valid(db)
                            or idle_anchor(db, row, anchor) != anchor
                        ):
                            return "skipped"
                    turn.message = save_check_in(row["chat"], turn)
            elif group:
                key = f"group:{peer}:{event.sender}:{remote}"
                turn = await guest_chat.guest_turn(
                    row, key, text, "群成员 " + event.sender, **guest_files
                )
            elif guest:
                turn = await guest_chat.guest_turn(
                    row, "dm:" + remote, text, "好友", progress=record_phase, notify=notify, **guest_files
                )
            else:
                delegate = channel_tasks.delegated(text)
                if delegate and cfg["worker"] == "disabled":
                    await send("这个账号的电脑委派还没开，可以在小家渠道管理里设置。")
                    return "skipped"
                if delegate:
                    trace.data["delegation"] = True
                    if not record_phase("preparing"):
                        return "expired"
                    trace.notify = notify
                turn = await runtime.run_turn(
                    row["chat"],
                    text,
                    self.kind,
                    files,
                    allow_media=bool(cfg["media"]),
                    **({"reference": event.quote} if event.quote else {}),
                    action_active=valid if delegate or cfg["actions"] else None,
                    worker_mode=cfg["worker"] if delegate else "disabled",
                    worker_dirs=json.loads(cfg["write_dirs"]) if delegate else (),
                )
            if turn is None:
                return "skipped"
        except Exception as exc:  # noqa: BLE001 - isolate transport failures without logging credentials
            trace.data["error"] = type(exc).__name__
            trace.stamp("error")
            log.warning("%s generation interrupted (%s)", self.kind, type(exc).__name__)
            with database() as db:
                if not valid(db):
                    return "expired"
            if not anchor:
                await send("这条消息太长了，还没执行。请拆成几条再发。" if isinstance(exc, InputTooLong)
                           else "这次处理没完成。如果涉及外部操作，请先核对结果，避免重复。")
            return "failed"
        finally:
            if indicator:
                indicator.stop()
            trace.notify = None
            turn_metrics.current.reset(token)
        files = turn.message.get("attachments", []) if not group and (guest or cfg["media"]) else []
        if not guest:
            trace.data["reply_id"] = turn.message["id"]
        usage = getattr(turn, "usage", None) or {}
        with database() as db:
            if not valid(db) or not db.execute(
                """UPDATE bot_deliveries SET state='sending',metrics=?,cached=?,tokens=?
                   WHERE session=? AND remote=? AND state='running'""",
                (json.dumps(trace.data), usage.get("cached_input_tokens"), usage.get("input_tokens"), sid, remote),
            ).rowcount:
                return "expired"

        def remember(i, end, part):
            contacts.remember(sid, f"reply:{remote}:{i}", "Casper", part)

        def can_upload(db):
            if not valid(db):
                return False
            if not guest:
                return True
            row = contacts.settings(db, self.account, "friend", peer)
            return row and row["id"] == sid and contacts.policy(row).returns_files

        async def upload(item):
            return await self.send(peer, "", False, can_upload, attachment=item)

        await deliver_reply(turn, trace, send, files, upload, limit=self.adapter.limit,
                            remember=remember if guest else None)
        trace.stamp("sent")
        return "sent"
