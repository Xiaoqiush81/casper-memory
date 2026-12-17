import asyncio
import json
from types import SimpleNamespace

import pytest

from app.bots import routes
from app.bots.link import Link
from app.bots.transport import Incoming, telegram_message
from app.db import database, initialize
from app.services import contacts, guest_chat, runtime, turn_metrics
from app.services.channel_delivery import parts


class Fake:
    limit = 4096

    def __init__(self):
        self.sent = []

    async def send(self, peer, text, group=False):
        self.sent.append((peer, text, group))
        return len(self.sent)


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "p.json"))
    initialize()
    link = Link("telegram", "55555", Fake())
    link.ready("55555", "test")
    monkeypatch.setattr(routes, "links", {"telegram": link})
    return link


async def drain(link):
    await asyncio.gather(*link.queues.values())


async def pair(link):
    code = link.issue()
    await link.receive(Incoming("12345", "12345", "1", code), 2)
    await drain(link)
    assert link.config()["owner_session"]
    return code


@pytest.mark.parametrize("kind", ["telegram", "discord"])
@pytest.mark.parametrize("failure", ["missing", "cancel", "revoked"])
def test_interrupted_reply_keeps_confirmed_prefix(bot, monkeypatch, kind, failure):
    from app.services import channel_log
    from app.services.conversation_history import recent_history, save_reply

    link = Link(kind, "66666", Fake())
    link.ready("66666", "test")
    monkeypatch.setattr(channel_log.bots, "configured_bots", lambda: {kind: "66666"})
    attempts = []

    async def generate(chat, *args, **kwargs):
        message = save_reply(chat, "好🐷\n\n好🐷", {}, [], pending_delivery=True)
        return SimpleNamespace(message={**message, "breaks": [3]},
                               usage={"input_tokens": 42, "cached_input_tokens": 21})

    async def send(peer, text, group):
        attempts.append(text)
        if len(attempts) == 1:
            if failure == "revoked":
                with database() as db:
                    db.execute("UPDATE bot_links SET revision=revision+1")
            return 11
        if failure == "cancel":
            raise asyncio.CancelledError
        return 0

    async def check():
        await pair(link)
        link.adapter.send = send
        event = Incoming("12345", "12345", "2", "在吗")
        await link.receive(event)
        await asyncio.gather(*link.queues.values(), return_exceptions=True)
        await link.receive(event)
        await drain(link)
        with database() as db:
            row = db.execute("""SELECT d.*,s.chat FROM bot_deliveries d JOIN channel_sessions s
                                ON d.session=s.id WHERE remote='2'""").fetchone()
        assert row["state"] == ("expired" if failure == "revoked" else "unknown")
        assert (row["tokens"], row["cached"]) == (42, 21)
        assert recent_history(row["chat"])[-1]["content"] == "好🐷"
        assert attempts == ["好🐷"] * (1 if failure == "revoked" else 2)
        latest = channel_log.read_logs("", source=kind)["items"][0]
        assert latest["parts"] == 1 and "first_ack" in latest["ms"]

    monkeypatch.setattr(runtime, "run_turn", generate)
    asyncio.run(check())


def test_generation_failure_keeps_delegation_metrics(bot, monkeypatch):
    async def fail(*args, **kwargs):
        turn_metrics.stamp("prepared")
        raise RuntimeError("private error text")

    async def check():
        await pair(bot)
        with database() as db:
            db.execute("UPDATE bot_links SET worker='read-only'")
        await bot.receive(Incoming("12345", "12345", "2", "/委派 任务"))
        await drain(bot)
        with database() as db:
            row = db.execute("SELECT state,metrics FROM bot_deliveries WHERE remote='2'").fetchone()
        assert row["state"] == "failed"
        data = json.loads(row["metrics"])
        assert data["delegation"] and "prepared" in data["ms"]
        assert data["error"] == "RuntimeError" and "private" not in row["metrics"]

    monkeypatch.setattr(runtime, "run_turn", fail)
    asyncio.run(check())


@pytest.mark.parametrize("kind", ["telegram", "discord"])
def test_cancel_during_wait_stays_terminal_and_quiet(bot, monkeypatch, kind):
    from app import channel_jobs
    from app.services import channel_log

    link = Link(kind, "66666", Fake())
    link.ready("66666", "test")
    monkeypatch.setattr(channel_log.bots, "configured_bots", lambda: {kind: link.bot_id})
    events = []

    async def work(*args, **kwargs):
        trace = turn_metrics.current.get()
        await trace.progress("waiting")
        job, = channel_jobs.jobs()
        events.append((job["phase"], job["can_cancel"]))
        channel_jobs.cancel(job["key"])
        await trace.progress("running")
        events.append("started")

    async def check():
        await pair(link)
        link.adapter.sent.clear()
        with database() as db:
            db.execute("UPDATE bot_links SET worker='read-only',progress=0")
        await link.receive(Incoming("12345", "12345", "2", "/委派 测试"))
        await drain(link)
        assert events == [("waiting", True)]
        assert not link.adapter.sent and not channel_jobs.jobs()
        assert len(channel_log.read_logs("", state="cancelled")["items"]) == 1

    monkeypatch.setattr(runtime, "run_turn", work)
    asyncio.run(check())


def test_job_panel_without_qq_uses_same_command_and_cancellation_as_worker(bot, monkeypatch):
    from app import channel_jobs

    from app.services import channel_log

    monkeypatch.setattr(channel_jobs, "HAS_QQ", False)
    monkeypatch.setattr(channel_log.bots, "configured_bots", lambda: {"telegram": bot.bot_id})

    async def check():
        await pair(bot)
        monkeypatch.setattr(bot, "wake", lambda sid: None)
        for remote, text in (("a", "/委派其他"), ("b", "  /委派  检查")):
            await bot.receive(Incoming("12345", "12345", remote, text))
        job, = channel_jobs.jobs()
        assert job["phase"] == "queued" and job["can_cancel"] and "检查" not in str(job)
        channel_jobs.cancel(job["key"])
        assert not channel_jobs.jobs()
        with database() as db:
            rows = dict(db.execute("SELECT remote,state FROM bot_deliveries"))
            assert rows["a"] == "queued" and rows["b"] == "cancelled"
            assert "已取消等待" in contacts.task_result(db, bot.config()["owner_session"], None)
        assert len(channel_log.read_logs("", state="cancelled")["items"]) == 1
        assert (await routes.status())[0]["ownerLatest"] == "cancelled"

    asyncio.run(check())


def test_binding_and_dedupe(bot, monkeypatch):
    turns = []

    async def run(chat, text, channel, files, **kwargs):
        turns.append((chat, text, channel, kwargs))
        return SimpleNamespace(
            message={"content": "一\n\n二", "breaks": [1], "id": "fake"},
            usage={"input_tokens": 51, "cached_input_tokens": 10},
        )

    monkeypatch.setattr(runtime, "run_turn", run)

    async def check():
        await bot.receive(Incoming("12345", "12345", "0", "旧消息"), 1)
        await bot.receive(Incoming("-88", "12345", "0", bot.issue(), True))
        assert not bot.config()["owner_session"]
        code = await pair(bot)
        await bot.receive(Incoming("33333", "33333", "2", code))
        await bot.receive(Incoming("12345", "33333", "3", "冒充"))
        for _ in range(2):
            await bot.receive(Incoming("12345", "12345", "4", "早呀"), 5)
        await drain(bot)
        assert len(turns) == 1
        assert turns[0][3]["action_active"] is None
        assert [s[1] for s in bot.adapter.sent[1:]] == ["一", "二"]
        assert (await routes.status())[0]["latest"]["cached"] == 10
        assert code not in json.dumps(await routes.status())
        with database() as db:
            assert not db.execute(
                "SELECT * FROM web_conversations WHERE id=?", (turns[0][0],)
            ).fetchone()
            assert not db.execute(
                "SELECT 1 FROM bot_deliveries WHERE payload IS NOT NULL"
            ).fetchone()
        await routes.unlink("telegram")
        await bot.receive(Incoming("12345", "12345", "5", "失效"))
        assert not bot.queues
        assert bot.config()["cursor"] == 5

    asyncio.run(check())


@pytest.mark.parametrize("kind", ["telegram", "discord"])
def test_from_empty_binding_to_visible_handoff(bot, monkeypatch, kind):
    from app.services.continuity import exchange, selection
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    async def generate(*args, **kwargs):
        return SupervisedReply(ProviderReply("收到了", "demo", "test"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    monkeypatch.setattr("app.bots.configured_bots", lambda: {kind: "55555"})
    monkeypatch.setenv("CASPER_CROSS_WINDOW_RECALL", "1")
    link = Link(kind, "55555", Fake())
    link.ready("55555", "test")
    monkeypatch.setattr(routes, "links", {kind: link})
    home = create_conversation()["id"]

    async def check():
        await pair(link)
        [empty] = selection(home)["options"]
        assert empty["platform"] == kind and empty["anchor"] is None
        await link.receive(Incoming("12345", "12345", "2", "暗号是芒果"))
        await drain(link)
        [ready] = selection(home)["options"]
        assert ready["anchor"]
        selection(home, ready["anchor"])
        assert [r["content"] for r in exchange(home)] == ["收到了", "暗号是芒果"]
        status = (await routes.status())[0]
        assert status["latest"]["audience"] == "owner" and status["ownerLatest"] == "sent"
        await routes.unlink(kind)
        assert not exchange(home) and not selection(home)["options"]

    asyncio.run(check())


def test_room_uses_guest_only(bot, monkeypatch):
    async def guest(row, mid, text, speaker):
        contacts.remember(row["id"], mid, speaker, text)
        return SimpleNamespace(message={"content": "公开回复", "breaks": []})

    monkeypatch.setattr(guest_chat, "guest_turn", guest)

    async def check():
        await pair(bot)
        await routes.group(
            "telegram", routes.Room(peer="-888", alias="群", enabled=True, daily=1)
        )
        assert (await routes.status())[0]["groups"][0]["alias"] == "群"
        for i in range(2):
            await bot.receive(Incoming("-888", "12345", str(i), "测试群", True))
        await drain(bot)
        assert bot.adapter.sent[1:] == [("-888", "公开回复", True)]
        with database() as db:
            assert db.execute("select count(*) from channel_history").fetchone()[0] == 2
        status = (await routes.status())[0]
        assert status["latest"]["audience"] == "group" and status["ownerLatest"] == "sent"
        room = status["groups"][0]
        routes.remove_group("telegram", room["id"])
        assert not (await routes.status())[0]["groups"]
        other = Link("discord", "55555", Fake())
        other.ready("55555", "other")
        await other.receive(Incoming("12345", "12345", "1", "same id"))
        assert not other.queues and not other.config()["owner_session"]

    asyncio.run(check())


@pytest.mark.parametrize("kind,peer", [("telegram", "-888"), ("discord", "888")])
def test_room_skip_never_enters_publish(bot, monkeypatch, kind, peer):
    from app.services.codex_runner import CodexResult, CodexRunner

    link = Link(kind, "55555", Fake())
    routes.links[kind] = link
    link.ready("55555", "demo")

    def run(self, prompt, **options):
        assert "[[SKIP]]" in prompt and options["sandbox"] == "read-only"
        return CodexResult("[[SKIP]]")

    async def check():
        await pair(link)
        await routes.group(kind, routes.Room(peer=peer, alias="测试", enabled=True))
        with database() as db:
            sid = contacts.settings(db, link.account, "group", peer)["id"]
            db.execute("UPDATE channel_policy SET options=json_set(options,'$.trigger','selective') WHERE session=?", (sid,))
        await link.receive(Incoming(peer, "12345", "2", "大家晚安", True))
        await drain(link)
        assert not link.adapter.sent[1:]
        with database() as db:
            assert db.execute("SELECT state FROM bot_deliveries WHERE session=?", (sid,)).fetchone()[0] == "skipped"

    monkeypatch.setattr(CodexRunner, "run", run)
    asyncio.run(check())


def test_task_permissions(bot, monkeypatch):
    async def run(chat, text, channel, files, **kwargs):
        assert kwargs["worker_mode"] == "read-only"
        with database() as db:
            assert kwargs["action_active"](db)
        await turn_metrics.current.get().progress("running")
        return SimpleNamespace(message={"content": "完成", "id": "fake", "breaks": []})

    monkeypatch.setattr(runtime, "run_turn", run)

    async def check():
        await pair(bot)
        await bot.receive(Incoming("12345", "12345", "2", "/委派 检查"))
        await drain(bot)
        assert "还没开" in bot.adapter.sent[-1][1]
        with database() as db:
            db.execute("update bot_links set worker='read-only',actions=1")
        await bot.receive(Incoming("12345", "12345", "3", "/委派 检查"))
        await drain(bot)
        assert (
            "开始处理" in bot.adapter.sent[-2][1] and bot.adapter.sent[-1][1] == "完成"
        )

    asyncio.run(check())


@pytest.mark.parametrize("kind", ["telegram", "discord"])
def test_owner_progress_and_opt_in_directories(bot, monkeypatch, tmp_path, kind):
    from fastapi import HTTPException

    from app.services.codex_worker import owner_write_dirs

    link = Link(kind, "55555", Fake())
    link.ready("55555", "test")
    monkeypatch.setattr(routes, "links", {kind: link})
    monkeypatch.setattr("app.bots.configured_bots", lambda: {kind: "55555"})
    monkeypatch.setenv("CASPER_QQ_CODEX_WRITE_DIRS", str(tmp_path))
    monkeypatch.setattr(link, "start", lambda: None)

    async def run(chat, text, channel, files, **kwargs):
        assert text == "/委派 测试"
        assert owner_write_dirs(channel, kwargs["worker_mode"], kwargs["worker_dirs"]) == (tmp_path.resolve(),)
        with database() as db:
            assert kwargs["action_active"](db)
        await turn_metrics.current.get().progress("running")
        await link.receive(Incoming("12345", "12345", "3", "/任务"))
        assert "正在执行" in link.adapter.sent[-1][1]
        return SimpleNamespace(message={"content": "完成", "id": "fake", "breaks": []})

    monkeypatch.setattr(runtime, "run_turn", run)

    async def check():
        await pair(link)
        data = (await routes.status())[0]["preferences"]
        assert not data["write_dirs"]
        data.update(worker="workspace-write", actions=False, progress=False)
        with pytest.raises(HTTPException):
            await routes.save(kind, routes.Options(**dict(data, write_dirs=[str(tmp_path.parent)])))
        data["write_dirs"] = [str(tmp_path.resolve())]
        await routes.save(kind, routes.Options(**data))
        assert (await routes.status())[0]["preferences"]["write_dirs"] == data["write_dirs"]
        assert not owner_write_dirs(kind, "read-only", data["write_dirs"])
        await link.receive(Incoming("12345", "12345", "2", "/委派 测试"))
        await drain(link)
        assert link.adapter.sent[-1][1] == "完成"
        await link.receive(Incoming("12345", "12345", "4", "/任务"))
        assert "回复已发出" in link.adapter.sent[-1][1]
        await routes.unlink(kind)
        assert not (await routes.status())[0]["preferences"]["write_dirs"]

    asyncio.run(check())


def test_revoked_while_reporting_does_not_launch_worker(bot, monkeypatch, tmp_path):
    from dataclasses import replace

    from app.services.codex_runner import CodexResult, CodexRunner

    monkeypatch.setenv("CASPER_QQ_CODEX_TRANSPORT", "exec")
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path))
    monkeypatch.setenv("CASPER_QQ_CODEX_WRITE_DIRS", str(tmp_path))
    cfg = replace(runtime.active_chat_settings(), provider="codex-cli")
    monkeypatch.setattr(runtime, "active_chat_settings", lambda: cfg)
    calls = []

    def run(self, prompt, **options):
        calls.append(options["sandbox"])
        return CodexResult('{"action":"delegate","task":"检查项目"}')

    monkeypatch.setattr(CodexRunner, "run", run)

    async def check():
        await pair(bot)
        with database() as db:
            db.execute("UPDATE bot_links SET worker='workspace-write',progress=1,actions=0")
        send = bot.adapter.send

        async def revoke(peer, text, group=False):
            if "开始处理" in text:
                with database() as db:
                    db.execute("UPDATE bot_links SET revision=revision+1,worker='disabled'")
            return await send(peer, text, group)

        bot.adapter.send = revoke
        await bot.receive(Incoming("12345", "12345", "2", "/委派 检查项目"))
        await drain(bot)
        assert len(calls) == 1 and "workspace-write" not in calls
        assert (await routes.status())[0]["ownerLatest"] == "expired"
        await bot.receive(Incoming("12345", "12345", "3", "/任务"))
        assert "权限已变更" in bot.adapter.sent[-1][1]

    asyncio.run(check())


def test_protocol():
    event = {
        "message_id": 2,
        "chat": {"type": "supergroup", "id": -11},
        "from": {"id": 11},
        "text": "未提及",
    }
    assert not telegram_message(event, "Casper")
    event["text"] = "/ask@Casper 你好"
    assert telegram_message(event, "Casper").text == "你好"
    event["forward_origin"] = {"type": "user"}
    assert not telegram_message(event, "Casper")
    assert list(parts({"content": "a😀b\n\n好", "breaks": [4]}, 3)) == [
        "a😀",
        "b",
        "好",
    ]


def test_outbound_only_bound_owner(bot, monkeypatch):
    from app.plugins import actions

    monkeypatch.setenv("CASPER_QQ_ENABLED", "0")
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "bots,account")

    async def check():
        await pair(bot)
        with database() as db:
            db.execute("update bot_links set actions=1")
        menu = actions.offers("发到我的TG：晚安", [], lambda db: True)
        assert list(menu) == ["telegram.send"]
        call = menu["telegram.send"].execute
        await call("one", {"text":"晚安"})
        await call("one", {"text":"晚安"})
        assert bot.adapter.sent[1:] == [("12345", "晚安", False)]
        await routes.unlink("telegram")
        assert "变化" in await call("two", {"text":"晚安"})
        assert len(bot.adapter.sent) == 2

    asyncio.run(check())


def test_forward_stops_if_owner_session_disabled_before_attachment(bot, monkeypatch):
    from app.plugins import actions

    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "bots")

    async def check():
        await pair(bot)
        with database() as db:
            db.execute("UPDATE bot_links SET actions=1, media=1")
        sent = bot.adapter.send

        async def disable_after_text(*args):
            ack = await sent(*args)
            with database() as db:
                db.execute("UPDATE channel_sessions SET enabled=0")
            return ack

        monkeypatch.setattr(bot.adapter, "send", disable_after_text)
        menu = actions.offers("转发", [], lambda db: True, files=[{"id": "test"}])
        receipt = await menu["telegram.send"].execute("one", {"text": "测试", "attach": True})
        assert "已发到绑定" in receipt and "后续已停止" in receipt
        assert bot.adapter.sent[1:] == [("12345", "测试", False)]

    asyncio.run(check())


def test_send_retries_only_before_connection_and_rechecks_access(bot, monkeypatch):
    import aiohttp

    async def check():
        attempts = []

        async def send(peer, text, group):
            attempts.append(text)
            if text == "unknown":
                raise aiohttp.ServerDisconnectedError()
            if attempts.count(text) == 1:
                raise aiohttp.ClientConnectorError(None, OSError(10054, "reset"))
            return 42

        monkeypatch.setattr(bot.adapter, "send", send)
        assert await bot.send("12345", "connect", False, lambda db: True) == 42
        with pytest.raises(aiohttp.ServerDisconnectedError):
            await bot.send("12345", "unknown", False, lambda db: True)
        with pytest.raises(ValueError, match="Binding changed"):
            await bot.send(
                "12345", "revoked", False, lambda db: "revoked" not in attempts
            )
        assert attempts == ["connect", "connect", "unknown", "revoked"]

    asyncio.run(check())


def test_file_delivery(bot, monkeypatch):
    from zipfile import ZipFile

    from app.services.attachments import attachment_path
    from app.services.exports import collect
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    async def generate(settings, history, system, **kwargs):
        assert "END_FILE" in system
        return SupervisedReply(
            ProviderReply(
                "整理好了\nFILE: 小猪.md\n咪咪\nEND_FILE\nFILE: 说明.docx\nA & B\nEND_FILE",
                "demo",
                "demo",
            )
        )

    uploads = []

    async def upload(peer, item):
        assert peer == "12345"
        uploads.append(attachment_path(item["id"]))
        return len(uploads)

    async def check():
        await pair(bot)
        await bot.receive(Incoming("12345", "12345", "2", "生成文件"))
        await drain(bot)
        assert uploads[0].read_text(encoding="utf8").strip() == "咪咪"
        assert b"A &amp; B" in ZipFile(uploads[1]).read("word/document.xml")
        assert bot.adapter.sent[-1][1] == "整理好了"

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    bot.adapter.upload = upload
    asyncio.run(check())
    for text in [
        "FILE: ../x.txt\na\nEND_FILE",
        "FILE: x.txt\nbad",
        'FILE: a.zip\n{"../a":"x"}\nEND_FILE',
    ]:
        assert not collect(text)[1]


@pytest.mark.parametrize("kind", ["telegram", "discord"])
def test_guest_attachment_permissions(bot, monkeypatch, kind):
    import io

    from app import people
    from app.bots.transport import Media
    from app.services.codex_runner import CodexResult, CodexRunner

    link = Link(kind, "55555", Fake())
    link.ready("55555", "test")
    monkeypatch.setattr(routes, "links", {kind: link})
    downloaded, prompts = [], []
    image = b"\x89PNG\r\n\x1a\n"

    async def download(item):
        downloaded.append(item.file)
        return io.BytesIO(image if item.file == "photo" else "/委派 附件秘密".encode())

    def run(self, prompt, **options):
        assert options["images"] == [image]
        assert not options["collaboration"]
        prompts.append(prompt)
        return CodexResult("已读")

    link.adapter.download = download
    monkeypatch.setattr(CodexRunner, "run", run)

    async def check():
        await pair(link)
        media = (Media("photo", "pic.png", 8), Media("text", "note.md", 20))
        config = people.Person(alias="模拟好友", enabled=True, accounts={kind: "22222"})
        config.id = people.save(config)["id"]
        await link.receive(Incoming("22222", "22222", "2", "看看", media=media))
        await drain(link)
        assert not downloaded and "没开启" in link.adapter.sent[-1][1]
        config.attachments[kind] = people.AttachmentAccess(media=True, files=True)
        people.save(config)
        assert people.people()["people"][0]["attachments"][kind]["files"]
        await link.receive(Incoming("22222", "22222", "3", "看看", media=media))
        await drain(link)
        assert downloaded == ["photo", "text"]
        assert "附件秘密" in prompts[0]
        with database() as db:
            assert not db.execute("SELECT 1 FROM attachments").fetchone()
            assert not db.execute("SELECT 1 FROM channel_history WHERE body LIKE '%附件秘密%'").fetchone()
        room = "-888" if kind == "telegram" else "888"
        await routes.group(kind, routes.Room(peer=room, alias="测试群", enabled=True, media=True))
        await link.receive(Incoming(room, "22222", "4", "看看", True, media))
        await drain(link)
        assert len(downloaded) == 2 and "读取文本附件" in link.adapter.sent[-1][1]
        await routes.group(kind, routes.Room(peer=room, alias="测试群", enabled=True, media=True, files=True))
        await link.receive(Incoming(room, "22222", "5", "看看", True, media))
        await drain(link)
        assert len(prompts) == 2 and link.adapter.sent[-1] == (room, "已读", True)

    asyncio.run(check())


def test_role_is_shared_across_three_private_accounts(bot, monkeypatch, tmp_path):
    from app import channel_routes, people, qq

    monkeypatch.setattr(qq, "owner", lambda: qq.Binding("10001", "10002", "owner"))
    root = tmp_path / "copies"
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "owner"))
    (root / "el" / ".git").mkdir(parents=True)
    (root / "team@el" / ".git").mkdir(parents=True)
    other = Link("discord", "77777", Fake())
    routes.links["discord"] = other
    other.ready("77777", "demo")

    async def bind():
        await pair(bot)
        await pair(other)

    asyncio.run(bind())
    accounts = {"qq":"10003", "telegram":"22222", "discord":"33333"}
    config = people.Person(alias="模拟", accounts=accounts, enabled=True, trusted=True,
                           workspace="team@el", extra_workspaces=["el"])
    person = people.save(config)["id"]
    with database() as db:
        row = contacts.settings(db, "10001", "friend", "10003")
    assert next(c for c in channel_routes.snapshot()["contacts"] if c["id"] == row["id"])["linked"]
    channel_routes.edit_contact(row["id"], contacts.Policy(alias="模拟", enabled=True, media=True))
    for trusted in (True, False):
        if not trusted:
            people.save(config.model_copy(update={"id":person, "trusted":False, "workspace":"", "extra_workspaces":[]}))
        with database() as db:
            for kind, (account, _) in people.endpoints(db).items():
                peer = contacts.settings(db, account, "friend", accounts[kind])
                rules = contacts.policy(peer)
                assert rules.trusted == rules.returns_files == trusted
                assert rules.git_rights == ({"team@el":"publish", "el":"publish"} if trusted else {})
                if kind == "qq":
                    assert rules.media


def test_shared_person(bot, monkeypatch, tmp_path):
    from fastapi import HTTPException

    from app import channel_jobs, people
    from app.services.codex_runner import CodexResult, CodexRunner

    project = tmp_path / "projects" / "el"
    (project / ".git").mkdir(parents=True)
    seed = project.parent / "el-seed"
    (seed / ".git").mkdir(parents=True)
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(project.parent))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "owner"))
    seen = []

    def run(self, prompt, **kw):
        assert kw["isolated"] and kw["collaboration"] and self.workdir == project
        assert kw["extra_dirs"] == (seed,) and kw["model"] == "build-model"
        assert kw["reasoning_effort"] == "high"
        seen.append(prompt)
        return CodexResult("检查结束")

    monkeypatch.setattr(CodexRunner, "run", run)

    async def check():
        await pair(bot)
        other = Link("discord", "77777", Fake())
        routes.links["discord"] = other
        other.ready("77777", "demo")
        await pair(other)
        config = people.Person(
            alias="模拟",
            accounts={"telegram": "22222", "discord": "33333"},
            workspace="el",
            extra_workspaces=["el-seed"],
            worker_model="build-model",
            worker_reasoning_effort="high",
            reasoning_effort="low",
            shared=True,
            enabled=True,
            daily=2,
        )
        with pytest.raises(HTTPException):
            people.save(config.model_copy(update={"accounts": {"telegram": "12345"}}))
        person = people.save(config)["id"]
        saved = people.people()["people"][0]
        assert saved["accounts"] == config.accounts
        assert saved["reasoning_effort"] == "low" and saved["worker_reasoning_effort"] == "high"
        assert saved["extra_workspaces"] == ["el-seed"] and saved["worker_model"] == "build-model"
        await bot.receive(Incoming("22222", "22222", "7", "/委派 检查"))
        links = (bot, other)
        revisions = [link.config()["revision"] for link in links]
        people.save(config.model_copy(update={"id": person, "alias": "新备注", "note": "改个名字"}))
        assert [link.config()["revision"] for link in links] == revisions
        await drain(bot)
        assert len(seen) == 1 and bot.adapter.sent[-1][1] == "检查结束"
        with database() as db:
            sid = contacts.settings(db, other.account, "friend", "33333")["id"]
            assert contacts.history(db, sid, 30)[-1]["body"] == "检查结束"
            assert contacts.daily_count(db, sid) == 1
            rules = contacts.policy(
                contacts.settings(db, other.account, "friend", "33333")
            )
            assert "检查结束" in contacts.task_result(db, sid, rules)
            db.execute("UPDATE person_accounts SET shared=0")
            assert "检查结束" not in contacts.task_result(db, sid, rules)
        items = people.history(person)["items"]
        assert [i["channel"] for i in items] == ["telegram", "telegram"]
        assert [i["body"] for i in items] == ["/委派 检查", "检查结束"]
        assert people.history(person, items[-1]["id"])["items"] == items[:1]
        assert not people.history("unknown")["items"]
        await other.receive(Incoming("33333", "33333", "8", "/委派 检查"))
        job = next(j for j in channel_jobs.jobs() if j["key"].startswith("bot-"))
        channel_jobs.cancel(job["key"])
        await drain(other)
        assert len(seen) == 1
        people.disable(person)
        await bot.receive(Incoming("22222", "22222", "9", "/委派 检查"))
        assert not bot.queues
        people.unregister(person)
        assert not people.people()["people"]
        with database() as db:
            assert not contacts.settings(db, bot.account, "friend", "22222")
            assert not contacts.settings(db, other.account, "friend", "33333")
            assert contacts.settings(db, bot.account, "friend", "12345")

    asyncio.run(check())


def test_reviewed_local_patch(tmp_path):
    from app.services import checkouts

    git = checkouts.git
    src = tmp_path / "source"
    src.mkdir()
    git(src, "init", "-q")
    (src / "a.txt").write_bytes(b"one\n")
    git(src, "add", "a.txt")
    git(
        src,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "base",
    )
    target = tmp_path / "target"
    git(tmp_path, "clone", "-q", str(src), str(target))
    (src / "a.txt").write_bytes(b"two\n")
    _, digest = checkouts.changes(src)
    with pytest.raises(ValueError):
        checkouts.transfer(src, target, "stale")
    (target / "local.txt").write_bytes(b"mine")
    with pytest.raises(ValueError):
        checkouts.transfer(src, target, digest)
    (target / "local.txt").unlink()
    checkouts.transfer(src, target, digest)
    assert (target / "a.txt").read_text().strip() == "two"
    assert git(src, "rev-parse", "HEAD") == git(target, "rev-parse", "HEAD")


def test_owner_idle_checkin(bot, monkeypatch):
    from datetime import datetime

    from app.bots import link
    from app.plugins import proactive
    from app.services.conversation_history import save_reply

    # Simulate an afternoon. Subtracting 30 minutes from wall time after midnight
    # would otherwise move today's deliveries into yesterday's quota.
    noon = datetime(2025, 1, 2, 12)
    monkeypatch.setattr(link, "datetime", SimpleNamespace(now=lambda: noon))

    async def propose(chat, **kwargs):
        return SimpleNamespace(
            text="在嘛", model="mock", provider="demo", breaks=[], sticker=None
        )

    monkeypatch.setattr(proactive, "channel_check_in", propose)
    monkeypatch.setattr(bot, "start", lambda: None)

    async def check():
        await pair(bot)
        prefs = (await routes.status())[0]["preferences"]
        assert not prefs["proactive"]
        prefs.update(proactive=True, idle=15, start=0, end=24, daily=2)
        await routes.save("telegram", routes.Options(**prefs))
        with database() as db:
            chat = contacts.settings(db, bot.account, "friend", "12345")["chat"]
        save_reply(chat, "上次的回复", {}, [])

        def age():
            with database() as db:
                db.execute("UPDATE messages SET created_at=min(created_at,?)-1800", (noon.timestamp(),))
                db.execute("UPDATE bot_deliveries SET arrived=min(arrived,?)-1800", (noon.timestamp(),))

        age()
        bot.schedule()
        bot.schedule()
        await drain(bot)
        assert bot.adapter.sent[-1][1] == "在嘛"
        latest = (await routes.status())[0]["latest"]
        assert latest["state"] == "sent" and latest["first_ack"] is not None
        with database() as db:
            assert not db.execute("SELECT 1 FROM delivery_progress").fetchone()
        age()
        bot.schedule()
        assert not bot.queues
        prefs["wait_reply"] = False
        await routes.save("telegram", routes.Options(**prefs))
        bot.schedule()
        await drain(bot)
        assert len(bot.adapter.sent) == 3
        age()
        bot.schedule()
        assert not bot.queues

        async def interrupted(chat, **kwargs):
            from app.services.conversation_history import append_user_message

            append_user_message(chat, "刚刚回来了")
            return await propose(chat)

        prefs["daily"] = 3
        await routes.save("telegram", routes.Options(**prefs))
        monkeypatch.setattr(proactive, "channel_check_in", interrupted)
        bot.schedule()
        await drain(bot)
        assert len(bot.adapter.sent) == 3
        assert (await routes.status())[0]["latest"]["state"] == "skipped"

    asyncio.run(check())


def test_album_one_turn(bot, monkeypatch):
    from io import BytesIO

    from app.bots.transport import telegram_events

    updates = [
        {"update_id": i, "message": {
            "message_id": i, "chat": {"type": "private", "id": peer}, "from": {"id": peer},
            "media_group_id": "album", "document": {"file_id": str(i), "file_name": f"{i}.txt"},
        }}
        for i, peer in enumerate([12345, 12345, 99999], 2)
    ]
    (event, cursor), (other, end) = telegram_events(updates, "test")
    assert cursor == 4 and end == 5 and len(other.media) == 1
    seen = []

    async def download(item):
        return BytesIO(item.file.encode())

    async def run(chat, text, channel, files, **kwargs):
        seen.append(files)
        return SimpleNamespace(message={"content": "收到", "id": "test"}, usage={})

    monkeypatch.setattr(bot.adapter, "download", download, raising=False)
    monkeypatch.setattr(runtime, "run_turn", run)

    async def check():
        await pair(bot)
        await bot.receive(event, cursor)
        await drain(bot)
        assert len(seen) == 1 and len(set(seen[0])) == 2

    asyncio.run(check())


def test_progress_milestones():
    async def check():
        trace = turn_metrics.Metrics(0)
        trace.data["phase"] = "running"
        assert not trace.should_report("command")
        trace.start -= 16
        assert trace.should_report("command")
        trace.data["phase"] = "command"
        assert not trace.should_report("command")
        assert trace.should_report("changed")
        trace.data["phase"] = "changed"
        assert not trace.should_report("changed")
        assert not trace.should_report("command")

    asyncio.run(check())


@pytest.mark.parametrize("trusted", [False, True])
def test_live_task_query_and_two_project_push(bot, tmp_path, monkeypatch, trusted):
    import threading

    from app import people
    from app.services import checkouts, git_delivery
    from app.services.codex_runner import CodexResult, CodexRunner

    git = checkouts.git
    root = tmp_path / "copies"
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "home"))
    names = ("el", "el-seed")
    for name in names:
        path = root / name
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "master")
        git(path, "config", "user.name", "Test")
        git(path, "config", "user.email", "test@example.invalid")
        git(path, "commit", "-qm", "base", "--allow-empty")
        git(tmp_path, "init", "--bare", name)
        (path / "new.txt").write_text("checked", encoding="utf8")
    monkeypatch.setattr(git_delivery, "remote", lambda name: str(tmp_path / name))
    started, release = threading.Event(), threading.Event()

    def run(self, prompt, **kwargs):
        if not kwargs["collaboration"]:
            assert "work" in kwargs["output_schema"]["properties"]
            return CodexResult('{"work":true,"reply":""}')
        assert kwargs["isolated"] and "git" in kwargs["output_schema"]["properties"]
        assert prompt.count("把上次的结果提交并推送") == 1
        started.set()
        assert release.wait(15)
        assert all((root / n / "new.txt").exists() for n in names)
        return CodexResult(json.dumps({"reply":"测试通过", "git":[
            dict(project=n, action="push", branch="", title="test", files=["new.txt"]) for n in names
        ]}))

    monkeypatch.setattr(CodexRunner, "run", run)

    async def check():
        await pair(bot)
        people.save(people.Person(alias="协作者", accounts={"telegram":"22222"},
            enabled=True, workspace="el", extra_workspaces=["el-seed"],
            trusted=trusted, git_access={} if trusted else {n:"publish" for n in names}, daily=1))
        await bot.receive(Incoming("22222", "22222", "1", "把上次的结果提交并推送"))
        try:
            assert await asyncio.to_thread(started.wait, 10)
            query = Incoming("22222", "22222", "2", "/任务")
            await bot.receive(query)
            assert "正在执行" in bot.adapter.sent[-1][1]
            count = len(bot.adapter.sent)
            await bot.receive(query)
            assert len(bot.adapter.sent) == count
        finally:
            release.set()
        await drain(bot)
        answer = "".join(text for peer,text,_ in bot.adapter.sent if peer=="22222")
        assert answer.count("已推送") == 2 and "GIT:" not in answer
        for name in names:
            assert git(tmp_path/name,"show","master:new.txt") == b"checked"
            assert b"new.txt" in checkouts.changes(root/name)[0]
            assert git(root/name,"rev-parse","master") == git(root/name,"rev-parse","HEAD")
        with database() as db:
            sid = contacts.settings(db, bot.account, "friend", "22222")["id"]
            assert contacts.daily_count(db, sid) == 1
    asyncio.run(check())


def test_git_policy_stops_unapproved_files_and_revocation(tmp_path, monkeypatch):
    from app.services import checkouts, git_delivery
    git = checkouts.git
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "commit", "-qm", "base", "--allow-empty")
    before = git_delivery.snapshot(tmp_path)
    heads = {"el":(tmp_path,before)}
    (tmp_path/"test").write_text("data")
    raw = [git_delivery.Operation(project="el", action="push", branch="", title="fix", files=["test"])]
    assert "未开放" in git_delivery.publish(raw, {"el":"commit"}, heads, lambda: True)
    raw[0].action = "commit"
    assert "授权" in git_delivery.publish(raw, {"el":"commit"}, heads, lambda: False)
    assert git(tmp_path,"rev-parse","HEAD").decode().strip() == before
    (tmp_path/"other").write_text("other")
    assert "不符" in git_delivery.publish(raw,{"el":"commit"},heads,lambda: True)

    assert git_delivery.snapshot(tmp_path) == before


def test_selected_branch_and_later_push(tmp_path, monkeypatch):
    from app.services import checkouts, git_delivery
    git = checkouts.git
    path = tmp_path / "copy"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "commit", "-qm", "base", "--allow-empty")
    git(tmp_path, "init", "--bare", "remote")
    monkeypatch.setattr(git_delivery, "remote", lambda name: str(tmp_path / "remote"))

    def run(access, **entry):
        heads = {"el": (path, git_delivery.snapshot(path))}
        op = git_delivery.Operation(**{"project":"el","branch":"","title":"","files":[],**entry})
        return git_delivery.publish([op], {"el": access}, heads, lambda: True)

    base = git_delivery.snapshot(path)
    (path / "a").write_text("ok")
    assert "失败" in run("publish", action="branch", branch="../bad")
    assert "失败" in run("push", action="branch", branch="dev")
    assert "已提交" in run("publish", action="commit", branch="dev", title="fix", files=["a"])
    assert git(path, "rev-parse", "main").decode().strip() == base
    assert "已推送到 dev" in run("publish", action="push")
    assert git(tmp_path / "remote", "show", "dev:a") == b"ok"
    assert not git(tmp_path / "remote", "branch", "--list", "main")
    assert "main" in run("publish", action="switch", branch="main")
    assert git_delivery.snapshot(path) == base
    assert not (path / "a").exists()


@pytest.mark.parametrize("kind", ["telegram", "discord"])
@pytest.mark.parametrize("interrupt", [False, True])
def test_guest_task_files_are_ephemeral_and_private(bot, monkeypatch, tmp_path, kind, interrupt):
    from app import people
    from app.services.attachments import attachment_stream
    from app.services.codex_runner import CodexResult, CodexRunner

    project = tmp_path / "projects" / "el"
    (project / ".git").mkdir(parents=True)
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(project.parent))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "owner"))
    link = Link(kind, "55555", Fake())
    routes.links[kind] = link
    link.ready("55555", "demo")
    uploads, folders = [], []

    def run(self, prompt, **options):
        if not options["collaboration"]:
            assert "work" in options["output_schema"]["properties"]
            return CodexResult('{"work":true,"reply":""}')
        if options["extra_dirs"]:
            folder, = options["extra_dirs"]
            folders.append(folder)
            assert folder != project and str(folder) in prompt
            (folder / "报告.md").write_text("test", encoding="utf8")
            (folder / "data.csv").write_bytes(b"1,2")
        return CodexResult('{"reply":"检查完毕","git":[]}' if options["output_schema"] else "检查完毕")

    async def upload(peer, item):
        with attachment_stream(item) as stream:
            uploads.append((peer, item["name"], stream.read()))
        if interrupt and len(uploads) == 2:
            raise TimeoutError("second file")
        return 1

    monkeypatch.setattr(CodexRunner, "run", run)
    link.adapter.upload = upload

    async def check():
        await pair(link)
        data = people.Person(alias="协作者", accounts={kind: "22222"}, enabled=True, workspace="el")
        person = people.save(data)["id"]
        await link.receive(Incoming("22222", "22222", "2", "/委派 发报告"))
        await drain(link)
        assert not folders and not uploads
        monkeypatch.setattr(guest_chat.git_delivery, "snapshot", lambda path: "base")
        people.save(data.model_copy(update={"id": person, "trusted": True}))
        assert people.people()["people"][0]["trusted"]
        assert people.people()["capabilities"][kind] == (await routes.status())[-1]["capabilities"]
        from unittest.mock import patch
        with patch.object(guest_chat, "history", wraps=contacts.history) as history:
            await link.receive(Incoming("22222", "22222", "3", "请检查项目并发报告"))
            await drain(link)
            assert history.call_count == 1
        latest = next(b["latest"] for b in await routes.status() if b["kind"] == kind)
        assert latest["state"] == ("unknown" if interrupt else "sent")
        assert latest["files"] == 2 and latest["files_confirmed"] == (1 if interrupt else 2)
        await link.receive(Incoming("22222", "22222", "3", "请检查项目并发报告"))
        await drain(link)
        assert len(folders) == 1 and not folders[0].exists()
        assert sorted(uploads) == [("22222", "data.csv", b"1,2"), ("22222", "报告.md", b"test")]
        with database() as db:
            assert not db.execute("SELECT 1 FROM attachments").fetchone()
        assert not people.tasks()

    asyncio.run(check())


def test_bot_owner_queries_qq_while_busy_without_forwarding_history(bot, monkeypatch):
    from app import qq
    from app.services.conversation_history import create_conversation, recent_history

    chat = create_conversation("QQ")["id"]
    for key, value in {"ACCOUNT": "11111", "PEER": "10001", "CHAT": chat, "ENABLED": "1"}.items():
        monkeypatch.setenv("CASPER_QQ_" + key, value)
    assert qq.bind_owner()
    assert qq.claim(qq.owner(), ("11111", "10001", "11"), 1730000000)
    with database() as db:
        db.execute("UPDATE qq_events SET details=? WHERE event_id='11'",
                   (json.dumps({"phase": "running", "delegation": True}),))

    async def check():
        for link in (bot, Link("discord", "66666", Fake())):
            link.ready(link.bot_id, "demo")
            await pair(link)
            await link.receive(Incoming("12345", "12345", "2", "/任务"))
            assert not link.queues
            answer = link.adapter.sent[-1][1]
            assert "QQ" in answer and "正在执行" in answer
            with database() as db:
                row = contacts.settings(db, link.account, "friend", "12345")
                assert not recent_history(row["chat"])

    asyncio.run(check())


@pytest.mark.parametrize("account", ["10001", "telegram:55555", "discord:77777"])
@pytest.mark.parametrize("revoke", [False, True])
def test_friend_github_read_before_issue(bot, tmp_path, monkeypatch, account, revoke):
    from app.services import git_delivery, github_tools
    from app.services.codex_runner import CodexResult, CodexRunner

    root = tmp_path / "copies"
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "owner"))
    (root / "team@demo" / ".git").mkdir(parents=True)
    monkeypatch.setattr(git_delivery, "snapshot", lambda path: "abc")
    contacts.upsert(account, contacts.ChannelContact(scene="friend", peer="22222", alias="测试",
                    enabled=True, trusted=True, workspace="team@demo"))
    with database() as db:
        row = contacts.settings(db, account, "friend", "22222")

    calls = []

    def api(endpoint, method="GET", **fields):
        calls.append((endpoint, method))
        if method == "GET":
            person = contacts.ChannelContact(scene="friend", peer="22222", alias="新备注", note="编辑显示信息",
                                             enabled=not revoke, trusted=True, workspace="team@demo")
            contacts.upsert(account, person, row["id"])
            return [{"title":"already known", "number":1}]
        return {"html_url":"https://github.com/team/demo/issues/42"}

    def run(self, prompt, **kwargs):
        assert kwargs["isolated"] and kwargs["collaboration"]
        assert "github" in kwargs["output_schema"]["properties"]
        if not calls:
            req = github_tools.Request(repo="team/demo", action="issue_list")
        else:
            assert not revoke and "already known" in prompt
            req = github_tools.Request(repo="team/demo", action="issue_create", title="missing", body="test")
        return CodexResult(json.dumps({"reply":"", "git":[], "github":[req.model_dump()]}))

    monkeypatch.setattr(github_tools, "api", api)
    monkeypatch.setattr(CodexRunner, "run", run)
    result = asyncio.run(guest_chat.guest_turn(row, "event", "/委派 先查看再发 Issue", "好友"))
    if revoke:
        assert result is None and calls == [("repos/team/demo/issues", "GET")]
        return
    assert calls == [("repos/team/demo/issues", "GET"), ("repos/team/demo/issues", "POST")]
    assert "https://github.com/team/demo/issues/42" in result.message["content"]
