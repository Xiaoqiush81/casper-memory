"""QQ tools. The model chooses the operation, the adapter binds real destinations."""

import asyncio
import json
from contextlib import closing
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException, UploadFile
from pydantic import Field, model_validator

from .. import qq, qq_account, qq_controls, qq_space, qq_space_actions
from ..db import database
from ..qq_delivery import send_text
from ..services.attachments import attachment_path
from .actions import Action, Arguments, Result


class Preview(Arguments):
    avatar: str = Field(min_length=1, max_length=1500)


class Profile(Arguments):
    send_copy: bool = False
    nickname: str = Field(default="", min_length=1, max_length=24)
    signature: str = Field(default="", min_length=1, max_length=100)
    avatar: str = Field(default="", min_length=1, max_length=1500)

    @model_validator(mode="after")
    def has_change(self):
        if not (self.nickname or self.signature or self.avatar) or (self.send_copy and not self.avatar):
            raise ValueError("请指定要修改的资料")
        return self


class Target(Arguments):
    target: str = Field(min_length=1)


class FileSelection(Target):
    indices: list[int] = Field(min_length=1, max_length=4)


class Message(Target):
    text: str = Field(min_length=1, max_length=2000)


class Card(Target):
    name: str = Field(min_length=1, max_length=24)


class Interaction(Target):
    post: Literal["最新"]
    verb: Literal["点赞", "取消赞", "评论", "回复"]
    comment: Literal["第一条"] | None = None
    content: str = Field(default="", min_length=1, max_length=1000)

    @model_validator(mode="after")
    def check_fields(self):
        if (self.verb in ("评论", "回复")) != bool(self.content):
            raise ValueError("只有评论和回复需要正文")
        if (self.verb == "回复") != bool(self.comment):
            raise ValueError("回复请指定第一条评论")
        return self


def contact(db, binding, name):
    if name == "我":
        rows = db.execute(
            "SELECT * FROM channel_sessions WHERE account=? AND chat=? AND peer=? AND enabled",
            (binding.account, binding.chat, binding.peer),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM channel_sessions WHERE account=? AND alias=? AND enabled AND chat<>?",
            (binding.account, name, binding.chat),
        ).fetchall()
    if len(rows) == 1:
        r = rows[0]
        return (r["id"], r["scene"], r["peer"])


def previous_preview(db, chat, account):
    previous = db.execute(
        """SELECT role,metadata_json FROM visible_messages WHERE conversation_id=?
        AND created_at>=unixepoch()-600 ORDER BY created_at DESC,id DESC LIMIT 1""",
        (chat,),
    ).fetchone()
    if previous and previous["role"] == "assistant":
        meta = json.loads(previous["metadata_json"])
        target = "qq.avatar:" + account
        matches = [
            item["id"]
            for item in meta.get("attachments", [])
            if item.get("preview_target") == target
        ]
        if matches:
            return matches[0] if len(matches) == 1 else None
        if meta.get("preview_target") == target:  # older single-image receipts
            return meta["attachments"][0]["id"]


def offer(text, images, active, files=(), *, chat=None):
    from ..services.portraits import ImageUnavailable, generate_image

    binding = qq.owner()
    if not qq.enabled() or not binding.account:
        return
    result = []
    with database() as db:
        options = qq_controls.read(binding.account, db)
        # Snapshot only addresses named this turn. IDs never enter the model prompt.
        aliases = db.execute(
            "SELECT DISTINCT alias FROM channel_sessions WHERE account=? AND enabled AND alias<>'' AND instr(?,alias)",
            (binding.account, text),
        )
        targets = {name: contact(db, binding, name) for (name,) in aliases}
        targets["我"] = contact(db, binding, "我")
        previous = (
            previous_preview(db, chat, binding.account) if chat and not images else None
        )

    draw = "自主设计时填写具体画面描述，包含主体、风格、光线和配色，由 Codex 生图。不要夹带聊天记录或隐私。"
    assets = {}
    if previous:
        assets["上次预览"] = previous
    if len(images) == 1:
        assets["本轮图片"] = images[0]

    async def preview(request_id, args):
        with database() as db:
            if (
                binding != qq.owner()
                or not active(db)
                or not qq_controls.read(binding.account, db).profile
            ):
                return "权限已变化，未执行。"
        try:
            asset = await asyncio.to_thread(generate_image, args["avatar"], avatar=True)
        except ImageUnavailable as error:
            return str(error) + "QQ 没有改动。"
        return Result.with_attachment(
            "头像已生成并随回复附上，仅预览，QQ 还没改。十分钟内可以直接使用这张预览。",
            asset,
            "qq.avatar:" + binding.account,
            preview=True,
        )

    if options.profile and chat:
        result.append(
            Action(
                "profile.preview",
                "仅预览 QQ 头像。参数 avatar 为画面描述。" + draw,
                preview,
                "只看 QQ 头像预览",
                Preview,
            )
        )

    def register(
        name, setting, description, instruction, handler, parameters, *, write=True
    ):
        if not getattr(options, setting):
            return

        async def execute(request_id, args):
            args = args.copy()
            alias = args.pop("target", None)
            target = None
            if (
                alias is not None
                and not (setting == "social" and alias == "小号")
                and (not isinstance(alias, str) or not (target := targets.get(alias)))
            ):
                return "找不到唯一且已启用的联系人，请核对备注。"

            def authorized(db):
                return (
                    binding == qq.owner()
                    and active(db)
                    and getattr(qq_controls.read(binding.account, db), setting)
                    and (not target or contact(db, binding, alias) == target)
                )

            if (
                not qq.enabled()
                or not qq.connection.active
                or not qq.status["matched"]
                or not qq.status["connected"]
            ):
                return "小号尚未连接或账号未核对，本次没有执行。"
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                if not authorized(db):
                    return "权限已变化，未执行。"
                if (
                    write
                    and not db.execute(
                        "INSERT OR IGNORE INTO action_receipts(request_id,action) VALUES (?,?)",
                        (request_id, name),
                    ).rowcount
                ):
                    return "这项操作已处理过，请在 QQ 核对，不会重复提交。"
            try:
                return await handler(args, authorized, target, request_id)
            except HTTPException as exc:
                return str(exc.detail)

        result.append(Action(name, instruction, execute, description, parameters))

    async def profile(args, authorize, target, rid):
        nick = args.get("nickname", "")
        sign = args.get("signature", "")
        avatar = ""
        if "avatar" in args:
            design = args["avatar"]
            if design in assets:
                avatar = assets[design]
            elif design in ("上次预览", "本轮图片"):
                return "没找到要换的头像，没改。"
            else:
                try:
                    avatar = await asyncio.to_thread(
                        generate_image, design, avatar=True
                    )
                except ImageUnavailable as error:
                    return str(error) + "本轮没有改动 QQ 资料。"
        patch = {"id": 0, "nickname": nick, "signature": sign, "avatar": avatar}
        async with qq_account.connection() as client:
            try:
                changed = await qq_account.apply(
                    client, 0, patch=patch, authorize=authorize
                )
            except qq_account.ProfilePending:
                fields = "、".join(
                    k
                    for k, v in (("昵称", nick), ("签名", sign), ("头像", avatar))
                    if v
                )
                return f"QQ 已接收{fields}修改，暂时没法核对最新资料。可以点开小号看看，不用再发一次。"
            if not changed:
                with database() as db:
                    if not authorize(db):
                        return "权限已变化，未执行。"
                reason = "这次没改，两次换装至少要间隔一分钟。"
                if avatar and args.get("send_copy") and not nick and not sign:
                    return Result.with_attachment(
                        reason
                        + "先看看这张图，等满一分钟后，十分钟内回「直接换」就好。",
                        avatar,
                        "qq.avatar:" + binding.account,
                        preview=True,
                    )
                return reason
        message = (f"小号现在叫「{nick}」啦。" if nick else "") + (
            "签名改好了。" if sign else ""
        )
        if not avatar:
            return message
        message += "QQ 已接收新头像，还没核对显示效果。"
        if not args.get("send_copy"):
            return message
        return Result.with_attachment(
            message,
            avatar,
            "qq.avatar:" + binding.account,
        )

    register(
        "profile.update",
        "profile",
        "修改 QQ 小号头像、昵称或签名，可自主设计并换上",
        "立即修改 QQ 小号，只填明确要改的字段：nickname 昵称、signature 签名、avatar 头像。"
        "默认换完只回文字。仅当用户明确要求换好后另发一份图片时才填 send_copy=true。"
        + draw
        + "指定已有图片时，avatar 必须填可用来源原名，没有对应来源就跳过。可用来源："
        + ("、".join(assets) or "无"),
        profile,
        Profile,
    )
    address = "target 填本轮原文中的准确备注，主号用“我”。"
    register(
        "group.card",
        "profile",
        "修改 QQ 群名片",
        address + "name 填新群名片。",
        card,
        Card,
    )

    async def message(args, authorize, target, rid):
        _, scene, peer = target
        body = args["text"]
        async with qq_account.changing, qq_account.connection() as client:
            ack = await send_text(
                client, binding.account, scene, peer, body, authorize=authorize
            )
            if ack is None:
                return "收件人设置已变化，未发送。"
            recipient = "主号" if peer == binding.peer else "指定会话"
            return f"QQ 已收到发给「{recipient}」的消息。"

    async def upload(args, authorize, target, rid):
        indices = args.get("indices", [1])
        if len(set(indices)) != len(indices) or not all(1 <= i <= len(files) for i in indices):
            return "附件序号重复或超出范围，未发送。"
        for done, index in enumerate(indices):
            item = files[index - 1]
            try:
                with closing(attachment_path(item["id"]).open("rb")) as body:
                    await qq_account.upload_to(
                        target[0], UploadFile(body, filename=item["name"]), authorize=authorize
                    )
            except (HTTPException, OSError) as exc:
                reason = exc.detail if isinstance(exc, HTTPException) else "本地文件不可用"
                return f"QQ 已受理 {done} 个，附件 {index} 需核对，后续已停发。{reason}"
        return f"QQ 已受理 {len(indices)} 个附件。"

    register(
        "message.send",
        "messaging",
        "QQ 发消息",
        address + "text 填指定的 QQ 消息正文。",
        message,
        Message,
    )
    if 1 <= len(files) <= 4:
        single = len(files) == 1
        register(
            "message.file",
            "messaging",
            "QQ 转发附件",
            address + ("转发本轮唯一附件。" if single else
                       f"indices 按本轮附件顺序从 1 到 {len(files)}，只列出明确要求转发的序号，范围不清先问。"),
            upload,
            Target if single else FileSelection,
        )

    async def read(args, authorize, target, rid):
        return await space_action(None, args, authorize, target, rid)

    async def interact(args, authorize, target, rid):
        verb = args.pop("verb")
        args.pop("post")
        args.pop("comment", None)
        return await space_action(verb, args, authorize, target, rid)

    space = address + "自己的 QQ 空间用“小号”。"
    register("space.read", "social", "查看 QQ 空间", space, read, Target, write=False)
    register(
        "space.interact",
        "social",
        "QQ 空间最新动态点赞、取消赞、评论或回复",
        space
        + "只支持明确指定 post=最新，verb 选点赞、取消赞、评论、回复。评论或回复需 content 正文，回复仅限明确指定 comment=第一条。",
        interact,
        Interaction,
    )
    return result


async def card(args, authorize, target, rid):
    name = args["name"]
    if target[1] != "group":
        return "请核对群聊和新名片。"
    async with qq_account.changing, qq_account.connection() as client:
        changed = await qq_account.change_card(
            client, qq.owner().account, target[0], name.strip(), authorize=authorize
        )
    return "群名片已核对。" if changed else "名片未更改，请核对权限和修改间隔。"


async def space_action(verb, args, authorize, target, rid):
    sid = target[0] if target else 0
    if target and target[1] != "friend":
        return "群聊没有个人空间。"
    data = await qq_space.read("msg_list", sid, pos=0, num=qq_space.PAGE)
    with database() as db:
        if not authorize(db):
            return "授权发生变化，已取消。"
    posts = qq_space.rows(data, "msglist")
    if not posts:
        return "没看到可读的说说。"
    if not verb:
        return "最近的说说\n" + "\n".join(
            str(i + 1) + " · " + (qq_space.text(p, "content")[:180] or "图片动态")
            for i, p in enumerate(posts[:3])
        )
    post = posts[0]
    reply = None
    if verb == "回复":
        detail = await qq_space.read(
            "msg_detail", sid, tid=post["tid"], pos=0, num=qq_space.PAGE
        )
        comments = qq_space.rows(detail, "comments")
        if not comments or not (reply := qq_space.comment_key(comments[0])):
            return "还没有可以回复的评论。"
    action = {"点赞": "like", "取消赞": "unlike"}.get(verb, "comment")
    item = qq_space_actions.Interaction(
        request_id=uuid5(NAMESPACE_URL, rid),
        sid=sid,
        page=0,
        post=qq_space.key(post, sid),
        action=action,
        reply=reply,
        **args,
    )
    result = await qq_space_actions.interaction(item, authorize=authorize)
    return (
        "QQ 已受理空间互动。"
        if result["state"] == "accepted"
        else "空间互动结果待核对。"
    )
