"""OneBot delivery: check the account and acknowledge only what made it onto the wire."""

import asyncio
import re
import time

from .db import database
from .services import contacts
from .services.conversation_history import confirm_text
from .services.reply_style import bubbles

status = {"connected": False, "checked": None, "matched": None}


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


def qq_text(text):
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

    return _QQ_MARKUP.sub(plain, text) or text


async def deliver(client, binding, turn, key, trace, still_sending, *, isolated_file):
    mid = key[2]
    row = binding.contact() if binding.guest else None
    confirmed = 0
    sticker = getattr(turn, "sticker", None)
    only_sticker = sticker and turn.message["content"] == "[表情]"
    files = [] if sticker else turn.message.get("attachments", [])
    if files:
        trace.data.update(files=len(files), files_confirmed=0)
    for part in () if only_sticker else bubbles(turn.message):
        if confirmed:
            await asyncio.sleep(0.35)
        ack = await send_part(client, binding, qq_text(part), authorize=still_sending)
        if ack is None:
            return False
        trace.data.setdefault("acks", []).append(ack)
        trace.data.setdefault("spans", []).append([confirmed + (2 if confirmed else 0), len(part)])
        trace.stamp("first_ack")
        # SQLite substr counts code points, including one per emoji.
        confirmed += len(part) + (2 if confirmed else 0)
        if binding.guest and not isolated_file:
            contacts.remember(row["id"], mid + ":" + str(confirmed), "Casper", part)
        elif turn.message["id"]:
            confirm_text(turn.message["id"], confirmed)
    if files:
        from fastapi import UploadFile

        from .qq_account import upload_to
        from .services.attachments import attachment_stream

        for item in files:
            with attachment_stream(item) as body:
                receipt = await upload_to(
                    binding.contact()["id"],
                    UploadFile(body, filename=item["name"]),
                    authorize=still_sending, task=binding.guest,
                )
            if receipt and receipt.get("message_id"):
                trace.data.setdefault("file_acks", []).append(str(receipt["message_id"]))
            trace.data["files_confirmed"] += 1
            trace.stamp("first_ack")
    if sticker:
        from .qq_stickers import send

        ack = await send(client, binding, sticker, authorize=still_sending)
        if ack is None:
            return False
        trace.data.setdefault("acks", []).append(ack)
        trace.stamp("first_ack")
    return True
