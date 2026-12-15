"""Owner chat → Qzone. Bind recipients and attachments locally, never from model IDs."""

import asyncio

from fastapi import HTTPException

from .. import qq, qq_controls
from ..db import database
from ..qq_media import encoded_image
from ..qq_space_actions import eligible_readers, publish_post
from ..services.attachments import attachment_path
from .actions import Action


def recipients(readers, names, text):
    if not isinstance(names, list):
        return None
    peers = []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            return None
        if name == "我":
            peers.append(readers[0][0])
        else:
            matches = [
                peer for i, (peer, alias) in readers.items() if i and alias == name
            ]
            if name not in text or len(matches) != 1:
                return None
            peers.extend(matches)
    return tuple(dict.fromkeys(peers))


def offer(text, images, active, files=(), *, chat=None):
    binding = qq.owner()
    if not qq.enabled() or not binding.account:
        return
    with database() as db:
        if not qq_controls.read(binding.account, db).space:
            return
        readers = eligible_readers(db, binding)

    async def execute(request_id, args):
        names = args.get("readers")
        peers = recipients(readers, names, text)
        attach = args.get("image", False)
        body = args.get("content")
        if (
            set(args) - {"content", "readers", "image"}
            or not isinstance(attach, bool)
            or not isinstance(body, str)
            or not 0 < len(body.strip()) <= 2000
        ):
            return "说说需要 1 到 2000 字正文，这次没发。"
        if peers is None:
            return (
                "没能确定可见范围，未发布。可以写「只给我看」或指定已允许的好友备注。"
            )
        if not qq.enabled() or not qq.connection.active or not qq.status["connected"]:
            return "QQ 小号未连接，没发出去。连接后请重新提出请求。"
        if attach and len(images) != 1:
            return "请在同一条消息里附上一张图片，这次没有发布。"
        files = []
        if attach:
            try:
                files.append(
                    await asyncio.to_thread(
                        lambda: encoded_image(attachment_path(images[0]).read_bytes())
                    )
                )
            except (ValueError, OSError):
                return "本轮图片无法读取或格式不支持，没发出去。"

        def authorized(db):
            return (
                active(db)
                and qq_controls.read(binding.account, db).space
                and qq.owner() == binding
                and recipients(eligible_readers(db, binding), names, text) == peers
            )

        try:
            result = await publish_post(
                "chat:" + request_id,
                binding.account,
                body.strip(),
                peers,
                images=files,
                authorize=authorized,
            )
        except HTTPException as error:
            return str(error.detail)
        if result["state"] == "unknown":
            return "QQ 空间发布结果未确认，请先在小号核对，别重复发。"
        if result["state"] == "confirmed":
            return "已在小号空间核对到这条私密说说，仅自己可见。"
        scope = (
            "仅小号自己"
            if not peers
            else "仅小猪"
            if peers == (binding.peer,)
            else f"指定的 {len(peers)} 位好友"
        )
        return f"QQ 已受理这条说说，提交范围为{scope}可见。实际可见范围还没核实。"

    return Action(
        "space.publish",
        '发 QQ 空间。参数 {"content":"最终正文","readers":[],"image":false}。'
        "默认仅小号自己看 []。指定可见范围时逐个填写本轮原文中的好友备注，主号用“我”。"
        "要求公开或范围不清就跳过。明确要带本轮图片才设 image 为 true。不夹带隐私。",
        execute,
        "发表 QQ 空间说说",
    )
