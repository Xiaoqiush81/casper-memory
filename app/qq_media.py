"""QQ attachments use protocol ids, never arbitrary filesystem paths from messages."""

import asyncio
import base64
import io
import ipaddress
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from .services.attachments import MAX_UPLOAD_BYTES, TYPES, save_attachment


def references(event, enabled_images, enabled_files):
    refs = []
    for item in event["message"]:
        kind, data = item["type"], item["data"]
        if kind == "image" and enabled_images and data.get("file"):
            ref = {"kind": "image", "id": str(data["file"])[:512]}
            if str(data.get("sub_type")) == "1":
                ref["sticker"] = True
            refs.append(ref)
        if kind == "file" and enabled_files and data.get("file_id"):
            refs.append(
                {
                    "kind": "file",
                    "id": str(data["file_id"])[:512],
                    "size": data.get("file_size") or data.get("size"),
                    "hash": str(data.get("file_hash") or "")[:256],
                    "name": Path(str(data.get("name", ""))).name[:120],
                }
            )
    return refs[:4]


def image_name(content):
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "QQ.gif"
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


def validate_private_transfer(url, size):
    # Only the authenticated get_private_file_url response may enter this branch.
    parsed = urlsplit(url)
    address = ipaddress.IPv4Address(parsed.hostname or "")
    params = parse_qs(parsed.query, max_num_fields=24)
    if (
        not address.is_global
        or address.is_multicast
        or address.is_reserved
        or parsed.scheme != "http"
        or parsed.netloc not in (str(address), f"{address}:80")
        or not re.fullmatch(r"/asn[.]com/[a-zA-Z0-9._-]{1,120}", parsed.path)
        or not {"openid", "rkey", "rkeycodec", "fileType"} <= params.keys()
        or parsed.fragment
        or not 0 < size <= MAX_UPLOAD_BYTES
    ):
        raise ValueError("无法确认私聊文件地址")


async def download(url):
    validate_source(url)
    return await read_bytes(url)


async def read_bytes(url, expected=None):
    body = bytearray()
    async with (
        httpx.AsyncClient(trust_env=False, timeout=12) as client,
        client.stream("GET", url) as stream,
    ):
        stream.raise_for_status()
        if expected is not None and (
            int(stream.headers.get("content-length", "-1")) != expected
            or stream.headers.get("content-encoding")
        ):
            raise ValueError("文件长度或编码不符")
        async for chunk in stream.aiter_bytes(65536):
            if len(body) + len(chunk) > (expected or MAX_UPLOAD_BYTES):
                raise ValueError("附件超过 16 MB")
            body.extend(chunk)
    if expected is not None and len(body) != expected:
        raise ValueError("文件传输不完整")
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
                args = {
                    "file_id": ref["id"],
                    ("group_id" if group else "user_id"): int(binding.peer),
                }
                if not group and ref.get("hash"):
                    args["file_hash"] = ref["hash"]
                mime = TYPES.get(Path(ref["name"]).suffix.lower(), "")
                if not mime.startswith("text/") and mime != "application/json":
                    raise ValueError("Unsupported file")
            data = result(await client.post("/" + api, json=args))
            if not isinstance(data, dict) or not isinstance(data.get("url"), str):
                raise TypeError("缺少附件地址")
            if api == "get_private_file_url" and data["url"].startswith("http://"):
                size = int(ref.get("size") or 0)
                validate_private_transfer(data["url"], size)
                raw = await asyncio.wait_for(read_bytes(data["url"], size), timeout=25)
                excerpt = raw.decode("utf-8-sig")
                if "\x00" in excerpt:
                    raise ValueError("不是文本")
                excerpts.append(
                    ("unverified", excerpt[:10000] + ("（节选）" if len(excerpt) > 10000 else ""))
                )
                continue
            body = await asyncio.wait_for(download(data["url"]), timeout=25)
            name = image_name(body) if image else ref["name"]
            if binding.guest:
                if image:
                    from .services.animation import frames

                    excerpts.append(("image", await asyncio.to_thread(frames, body)))
                else:
                    excerpts.append(("text", body.decode("utf-8-sig")[:3000]))
            else:
                meta = await asyncio.to_thread(save_attachment, io.BytesIO(body), name)
                ids.append(meta["id"])
                if image and ref.get("sticker"):
                    from . import qq_controls, qq_stickers

                    if qq_controls.read(binding.account).auto_collect:
                        qq_stickers.collect(binding.account, meta["id"])
        except (OSError, KeyError, TypeError, ValueError, httpx.HTTPError):
            excerpts.append(("text", "附件未读取，请勿猜测其内容。"))
    return ids, excerpts


def encoded_image(content):
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("图片大小不符合要求")
    image_name(content)
    return "base64://" + base64.b64encode(content).decode("ascii")
