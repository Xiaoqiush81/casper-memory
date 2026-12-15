"""QQ tools. The model chooses the operation, the adapter binds real destinations."""

import asyncio
import json
from contextlib import closing
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException, UploadFile

from .. import qq, qq_account, qq_controls, qq_space, qq_space_actions
from ..db import database
from ..services.attachments import attachment_path
from .actions import Action, Result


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
        if set(args) != {"avatar"}:
            return "缺少头像设计，QQ 没有改动。"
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
            )
        )

    def register(
        name, setting, description, instruction, handler, *, addressed=False, write=True
    ):
        if not getattr(options, setting):
            return

        async def execute(request_id, args):
            args = args.copy()
            alias = args.pop("target", None) if addressed else None
            target = None
            if (
                addressed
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

        result.append(Action(name, instruction, execute, description))

    async def profile(args, authorize, target, rid):
        if (
            not args
            or set(args) - {"nickname", "signature", "avatar"}
            or not all(isinstance(v, str) and v.strip() for v in args.values())
        ):
            return "换装内容不完整，没有修改。"
        nick = args.get("nickname", "").strip()
        sign = args.get("signature", "").strip()
        if len(nick) > 24 or len(sign) > 100:
            return "昵称或签名太长，没改。"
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
                if avatar and not nick and not sign:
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
        return Result.with_attachment(
            message + "QQ 已接收新头像，还没核对显示效果。",
            avatar,
            "qq.avatar:" + binding.account,
        )

    register(
        "profile.update",
        "profile",
        "修改 QQ 小号头像、昵称或签名，可自主设计并换上",
        "立即修改 QQ 小号，只填明确要改的字段：nickname 昵称、signature 签名、avatar 头像。"
        + draw
        + "指定已有图片时，avatar 必须填可用来源原名，没有对应来源就跳过。可用来源："
        + ("、".join(assets) or "无"),
        profile,
    )
    address = "target 填本轮原文中的准确备注，主号用“我”。"
    register(
        "group.card",
        "profile",
        "修改 QQ 群名片",
        address + "name 填新群名片。",
        card,
        addressed=True,
    )

    async def message(args, authorize, target, rid):
        _, scene, peer = target
        body = args.get("text")
        if (
            set(args) != {"text"}
            or not isinstance(body, str)
            or not 0 < len(body.strip()) <= 2000
        ):
            return "没有明确的消息正文，未发送。"
        async with qq_account.changing, qq_account.connection() as client:
            await qq.verify_account(client, binding.account)
            with database() as db:
                if not authorize(db):
                    return "收件人设置已变化，未发送。"
            group = scene == "group"
            payload = {
                "group_id" if group else "user_id": int(peer),
                "message": [{"type": "text", "data": {"text": body.strip()}}],
            }
            ack = qq.result(
                await client.post(
                    "/send_group_msg" if group else "/send_private_msg", json=payload
                )
            )
            return (
                "QQ 已收到发给「"
                + ("主号" if peer == binding.peer else "指定会话")
                + "」的消息。"
                if ack.get("message_id") is not None
                else "消息结果未确认，请核对。"
            )

    async def upload(args, authorize, target, rid):
        if args:
            return "附件参数无效。"
        item = files[0]
        with closing(attachment_path(item["id"]).open("rb")) as body:
            await qq_account.upload_to(
                target[0], UploadFile(body, filename=item["name"]), authorize=authorize
            )
        return "QQ 已受理附件。"

    register(
        "message.send",
        "messaging",
        "QQ 发消息",
        address + "text 填指定的 QQ 消息正文。",
        message,
        addressed=True,
    )
    if len(files) == 1:
        register(
            "message.file",
            "messaging",
            "QQ 转发附件",
            address + "转发本轮唯一附件。",
            upload,
            addressed=True,
        )

    async def read(args, authorize, target, rid):
        return await space_action(None, args, authorize, target, rid)

    async def interact(args, authorize, target, rid):
        verb = args.pop("verb", None)
        if (
            verb not in ("点赞", "取消赞", "评论", "回复")
            or args.pop("post", None) != "最新"
        ):
            return "请明确要操作的是最新一条说说。"
        if verb == "回复" and args.pop("comment", None) != "第一条":
            return "只能回复第一条评论。"
        return await space_action(verb, args, authorize, target, rid)

    space = address + "自己的 QQ 空间用“小号”。"
    register(
        "space.read", "social", "查看 QQ 空间", space, read, addressed=True, write=False
    )
    register(
        "space.interact",
        "social",
        "QQ 空间最新动态点赞、取消赞、评论或回复",
        space
        + "只支持明确指定 post=最新，verb 选点赞、取消赞、评论、回复。评论或回复需 content 正文，回复仅限明确指定 comment=第一条。",
        interact,
        addressed=True,
    )
    return result


async def card(args, authorize, target, rid):
    name = args.get("name")
    if (
        target[1] != "group"
        or set(args) != {"name"}
        or not isinstance(name, str)
        or not 0 < len(name.strip()) <= 24
    ):
        return "请核对群聊和新名片。"
    async with qq_account.changing, qq_account.connection() as client:
        changed = await qq_account.change_card(
            client, qq.owner().account, target[0], name.strip(), authorize=authorize
        )
    return "群名片已核对。" if changed else "名片未更改，请核对权限和修改间隔。"


async def space_action(verb, args, authorize, target, rid):
    if set(args) != ({"content"} if verb in ("评论", "回复") else set()):
        return "空间互动参数无效。"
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
