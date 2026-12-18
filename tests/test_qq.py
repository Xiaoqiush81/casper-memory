import asyncio
import json
from contextlib import suppress

import httpx
import pytest
from websockets.asyncio.server import serve

from app import qq
from app.db import database, initialize
from app.services import guest_chat, orchestration, runtime
from app.services.codex_runner import CodexResult, CodexRunner
from app.services.codex_worker import configured_worker_mode
from app.services.conversation_history import (
    create_conversation,
    message_page,
    recent_history,
)
from app.services.orchestration import SupervisedReply
from app.services.providers import ProviderReply

EVENT = dict(
    post_type="message",
    message_type="private",
    sub_type="friend",
    self_id=10001,
    user_id=10002,
    message_id=-17,
    message=[{"type": "text", "data": {"text": "在吗"}}],
)


@pytest.fixture
def binding(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "life")
    monkeypatch.setenv("CASPER_SEMANTIC", "0")
    monkeypatch.setenv("CASPER_QQ_CODEX_TRANSPORT", "exec")
    monkeypatch.setenv("CASPER_CODEX_MODE", "workspace-write")
    monkeypatch.delenv("CASPER_QQ_CODEX_MODE", raising=False)
    initialize(tmp_path / "casper.db")
    with database() as db:
        db.execute("INSERT INTO runtime_preferences VALUES ('bubbles', '2')")

    async def generate(*args, **kwargs):
        assert kwargs["worker_mode"] == "disabled"
        return SupervisedReply(ProviderReply("你好🐷\n[[BUBBLE]]\n[CQ:at,qq=all]", "demo", "test"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    bound = qq.Binding("10001", "10002", create_conversation("QQ test")["id"])
    for key in ("account", "peer", "chat"):
        monkeypatch.setenv("CASPER_QQ_" + key.upper(), getattr(bound, key))
    return bound


def test_owner_status_without_model(binding, monkeypatch):
    monkeypatch.setattr(qq, "owner", lambda: binding)
    assert qq.bind_owner()
    sent = []

    async def check():
        async with local_client(sent) as client:
            await qq.handle(binding, ("1", "/任务"), client)
            assert "没有正在处理" in sent[-1]
            assert qq.claim(binding, (binding.account, binding.peer, "2"), 123)
            with database() as db:
                db.execute("update qq_events set details=? where event_id='2'", (json.dumps({"phase": "running"}),))
            await qq.handle(binding, ("3", "/任务"), client)
            assert "正在执行" in sent[-1]
            assert not recent_history(binding.chat)

    asyncio.run(check())


def test_private_text_only():
    binding = qq.Binding("10001", "10002", "chat")
    assert qq.route(binding, EVENT)[1] == ("-17", "在吗")
    for change in (
        dict(post_type="message_sent"),
        dict(message_type="group"),
        dict(sub_type="other"),
        dict(user_id=10001),
        dict(user_id=10003),
        dict(self_id=10004),
        dict(message_id=None),
        dict(message="raw"),
        dict(message=[{"type": "image"}]),
    ):
        assert qq.route(binding, EVENT | change) is None


def test_onebot_loopback(binding, monkeypatch):
    for key, value in dict(
        ACCOUNT=binding.account,
        PEER=binding.peer,
        CHAT=binding.chat,
        HTTP_TOKEN="test-http",
        WS_TOKEN="test-ws",
    ).items():
        monkeypatch.setenv("CASPER_QQ_" + key, value)

    async def run():
        replies = []
        done = asyncio.Event()

        async def api(reader, writer):
            headers = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
            assert "authorization: bearer test-http" in headers
            size = int(headers.split("content-length: ")[1].splitlines()[0])
            body = json.loads(await reader.readexactly(size))
            if headers.startswith("post /get_login_info "):
                data = {"user_id": 10001}
            else:
                assert headers.startswith("post /send_private_msg ") and body["user_id"] == 10002
                assert body["message"][0]["type"] == "text"
                replies.append(body["message"][0]["data"]["text"])
                data = {"message_id": len(replies)}
            writer.write(
                b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
                + json.dumps(dict(status="ok", retcode=0, data=data)).encode()
            )
            await writer.drain()
            writer.close()

        connections = 0

        async def events(socket):
            nonlocal connections
            connections += 1
            if connections == 1:
                await socket.send(json.dumps(EVENT))
                return
            assert socket.request.headers["Authorization"] == "Bearer test-ws"
            for event in (
                EVENT | {"message_type": "group", "message_id": 16},
                EVENT | {"user_id": 10003, "message_id": 17},
                EVENT,
                EVENT,
                EVENT | {"message_id": 18},
            ):
                await socket.send(json.dumps(event))
            while len(replies) < 4 and socket.close_code is None:
                await asyncio.sleep(0.01)
            done.set()

        async with (
            await asyncio.start_server(api, "127.0.0.1", 0) as http,
            serve(events, "127.0.0.1", 0) as ws,
        ):
            task = asyncio.create_task(
                qq.listen(
                    http_port=http.sockets[0].getsockname()[1],
                    ws_port=ws.sockets[0].getsockname()[1],
                )
            )
            try:
                await asyncio.wait_for(done.wait(), 16)
                assert connections == 2
                assert replies == ["你好🐷", "[CQ:at,qq=all]"] * 2
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    asyncio.run(run())
    assert len(message_page(binding.chat)) == 4
    with database() as db:
        assert {row[0] for row in db.execute("SELECT event_id FROM qq_receipts")} == {
            "-17",
            "18",
        }


@pytest.mark.parametrize("wrong_account", [False, True])
def test_no_retry_after_uncertain_send_or_account_mismatch(binding, wrong_account):
    sent = []

    def request(req):
        if req.url.path == "/get_login_info":
            return httpx.Response(
                200,
                json=dict(status="ok", retcode=0, data={"user_id": 10001 + wrong_account}),
            )
        if req.url.path == "/set_input_status":
            raise httpx.ReadTimeout("typing unavailable")
        assert req.url.path == "/send_private_msg"
        sent.append(req)
        if len(sent) == 1:
            return httpx.Response(200, json=dict(status="ok", retcode=0, data={"message_id": 11}))
        raise httpx.ReadTimeout("unknown")

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            with pytest.raises(ValueError if wrong_account else httpx.ReadTimeout):
                await qq.handle(binding, qq.route(binding, EVENT)[1], client)
            await qq.handle(binding, qq.route(binding, EVENT)[1], client)

    asyncio.run(run())
    assert len(sent) == (0 if wrong_account else 2)
    with database() as db:
        assert db.execute("SELECT state FROM qq_receipts").fetchone()[0] == (
            "failed" if wrong_account else "unknown"
        )

    if not wrong_account:
        assert recent_history(binding.chat)[-1]["content"] == "你好🐷"
        assert message_page(binding.chat)[-1]["content"].endswith("[CQ:at,qq=all]")


def local_client(sent):
    def request(req):
        data = {"user_id": 10001}
        if req.url.path in ("/send_private_msg", "/send_group_msg"):
            sent.append(json.loads(req.content)["message"][0]["data"]["text"])
            data = {"message_id": len(sent)}
        return httpx.Response(200, json=dict(status="ok", retcode=0, data=data))

    return httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(request))


def test_owner_recall_during_start_notification_stops_worker(binding, monkeypatch):
    from app import channel_jobs
    from app.services import turn_metrics

    monkeypatch.setenv("CASPER_QQ_CODEX_MODE", "read-only")
    assert qq.bind_owner()
    calls = []

    async def run(*args, **kwargs):
        await turn_metrics.current.get().progress("running")
        calls.append("worker")

    async def recall(*args, **kwargs):
        # A freshly bound QQ owner has no separate contact policy yet.
        job, = channel_jobs.jobs()
        calls.append((job["phase"], job["can_cancel"]))
        qq.recall_notice(EVENT | {"notice_type": "friend_recall"}, binding.account)
        return 1

    monkeypatch.setattr(qq, "run_turn", run)
    monkeypatch.setattr(qq, "send_part", recall)

    async def check():
        async with local_client([]) as client:
            with pytest.raises(ValueError, match="权限已变化"):
                await qq.handle(binding, ("-17", "/委派 检查"), client)
        assert calls == [("running", False)]
        assert not channel_jobs.jobs()
        with database() as db:
            assert db.execute("SELECT state FROM qq_receipts").fetchone()[0] == "failed"

    asyncio.run(check())


@pytest.mark.parametrize("explicit", [False, True])
def test_private_workspace(binding, monkeypatch, tmp_path, explicit):
    from dataclasses import replace

    assert configured_worker_mode("qq") == "disabled"
    monkeypatch.setenv("CASPER_CODEX_MODE", "read-only")
    monkeypatch.setenv("CASPER_QQ_CODEX_MODE", "workspace-write")
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path))
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("CASPER_QQ_CODEX_WRITE_DIRS", str(desktop))
    assert configured_worker_mode("home") == "read-only"
    assert configured_worker_mode("piglink") == configured_worker_mode("group") == "disabled"
    settings = replace(runtime.active_chat_settings(), provider="codex-cli")
    monkeypatch.setattr(runtime, "active_chat_settings", lambda: settings)
    monkeypatch.setattr(
        runtime, "generate_supervised_reply", orchestration.generate_supervised_reply
    )
    monkeypatch.setattr(qq, "owner", lambda: binding)
    modes, sent = [], []

    def run(self, prompt, **options):
        modes.append(options["sandbox"])
        if options["sandbox"] == "workspace-write":
            assert self.workdir == tmp_path.resolve()
            assert self.write_dirs == (desktop.resolve(),)
        else:
            assert not self.write_dirs
        if len(modes) == 1:
            assert "绑定主号私聊" in prompt
            if explicit:
                return CodexResult('{"action":"delegate","task":"检查项目"}')
        return CodexResult("完成")

    monkeypatch.setattr(CodexRunner, "run", run)

    async def run_event():
        async with local_client(sent) as client:
            incoming = ("42", "/委派 检查项目" if explicit else "检查项目")
            await qq.handle(binding, incoming, client)
            await qq.handle(binding, incoming, client)

    asyncio.run(run_event())
    assert modes == (
        ["read-only", "workspace-write", "read-only"] if explicit else ["workspace-write"]
    )
    assert sent == (["开始处理这项委派了，做完告诉你结果。","完成"] if explicit else ["完成"])
    assert recent_history(binding.chat)[-1]["content"] == "完成"


def test_over_budget_notice(binding, monkeypatch):
    sent = []

    async def unexpected(*args, **kwargs):
        pytest.fail("should not invoke any provider")

    monkeypatch.setattr(runtime, "generate_supervised_reply", unexpected)

    async def run():
        async with local_client(sent) as client:
            await qq.handle(binding, ("long", "水" * 30000), client)

    asyncio.run(run())
    assert len(sent) == 1 and "还没执行" in sent[0]
    assert len(message_page(binding.chat)[0]["content"]) == 30000


def test_unconfirmed_first_part_stays_out_of_recall(binding):
    def request(req):
        if req.url.path == "/send_private_msg":
            raise httpx.ReadTimeout("unknown")
        return httpx.Response(200, json=dict(status="ok", retcode=0, data={"user_id": 10001}))

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            with pytest.raises(httpx.ReadTimeout):
                await qq.handle(binding, qq.route(binding, EVENT)[1], client)

    asyncio.run(run())
    assert [m["role"] for m in recent_history(binding.chat)] == ["user"]
    assert message_page(binding.chat)[-1]["role"] == "assistant"


def test_binding_hidden_only_in_web(binding, monkeypatch):
    from fastapi import HTTPException

    from app import main
    from app.plugins import proactive
    from app.services.conversation_history import append_user_message, conversation_page

    for key, value in dict(ACCOUNT=binding.account, PEER=binding.peer, CHAT=binding.chat).items():
        monkeypatch.setenv("CASPER_QQ_" + key, value)
    web = create_conversation("web")
    proactive.configure(binding.chat)
    assert not qq.bind_owner()
    proactive.configure(None)
    assert qq.bind_owner() and qq.bind_owner()
    append_user_message(binding.chat, "QQ only")
    assert [r["id"] for r in conversation_page(limit=1)] == [web["id"]]
    assert not conversation_page(search="QQ")
    assert recent_history(binding.chat)[0]["content"] == "QQ only"
    with pytest.raises(HTTPException):
        main.list_messages(binding.chat)
    with pytest.raises(HTTPException):
        asyncio.run(main.generate_pending(binding.chat, stream=True))
    with pytest.raises(HTTPException):
        asyncio.run(main.delete_conversation(binding.chat))
    with pytest.raises(ValueError):
        proactive.configure(binding.chat)


def test_persistent_inbox_and_redacted_trace(binding, monkeypatch):
    from app import channel_routes

    for key, value in dict(ACCOUNT=binding.account, PEER=binding.peer, CHAT=binding.chat).items():
        monkeypatch.setenv("CASPER_QQ_" + key, value)
    assert qq.bind_owner()
    item = ("one", "NEVER_LOG_BODY")
    qq.enqueue(binding, item)
    qq.enqueue(binding, item)
    assert channel_routes.snapshot()["queued"] == 1

    async def run():
        async with local_client([]) as client:
            await qq.handle(binding, item, client)
            qq.enqueue(binding, item)

    asyncio.run(run())
    assert channel_routes.snapshot()["queued"] == 0
    rows = channel_routes.events(q="主号")["items"]
    assert len(rows) == 1 and rows[0]["parts"] == 2 and rows[0]["ms"]["sent"] >= 0
    assert "NEVER_LOG_BODY" not in json.dumps(rows)
    assert not channel_routes.events(q="", state="unknown")["items"]


def test_contact_scope_and_group_trigger(binding, monkeypatch):
    from app import channel_routes as api
    from app.services import contacts
    from app.services.conversation_history import conversation_page

    for key, value in dict(ACCOUNT=binding.account, PEER=binding.peer, CHAT=binding.chat).items():
        monkeypatch.setenv("CASPER_QQ_" + key, value)
    assert qq.bind_owner()
    friend = api.add_contact(
        contacts.NewContact(scene="friend", peer="10003", alias="主号", enabled=True)
    )["id"]
    group = api.add_contact(
        contacts.NewContact(scene="group", peer="10004", alias="群", enabled=True)
    )["id"]
    contacts.remember(friend, "1", "好友", "PRIVATE_FRIEND")
    contacts.remember(group, "1", "群成员", "PUBLIC_GROUP")
    assert not conversation_page()
    f_event = EVENT | dict(user_id=10003)
    g_event = f_event | dict(message_type="group", group_id=10004)
    assert not qq.route(binding, g_event)
    g_event["message"] = [dict(type="at", data=dict(qq="10001"))] + EVENT["message"]
    traces = []

    def run(self, prompt, **kwargs):
        assert kwargs["sandbox"] == "read-only" and kwargs["isolated"]
        traces.append(prompt)
        return CodexResult("收到")

    monkeypatch.setattr(CodexRunner, "run", run)
    monkeypatch.setattr(
        runtime, "generate_supervised_reply", lambda *a, **kw: pytest.fail("owner path")
    )
    sent = []

    async def execute():
        async with local_client(sent) as client:
            for event in [f_event, g_event]:
                target, item = qq.route(binding, event)
                assert target.guest
                await qq.handle(target, item, client)

    asyncio.run(execute())
    assert sent == ["收到", "收到"]
    assert "PUBLIC_GROUP" not in traces[0] and "PRIVATE_FRIEND" in traces[0]
    assert "PRIVATE_FRIEND" not in traces[1] and "PUBLIC_GROUP" in traces[1]
    qq.recall_notice(g_event | dict(notice_type="group_recall"), binding.account)
    assert not any("在吗" in m["body"] for m in api.contact_history(group))
    api.edit_contact(friend, contacts.Policy(alias="停用", enabled=False))
    assert not qq.route(binding, f_event)


def test_reminders_respect_local_hours_and_wait(binding):
    from datetime import datetime

    from app.services import contacts

    policy = contacts.NewContact(
        peer="12345",
        scene="friend",
        alias="A",
        enabled=True,
        start=0,
        end=24,
        proactive=True,
        idle=15,
    )
    sid = contacts.upsert(binding.account, policy)
    contacts.remember(sid, "123", "好友", "hello")
    with database() as db:
        db.execute("UPDATE channel_history SET created=unixepoch()-1800")
    assert len(contacts.reminders(binding.account)) == 1
    contacts.remember(sid, "idle:123:2", "Casper", "hi")
    with database() as db:
        db.execute("UPDATE channel_history SET created=unixepoch()-1800")
    assert not contacts.reminders(binding.account)
    assert contacts.Policy(alias="A", start=22, end=7).quiet(datetime(2026, 1, 1, 12))


def test_qq_media_sources(monkeypatch):
    from app import qq_media
    from app.qq_media import validate_source

    validate_source("https://multimedia.nt.qq.com.cn/download")
    validate_source("https://example.qpic.cn/image")
    for url in (
        "https://multimedia.nt.qq.com.cn.invalid/download",
        "https://user@multimedia.nt.qq.com.cn/download",
        "http://192.0.2.1/file",
        "file:///private.txt",
    ):
        with pytest.raises(ValueError):
            validate_source(url)

    fetched = []
    async def fake_read(url, expected=None):
        fetched.append(url)
        return b"ok"

    monkeypatch.setattr(qq_media, "read_bytes", fake_read)
    assert asyncio.run(qq_media.download("http://photogzmaz.photo.store.qq.com/psc?/demo")) == b"ok"
    assert fetched == ["https://photogzmaz.photo.store.qq.com/psc?/demo"]
    for bad in ("http://192.0.2.1/file", "http://photogzmaz.photo.store.qq.com:8080/psc"):
        with pytest.raises(ValueError):
            asyncio.run(qq_media.download(bad))


def test_mixed_images_and_files(binding, monkeypatch):
    from app import qq_media
    from app.services.attachments import get_attachment

    mixed = EVENT | dict(
        message=[
            {"type": "image", "data": {"file": "test.png"}},
            {"type": "face", "data": {"id": 14}},
            *EVENT["message"],
            {"type": "file", "data": {"file_id": "abc", "name": "hello.txt"}},
        ]
    )
    target, incoming = qq.route(binding, mixed)
    assert target == binding and incoming[1] == "[图片][QQ表情 14]在吗[文件]"
    assert not qq_media.references(mixed, False, False)
    refs = qq_media.references(mixed, True, True)
    calls = []

    async def download(url):
        return b"hello" if url == "text" else b"\x89PNG\r\n\x1a\nmock"

    monkeypatch.setattr(qq_media, "download", download)

    def request(req):
        calls.append(req.url.path)
        url = "image" if req.url.path == "/get_image" else "text"
        return httpx.Response(200, json=dict(status="ok", retcode=0, data={"url": url}))

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            ids, extra = await qq_media.receive(client, binding, refs)
            assert not extra and len(ids) == 2
            assert get_attachment(ids[0])["media_type"] == "image/png"
            assert get_attachment(ids[1])["name"] == "hello.txt"

    asyncio.run(run())
    assert calls == ["/get_image", "/get_private_file_url"]


def test_look_requires_match_and_respects_frequency(binding, monkeypatch):
    from app import qq_account

    monkeypatch.setattr(qq, "owner", lambda: binding)
    with database() as db:
        db.execute(
            "INSERT INTO qq_looks(account,nickname,signature,avatar,enabled) VALUES (?, 'Demo', '', '',1)",
            (binding.account,),
        )
    changed = []

    def request(req):
        if req.url.path == "/set_qq_profile":
            changed.append(json.loads(req.content))
            data = None
        else:
            data = dict(user_id=10001, nickname="Demo" if changed else "Before")
        return httpx.Response(200, json=dict(status="ok", retcode=0, data=data))

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            assert await qq_account.apply(client)
            assert not await qq_account.apply(client)

    asyncio.run(run())
    assert changed == [{"nickname": "Demo"}]
    assert qq_account.looks()["last"]["result"] == "confirmed"


def test_workspace_is_explicit_private_only(binding, monkeypatch, tmp_path):
    from app.services import contacts

    root = tmp_path / "checkouts"
    work = root / "demo"
    (work / ".git").mkdir(parents=True)
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "other"))
    person = contacts.NewContact(
        alias="测试", peer="10009", scene="friend", enabled=True, workspace="demo"
    )
    with pytest.raises(ValueError):
        contacts.upsert(binding.account, person.model_copy(update={"scene": "group"}))
    for change in [{"scene":"group"}, {"scene":"group","workspace":""}, {"deliverables":True}]:
        with pytest.raises(ValueError):
            contacts.upsert(binding.account, person.model_copy(update={"trusted":True, **change}))
    contacts.upsert(binding.account, person)
    with database() as db:
        row = contacts.settings(db, binding.account, "friend", "10009")
        original = contacts.policy(row)
        assert not original.trusted and not original.returns_files and not original.git_rights
    runs = []

    def run(self, prompt, **options):
        runs.append((self.workdir, options["sandbox"], options["collaboration"]))
        if not options["collaboration"]:
            return CodexResult('{"work":false,"reply":"请说具体任务"}')
        return CodexResult("完成")

    monkeypatch.setattr(CodexRunner, "run", run)
    asyncio.run(guest_chat.guest_turn(row, "1", "改一下", "好友"))
    asyncio.run(guest_chat.guest_turn(row, "2", "/委派 开工", "好友"))
    assert runs[0][1:] == ("read-only", False)
    assert runs[1] == (work.resolve(), "workspace-write", True)

    def revoke(self, prompt, **options):
        assert options["sandbox"] == "read-only"
        with database() as db:
            db.execute("UPDATE channel_sessions SET enabled=0 WHERE id=?", (row["id"],))
        return CodexResult('{"work":true,"reply":""}')

    monkeypatch.setattr(CodexRunner, "run", revoke)
    with pytest.raises(ValueError, match="权限已变更"):
        asyncio.run(guest_chat.guest_turn(row, "3", "请帮忙编译", "好友"))


def test_owner_check_in_off_by_default_no_fake_input(binding, monkeypatch):
    from dataclasses import replace

    from app import channel_routes as api
    from app.plugins import proactive
    from app.services import contacts
    from app.services.conversation_history import append_user_message, save_reply

    for key, value in dict(ACCOUNT=binding.account, PEER=binding.peer, CHAT=binding.chat).items():
        monkeypatch.setenv("CASPER_QQ_" + key, value)
    assert qq.bind_owner()
    append_user_message(binding.chat, "早")
    save_reply(binding.chat, "早上好", {}, [])
    with database() as db:
        db.execute("UPDATE messages SET created_at=created_at-1800")
    assert not contacts.reminders(binding.account)
    api.owner_activity(
        contacts.Policy(alias="主号", start=0, end=24, idle=15, proactive=True, daily=1)
    )
    row, mid = contacts.reminders(binding.account)[0]
    assert row["chat"] == binding.chat
    with database() as db:
        db.execute(
            "INSERT INTO qq_receipts(account,peer,event_id,state) VALUES (?,?,42,'sent')",
            (binding.account, binding.peer),
        )
        db.execute(
            "INSERT INTO qq_events(account,peer,event_id,chat,arrived) VALUES (?,?,42,?,unixepoch())",
            (binding.account, binding.peer, binding.chat),
        )

    from app.services import stickers
    monkeypatch.setattr(stickers, "choices", lambda: {1: {"label": "问候测试表情"}})

    async def fake(settings, history, system):
        assert "问候测试表情" not in system and "问候测试表情" in history[-1]["content"]
        assert "主动问候" in system
        return ProviderReply("今天过得怎么样", "codex-cli", "test")

    cfg = replace(runtime.active_chat_settings(), provider="codex-cli")
    monkeypatch.setattr(proactive, "active_chat_settings", lambda: cfg)
    monkeypatch.setattr(proactive, "generate_reply", fake)
    sent = []

    async def run():
        async with local_client(sent) as client:
            await qq.handle(binding, (mid, "reminder"), client)

    asyncio.run(run())
    assert sent == ["今天过得怎么样"]
    assert [m["role"] for m in recent_history(binding.chat)] == [
        "user",
        "assistant",
        "assistant",
    ]
    with database() as db:
        db.execute("UPDATE messages SET created_at=created_at-3600")
        db.execute("UPDATE qq_events SET arrived=arrived-3600")
    assert not contacts.reminders(binding.account)


def test_reviewed_notes_expiry_and_members(binding, monkeypatch):
    from app import channel_routes as api
    from app.services import contacts as c

    monkeypatch.setattr(qq, "owner", lambda: binding)

    def add(scene, peer):
        c.upsert(
            binding.account,
            c.NewContact(scene=scene, peer=peer, alias="小蓝", enabled=True, ambient=True),
        )
        with database() as db:
            return c.settings(db, binding.account, scene, peer)

    g = add("group", "10004")
    other = add("group", "10005")
    friend = add("friend", "10003")
    e = EVENT | {
        "message_type": "group",
        "group_id": 10004,
        "user_id": 10003,
        "sender": {"card": "同名"},
    }
    assert not qq.route(binding, e)
    source = api.contact_history(g["id"])[0]["id"]
    with pytest.raises(ValueError):
        with database() as db:
            c.review(db, other, source, c.Note(text="wrong group"))
    api.review_note(
        g["id"],
        source,
        c.Note(revision=api.contact_history(g["id"])[0]["revision"], text="爱吃蓝莓"),
    )

    def check(row, mid):
        with database() as db:
            return c.enrich(db, row, c.policy(row), mid, [{"content": "我换名字啦"}], "")

    for i in range(40):
        c.remember(g["id"], f"group:10004:10008:{i}", "群成员", "大" * 10000)
    assert "蓝莓" in check(g, "group:10004:10003:42")
    assert "蓝莓" not in check(g, "group:10004:10008:43")
    assert not check(other, "group:10005:10003:42") and not check(friend, "1")
    api.review_note(
        g["id"],
        source,
        c.Note(revision=api.contact_notes(g["id"])[0]["revision"], text="群约定", shared=True),
    )
    assert "群约定" in check(g, "group:10004:10008:43")
    qq.recall_notice(e | {"notice_type": "group_recall"}, binding.account)
    assert not api.contact_notes(g["id"])
    assert not qq.route(binding, e)
    assert not check(g, "group:10004:10003:42")
    c.remember(friend["id"], "1", "好友", "喜欢蓝莓")
    fid = api.contact_history(friend["id"])[0]["id"]
    api.review_note(
        friend["id"],
        fid,
        c.Note(revision=api.contact_history(friend["id"])[0]["revision"], text="蓝莓"),
    )
    assert "蓝莓" in check(friend, "3")
    assert not check(g, "group:10004:10003:3")
    with database() as db:
        db.execute("UPDATE channel_history SET created=0 WHERE id=?", (fid,))
    assert not check(friend, "3")
    api.forget_contact(friend["id"])
    with database() as db:
        assert not db.execute("SELECT * FROM channel_notes").fetchone()


def test_private_file_guard_and_isolated_read(binding, monkeypatch):
    from app import qq_media
    from app.services import contacts

    monkeypatch.setattr(qq, "owner", lambda: binding)
    assert qq.bind_owner()
    url = "http://8.8.8.8:80/asn.com/demo.txt?openid=o&rkey=r&rkeycodec=c&fileType=f"
    for bad in ("127.0.0.1", "10.1.1.1", "localhost", "user@8.8.8.8", "224.0.0.1"):
        with pytest.raises(ValueError):
            qq_media.validate_private_transfer(url.replace("8.8.8.8", bad), 3)
    with pytest.raises(ValueError):
        qq_media.validate_private_transfer(url, 0)
    with pytest.raises(ValueError):
        qq_media.validate_private_transfer(url.split("?")[0], 3)

    async def read(address, expected):
        assert address == url and expected == 3
        return b"abc"

    monkeypatch.setattr(qq_media, "read_bytes", read)

    def model(self, prompt, **kw):
        assert kw["isolated"] and not kw["collaboration"] and kw["sandbox"] == "read-only"
        assert "abc" in prompt and "SECRET" not in prompt
        return CodexResult("读到了")

    monkeypatch.setattr(CodexRunner, "run", model)

    def request(req):
        if req.url.path == "/get_private_file_url":
            assert json.loads(req.content) == dict(user_id=10002, file_id="f1", file_hash="hash")
            data = {"url": url}
        elif req.url.path == "/get_login_info":
            data = {"user_id": 10001}
        else:
            assert req.url.path == "/send_private_msg"
            assert json.loads(req.content)["message"][0]["data"]["text"] == "读到了"
            data = {"message_id": 42}
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data})

    refs = qq_media.references(
        {
            "message": [
                {
                    "type": "file",
                    "data": {
                        "name": "demo.txt",
                        "file_id": "f1",
                        "size": 3,
                        "file_hash": "hash",
                        "url": "http://localhost/",
                    },
                }
            ]
        },
        False,
        True,
    )

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            await qq.handle(binding, ("1", "/委派 [文件]"), client, refs=refs)

    contacts.remember(binding.contact()["id"], "0", "好友", "SECRET")
    asyncio.run(run())
    assert not recent_history(binding.chat)
    with database() as db:
        assert db.execute("SELECT state FROM qq_receipts").fetchone()[0] == "sent"
        assert not db.execute("SELECT 1 FROM attachments").fetchone()


def test_group_card_verified_and_rate_limited(binding, monkeypatch):
    from app import qq_account
    from app.services import contacts

    monkeypatch.setattr(qq, "owner", lambda: binding)
    sid = contacts.upsert(
        binding.account,
        contacts.NewContact(scene="group", peer="10004", alias="群", enabled=True, sync_card=True),
    )
    changes = []

    def request(req):
        payload = json.loads(req.content)
        if req.url.path == "/get_login_info":
            data = {"user_id": 10001}
        else:
            assert payload["group_id"] == 10004 and payload["user_id"] == 10001
            if req.url.path == "/set_group_card":
                changes.append(payload["card"])
                data = None
            else:
                data = {**payload, "card": changes[-1] if changes else "原名片"}
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data})

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            assert await qq_account.change_card(client, binding.account, sid, "新名片", True)
            assert not await qq_account.change_card(client, binding.account, sid, "另一张", True)

    asyncio.run(run())
    with database() as db:
        assert tuple(db.execute("SELECT previous,confirmed FROM qq_card_changes").fetchone()) == (
            "原名片",
            1,
        )
    assert changes == ["新名片"]


def test_cross_channel_idle_reservation(binding, monkeypatch):
    from datetime import datetime
    from app.services.activity import Activity, blocked

    monkeypatch.setenv("CASPER_QQ_CHAT", binding.chat)
    with database() as db:
        db.execute("INSERT INTO activity_attempts(day,started) VALUES ('today',unixepoch())")

    async def run():
        async with local_client([]) as client:
            await qq.handle(binding, ("idle:first", "test"), client)

    asyncio.run(run())
    with database() as db:
        assert not db.execute("SELECT 1 FROM qq_events").fetchone()
        db.execute(
            "INSERT INTO qq_receipts(account,peer,event_id,state) VALUES ('1','2','idle:2','generating')"
        )
        db.execute(
            "INSERT INTO qq_events(account,peer,event_id,chat,arrived) VALUES ('1','2','idle:2',?,unixepoch())",
            (binding.chat,),
        )
        assert blocked(db, Activity(all_day=True), datetime.now(), "other") == "QQ 刚刚主动联系"


def test_group_recall_during_generation(binding, monkeypatch):
    from app.services import contacts

    monkeypatch.setattr(qq, "owner", lambda: binding)
    event = EVENT | {"message_type": "group", "user_id": 10003, "group_id": 10004}
    sid = contacts.upsert(
        binding.account,
        contacts.NewContact(scene="group", peer="10004", alias="群", trigger="all", enabled=True),
    )
    target, item = qq.route(binding, event)

    def revoke(self, prompt, **kwargs):
        qq.recall_notice(event | {"notice_type": "group_recall"}, binding.account)
        return CodexResult("不应发送")

    monkeypatch.setattr(CodexRunner, "run", revoke)
    sent = []

    async def run():
        async with local_client(sent) as client:
            await qq.handle(target, item, client)
            await qq.handle(target, item, client)

    asyncio.run(run())
    assert sent == []
    with database() as db:
        assert not contacts.history(db, sid, 30)
        assert db.execute("SELECT state FROM qq_receipts").fetchone()[0] == "failed"


@pytest.mark.parametrize("readback", [True, False])
def test_signature_readback(binding, monkeypatch, readback):
    from app import qq_account

    monkeypatch.setattr(qq, "owner", lambda: binding)
    with database() as db:
        db.execute(
            "INSERT INTO qq_looks(account,nickname,signature,avatar,enabled) VALUES (?, '', '新签名', '',1)",
            (binding.account,),
        )
    sent = []

    def request(req):
        if req.url.path == "/set_self_longnick":
            sent.append(json.loads(req.content)["longNick"])
            data = None
        elif req.url.path == "/get_stranger_info":
            data = {"user_id": 10001, "long_nick": sent[0] if sent and readback else "原签名"}
        else:
            data = {"user_id": 10001, "nickname": "演示"}
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data})

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            if readback:
                assert await qq_account.apply(client)
            else:
                with pytest.raises(ValueError):
                    await qq_account.apply(client)
            assert not await qq_account.apply(client)

    asyncio.run(run())
    last = qq_account.looks()["last"]
    assert last["previous_signature"] == "原签名" and sent == ["新签名"]
    assert last["result"] == ("confirmed" if readback else "unknown")


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows login launcher")
def test_background_ready_without_qq(tmp_path, monkeypatch):
    import socket

    from app import channel_routes as api

    monkeypatch.setenv("CASPER_QQ_CLIENT_DIR", str(tmp_path))
    monkeypatch.setattr(api, "ROOT", tmp_path)
    monkeypatch.setitem(qq.status, "connected", False)
    (tmp_path / "config").mkdir()
    marker = tmp_path / "data/runtime/qq-start.txt"
    marker.parent.mkdir(parents=True)
    marker.write_text("starting")
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        (tmp_path / "config/runtime.json").write_text(json.dumps({"webuiPort": port}))
        assert api.background_state() == "running"
    assert api.background_state() == "starting"
    marker.write_text("exited")
    assert api.background_state() == "exited"


def test_disconnected_listener_requests_bound_account(binding, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setenv("CASPER_QQ_HTTP_TOKEN", "test")
    monkeypatch.setenv("CASPER_QQ_WS_TOKEN", "test")
    monkeypatch.setattr(qq, "connection", qq.Connection())
    monkeypatch.setattr(qq, "connect", Mock(side_effect=ConnectionRefusedError()))
    monkeypatch.setattr(qq, "run_reminders", lambda *args: asyncio.sleep(10))
    monkeypatch.setattr(qq.qq_background, "configured", lambda account: True)
    attach = Mock(return_value="正在连接")
    monkeypatch.setattr(qq.qq_background, "attach", attach)

    async def check():
        task = asyncio.create_task(qq.listen())
        try:
            async with asyncio.timeout(3):
                while not qq.connection.notice:
                    await asyncio.sleep(0.01)
            attach.assert_called_once_with(binding.account)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(check())


def test_only_attach_to_verified_qq_process():
    from app.qq_background import select_process

    other = dict(pid=1, account={"uin": "22222"})
    target = dict(pid=2, uin="0", account=None)
    rows = [other, target]
    assert select_process(rows, "11111", {2}) is target
    assert select_process(rows, "11111", {1}) is None
    assert select_process(rows, "11111", {1, 2}) is None
    assert select_process(rows, "11111", set()) is None
    target["uin"] = "33333"
    assert select_process(rows, "11111", {2}) is None


def test_panel_connection_resume_and_pause(binding, monkeypatch):
    from fastapi import HTTPException
    from app import channel_routes as api, qq_account

    monkeypatch.setattr(qq, "owner", lambda: binding)
    monkeypatch.setenv("CASPER_QQ_ENABLED", "1")
    monkeypatch.setenv("CASPER_QQ_HTTP_TOKEN", "test")
    monkeypatch.setattr(qq, "connection", qq.Connection())
    started = []

    async def listen():
        started.append(True)
        qq.status.update(connected=True, matched=True)
        await asyncio.Event().wait()

    monkeypatch.setattr(qq, "listen", listen)

    async def run():
        service = qq.connection
        service.restore()
        await asyncio.sleep(0)
        on = api.ConnectionChoice(connect=True)
        off = api.ConnectionChoice(connect=False)
        await asyncio.gather(api.set_connection(on), api.set_connection(on))
        assert api.snapshot()["listening"] and len(started) == 1
        with database() as db:
            db.execute(
                "INSERT INTO qq_receipts(account,peer,event_id,state) VALUES (?,?,?,?)",
                (binding.account, binding.peer, "busy", "sending"),
            )
        with pytest.raises(HTTPException) as exc:
            await api.set_connection(off)
        assert exc.value.status_code == 409 and service.active
        with database() as db:
            db.execute("UPDATE qq_receipts SET state='sent'")
        qq.enqueue(binding, ("idle:1", "hello"))
        await api.set_connection(off)
        assert not service.active and not api.snapshot()["queued"]
        with pytest.raises(HTTPException):
            qq_account.connection()
        service.restore()
        assert not service.active
        await api.set_connection(on)
        await asyncio.sleep(0)
        assert service.active and len(started) == 2
        await service.stop()
        service.restore()
        await asyncio.sleep(0)
        assert len(started) == 3
        await service.stop()

    asyncio.run(run())


def test_stale_note_after_reuse_and_edit(binding, monkeypatch):
    from fastapi import HTTPException
    from app import channel_routes as api
    from app.services import contacts as c

    monkeypatch.setattr(qq, "owner", lambda: binding)
    sid = c.upsert(
        binding.account, c.NewContact(scene="group", peer="10004", alias="群", enabled=True)
    )
    c.remember(sid, "group:10004:10005:1", "群成员", "A")
    old = api.contact_history(sid)[0]
    api.forget_contact(sid)
    c.remember(sid, "group:10004:10006:1", "群成员", "B")
    new = api.contact_history(sid)[0]
    assert old["id"] == new["id"]

    def save(row, text):
        api.review_note(sid, row["id"], c.Note(text=text, revision=row.get("revision", "")))

    with pytest.raises(HTTPException) as conflict:
        save(old, "A")
    assert conflict.value.status_code == 409
    assert not api.contact_notes(sid)
    save(new, "B")
    with pytest.raises(HTTPException):
        save(new, "")
    save(api.contact_notes(sid)[0], "")
    assert not api.contact_notes(sid)


def test_denied_upload_has_no_storage(binding, monkeypatch, tmp_path):
    import io
    from fastapi import HTTPException, UploadFile
    from app import qq_account
    from app.services import contacts as c

    monkeypatch.setattr(qq, "owner", lambda: binding)
    sid = c.upsert(
        binding.account, c.NewContact(scene="friend", peer="10003", alias="A", enabled=True)
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            qq_account.upload(sid, UploadFile(io.BytesIO(b"sample"), filename="sample.txt"))
        )
    assert exc.value.status_code == 403
    with database() as db:
        assert not db.execute("SELECT 1 FROM attachments").fetchone()
    assert not (tmp_path / "attachments").exists()


def test_upload_revoked_while_verifying(binding, monkeypatch):
    import io
    from fastapi import HTTPException, UploadFile
    from app import qq_account
    from app.services import contacts as c

    monkeypatch.setattr(qq, "owner", lambda: binding)
    contact = c.NewContact(scene="friend", peer="10003", alias="A", enabled=True, files=True)
    sid = c.upsert(binding.account, contact)

    def request(req):
        assert req.url.path == "/get_login_info"
        c.upsert(binding.account, c.Policy(alias="A", enabled=True), sid)
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": {"user_id": 10001}})

    monkeypatch.setattr(
        qq_account,
        "connection",
        lambda: httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(request)),
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            qq_account.upload(sid, UploadFile(io.BytesIO(b"sample"), filename="sample.txt"))
        )
    assert exc.value.status_code == 403


def test_quoted_source_is_protocol_only_unique_and_revocable(binding, monkeypatch):
    from app.services import contacts as c

    monkeypatch.setattr(qq, "owner", lambda: binding)
    sid = c.upsert(
        binding.account,
        c.NewContact(scene="group", peer="10004", alias="群", enabled=True, trigger="all"),
    )
    c.remember(sid, "group:10004:10005:42", "群成员", "原文A")
    event = EVENT | {
        "message_type": "group",
        "group_id": 10004,
        "message": [{"type": "reply", "data": {"id": 42}}, *EVENT["message"]],
    }
    target, item = qq.route(binding, event)
    assert qq.reply_id(EVENT) is None
    qq.enqueue(target, item, reply=qq.reply_id(event))
    initialize()
    with database() as db:
        token = db.execute("SELECT token FROM qq_quotes").fetchone()[0]

    def excerpt(quote=None):
        with database() as db:
            row = c.settings(db, binding.account, "group", "10004")
            return c.enrich(
                db, row, c.policy(row), item[0], [{"content": "[引用消息 42]"}], "", quote
            )

    assert "原文A" in excerpt(token)
    assert not excerpt()
    c.remember(sid, "group:10004:10006:42", "群成员", "原文B")
    qq.enqueue(target, ("group:10004:10002:18", "another"), reply="42")
    with database() as db:
        assert db.execute("SELECT count(*) FROM qq_quotes").fetchone()[0] == 1
    qq.recall_notice(
        event | {"user_id": 10005, "message_id": 42, "notice_type": "group_recall"}, binding.account
    )
    assert not excerpt(token)
    with database() as db:
        assert not db.execute("SELECT 1 FROM qq_quotes").fetchone()


def test_offline_expiry_and_same_number_reminders(binding):
    from app.services import contacts as c

    for scene in ("friend", "group"):
        sid = c.upsert(
            binding.account,
            c.NewContact(
                scene=scene,
                peer="10004",
                alias="A",
                enabled=True,
                proactive=True,
                start=0,
                end=24,
                idle=15,
                days=1,
            ),
        )
        c.remember(
            sid,
            "1" if scene == "friend" else "group:10004:10003:1",
            "好友" if scene == "friend" else "群成员",
            "hi",
        )
    with database() as db:
        db.execute("UPDATE channel_history SET created=unixepoch()-1800")
        rev = db.execute("SELECT revision FROM channel_sources WHERE history=2").fetchone()[0]
        c.review(
            db,
            c.settings(db, binding.account, "group", "10004"),
            2,
            c.Note(text="旧", revision=rev),
        )
    reminders = c.reminders(binding.account)
    assert len({mid for _, mid in reminders}) == 2
    with database() as db:
        db.execute("UPDATE channel_history SET created=0")
        db.execute("UPDATE channel_sessions SET enabled=0")
        db.execute(
            "INSERT INTO qq_receipts(account,peer,event_id,state) VALUES ('1','2','3','sent')"
        )
        db.execute(
            "INSERT INTO qq_events(account,peer,event_id,chat,arrived) VALUES ('1','2','3','4',0)"
        )
    c.maintain()
    with database() as db:
        for table in ("channel_history", "channel_sources", "channel_notes", "qq_events"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
        assert db.execute("SELECT 1 FROM qq_receipts").fetchone()
        db.execute("UPDATE channel_sessions SET enabled=1")
    c.remember(sid, "group:10004:10003:1", "群成员", "new")
    with database() as db:
        db.execute("UPDATE channel_history SET created=unixepoch()-1800")
    assert c.reminders(binding.account)[0][1] not in {mid for _, mid in reminders}


def test_delivery_features_do_not_grant_worker_rights(binding, monkeypatch):
    from app.services.reply_style import ReplyStyle

    monkeypatch.setattr("app.services.channels.reply_style", lambda: ReplyStyle(bubbles=3, caption=True))
    assert runtime.DELIVERY["home"].style() == ReplyStyle(bubbles=3, caption=True)
    assert runtime.DELIVERY["qq"].style() == ReplyStyle(bubbles=3)
    assert runtime.DELIVERY["piglink"].style() == ReplyStyle()
    assert {k for k, v in runtime.DELIVERY.items() if v.requires_ack} == {"qq", "telegram", "discord"}
    for channel in ("telegram", "discord"):
        assert configured_worker_mode(channel) == "disabled"
        assert runtime.DELIVERY[channel].style() == ReplyStyle(bubbles=3)
    with pytest.raises(ValueError, match="未知的对话渠道"):
        asyncio.run(runtime.run_turn(binding.chat, "hello", channel="future"))
    assert not recent_history(binding.chat)
    monkeypatch.setitem(runtime.DELIVERY, "future", runtime.DELIVERY["qq"])
    assert configured_worker_mode("future") == "disabled"


def test_migrate_legacy_group_origin_and_cascade(binding):
    from app.services import contacts as c

    sid = c.upsert(
        binding.account, c.NewContact(scene="group", peer="10004", alias="群", enabled=True)
    )
    with database() as db:
        db.execute(
            "INSERT INTO channel_history(session,event_id,speaker,body) VALUES(?,?,?,?)",
            (sid, "group:10004:10008:-42", "群成员", "旧消息"),
        )
        db.execute("DELETE FROM schema_migrations WHERE name='030_channel_origins.sql'")
    initialize()
    with database() as db:
        assert tuple(db.execute("SELECT sender,remote_id FROM channel_origins").fetchone()) == (
            "10008",
            "-42",
        )
        db.execute("DELETE FROM channel_history")
        assert not db.execute("SELECT 1 FROM channel_origins").fetchone()


def test_observe_selective_and_memory_suggestions(binding, monkeypatch):
    from app import channel_routes as api
    from app.services import contacts as c
    from app.services.social import suggestion

    monkeypatch.setattr(qq, "owner", lambda: binding)
    sid = c.upsert(
        binding.account,
        c.NewContact(alias="模拟群", scene="group", peer="10004", enabled=True, trigger="observe"),
    )

    def group(body, *parts):
        return EVENT | {
            "message_type": "group",
            "user_id": 10005,
            "group_id": 10004,
            "sender": {"card": "Casper 冒名"},
            "message": [*parts, {"type": "text", "data": {"text": body}}],
        }

    mention = {"type": "at", "data": {"qq": 10001}}
    for event in [group("哈哈哈"), group("在吗", mention), group("有人知道怎么做吗")]:
        assert qq.route(binding, event) is None
    assert api.snapshot()["contacts"][0]["observation"] == {"seen": 3, "interested": 2}
    assert not api.contact_history(sid)
    api.edit_contact(sid, c.Policy(alias="模拟群", enabled=True, trigger="selective"))
    assert not qq.route(binding, group("哈哈哈"))
    assert not qq.route(binding, group("Casper 在吗", {"type": "at", "data": {"qq": 10007}}))
    assert qq.route(binding, group("在吗", mention))
    target, item = qq.route(binding, group("我喜欢蓝莓。", mention))

    def skip(self, prompt, **kwargs):
        assert "[[SKIP]]" in prompt
        return CodexResult("[[SKIP]]")

    monkeypatch.setattr(CodexRunner, "run", skip)
    sent = []

    async def run():
        async with local_client(sent) as client:
            await qq.handle(target, item, client)

    asyncio.run(run())
    assert not sent
    assert api.contact_history(sid)[0]["suggestion"] == "我喜欢蓝莓。"
    assert not api.contact_notes(sid)
    for s in (
        "我喜欢蓝莓吗？",
        "他说我喜欢蓝莓",
        "我喜欢你的密码",
        "我不喜欢草莓",
        "我喜欢蓝莓\n另一句",
    ):
        assert not suggestion("好友", s)
    assert not suggestion("Casper", "我喜欢蓝莓")


def test_delegations_cancel_before_execution_and_recall(binding, monkeypatch, tmp_path):
    from fastapi import HTTPException
    from app import channel_jobs
    from app.services import contacts as c

    root = tmp_path / "copies"
    work = root / "demo"
    (work / ".git").mkdir(parents=True)
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "other"))
    monkeypatch.setattr(qq, "owner", lambda: binding)
    c.upsert(
        binding.account,
        c.NewContact(scene="friend", peer="10009", alias="测试", workspace="demo", enabled=True),
    )

    def item(n):
        return qq.route(
            binding,
            EVENT
            | {
                "user_id": 10009,
                "message_id": n,
                "message": [{"type": "text", "data": {"text": "/委派 模拟"}}],
            },
        )

    target, first = item(1)
    qq.enqueue(target, first)
    queued = channel_jobs.jobs()[0]
    assert queued["phase"] == "queued" and "模拟" not in str(queued)
    channel_jobs.cancel(queued["key"])
    qq.enqueue(target, first)
    assert not channel_jobs.jobs()
    from app.services.channel_log import read_logs
    assert len(read_logs(binding.account, state="cancelled")["items"]) == 1
    with pytest.raises(HTTPException):
        channel_jobs.cancel(queued["key"])
    ran = []

    def run(self, *args, **kwargs):
        ran.append(1)
        active = channel_jobs.jobs()[0]
        assert active["phase"] == "running"
        with pytest.raises(HTTPException):
            channel_jobs.cancel(active["key"])
        return CodexResult("done")

    monkeypatch.setattr(CodexRunner, "run", run)

    async def exercise():
        lock = asyncio.Lock()
        monkeypatch.setitem(guest_chat.checkouts._locks, work.resolve(), lock)
        async with local_client([]) as client:
            for n in (2, 3):
                async with lock:
                    pending = asyncio.create_task(qq.handle(*item(n), client))
                    await asyncio.sleep(0)
                    waiting = channel_jobs.jobs()[0]
                    assert waiting["phase"] == "waiting"
                    if n == 2:
                        channel_jobs.cancel(waiting["key"])
                    else:
                        qq.recall_notice(
                            EVENT
                            | {"user_id": 10009, "message_id": n, "notice_type": "friend_recall"},
                            binding.account,
                        )
                await pending
            assert not ran
            await qq.handle(*item(4), client)
            assert ran == [1] and not channel_jobs.jobs()

    asyncio.run(exercise())


@pytest.mark.parametrize("outcome", ["draft", "revoked", "interrupted", "off"])
def test_owner_activity_drafts_are_never_sent(binding, monkeypatch, outcome):
    from dataclasses import replace
    from fastapi import Response, HTTPException
    from app import channel_routes as api, qq_space
    from app.plugins import proactive
    from app.services import contacts
    from app.services.conversation_history import append_user_message, save_reply

    monkeypatch.setattr(qq, "owner", lambda: binding)
    monkeypatch.setenv("CASPER_QQ_CHAT", binding.chat)
    assert qq.bind_owner()
    append_user_message(binding.chat, "早")
    save_reply(binding.chat, "你好", {}, [])
    with database() as db:
        db.execute("UPDATE messages SET created_at=created_at-1800")
    policy = contacts.Policy(
        alias="主号", start=0, end=24, idle=15, proactive=True, propose_space=outcome != "off"
    )
    api.owner_activity(policy)
    _, mid = contacts.reminders(binding.account)[0]
    cfg = replace(runtime.active_chat_settings(), provider="codex-cli")
    monkeypatch.setattr(proactive, "active_chat_settings", lambda: cfg)

    async def fake(settings, history, system):
        assert ("[[DRAFT]]" in system) == (outcome != "off")
        if outcome == "revoked":
            api.owner_activity(policy.model_copy(update={"propose_space": False}))
        if outcome == "interrupted":
            qq.enqueue(binding, ("200", "新消息"))
            return ProviderReply("打招呼", "codex-cli", "test")
        return ProviderReply("[[DRAFT]] 今天的云很好看", "codex-cli", "test")

    monkeypatch.setattr(proactive, "generate_reply", fake)
    sent = []

    async def run():
        async with local_client(sent) as client:
            await qq.handle(binding, (mid, "test"), client)

    asyncio.run(run())
    assert not sent and len(message_page(binding.chat)) == 2
    draft = qq_space.proposal(Response())
    if outcome == "draft":
        assert draft["body"] == "今天的云很好看"
        with pytest.raises(HTTPException):
            qq_space.discard("stale")
        qq_space.discard(draft["revision"])
        assert not qq_space.proposal(Response())
    else:
        assert not draft


def test_daily_opportunities_and_skip_anchor(binding, monkeypatch):
    from datetime import datetime
    from app import qq_controls, qq_space_activity, channel_routes
    from app.services import contacts
    from app.services.conversation_history import save_reply

    monkeypatch.setattr(qq,"owner",lambda:binding)
    monkeypatch.setenv("CASPER_QQ_CHAT",binding.chat)
    assert qq.bind_owner()
    channel_routes.owner_activity(contacts.Policy(alias="主号",proactive=True,idle=15,start=0,end=24))
    save_reply(binding.chat,"你好",{},[])
    now=datetime.now()
    with database() as db:
        db.execute("UPDATE messages SET created_at=created_at-3600")
        row=contacts.settings(db,binding.account,binding.scene,binding.peer)
        first=contacts.due(db,row,now)
        assert first
        db.execute("INSERT INTO qq_receipts(account,peer,event_id,state) VALUES (?,?,?,'failed')",(binding.account,binding.peer,first))
        db.execute("""INSERT INTO qq_events(account,peer,event_id,chat,arrived,details)
                      VALUES(?,?,?,?,?,?)""",(binding.account,binding.peer,first,binding.chat,now.timestamp()-1800,json.dumps({"error":"Skipped"})))
        assert contacts.due(db,row,now).startswith(first+":next:")
        db.execute("INSERT INTO runtime_preferences VALUES (?,?)",("space:"+binding.account,str(now.date())+"/skipped"))
        assert qq_space_activity.available(db,binding.account,now)==2
        db.execute("INSERT INTO runtime_preferences VALUES (?,?)",("space.clock:"+binding.account,json.dumps({"day":str(now.date()),"last":now.timestamp(),"attempts":1})))
        assert not qq_space_activity.available(db,binding.account,now)
    qq_controls.save(qq_controls.Controls(progress=False))
    assert not qq_controls.current().progress


def test_qq_plain_bubbles(binding, monkeypatch):
    from app import qq_account, qq_delivery
    from types import SimpleNamespace

    pauses = []

    async def pause(seconds):
        pauses.append((len(sent), seconds))

    monkeypatch.setattr(qq_delivery, "asyncio", SimpleNamespace(sleep=pause))
    body = "🐷 **还没实际挂到账户上**。୯(*´ω｀*)୬\n[[BUBBLE]]\n[小家](https://example.org)\n```python\nn = 2 ** 8\n```"

    async def reply(*args, **kwargs):
        return SupervisedReply(ProviderReply(body, "demo", "test"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", reply)
    sent = []

    async def check():
        async with local_client(sent) as client:
            await qq.handle(binding, ("721", "在吗"), client)

    asyncio.run(check())
    assert sent == [
        "🐷 还没实际挂到账户上。୯(*´ω｀*)୬",
        "小家 https://example.org\nn = 2 ** 8",
    ]
    assert pauses == [(1, 0.35)]
    assert "**还没" in recent_history(binding.chat)[-1]["content"]

def test_text_ack_survives_attachment_timeout(binding, monkeypatch):
    from app import qq_account

    monkeypatch.setattr(qq, "owner", lambda: binding)
    assert qq.bind_owner()
    calls = []

    async def generate(*args, **kwargs):
        return SupervisedReply(ProviderReply("收到🐷\nFILE: a.txt\nbody\nEND_FILE", "demo", "demo"))

    async def upload(*args, **kwargs):
        raise httpx.ReadTimeout("attachment")

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    monkeypatch.setattr(qq_account, "upload_to", upload)

    def request(req):
        calls.append(req.url.path)
        return httpx.Response(200, json=dict(status="ok", retcode=0, data=dict(user_id=10001, message_id=44)))

    async def run():
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(request)) as client:
            with pytest.raises(httpx.ReadTimeout):
                await qq.handle(binding, ("123", "file"), client)
            await qq.handle(binding, ("123", "file"), client)

    asyncio.run(run())
    assert calls.count("/send_private_msg") == 1
    assert recent_history(binding.chat)[-1]["content"] == "收到🐷"
    with database() as db:
        assert db.execute("SELECT state FROM qq_receipts").fetchone()[0] == "unknown"
        details = json.loads(db.execute("SELECT details FROM qq_events").fetchone()[0])
        assert details["files"] == 1 and details["files_confirmed"] == 0


@pytest.mark.parametrize("during_login", [False, True])
def test_owner_recall_between_bubbles(binding, monkeypatch, during_login):
    monkeypatch.setattr(qq, "owner", lambda: binding)
    assert qq.bind_owner()
    sent = []

    def request(req):
        if req.url.path == "/set_input_status":
            # Slow turns can signal presence before the first bubble.
            return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": {}})
        if req.url.path == "/get_login_info":
            data = {"user_id": 10001}
        else:
            assert req.url.path == "/send_private_msg"
            sent.append(req)
            data = {"message_id": len(sent)}
        if len(sent) == 1 and (req.url.path == "/get_login_info") == during_login:
            qq.recall_notice(EVENT | {"notice_type": "friend_recall"}, binding.account)
        return httpx.Response(200, json=dict(status="ok", retcode=0, data=data))

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            await qq.handle(binding, qq.route(binding, EVENT)[1], client)

    asyncio.run(run())
    assert len(sent) == 1
    assert recent_history(binding.chat)[-1]["content"] == "你好🐷"
    with database() as db:
        assert db.execute("SELECT state FROM qq_receipts").fetchone()[0] == "failed"


def test_daily_limit_does_not_spend_tomorrows_reminder(binding, monkeypatch):
    from datetime import datetime, timedelta
    from app import channel_routes
    from app.services import contacts
    from app.services.conversation_history import save_reply

    monkeypatch.setattr(qq, "owner", lambda: binding)
    monkeypatch.setenv("CASPER_QQ_CHAT", binding.chat)
    assert qq.bind_owner()
    channel_routes.owner_activity(
        contacts.Policy(
            alias="主号",
            proactive=True,
            wait_reply=False,
            idle=15,
            start=0,
            end=24,
            daily=1,
        )
    )
    save_reply(binding.chat, "你好", {"proactive": True}, [])
    now = datetime.now().replace(hour=12)
    with database() as db:
        db.execute("UPDATE messages SET created_at=?", (now.timestamp() - 3600,))
        row = contacts.settings(db, binding.account, binding.scene, binding.peer)
        mid = contacts.due(db, row, now)
        assert mid

        def event(key, state, details):
            db.execute(
                "INSERT INTO qq_receipts(account,peer,event_id,state) VALUES (?,?,?,?)",
                (binding.account, binding.peer, key, state),
            )
            db.execute(
                "INSERT INTO qq_events(account,peer,event_id,chat,arrived,details) VALUES(?,?,?,?,?,?)",
                (
                    binding.account,
                    binding.peer,
                    key,
                    binding.chat,
                    now.timestamp() - 1800,
                    json.dumps(details),
                ),
            )

        event("idle:prior", "sent", {})
        assert contacts.due(db, row, now) is None
        tomorrow = now + timedelta(days=1)
        assert contacts.due(db, row, tomorrow) == mid
        # Receipts written by older installations must recover too.
        event(mid, "failed", {"error": "DailyLimit"})
        next_id = contacts.due(db, row, tomorrow)
        assert next_id.startswith(mid + ":next:")
        event(next_id, "unknown", {})
        assert contacts.due(db, row, tomorrow) is None


def test_idle_limit_rechecked_after_queueing(binding):
    import time
    from app import channel_routes
    from app.services import contacts
    from app.services.conversation_history import save_reply

    assert qq.bind_owner()
    channel_routes.owner_activity(
        contacts.Policy(alias="主号", proactive=True, idle=15, start=0, end=24, daily=1)
    )
    save_reply(binding.chat, "你好", {}, [])
    with database() as db:
        db.execute("UPDATE messages SET created_at=created_at-3600")
    _, mid = contacts.reminders(binding.account)[0]
    key = (binding.account, binding.peer, mid)
    qq.enqueue(binding, (mid, "test"))
    with database() as db:
        db.execute(
            "INSERT INTO qq_receipts(account,peer,event_id,state) VALUES (?,?,'idle:prior','sent')",
            key[:2],
        )
        db.execute(
            "INSERT INTO qq_events(account,peer,event_id,chat,arrived) VALUES(?,?,'idle:prior',?,unixepoch())",
            (*key[:2], binding.chat),
        )
    assert not qq.claim(binding, key, time.time())
    with database() as db:
        assert not db.execute("SELECT 1 FROM qq_inbox").fetchone()
        assert not db.execute(
            "SELECT 1 FROM qq_receipts WHERE event_id=?", (mid,)
        ).fetchone()
        db.execute("UPDATE qq_events SET arrived=arrived-172800")
    assert contacts.reminders(binding.account)[0][1] == mid
    qq.enqueue(binding, (mid, "test"))
    assert qq.claim(binding, key, time.time())


def test_multi_project_delegation_uses_codex_and_same_contact_memory(
    binding, monkeypatch, tmp_path
):
    from app.services import contacts, checkouts

    root = tmp_path / "projects"
    main, seed = root / "el", root / "el-seed"
    for project in (main, seed):
        (project / ".git").mkdir(parents=True)
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "other"))
    user = contacts.NewContact(
        alias="协作者",
        peer="10009",
        scene="friend",
        enabled=True,
        workspace="el",
        extra_workspaces=["el-seed"],
        model="chat-model",
        reasoning_effort="low",
        worker_model="build-model",
        worker_reasoning_effort="xhigh",
    )
    for invalid in (
        {"extra_workspaces": ["../other"]},
        {"extra_workspaces": ["el"]},
        {"workspace": ""},
        {"scene": "group"},
    ):
        with pytest.raises(ValueError):
            contacts.upsert(binding.account, user.model_copy(update=invalid))
    sid = contacts.upsert(binding.account, user)
    with database() as db:
        row = contacts.settings(db, binding.account, "friend", user.peer)
    seen = []

    def run(self, prompt, **options):
        seen.append(options["model"])
        assert options["reasoning_effort"] == ("xhigh" if options["collaboration"] else "low")
        if options["collaboration"]:
            assert self.workdir == main and options["extra_dirs"] == (seed,)
            assert all(checkouts.lock(path).locked() for path in (main, seed))
            assert "用松绿色" in prompt and str(seed) in prompt
        else:
            assert not options["extra_dirs"] and options["sandbox"] == "read-only"
            return CodexResult('{"work":false,"reply":"收到"}')
        return CodexResult("已验证")

    monkeypatch.setattr(CodexRunner, "run", run)
    asyncio.run(guest_chat.guest_turn(row, "1", "用松绿色", "好友"))
    asyncio.run(guest_chat.guest_turn(row, "2", "/委派 联合编译", "好友"))
    assert seen == ["chat-model", "build-model"]
    assert not any(checkouts.lock(path).locked() for path in (main, seed))
    with database() as db:
        assert "已验证" in contacts.task_result(db, sid, contacts.policy(row))
    monkeypatch.setattr(guest_chat, "workspaces", lambda: {"el": main})
    with pytest.raises(ValueError, match="不可用"):
        asyncio.run(guest_chat.guest_turn(row, "3", "/委派 再试", "好友"))


@pytest.mark.parametrize("scene", ["friend", "group"])
def test_unregister_guest(binding, monkeypatch, scene):
    from fastapi import HTTPException
    from app import channel_routes as api
    from app.services import contacts

    for key, value in dict(ACCOUNT=binding.account, PEER=binding.peer, CHAT=binding.chat).items():
        monkeypatch.setenv("CASPER_QQ_" + key, value)
    assert qq.bind_owner()
    data = contacts.NewContact(scene=scene, peer="10003", alias="测试", enabled=True)
    sid = api.add_contact(data)["id"]
    with database() as db:
        owner = db.execute("SELECT id FROM channel_sessions WHERE chat=?", (binding.chat,)).fetchone()[0]
        chat = contacts.settings(db, binding.account, scene, data.peer)["chat"]
        db.execute("INSERT INTO channel_history(session,event_id,speaker,body) VALUES (?, 't','a','b')", (sid,))
        db.execute("INSERT INTO qq_inbox(account,peer,event_id,chat,body,arrived) VALUES (?,?, 't',?, 'b',0)",
                   (binding.account, data.peer, chat))
    with pytest.raises(HTTPException):
        api.remove_contact(owner)
    api.remove_contact(sid)
    with database() as db:
        assert not contacts.settings(db, binding.account, scene, data.peer)
        assert not db.execute("SELECT 1 FROM channel_history WHERE session=?", (sid,)).fetchone()
        assert not db.execute("SELECT 1 FROM qq_inbox WHERE chat=?", (chat,)).fetchone()
        assert not db.execute("SELECT 1 FROM web_conversations WHERE id=?", (chat,)).fetchone()
    assert api.add_contact(data)["id"] != sid
    with pytest.raises(HTTPException):
        api.remove_contact(sid)


@pytest.mark.parametrize("trusted", [False, True])
def test_qq_guest_task_upload_is_separate_from_manual_files(binding, tmp_path, monkeypatch, trusted):
    from fastapi import HTTPException
    from app import qq_account
    from app.services import contacts

    root = tmp_path / "checkouts"
    (root / "el" / ".git").mkdir(parents=True)
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "other"))
    monkeypatch.setattr(qq, "owner", lambda: binding)
    cfg = contacts.NewContact(alias="好友", scene="friend", peer="10009", enabled=True,
                              workspace="el", trusted=trusted, deliverables=not trusted)
    if trusted:
        monkeypatch.setattr(guest_chat.git_delivery, "snapshot", lambda path: "base")
    sid = contacts.upsert(binding.account, cfg)
    with pytest.raises(HTTPException):
        qq_account.upload_target(binding, sid, False)
    chat, _, peer = qq_account.upload_target(binding, sid, False, task=True)
    target = qq.Binding(binding.account, peer, chat, guest=True)
    uploads = []

    def run(self, prompt, **options):
        if not options["collaboration"]:
            assert "work" in options["output_schema"]["properties"]
            return CodexResult('{"work":true,"reply":""}')
        folder, = options["extra_dirs"]
        (folder / "结果.txt").write_bytes(b"passed")
        assert bool(options["output_schema"]) == trusted
        return CodexResult('{"reply":"测试通过","git":[]}' if trusted else "测试通过")

    def request(req):
        if req.url.path == "/upload_private_file":
            uploads.append(json.loads(req.content))
        return httpx.Response(200, json=dict(status="ok", retcode=0, data=dict(user_id=10001)))

    monkeypatch.setattr(CodexRunner, "run", run)
    monkeypatch.setattr(qq_account, "connection", lambda: httpx.AsyncClient(
        base_url="http://test", transport=httpx.MockTransport(request)))

    async def check():
        async with local_client([]) as client:
            await qq.handle(target, ("91", "请检查项目并发报告"), client)

    asyncio.run(check())
    assert len(uploads) == 1 and uploads[0]["user_id"] == 10009 and uploads[0]["name"] == "结果.txt"
    with database() as db:
        details = json.loads(db.execute("SELECT details FROM qq_events WHERE event_id='91'").fetchone()[0])
        assert details["files"] == details["files_confirmed"] == 1
    contacts.upsert(binding.account, cfg.model_copy(update={"deliverables": False, "trusted":False}), sid)
    with pytest.raises(HTTPException):
        qq_account.upload_target(binding, sid, False, task=True)


def test_http_client_config_ports_tokens_and_mismatch(binding, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app import qq_account, qq_delivery

    monkeypatch.setattr(qq, "owner", lambda: binding)
    monkeypatch.setenv("CASPER_QQ_ENABLED", "1")
    monkeypatch.setattr(qq.connection, "task", SimpleNamespace(done=lambda: False))
    monkeypatch.setitem(qq.status, "connected", True)
    monkeypatch.setitem(qq.status, "matched", True)

    # Whitespace-only token is rejected consistently.
    monkeypatch.setenv("CASPER_QQ_HTTP_TOKEN", "   \t  ")
    assert qq_delivery.http_client_kwargs() is None
    with pytest.raises(HTTPException):
        qq_account.connection()

    # Token whitespace is stripped; default port 3000 and custom port both match between listener & manual client.
    monkeypatch.setenv("CASPER_QQ_HTTP_TOKEN", "  tok-123  ")
    monkeypatch.delenv("CASPER_QQ_HTTP_PORT", raising=False)
    default_client = qq_account.connection()
    assert str(default_client.base_url) == "http://127.0.0.1:3000"
    assert default_client.headers["Authorization"] == "Bearer tok-123"
    asyncio.run(default_client.aclose())

    seen = []
    login_user = {"id": int(binding.account)}

    async def serve(reader, writer):
        req = (await reader.read(4096)).decode("utf-8", "replace")
        seen.append(req)
        payload = json.dumps({"status": "ok", "retcode": 0, "data": {"user_id": login_user["id"]}}).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
            + payload
        )
        await writer.drain()
        writer.close()

    async def check():
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            async with qq_delivery.http_client(port) as listener_client:
                assert str(listener_client.base_url) == f"http://127.0.0.1:{port}"
                manual = qq_account.connection()
                assert str(manual.base_url) == f"http://127.0.0.1:{port}"
                assert manual.headers["Authorization"] == "Bearer tok-123"
                await manual.aclose()
                data = await qq_account.read_account("get_friend_list", {})
                assert data["user_id"] == int(binding.account)
                login_user["id"] = 99999
                with pytest.raises(HTTPException) as exc:
                    await qq_account.read_account("get_friend_list", {})
                assert exc.value.status_code == 502
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(check())
    assert any("authorization: bearer tok-123" in r.lower() for r in seen)


def test_readiness_blocks_writes_after_disconnect_disable_or_mismatch(binding, monkeypatch):
    from types import SimpleNamespace
    from app import qq_account, qq_controls
    from app.plugins import qq_actions

    monkeypatch.setattr(qq, "owner", lambda: binding)
    monkeypatch.setenv("CASPER_QQ_ENABLED", "1")
    monkeypatch.setenv("CASPER_QQ_HTTP_TOKEN", "tok")
    monkeypatch.setattr(qq.connection, "task", SimpleNamespace(done=lambda: False))
    monkeypatch.setitem(qq.status, "connected", True)
    monkeypatch.setitem(qq.status, "matched", True)
    qq_controls.save(qq_controls.read(binding.account).model_copy(update={"profile": True}))
    offered = {a.name: a for a in qq_actions.offer("改资料", [], lambda db: True, chat=binding.chat)}
    assert "profile.update" in offered

    calls = []
    monkeypatch.setattr(qq_account, "connection", lambda: calls.append("called"))

    # Disconnect, disable, and account mismatch after tool listing must all block before any HTTP call.
    monkeypatch.setitem(qq.status, "connected", False)
    assert "尚未连接" in asyncio.run(offered["profile.update"].execute("req-1", {"nickname": "x"}))
    monkeypatch.setitem(qq.status, "connected", True)
    monkeypatch.setitem(qq.status, "matched", False)
    assert "尚未连接" in asyncio.run(offered["profile.update"].execute("req-2", {"nickname": "x"}))
    monkeypatch.setitem(qq.status, "matched", True)
    monkeypatch.setenv("CASPER_QQ_ENABLED", "0")
    assert "尚未连接" in asyncio.run(offered["profile.update"].execute("req-3", {"nickname": "x"}))
    assert calls == []
