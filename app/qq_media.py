"""QQ attachments use protocol ids, never arbitrary filesystem paths from messages."""

import asyncio
import base64
import io
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .services.attachments import MAX_UPLOAD_BYTES, TYPES, save_attachment


def references(event, enabled_images, enabled_files):
    refs = []
    for item in event["message"]:
        kind, data = item["type"], item["data"]
        if kind == "image" and enabled_images and data.get("file"):
            refs.append({"kind": "image", "id": str(data["file"])[:512]})
        if kind == "file" and enabled_files and data.get("file_id"):
            refs.append(
                {
                    "kind": "file",
                    "id": str(data["file_id"])[:512],
                    "name": Path(str(data.get("name", ""))).name[:120],
                }
            )
    return refs[:4]


def image_name(content):
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "QQ.png"
    if content.startswith(b"\xff\xd8\xff"):
        return "QQ.jpg"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "QQ.webp"
    raise ValueError("仅支持 PNG、JPEG、WebP")


def validate_source(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or not (
            parsed.hostname == "multimedia.nt.qq.com.cn"
            or (parsed.hostname or "").endswith((".qq.com", ".qpic.cn", ".gtimg.cn"))
        )
    ):
        raise ValueError("不支持的附件来源")


async def download(url):
    validate_source(url)
    body = bytearray()
    async with (
        httpx.AsyncClient(trust_env=False, timeout=12) as client,
        client.stream("GET", url) as stream,
    ):
        stream.raise_for_status()
        async for chunk in stream.aiter_bytes(65536):
            if len(body) + len(chunk) > MAX_UPLOAD_BYTES:
                raise ValueError("附件超过 16 MB")
            body.extend(chunk)
    return bytes(body)


async def receive(client, binding, refs):
    from .qq import result

    ids, excerpts = [], []
    for ref in refs:
        try:
            image = ref["kind"] == "image"
            if binding.guest:
                from .services.contacts import policy

                rules = policy(binding.contact())
                if not (rules.media if image else rules.files):
                    continue
            if image:
                api, args = "get_image", {"file": ref["id"]}
            else:
                group = binding.scene == "group"
                api = "get_group_file_url" if group else "get_private_file_url"
                args = {"file_id": ref["id"], ("group_id" if group else "user_id"): int(binding.peer)}
                mime = TYPES.get(Path(ref["name"]).suffix.lower(), "")
                if not mime.startswith("text/") and mime != "application/json":
                    raise ValueError("Unsupported file")
            data = result(await client.post("/" + api, json=args))
            body = await asyncio.wait_for(download(data["url"]), timeout=25)
            name = image_name(body) if image else ref["name"]
            if binding.guest:
                if image:
                    excerpts.append(("image", body))
                else:
                    excerpts.append(("text", body.decode("utf-8-sig")[:3000]))
            else:
                meta = await asyncio.to_thread(save_attachment, io.BytesIO(body), name)
                ids.append(meta["id"])
        except (OSError, KeyError, TypeError, ValueError, httpx.HTTPError):
            excerpts.append(("text", "附件未读取，请勿猜测其内容。"))
    return ids, excerpts


def encoded_image(content):
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("图片大小不符合要求")
    image_name(content)
    return "base64://" + base64.b64encode(content).decode("ascii")
