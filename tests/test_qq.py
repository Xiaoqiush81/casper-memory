import asyncio
import json
from contextlib import suppress

import httpx
import pytest
from websockets.asyncio.server import serve

from app import qq
from app.db import database, initialize
from app.services import runtime
from app.services.conversation_history import create_conversation, message_page
from app.services.orchestration import SupervisedReply
from app.services.providers import ProviderReply

EVENT = dict(post_type="message", message_type="private", sub_type="friend",
             self_id=10001, user_id=10002, message_id=-17,
             message=[{"type": "text", "data": {"text": "在吗"}}])


@pytest.fixture
def binding(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "life")
    monkeypatch.setenv("CASPER_SEMANTIC", "0")
    monkeypatch.setenv("CASPER_CODEX_MODE", "workspace-write")
    initialize(tmp_path / "casper.db")
    with database() as db:
        db.execute("INSERT INTO runtime_preferences VALUES ('bubbles', '2')")

    async def generate(*args, **kwargs):
        assert kwargs["worker_mode"] == "disabled"
        return SupervisedReply(ProviderReply("你好🐷\n[[BUBBLE]]\n[CQ:at,qq=all]", "demo", "test"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    return qq.Binding("10001", "10002", create_conversation("QQ test")["id"])


def test_private_text_only():
    binding = qq.Binding("10001", "10002", "chat")
    assert binding.incoming(EVENT) == ("-17", "在吗")
    for change in (dict(post_type="message_sent"), dict(message_type="group"), dict(sub_type="other"),
                   dict(user_id=10001), dict(user_id=10003), dict(self_id=10004), dict(message_id=None),
                   dict(message="raw"), dict(message=EVENT["message"] + [{"type": "image"}])):
        assert binding.incoming(EVENT | change) is None


def test_onebot_loopback(binding, monkeypatch):
    for key, value in dict(ACCOUNT=binding.account, PEER=binding.peer, CHAT=binding.chat,
                           HTTP_TOKEN="test-http", WS_TOKEN="test-ws").items():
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
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" +
                         json.dumps(dict(status="ok", retcode=0, data=data)).encode())
            await writer.drain()
            writer.close()

        async def events(socket):
            assert socket.request.headers["Authorization"] == "Bearer test-ws"
            for event in (EVENT, EVENT, EVENT | {"message_id": 18}):
                await socket.send(json.dumps(event))
            while len(replies) < 4 and socket.close_code is None:
                await asyncio.sleep(.01)
            done.set()

        async with await asyncio.start_server(api, "127.0.0.1", 0) as http, serve(events, "127.0.0.1", 0) as ws:
            task = asyncio.create_task(qq.listen(http_port=http.sockets[0].getsockname()[1],
                                                 ws_port=ws.sockets[0].getsockname()[1]))
            try:
                await asyncio.wait_for(done.wait(), 8)
                assert replies == ["你好🐷", "[CQ:at,qq=all]"] * 2
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    asyncio.run(run())
    assert len(message_page(binding.chat)) == 4


@pytest.mark.parametrize("wrong_account", [False, True])
def test_no_retry_after_uncertain_send_or_account_mismatch(binding, wrong_account):
    sent = []

    def request(req):
        if req.url.path == "/get_login_info":
            return httpx.Response(200, json=dict(status="ok", retcode=0, data={"user_id": 10001 + wrong_account}))
        sent.append(req)
        if len(sent) == 1:
            return httpx.Response(200, json=dict(status="ok", retcode=0, data={"message_id": 11}))
        raise httpx.ReadTimeout("unknown")

    async def run():
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(request)) as client:
            with pytest.raises(ValueError if wrong_account else httpx.ReadTimeout):
                await qq.handle(binding, EVENT, client)
            await qq.handle(binding, EVENT, client)

    asyncio.run(run())
    assert len(sent) == (0 if wrong_account else 2)
    with database() as db:
        assert db.execute("SELECT state FROM qq_receipts").fetchone()[0] == ("failed" if wrong_account else "unknown")
