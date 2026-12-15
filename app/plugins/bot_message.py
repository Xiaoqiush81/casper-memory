"""Explicit owner-to-owner messages only. Destination comes from the authenticated panel."""

from ..db import database
from .actions import Action


def offer(text, images, active, files=(), *, chat=None):
    from ..bots.routes import links

    return [
        outbound(kind, link, cfg, active, files)
        for kind, link in links.items()
        if (cfg := link.config())
        and cfg["enabled"]
        and cfg["owner_session"]
        and cfg["actions"]
    ]


def outbound(kind, link, cfg, active, files):
    name = kind + ".send"

    async def send(request_id, args):
        body = args.get("text")
        attach = args.get("attach", False)
        if set(args) - {"text", "attach"} or not isinstance(attach, bool):
            return "消息参数无效，未发送。"
        if (
            not isinstance(body, str)
            or not body.strip()
            or len(body.encode("utf-16-le")) > 4000
        ):
            return "只支持转发一条不超过 2000 个字符的原文。"
        if (
            not link
            or not link.online
            or not cfg["owner_session"]
            or not cfg["actions"]
        ):
            return "请在渠道管理里绑定对应主号并开启跨平台操作。"
        if attach and (not cfg["media"] or not 1 <= len(files) <= 4):
            return "请开启附件收发并附上 1 至 4 个文件。"
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            dest = db.execute(
                """SELECT s.peer FROM bot_links b JOIN channel_sessions s
                ON b.owner_session=s.id AND b.account=s.account WHERE b.account=? AND b.revision=?
                AND b.enabled AND b.actions AND s.enabled AND s.scene='friend'""",
                (link.account, cfg["revision"]),
            ).fetchone()
            if not dest or not active(db):
                return "绑定或权限已变化，没有发送。"
            if not db.execute(
                "INSERT OR IGNORE INTO action_receipts(request_id,action) VALUES (?,?)",
                (request_id, name),
            ).rowcount:
                return "这条消息已经处理过，不重复发送。"

        def valid(db):
            return (
                active(db)
                and db.execute(
                    "SELECT 1 FROM bot_links WHERE account=? AND revision=? AND enabled AND actions",
                    (link.account, cfg["revision"]),
                ).fetchone()
            )

        await link.send(dest["peer"], body, False, valid)
        for item in files if attach else ():
            await link.send(dest["peer"], "", False, valid, attachment=item)
        return "已发到绑定的 " + kind.title() + " 私聊。"

    return Action(
        name,
        '转发到绑定主号私聊，参数 {"text":"用户指定原文","attach":false}，明确要求转发本轮附件才设 true。',
        send,
        "发往绑定的主号私聊，可带附件",
    )
