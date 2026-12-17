"""Translate official bot protocols into private messages and explicit group mentions."""

import asyncio
import io
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

import aiohttp

from ..services.attachments import (
    AUDIO,
    MAX_UPLOAD_BYTES,
    TYPES,
    attachment_stream,
    image_name,
    save_attachment,
)


@dataclass(frozen=True)
class Media:
    file: str
    name: str
    size: int


@dataclass(frozen=True)
class Incoming:
    peer: str
    sender: str
    remote: str
    text: str
    group: bool = False
    media: tuple[Media, ...] = ()
    quote: str = ""

    @classmethod
    def restore(cls, data):
        # Old single-file events can still be waiting in SQLite during upgrades.
        data = data.copy()
        if "file" in data:
            old = Media(data.pop("file"), data.pop("name"), data.pop("size"))
            return cls(**data, media=(old,) if old.file else ())
        media = tuple(Media(**m) for m in data.pop("media", ()))
        return cls(**data, media=media)


def telegram_message(msg, username):
    if msg.get("date", time.time()) < time.time() - 900:
        return
    chat = msg["chat"]
    sender = msg.get("from") or {}
    if (
        sender.get("is_bot")
        or "id" not in sender
        or msg.get("sender_chat")
        or msg.get("forward_origin")
    ):
        return
    text = msg.get("text") or msg.get("caption", "")
    group = chat["type"] != "private"
    if group:
        prefix = re.match(
            r"^(?:/ask)?@" + re.escape(username) + r"\s+", text, re.IGNORECASE
        )
        if not prefix or chat["type"] not in ("group", "supergroup"):
            return
        text = text[prefix.end() :]
    elif chat["id"] != sender["id"]:
        return
    photo = msg.get("photo")
    item = photo[-1] if photo else msg.get("voice") or msg.get("audio") or msg.get("document") or msg.get("sticker") or {}
    name = "photo.jpg" if photo else item.get("file_name", "sticker.webp")
    if msg.get("voice"):
        name = "voice.ogg"
    if item.get("is_animated") or item.get("is_video"):
        name = "unsupported"
    quoted = msg.get("reply_to_message") or {}
    quote = quoted.get("text") or quoted.get("caption") or ""
    if text or item:
        return Incoming(
            str(chat["id"]),
            str(sender["id"]),
            str(msg["message_id"]),
            text,
            group,
            (Media(item["file_id"], name, item.get("file_size", 0)),) if item.get("file_id") else (),
            quote[:800] if not group else "",
        )


def telegram_events(updates, username):
    """Combine adjacent private album items without delaying ordinary messages."""
    pending = album = cursor = None
    for item in updates:
        msg = item.get("message", {})
        event = telegram_message(msg, username) if msg else None
        key = msg.get("media_group_id") if event and event.media and not event.group else None
        if key and key == album and pending.peer == event.peer:
            pending = replace(pending, media=pending.media + event.media,
                              text="\n".join(filter(None, (pending.text, event.text))))
        else:
            if pending is not None:
                yield pending, cursor
            pending = event
        album = key
        cursor = item["update_id"] + 1
        if not key:
            yield pending, cursor
            pending = None
    if pending is not None:
        yield pending, cursor


class Telegram:
    limit = 4096
    typing_interval = 4

    async def typing(self, peer, group, recording):
        await self.call("sendChatAction", chat_id=peer, action="record_voice" if recording else "typing")

    def __init__(self, token, proxy):
        self.base = "https://api.telegram.org/bot" + token + "/"
        self.proxy = proxy

    async def call(self, method, **data):
        async with self.client.post(
            self.base + method, json=data, proxy=self.proxy, allow_redirects=False
        ) as response:
            if response.status != 200:
                raise RuntimeError("Telegram " + str(response.status))
            return (await response.json())["result"]

    async def run(self, link):
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=50)
        ) as self.client:
            me = await self.call("getMe")
            if (await self.call("getWebhookInfo"))["url"]:
                raise RuntimeError("Webhook active")
            offset = link.ready(str(me["id"]), me["username"])
            while True:
                updates = await self.call(
                    "getUpdates",
                    offset=offset,
                    timeout=25,
                    allowed_updates=["message"],
                    limit=25,
                )
                for event, offset in telegram_events(updates, me["username"]):
                    await link.receive(event, offset)

    async def send(self, peer, text, group=False):
        return (
            await self.call(
                "sendMessage",
                chat_id=peer,
                text=text,
                link_preview_options={"is_disabled": True},
            )
        )["message_id"]

    async def upload(self, peer, item):
        photo = (
            item["media_type"] in ("image/png", "image/jpeg")
            and item["size"] < 10_000_000
        )
        field = "photo" if photo else "document"
        if item["media_type"] in ("audio/mpeg", "audio/ogg", "audio/mp4"):
            field = "voice"
        form = aiohttp.FormData()
        form.add_field("chat_id", str(peer))
        with attachment_stream(item) as file:
            form.add_field(
                field, file, filename=item["name"], content_type=item["media_type"]
            )
            async with self.client.post(
                self.base + "send" + field.title(),
                data=form,
                proxy=self.proxy,
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise RuntimeError("Telegram upload " + str(response.status))
                return (await response.json())["result"]["message_id"]

    async def download(self, event):
        info = await self.call("getFile", file_id=event.file)
        url = self.base.replace("/bot", "/file/bot", 1) + info["file_path"]
        async with self.client.get(
            url, proxy=self.proxy, allow_redirects=False
        ) as response:
            if response.status != 200:
                raise ValueError("附件读取失败")
            return await bounded(response)


async def bounded(response):
    data = io.BytesIO()
    async for chunk in response.content.iter_chunked(65536):
        if data.tell() + len(chunk) > MAX_UPLOAD_BYTES:
            raise ValueError("附件过大")
        data.write(chunk)
    data.seek(0)
    return data


def guest_media_type(event, rules):
    mime = TYPES.get(Path(event.name).suffix.lower())
    if not mime or event.size > MAX_UPLOAD_BYTES:
        raise ValueError("附件类型或大小不支持")
    image = mime.startswith("image/")
    if not (rules.media if image or mime in AUDIO.values() else rules.files):
        raise PermissionError("这个会话还没开启" + ("看图和转写语音" if image or mime in AUDIO.values() else "读取文本附件") + "，这组消息没有交给模型。")
    return image


def guest_content(stream, image):
    """No persistent home attachment IDs for guests."""
    from ..services.animation import frames

    data = stream.read(MAX_UPLOAD_BYTES + 1)
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("附件为空或超出限制")
    if image:
        image_name(data)
        return frames(data)
    text = data.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError("不是文本")
    return text[:3000] + ("（仅节选前 3000 字）" if len(text) > 3000 else "")


async def store_media(adapter, event):
    if event.size > MAX_UPLOAD_BYTES or Path(event.name).suffix.lower() not in TYPES:
        raise ValueError("附件类型或大小不支持")
    stream = await adapter.download(event)
    item = await asyncio.to_thread(save_attachment, stream, Path(event.name).name)
    return item["id"]


class Discord:
    limit = 2000
    typing_interval = 8

    async def typing(self, peer, group, recording):
        import discord
        channel = (self.client.get_partial_messageable(int(peer)) if group
                   else await self.client.create_dm(discord.Object(id=int(peer))))
        await channel.typing()

    def __init__(self, token, proxy):
        self.token = token
        self.proxy = proxy

    async def run(self, link):
        import discord

        client = self.client = discord.Client(
            intents=discord.Intents(dm_messages=True, guild_messages=True),
            allowed_mentions=discord.AllowedMentions.none(),
            proxy=self.proxy,
            max_messages=None,
        )

        @client.event
        async def on_ready():
            link.ready(str(client.user.id), client.user.name)

        @client.event
        async def on_disconnect():
            link.online = False

        @client.event
        async def on_resumed():
            await on_ready()

        @client.event
        async def on_message(message):
            if (
                message.author.bot
                or message.webhook_id
                or message.is_system()
                or message.created_at.timestamp() < time.time() - 900
            ):
                return
            group = message.guild is not None
            text = message.content
            if group:
                mention = re.match(r"^<@!?" + str(client.user.id) + r">\s*", text)
                if not mention:
                    return
                text = text[mention.end() :]
            elif not isinstance(message.channel, discord.DMChannel):
                return
            sender = str(message.author.id)
            peer = str(message.channel.id) if group else sender
            media = message.attachments
            original = getattr(getattr(message, "reference", None), "resolved", None)
            quote = getattr(original, "content", "") if not group else ""
            if text or media:
                await link.receive(
                    Incoming(
                        peer,
                        sender,
                        str(message.id),
                        text,
                        group,
                        tuple(Media(item.url, item.filename, item.size) for item in media),
                        quote[:800],
                    )
                )

        async with client:
            await client.start(self.token, reconnect=True)

    async def send(self, peer, text, group=False):
        if group:
            channel = self.client.get_partial_messageable(int(peer))
        else:
            import discord

            channel = await self.client.create_dm(discord.Object(id=int(peer)))
        return (await channel.send(text)).id

    async def upload(self, peer, item):
        import discord

        channel = await self.client.create_dm(discord.Object(id=int(peer)))
        with attachment_stream(item) as stream:
            return (
                await channel.send(file=discord.File(stream, filename=item["name"]))
            ).id

    async def download(self, event):
        if not event.file.startswith("https://cdn.discordapp.com/attachments/"):
            raise ValueError("附件来源不可用")
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as client,
            client.get(event.file, proxy=self.proxy, allow_redirects=False) as response,
        ):
            if response.status != 200:
                raise ValueError("附件读取失败")
            return await bounded(response)
