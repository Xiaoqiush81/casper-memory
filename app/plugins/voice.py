"""Short voice notes share the current turn and ordinary attachment transport."""
import asyncio
from io import BytesIO
import os
import json
import re
from typing import Literal

import httpx
from pydantic import Field

from . import enabled_plugins
from .actions import Action, Arguments, Attachment, Result
from ..db import database
from ..services.provider_profiles import _protect, _unprotect, _write_env_value
from ..services.attachments import MAX_UPLOAD_BYTES, save_attachment

ELEVEN = "https://api.elevenlabs.io/v1"
MINI = {"minimax": "https://api.minimax.cn", "minimax-global": "https://api.minimax.io"}


CONFIG = "CASPER_VOICE_CONFIG"


class Setup(Arguments):
    provider: Literal["elevenlabs", "minimax", "minimax-global"]
    voice_id: str = Field(default="", max_length=128, pattern=r"^[\w.-]*$")
    model: str = Field(default="", max_length=100, pattern=r"^[\w.-]*$")
    eleven: str = ""
    mini: str = ""
    clear: bool = False


def config():
    if value := os.getenv(CONFIG):
        try:
            return json.loads(_unprotect(value))
        except (ValueError, OSError, AttributeError):
            return {}
    return dict(provider=os.getenv("CASPER_VOICE_PROVIDER", "elevenlabs").lower(),
                voice_id=os.getenv("CASPER_VOICE_ID", ""), model=os.getenv("CASPER_VOICE_MODEL", ""),
                eleven=os.getenv("ELEVENLABS_API_KEY", ""), mini=os.getenv("MINIMAX_API_KEY", ""))


def configure(change):
    old = config()
    data = change.model_dump(exclude={"clear"})
    for key in ("eleven", "mini"):
        data[key] = data[key] or old.get(key, "")
    if change.clear:
        data = {}
    value = _protect(json.dumps(data))
    _write_env_value(CONFIG, value)
    os.environ[CONFIG] = value


def settings():
    cfg = config()
    eleven = cfg.get("eleven")
    provider = cfg.get("provider", "elevenlabs")
    voice = cfg.get("voice_id", "")
    key = eleven if provider == "elevenlabs" else cfg.get("mini")
    ready = bool(key and re.fullmatch(r"[\w.-]{1,128}", voice) and provider in (*MINI, "elevenlabs"))
    return {"listen": bool(eleven), "speak": ready, "provider": provider,
            "voice_id": voice, "model": cfg.get("model", ""), "has_mini": bool(cfg.get("mini"))}


async def transcribe(body, name):
    if not body or len(body) > MAX_UPLOAD_BYTES:
        raise ValueError("语音为空或超过 16 MB")
    if "voice" not in enabled_plugins(tools=True) or not settings()["listen"]:
        raise ValueError("语音转写未配置或已关闭")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                ELEVEN + "/speech-to-text",
                headers={"xi-api-key": config()["eleven"]},
                data={"model_id": "scribe_v2"},
                files={"file": (name, body)},
            )
            text = response.raise_for_status().json()["text"].strip()
            if not text:
                raise ValueError
            return text
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("这段语音未能转写，请检查格式或语音服务。") from None


async def synthesize(text):
    cfg = config()
    provider = cfg["provider"]
    voice = cfg["voice_id"]
    async with httpx.AsyncClient(timeout=60) as client:
        if provider == "elevenlabs":
            response = await client.post(
                f"{ELEVEN}/text-to-speech/{voice}",
                headers={"xi-api-key": config()["eleven"]},
                json={"text": text, "model_id": cfg.get("model") or "eleven_multilingual_v2"},
            )
            audio = response.raise_for_status().content
        else:
            response = await client.post(
                MINI[provider] + "/v1/t2a_v2",
                headers={"Authorization": "Bearer " + cfg["mini"]},
                json={"text": text, "model": cfg.get("model") or "speech-2.8-hd",
                      "stream": False, "voice_setting": {"voice_id": voice},
                      "audio_setting": {"format": "mp3"}, "output_format": "hex"},
            )
            audio = bytes.fromhex(response.raise_for_status().json()["data"]["audio"])
    if not 4 <= len(audio) <= MAX_UPLOAD_BYTES or not (
        audio.startswith(b"ID3") or audio[0] == 255 and audio[1] & 224 == 224
    ):
        raise ValueError("语音格式无效")
    return audio


class Note(Arguments):
    text: str = Field(min_length=1, max_length=1500)


def offer(text, images, active, files=(), *, chat=None):
    if not chat or not settings()["speak"]:
        return

    async def speak(rid, args):
        with database() as db:
            if not active(db) or not db.execute(
                "INSERT OR IGNORE INTO action_receipts(request_id,action) VALUES (?, 'voice.note')", (rid,)
            ).rowcount:
                return "语音未启用或已处理过。"
        try:
            from ..services.typing_status import recording
            recording()
            audio = await synthesize(args["text"])
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            return "语音合成失败，请改用文字回答。原文 " + args["text"]
        with database() as db:
            if not active(db):
                return "语音已停用，未发送。"
        item = await asyncio.to_thread(save_attachment, BytesIO(audio), "语音.mp3", generated=True)
        return Result(args["text"], (Attachment(item["id"], "voice"),), kind="reply")

    return Action("voice.note", "text 填当前对话中要说的完整原话，不写动作说明或 Markdown。单独使用，文字同步保留。",
                  speak, "在当前聊天回复一条可播放的语音", Note, standalone=True)
