"""Resolve the requested operation and destination from this owner's current turn."""

import asyncio
import json
import re
from contextlib import closing
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException, UploadFile

from .. import qq, qq_account, qq_controls, qq_space, qq_space_actions
from ..db import database
from ..services.attachments import attachment_path
from .actions import Action, AttachmentReceipt

_CHANGE = r"(?:换|改|设置|更新|起)(?:一?[个张套]|一下|下|我的|你的|QQ|小号|自己的|新(?:的)?|\s){0,6}"
_SPACE = r"(?:看看?|读读?|查看|点赞|点个赞|取消赞|评论|回复)"
_NEGATIVE = r"不要|不用|别换|别改|别发|不发|如果|比如|举例|假如|能不能|怎么|模拟操作|草稿|取消发送|先别|能做吗|[？?]"
_HINT = r"头像|昵称|名字|签名|群名片|空间|说说|发给|转给|发送|发到|发消息|给.{1,40}发"


def contact(db, binding, name):
    if name in ("我", "小猪", "主号", "我自己"):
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


def _design(account, theme, text):
    from ..services.portraits import PALETTES, portrait

    mascot = bool(re.search(r"设计|重画|重新画|幽灵|猪咪|小猪", text))
    with database() as db:
        last = db.execute(
            "SELECT value FROM runtime_preferences WHERE key=?", ("qq.last_avatar:" + account,)
        ).fetchone()
    asset = portrait(theme, mascot)
    if last and last[0] == asset and theme not in text:
        names = list(PALETTES)
        theme = names[(names.index(theme) + 1) % len(names)]
        asset = portrait(theme, mascot)
    return asset, ("夜巡猪幽灵·" if mascot else "") + theme


def prepare(chat, text, images, active):
    """Only a real, recent avatar receipt can supply an omitted target."""
    if images:
        return
    confirm = re.fullmatch(
        r"(?:(?:没|未)(?:看见|看到|收到|显示)(?:图|照片|图片|头像)[呀啊呢耶诶]?[。！!，, ]+)?(?:好[的呀啊]?[,，！! ]*)?(?:那就|就|直接|现在|帮我|给我)*"
        r"(?:换(?:上|掉|成这张)?|用这张)(?:就好[的了]?|吧|啦|呀|惹|了)?[！!。~～ ]*",
        text.strip(),
    )
    redesign = re.fullmatch(
        r"(?:(?:没看到|没看见|没收到|不好看|不喜欢)[呀哦呢啊]?[，。!！, ]*)?"
        r"(?:粑粑|爸爸|你|那|就|请|自己|帮我|给我|再|直接|现在|[，, ])*"
        r"(?:(?:重新设计|重画|重新画|再设计|再画|设计)(?:一[个张版]|个|张)?(?:然后|再|直接|并|[，, ])*"
        r"(?:换上|用上|换掉)|(?:再换|换)(?:一[个张]|个|张)(?:新的)?)"
        r"(?:吧|呀|啦|惹|了)?[！!。~～ ]*",
        text.strip(),
    )
    if confirm or redesign:
        with database() as db:
            previous = db.execute(
                """SELECT role,metadata_json FROM visible_messages WHERE conversation_id=?
                AND created_at>=unixepoch()-600 ORDER BY created_at DESC,id DESC LIMIT 1""",
                (chat,),
            ).fetchone()
        if not previous or previous["role"] != "assistant":
            return
        meta = json.loads(previous["metadata_json"])
        target = "qq.avatar:" + qq.owner().account
        if redesign:
            if target not in (meta.get("action_target"), meta.get("preview_target")):
                return
            selected = offer("换QQ头像，" + text, [], active)
            if selected:
                action = selected[0]
                return Action(
                    action.name,
                    "用户本轮要求重新换上 QQ 头像。只更换头像，选择新的配色。"
                    + action.instructions,
                    action.execute,
                )
            return
        if meta.get("preview_target") != target:
            return
        asset = meta["attachments"][0]["id"]
        selected = offer("换QQ头像", [asset], active)
        if selected:
            action = selected[0]
            return Action(
                action.name,
                "此轮确认使用上一轮已绑定的预览图，参数写「本轮图片」。" + action.instructions,
                action.execute,
            )
        return
    if (
        not re.search(r"(?:换|改|挑|做|选|画|设计|预览).{0,10}头像", text)
        or not re.search(r"能不能|可不可以|预览|先看看|先给我看|换.{0,8}头像.{0,4}[？?]", text)
        or re.search("别换|不要|不用|如果|假如|怎么|如何|比如|[图照]片|这张|昵称|名字|签名", text)
    ):
        return
    binding = qq.owner()
    if not binding.account or not qq_controls.read(binding.account).profile:
        return

    async def preview(request_id, args):
        from ..services.portraits import PALETTES

        theme = args.get("avatar")
        if not isinstance(theme, str) or theme not in PALETTES:
            return "没选出可预览的头像，小号没有改动。"
        asset, theme = await asyncio.to_thread(_design, binding.account, theme, text)
        return AttachmentReceipt(
            f"爸爸挑了「{theme}」。这是预览，QQ 还没改。喜欢的话，十分钟内回一句「直接换」就行。",
            asset,
            "qq.avatar:" + binding.account,
            preview=True,
        )

    return Action(
        "profile.preview",
        "帮用户预览 QQ 头像，只选一个现成设计：海月、晴湾、夕照。只输出 JSON，格式为 "
        '{"action":"call","name":"profile.preview","args":{"avatar":"晴湾"}}。不会修改账号。',
        preview,
        preview_only=True,
    )


def offer(text, images, active, files=()):
    directive = re.split(r"[：:\n「“]", text, maxsplit=1)[0].strip()[:240]
    if (
        not re.search(_HINT, directive)
        or re.search(_NEGATIVE, directive)
        or re.search("取消操作|先不发|不要发|不用发|先别|别发", text)
        or directive.startswith(("/", "[引用", "他说", "她说", "假设"))
    ):
        return
    binding = qq.owner()
    options = qq_controls.read(binding.account)
    result = []

    def register(name, setting, example, handler, alias=None, write=True):
        if not getattr(options, setting):
            return
        with database() as db:
            target = contact(db, binding, alias) if alias else None

        def authorized(db):
            return (
                binding == qq.owner()
                and active(db)
                and getattr(qq_controls.read(binding.account, db), setting)
                and (not alias or (target and contact(db, binding, alias) == target))
            )

        async def execute(request_id, args):
            if alias and not target:
                return "找不到唯一且已启用的联系人，请核对备注。"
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

        instruction = json.dumps(
            {"action": "call", "name": name, "args": example}, ensure_ascii=False
        )
        if name == "profile.update":
            instruction = (
                "profile.update 专门修改当前绑定的 QQ 小号，目标已确定。明确说换头像、重新试试换头像、"
                "自己设计并换上，均表示现在更换这个小号的头像。未附图时由你选配色，"
                "小家会在本地生成图片。只选一个配色名，不要照抄选项说明。"
                "若要求特定文件而本轮没有提供，不执行。\n" + instruction
            )
        result.append(Action(name, instruction, execute))

    if not re.search("预览|先看看|先给我看", text) and (
        re.search(_CHANGE + r"(?:(?:夜巡)?猪幽灵头像|头像|昵称|名字|签名|资料)", directive)
        or ("头像" in directive and re.search("换上|换掉|用上", directive))
    ):
        allowed = {}
        if "头像" in directive:
            allowed["avatar"] = "本轮图片" if images else "选海月、晴湾、夕照之一"
        if re.search("名字|昵称", directive):
            allowed["nickname"] = "新昵称，最多24字"
        if "签名" in directive:
            allowed["signature"] = "新签名，最多100字"
        if allowed:

            async def profile(args, authorize, target, rid):
                if set(args) != set(allowed) or not all(
                    isinstance(v, str) and v.strip() for v in args.values()
                ):
                    return "换装内容不完整，没有修改。"
                nick = args.get("nickname", "").strip()
                sign = args.get("signature", "").strip()
                if len(nick) > 24 or len(sign) > 100:
                    return "昵称或签名太长，没改。"
                avatar = ""
                if "avatar" in args:
                    from ..services.portraits import PALETTES

                    if images:
                        if len(images) != 1 or args["avatar"] != "本轮图片":
                            return "请只附一张要换的头像。"
                        avatar = images[0]
                    elif args["avatar"] in PALETTES and not re.search(
                        "这张|这幅|图片|照片", directive
                    ):
                        avatar, design = await asyncio.to_thread(
                            _design, binding.account, args["avatar"], text
                        )
                    else:
                        return "没找到要换的头像，没改。"
                patch = {"id": 0, "nickname": nick, "signature": sign, "avatar": avatar}
                async with qq_account.connection() as client:
                    try:
                        changed = await qq_account.apply(
                            client, 0, patch=patch, authorize=authorize
                        )
                    except qq_account.ProfilePending:
                        fields = "、".join(
                            k for k, v in (("昵称", nick), ("签名", sign), ("头像", avatar)) if v
                        )
                        return f"QQ 已接收{fields}修改，暂时没法核对最新资料。可以点开小号看看，不用再发一次。"
                    if not changed:
                        with database() as db:
                            if not authorize(db):
                                return "权限已变化，未执行。"
                        reason = "这次没改，两次换装至少要间隔一分钟。"
                        if avatar and not nick and not sign:
                            return AttachmentReceipt(
                                reason + "先看看这张图，等满一分钟后，十分钟内回「直接换」就好。",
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
                label = "这张图" if images else f"「{design}」"
                return AttachmentReceipt(
                    message + f"QQ 已接收新头像{label}，还没核对显示效果。",
                    avatar,
                    "qq.avatar:" + binding.account,
                )

            register("profile.update", "profile", allowed, profile)

    group = re.search(r"(?:把|改|换|设置)([^，。]{1,40}?)的群名片", directive)
    if group:
        register("group.card", "profile", {"name": "新名片"}, card, group[1])

    dest = re.search(r"(?:发给|转给|发到)([^，,。！!\s]{1,40})$", directive)
    before = re.search(r"给([^，。！\s]{1,40}?)发(?:送|一?条|消息|文件|图片|一?句|个)", directive)
    if (dest or before) and not re.search(
        r"(?:发(?:送)?(?:一?条)?(?:QQ)?(?:空间|说说))", directive
    ):
        alias = (dest or before)[1]
        if alias not in {"空间", "QQ空间", "说说"}:
            file = bool(re.search("图片|照片|附件|文件|这张图", directive))

            async def message(args, authorize, target, rid):
                sid, scene, peer = target
                if file:
                    if args or len(files) != 1:
                        return "请在本轮附上一个要发送的文件或图片。"
                    item = files[0]
                    with closing(attachment_path(item["id"]).open("rb")) as body:
                        await qq_account.upload_to(
                            sid, UploadFile(body, filename=item["name"]), authorize=authorize
                        )
                    return "QQ 已受理附件。"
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
                        "QQ 已收到发给「" + alias + "」的消息。"
                        if ack.get("message_id") is not None
                        else "消息结果未确认，请核对。"
                    )

            register(
                "message.file" if file else "message.send",
                "messaging",
                {} if file else {"text": "要求转达的正文"},
                message,
                alias,
            )

    feed = re.search(_SPACE + r"(?:一下|下)?([^，,。！\s]{0,40}?)的?(?:QQ)?空间", directive)
    if feed and not re.search("发表|发布|发空间|发条空间", directive):
        name = feed[1].removesuffix("的")
        alias = None if name in ("", "你", "自己", "小号") else name
        verb = next(
            (k for k in ("取消赞", "点赞", "点个赞", "评论", "回复") if k in directive), None
        )

        async def social(args, authorize, target, rid):
            if verb and ("最新" not in directive or "第" in directive.replace("第一条评论", "")):
                return "请明确要操作的是最新一条说说，或者在空间面板选中指定动态。"
            if verb == "回复" and "第一条评论" not in directive:
                return "请明确要回复最新说说的第一条评论。"
            return await space_action(verb, args, authorize, target, rid)

        register(
            "space.interact" if verb else "space.read",
            "social",
            {"content": "指定的评论正文"} if verb in ("评论", "回复") else {},
            social,
            alias,
            write=bool(verb),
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
        detail = await qq_space.read("msg_detail", sid, tid=post["tid"], pos=0, num=qq_space.PAGE)
        comments = qq_space.rows(detail, "comments")
        if not comments or not (reply := qq_space.comment_key(comments[0])):
            return "还没有可以回复的评论。"
    action = {"点赞": "like", "点个赞": "like", "取消赞": "unlike"}.get(verb, "comment")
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
    return "QQ 已受理空间互动。" if result["state"] == "accepted" else "空间互动结果待核对。"
