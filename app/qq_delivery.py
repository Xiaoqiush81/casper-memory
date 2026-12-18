"""OneBot delivery: check the account and acknowledge only what made it onto the wire."""

import asyncio
from contextlib import asynccontextmanager
import os
import re
import time

import httpx

from .db import database
from .services import contacts
from .services.channel_delivery import deliver_reply

status = {"connected": False, "checked": None, "matched": None}
_http_port: int | None = None


def http_port(port: int | None = None) -> int:
    if port is not None:
        return port
    if _http_port is not None:
        return _http_port
    return int(os.getenv("CASPER_QQ_HTTP_PORT", "3000").strip() or "3000")


def set_http_port(port: int | None) -> int | None:
    global _http_port
    previous, _http_port = _http_port, port
    return previous


def http_client_kwargs(port: int | None = None, *, timeout: float | None = None) -> dict | None:
    token = os.getenv("CASPER_QQ_HTTP_TOKEN", "").strip()
    if not token:
        return None
    kwargs = {
        "base_url": f"http://127.0.0.1:{http_port(port)}",
        "trust_env": False,
        "headers": {"Authorization": "Bearer " + token},
    }
    if timeout is not None:
        kwargs["timeout"] = timeout
    return kwargs


@asynccontextmanager
async def http_client(port: int | None = None):
    resolved = http_port(port)
    kwargs = http_client_kwargs(resolved)
    if not kwargs:
        raise ValueError("Missing QQ HTTP token")
    previous = set_http_port(resolved)
    try:
        async with httpx.AsyncClient(**kwargs) as client:
            yield client
    finally:
        set_http_port(previous)


def result(response):
    data = response.raise_for_status().json()
    if data["status"] != "ok" or data["retcode"] != 0:
        raise ValueError("OneBot request failed")
    return data["data"]


def message_id(receipt):
    mid = receipt.get("message_id") if isinstance(receipt, dict) else None
    if not re.fullmatch(r"-?[1-9][0-9]*", str(mid)):
        raise ValueError("No delivery receipt")
    return mid


async def verify_account(client, account):
    login = result(await client.post("/get_login_info", json={}))
    status.update(checked=time.time(), matched=str(login["user_id"]) == account)
    if not status["matched"]:
        raise ValueError("Wrong OneBot account")
    return login


async def send_part(client, binding, text, *, authorize):
    return await send_text(
        client, binding.account, binding.scene, binding.peer, text, authorize=authorize
    )


async def send_text(client, account, scene, peer, text, *, authorize):
    """Recheck the destination after the last network wait, immediately before sending."""
    await verify_account(client, account)
    with database() as db:
        if not authorize(db):
            return None
    kind = "group" if scene == "group" else "private"
    receipt = result(
        await client.post(
            f"/send_{kind}_msg",
            json={
                ("group_id" if kind == "group" else "user_id"): int(peer),
                "message": [{"type": "text", "data": {"text": text}}],
            },
        )
    )
    return message_id(receipt)


# QQ displays literal text. Keep code, URLs and emoticons intact.
_SOURCE_REQUEST = re.compile(r"来源|出处|链接|网址|原文|参考|引用|url|link|source", re.I)
_INLINE_CITATION = re.compile(
    r"[ \t]*[（(【]\[(?P<title>[^\]\n]{1,80})\]\((?P<url>https?://[^\s)]+)\)"
    r"(?:[ \t]*[,，、;；][ \t]*\[[^\]\n]{1,80}\]\(https?://[^\s)]+\))*[）)】]"
    r"|[ \t]*\[(?P<utitle>[^\]\n]{1,80})\]\((?P<uurl>https?://[^\s)]*utm_source=[^\s)]+)\)"
    r"|[ \t]*【\d+†[^】\n]+】"
)
_CITATION_PAIR = re.compile(r"\[([^\]\n]{1,80})\]\((https?://[^\s)]+)\)")
_QQ_MARKUP = re.compile(
    r"^(?P<fence>`{3,}|~{3,})[^\n]*\n(?P<body>[\s\S]*?)^(?P=fence)[ \t]*$"
    r"|`(?P<inline>[^`\n]+)`"
    r"|\[(?P<title>[^\]\n]+)\]\((?P<url>https?://[^\s)]+)\)"
    r"|https?://[^\s]+"
    r"|(?<!\w)__(?P<emphasis>[^\s_\n]+(?: [^_\n]+)?)__(?!\w)"
    r"|\*\*(?=\S)(?P<strong>[^*\n]+?)(?<!\s)\*\*"
    r"|^(?P<heading>#{1,6})[ \t]+(?=\S)",
    re.MULTILINE,
)


def wants_sources(user_text: str | None) -> bool:
    return bool(user_text and _SOURCE_REQUEST.search(user_text))


def qq_text(text, *, keep_sources: bool = False):
    sources = []
    seen = set()

    def collect_citation(m):
        if keep_sources:
            for title, url in _CITATION_PAIR.findall(m.group(0)):
                clean_url = re.sub(r"[?&]utm_source=[^&]+", "", url).rstrip("?&")
                if clean_url not in seen:
                    seen.add(clean_url)
                    sources.append(f"- {title.strip()} {clean_url}")
        return ""

    cleaned = _INLINE_CITATION.sub(collect_citation, text)
    cleaned = re.sub(r"[ \t]+([，。！？；：、,.!?;:])", r"\1", cleaned)

    def plain(m):
        if m["fence"]:
            return m["body"].removesuffix("\n")
        if m["url"]:
            return m["title"] + " " + m["url"]
        if m["heading"]:
            return ""
        if m["emphasis"] and m["emphasis"].isascii() and m["emphasis"].isidentifier():
            return m[0]
        return m["inline"] or m["strong"] or m["emphasis"] or m[0]

    result = (_QQ_MARKUP.sub(plain, cleaned) or cleaned).strip()
    if keep_sources and sources:
        result = f"{result}\n\n参考来源：\n" + "\n".join(sources)
    return result or text


async def deliver(client, binding, turn, key, trace, still_sending, *, isolated_file, keep_sources: bool = False):
    mid = key[2]
    row = binding.contact() if binding.guest else None
    sticker = getattr(turn, "sticker", None)
    files = [] if sticker else turn.message.get("attachments", [])

    async def text(part):
        if trace.data.get("acks"):
            await asyncio.sleep(0.35)
        return await send_part(client, binding, qq_text(part, keep_sources=keep_sources), authorize=still_sending)

    def remember(index, end, part):
        contacts.remember(row["id"], f"{mid}:{end}", "Casper", part)

    async def upload(item):
        from fastapi import UploadFile

        from .qq_account import upload_to
        from .services.attachments import attachment_stream

        with attachment_stream(item) as body:
            receipt = await upload_to(
                binding.contact()["id"], UploadFile(body, filename=item["name"]),
                authorize=still_sending, task=binding.guest,
            )
        return receipt.get("message_id")

    if not await deliver_reply(turn, trace, text, files, upload,
                               remember=remember if binding.guest and not isolated_file else None):
        return False
    if sticker:
        from .qq_stickers import send

        ack = await send(client, binding, sticker, authorize=still_sending)
        if ack is None:
            return False
        trace.data.setdefault("acks", []).append(ack)
        trace.stamp("first_ack")
    return True
