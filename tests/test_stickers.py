import asyncio
import io
import json

import httpx
import pytest
from PIL import Image

from app import qq, qq_stickers
from app.db import initialize
from app.services import stickers
from app.services.animation import vision_asset
from app.services.attachments import attachment_path


@pytest.fixture
def gif(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "p.json"))
    monkeypatch.setenv("CASPER_QQ_ACCOUNT", "10001")
    initialize(tmp_path / "casper.db")
    buf = io.BytesIO()
    Image.new("RGB", (12, 12), "red").save(
        buf, format="GIF", save_all=True, append_images=[Image.new("RGB", (12, 12), "blue")]
    )
    return buf.getvalue()


def test_sticker_only_turn_keeps_native_delivery_and_history(gif, monkeypatch):
    from app.services import runtime
    from app.services.conversation_history import create_conversation, message_page
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    qq_stickers.store("10001", gif, "猫猫", "native")
    (key, item), = stickers.choices().items()

    async def choose(*args, **kwargs):
        return SupervisedReply(ProviderReply(f"STICKER: {key}", "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", choose)
    chat = create_conversation("test")["id"]
    turn = asyncio.run(runtime.run_turn(chat, "咪", "qq", worker_mode="disabled"))
    assert turn.sticker == item and turn.message["content"] == "[表情]"
    assert turn.message["attachments"][0]["id"] == item["asset"]
    assert message_page(chat)[-1]["metadata"]["attachments"] == turn.message["attachments"]


def test_native_sticker_and_frames(gif, monkeypatch):
    qq_stickers.store("10001", gif, "猫猫", "native")
    qq_stickers.store("10001", gif, "重复")
    (item,) = qq_stickers.library()
    assert item["label"] == "猫猫"
    with Image.open(attachment_path(vision_asset(item["asset"]))) as sheet:
        assert sheet.size == (24, 12)
    assert attachment_path(item["asset"]).read_bytes() == gif
    menu = stickers.choices()
    assert "native" not in stickers.prompt(menu)
    text, chosen = stickers.pick("好耶\nSTICKER: " + str(item["id"]), menu)
    assert text == "好耶"

    def request(req):
        if req.url.path == "/send_custom_face":
            assert json.loads(req.content) == {"user_id": 10002, "emoji_id": "native"}
            data = {"message_id": 9}
        else:
            data = {"user_id": 10001}
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data})

    monkeypatch.setenv("CASPER_QQ_PEER", "10002")
    monkeypatch.setattr(qq, "status", {})

    async def run():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            assert await qq_stickers.send(client, qq.owner(), chosen) == 9
            qq_stickers.remove(item["id"])
            with pytest.raises(ValueError):
                await qq_stickers.send(client, qq.owner(), chosen)

    asyncio.run(run())
    assert not stickers.choices()


def test_palette_ignores_other_accounts(gif):
    qq_stickers.store("20001", gif, "其他")
    assert not stickers.choices() and not qq_stickers.library()
