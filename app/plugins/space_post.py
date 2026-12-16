"""Owner chat → Qzone. Bind recipients and attachments locally, never from model IDs."""

import asyncio
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from .. import qq, qq_controls
from ..db import database
from ..qq_media import encoded_image
from ..qq_space_actions import eligible_readers, publish_post
from ..services.attachments import attachment_path
from . import enabled_plugins
from .actions import Action, Arguments
from .space_tools import Space


async def post_images(images, indices):
    if len(set(indices)) != len(indices) or not all(1 <= i <= len(images) for i in indices):
        raise HTTPException(400, "图片序号重复或越界，未发送。")
    try:
        return await asyncio.to_thread(
            lambda: [encoded_image(attachment_path(images[i - 1]).read_bytes()) for i in indices]
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(400, "本轮图片无法读取或格式不支持，未发送。") from exc


def recipients(readers, names):
    if not isinstance(names, list):
        return None
    peers = [] if names else [readers[0][0]]
    for name in names:
        if not isinstance(name, str) or not name.strip():
            return None
        if name == "我":
            peers.append(readers[0][0])
        else:
            matches = [
                peer for i, (peer, alias) in readers.items() if i and alias == name
            ]
            if len(matches) != 1:
                return None
            peers.extend(matches)
    return tuple(dict.fromkeys(peers))


class Publish(Arguments):
    content: str = Field(default="", max_length=2000)
    scope: Literal["default", "owner", "friends", "public", "include", "exclude"] = "default"
    save_default: bool = False
    readers: list[str] = Field(default_factory=list)
    image: bool = False
    images: list[int] = Field(default_factory=list, max_length=9)


def offer(text, images, active, files=(), *, chat=None):
    binding = qq.owner()
    if not qq.enabled() or not binding.account:
        return
    with database() as db:
        options = qq_controls.read(binding.account, db)
        if not options.space:
            return
        readers = eligible_readers(db, binding)
        friends = eligible_readers(db, binding, exclude=True)

    async def execute(request_id, args):
        names = args.get("readers", [])
        attach = args.get("image", False)
        indices = args.get("images", [])
        body = args.get("content", "").strip()
        scope = args.get("scope", "default")
        if args.get("save_default"):
            if scope not in qq_controls.AUDIENCES or body or names or attach or indices:
                return "请单独指定默认可见范围，不附带正文。这次未修改、未发布。"
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                current = qq_controls.read(binding.account, db)
                if not active(db) or not current.space or qq.owner() != binding:
                    return "授权已变化，未修改。"
                current.audience = scope
                db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES (?,?)",
                           ("qq.controls:" + binding.account, current.model_dump_json()))
            return f"说说默认范围已保存为{qq_controls.AUDIENCES[scope]}可见，适用于聊天和自主发布。这次没发说说。"
        if not body:
            return "缺少说说正文，未发布。"
        if scope == "default":
            scope = "include" if names else ("owner" if options.audience == "auto" else options.audience)
        listed = scope in ("include", "exclude")
        peers = recipients(friends if scope == "exclude" else readers, names) if listed else ()
        native = listed and peers is None and options.social and "account" in enabled_plugins(tools=True)
        if native:
            directory = Space(binding, active)
            try:
                directory.check()
                peers = tuple([await directory.peer(name) for name in names])
            except HTTPException as error:
                return str(error.detail) + "未发布。"
        if peers is None or listed != bool(names):
            return (
                "没能确定可见范围，未发布。可以写「只给我看」或指定好友备注。"
            )
        if not qq.enabled() or not qq.connection.active or not qq.status["connected"]:
            return "QQ 小号未连接，没发出去。连接后请重新提出请求。"
        if attach and (len(images) != 1 or indices):
            return "请指定本轮要用的图片序号，这次没有发布。"
        try:
            files = await post_images(images, [1] if attach else indices) if attach or indices else []
        except HTTPException as error:
            return str(error.detail)

        def authorized(db):
            return (
                active(db)
                and (current := qq_controls.read(binding.account, db)).space
                and qq.owner() == binding
                and current.audience == options.audience
                and (not listed or (native and current.social and "account" in enabled_plugins(db, tools=True)) or recipients(eligible_readers(db, binding, exclude=scope == "exclude"), names) == peers)
            )

        try:
            result = await publish_post(
                "chat:" + request_id,
                binding.account,
                body.strip(),
                (binding.peer,) if scope == "owner" else peers,
                scope="include" if scope == "owner" else scope,
                images=files,
                authorize=authorized,
            )
        except HTTPException as error:
            return str(error.detail)
        if result["state"] == "unknown":
            return "QQ 空间发布结果未确认，请先在小号核对，别重复发。"
        scope = (f"排除指定的 {len(peers)} 位好友后其余人" if scope == "exclude" else
                 "仅小猪" if scope == "owner" or peers == (binding.peer,) else
                 qq_controls.AUDIENCES.get(scope, f"指定的 {len(peers)} 位好友"))
        return f"QQ 已受理说说「{body.strip()[:100]}」，发布账号是 QQ 小号，提交范围为{scope}可见。实际可见范围还没核实。读者需打开小号的空间查看，暂时看不到也不能断定发布失败。"

    return Action(
        "space.publish",
        "要更改今后默认范围时只传 save_default=true 和 scope，不发帖。只在用户明确设置时保存。"
        "发布时 content 填最终正文，没给正文就自行原创。默认省略 scope。单条指定范围不改默认。"
        "public 所有人，friends 全部好友，owner 只给小猪，include 仅名单，exclude 排除名单。"
        "后两种 readers 逐个填好友备注，主号用我。未登记或备注重复的好友先用 space.read 查好友，readers 填返回的 f 编号。名单不明确或仅小号自己看时跳过。"
        "附图时 images 填本轮图片序号数组，从1起。单张也可 image=true。不夹带隐私。",
        execute,
        f"发表 QQ 空间说说或设置以后默认可见范围，当前默认{qq_controls.AUDIENCES[options.audience]}可见",
        parameters=Publish,
    )
