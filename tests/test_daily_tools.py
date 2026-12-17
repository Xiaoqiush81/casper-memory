import asyncio
import io
import json

import httpx
import pytest

from app import qq, qq_account, qq_media
from app.bots.transport import telegram_message
from app.db import initialize, database
from app.plugins import actions, enabled_plugins, set_enabled, voice
from app.plugins.space_tools import Space
from app.services.attachments import attachment_path, save_attachment


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,snow,voice")
    monkeypatch.setattr(qq, "enabled", lambda: True)
    monkeypatch.setattr(qq, "owner", lambda: qq.Binding("12345", "67890", "main"))
    initialize()
    return tmp_path


@pytest.mark.parametrize("provider", ["elevenlabs", "minimax", "minimax-global"])
def test_voice_delivery(local, monkeypatch, provider):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "example-eleven")
    monkeypatch.setenv("MINIMAX_API_KEY", "example-mini")
    monkeypatch.setenv("CASPER_VOICE_PROVIDER", provider)
    monkeypatch.setenv("CASPER_VOICE_ID", "voice-one")
    audio = b"ID3\x00test"
    calls = []

    def request(req):
        calls.append(req.url.path)
        if req.url.path.endswith("speech-to-text"):
            assert b"scribe_v2" in req.content and audio in req.content
            return httpx.Response(200, json={"text": "听见了"})
        data = json.loads(req.content)
        assert data["text"] == "早上好"
        if provider == "elevenlabs":
            assert req.headers["xi-api-key"] == "example-eleven"
            assert req.url.path.endswith("/voice-one")
            return httpx.Response(200, content=audio)
        assert req.headers["Authorization"] == "Bearer example-mini"
        assert data["voice_setting"]["voice_id"] == "voice-one"
        return httpx.Response(200, json={"data": {"audio": audio.hex()}})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(request)))
    assert "example-" not in str(voice.settings())
    assert asyncio.run(voice.transcribe(audio, "a.mp3")) == "听见了"
    tool = voice.offer("", [], lambda db: True, chat="home")
    args = {"text": "早上好"}
    call = {"action": "call", "name": tool.name, "args": args}
    other = actions.Action("demo", "", lambda *_: pytest.fail("mixed calls must not run"))
    tools = {tool.name: tool, other.name: other}
    batch = {"calls": [call, {**call, "name": other.name}]}
    assert asyncio.run(actions.dispatch(tools, "r", json.dumps(batch))).kind == "rejected"
    result = asyncio.run(actions.dispatch(tools, "r", json.dumps(call)))
    assert result.kind == "reply"
    assert result.text == args["text"] and result.attachments[0].target == "voice"
    assert attachment_path(result.attachments[0].asset).read_bytes() == audio
    assert "处理" in asyncio.run(tool.execute("r", args)) and len(calls) == 2
    set_enabled("voice", False)
    assert "voice" not in enabled_plugins(tools=True)
    with pytest.raises(ValueError):
        asyncio.run(voice.transcribe(audio, "a.mp3"))


def test_audio_and_forwards(local):
    msg = {"chat": {"id": 1, "type": "private"}, "from": {"id": 1}, "message_id": 4,
           "voice": {"file_id": "ogg1"}, "reply_to_message": {"text": "之前"}}
    incoming = telegram_message(msg, "")
    assert incoming.media[0].name == "voice.ogg" and incoming.quote == "之前"
    event = {"message": [{"type": "record", "data": {"file": "abc"}},
                         {"type": "forward", "data": {"id": "def"}}]}
    refs = qq_media.references(event, True, True)
    assert [r["kind"] for r in refs] == ["record", "forward"]
    assert not qq_media.references(event, False, False)
    text = qq_media.forward_text({"messages": [{"sender": {"nickname": "甲"}, "content": [
        {"type": "text", "data": {"text": "原文"}}, {"type": "image", "data": {}}]}]})
    assert "甲 · 原文[图片]" in text
    assert save_attachment(io.BytesIO(b"OggS\x00audio"), "voice.ogg")["media_type"] == "audio/ogg"


def test_snow_directory_authority_and_receipt(local, monkeypatch):
    requests = []

    def respond(req):
        method = req.url.path[1:]
        if method == "get_login_info":
            data = {"user_id": 12345}
        else:
            requests.append((method, json.loads(req.content)))
            data = {"message_id": -88}
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data})

    monkeypatch.setattr(qq_account, "connection", lambda: httpx.AsyncClient(
        base_url="http://test", transport=httpx.MockTransport(respond)))
    offered = actions.offers("查消息", [], lambda db: True, chat="home")
    read, act = offered["snow.read"], offered["snow.act"]
    def invoke(tool, name, **params):
        return asyncio.run(actions.invoke(tool, "turn", {"method": name, "params": json.dumps(params)})).text
    assert "friend_poke" in invoke(read, "消息")
    for name in ("get_credentials", "get_recent_contact", "delete_msg", "get_clientkey"):
        assert "目录" in invoke(read, name)
    assert "参数" in invoke(act, "friend_poke", file="invalid")
    assert not requests
    assert "受理" in invoke(act, "friend_poke", user_id="主号")
    assert "提交过" in invoke(act, "friend_poke", user_id="主号")
    assert requests == [("friend_poke", {"user_id": 67890})]
    set_enabled("account", False)
    assert "friend_poke" in invoke(read, "消息")
    assert "snow.act" in actions.offers("", [], lambda db: True, chat="home")
    set_enabled("snow", False)
    assert "snow.read" not in actions.offers("", [], lambda db: True, chat="home")
    assert "变化" in invoke(read, "get_group_list")
    with database() as db:
        assert db.execute("SELECT count(*) FROM activity_attempts WHERE outcome='accepted'").fetchone()[0] == 1


def test_vision_is_not_forwarded(local, monkeypatch):
    async def image(rows, number):
        assert number == 2 and rows == ["one", "two"]
        return "picture-id"
    monkeypatch.setattr(qq_media, "vision_picture", image)
    space = Space(qq.owner(), lambda db: True)
    post = space.keep("p", ("66666", {"images": ["one", "two"]}, None))
    result = asyncio.run(space.read("r", {"view": "详情", "post": post, "picture": 2}))
    assert result.vision == ("picture-id",) and not result.attachments


def test_voice_settings_are_private(local, monkeypatch):
    import sys
    if sys.platform != "win32":
        pytest.skip("Windows credential vault")
    from app.services import provider_profiles

    monkeypatch.setattr(provider_profiles, "ROOT", local)
    monkeypatch.setenv(voice.CONFIG, "")
    voice.configure(voice.Setup(provider="minimax", mini="example-secret", voice_id="demo"))
    assert voice.settings()["speak"] and voice.config()["mini"] == "example-secret"
    assert "example-secret" not in (local / ".env").read_text()
    assert "example-secret" not in str(voice.settings())
    voice.configure(voice.Setup(provider="minimax", voice_id="changed"))
    assert voice.config()["mini"] == "example-secret"
    voice.configure(voice.Setup(provider="minimax", clear=True))
    assert not voice.settings()["speak"]


def test_shared_music_and_malformed_card():
    meta = {"music":{"title":"歌名","desc":"歌手","jumpUrl":"https://example.org/music"}}
    note = qq_media.card_text(json.dumps({"meta":meta}))
    assert "歌名" in note and "https://example.org/music" in note
    assert "未解析" in qq_media.card_text("{broken")


def test_original_link_echo_is_bound_to_recipient():
    from app.qq_space_actions import verified_link
    segments = [{"type":"text", "data":{"text":"https://example.org/p"}}]
    params = {"user_id":67890,"message":segments}
    async def run(peer):
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"status":"ok", "retcode":0, "data":{
                "message_id":-3, "message_type":"private", "user_id":12345, "target_id":peer,
                "message":segments}})
        )) as client:
            return await verified_link(client, "12345", params, -3)
    assert asyncio.run(run(67890))
    assert not asyncio.run(run(11223))


def test_qq_voice_needs_message_id(local, monkeypatch):
    from fastapi import HTTPException, UploadFile
    receipt = {"message_id": -43}
    def respond(req):
        if req.url.path == "/get_login_info":
            data = {"user_id": 12345}
        else:
            assert req.url.path == "/send_private_msg"
            segment, = json.loads(req.content)["message"]
            assert segment["type"] == "record" and segment["data"]["file"].startswith("base64://")
            data = receipt
        return httpx.Response(200, json={"status":"ok", "retcode":0, "data":data})

    monkeypatch.setattr(qq_account, "connection", lambda: httpx.AsyncClient(
        base_url="http://test", transport=httpx.MockTransport(respond)))
    monkeypatch.setattr(qq_account, "upload_target", lambda *a: ("main", "friend", "67890"))
    def send():
        return asyncio.run(qq_account.upload_to(1, UploadFile(io.BytesIO(b"ID3voice"), filename="语音.mp3")))
    assert send()["message_id"] == -43
    receipt["message_id"] = 0
    with pytest.raises(HTTPException) as error:
        send()
    assert "核对" in error.value.detail


@pytest.mark.parametrize("channel", ["home", "qq", "telegram", "discord"])
def test_native_audio_turn_only(local, monkeypatch, channel):
    from dataclasses import replace
    from app.config import get_settings
    from app.services import runtime, providers
    from app.services.conversation_history import create_conversation

    cfg = replace(get_settings(), provider="openai-compatible", model="test", native_audio=True,
                  api_base="https://example.test/v1", api_key="test")
    monkeypatch.setattr(runtime, "active_chat_settings", lambda: cfg)
    requests = []

    async def submit(settings, path, payload):
        requests.append(payload["messages"])
        return {"choices": [{"message": {"content": "听到了"}}]}

    monkeypatch.setattr(providers, "_post_json", submit)
    set_enabled("voice", False)
    chat = create_conversation("test")["id"]
    file = save_attachment(io.BytesIO(b"ID3hello"), "voice.mp3")
    asyncio.run(runtime.run_turn(chat, "听一下", channel=channel, attachment_ids=[file["id"]]))
    part = requests[0][-1]["content"][-1]
    assert part == {"type":"input_audio", "input_audio":{"format":"mp3","data":"SUQzaGVsbG8="}}
    asyncio.run(runtime.run_turn(chat, "再见", channel=channel))
    assert "input_audio" not in str(requests[-1])


def test_audio_rejection_not_network_retry(local, monkeypatch):
    from app.services import audio_input
    item = save_attachment(io.BytesIO(b"ID3hello"), "voice.mp3")
    attempts = []

    async def transcribe(body, name):
        return "早安"

    monkeypatch.setattr(voice, "transcribe", transcribe)
    for status in (415, 500):
        messages = [{"content":[{"type":"text", "text":"听听"}]}]
        attempts.clear()

        async def submit():
            attempts.append(json.dumps(messages, ensure_ascii=False))
            if len(attempts) == 1:
                httpx.Response(status, request=httpx.Request("POST", "https://example.test")).raise_for_status()
            return "ok"

        call = audio_input.submit_audio([(0, [item])], messages, submit)
        if status == 415:
            assert asyncio.run(call) == "ok"
            assert len(attempts) == 2 and "早安" in attempts[1] and "input_audio" not in attempts[1]
        else:
            with pytest.raises(httpx.HTTPStatusError):
                asyncio.run(call)
            assert len(attempts) == 1


def test_indicator_switches_and_stops():
    from app.services.typing_status import Indicator, recording

    async def run():
        states = asyncio.Queue()
        indicator = Indicator(states.put, 5)
        try:
            assert await asyncio.wait_for(states.get(), 1) is False
            recording()
            assert await asyncio.wait_for(states.get(), 1) is True
        finally:
            indicator.stop()
        await asyncio.sleep(0)
        assert indicator.task.done()
    asyncio.run(run())
