"""Explicit owner-to-owner messages only. Destination comes from the authenticated panel."""

from pydantic import Field

from ..db import database
from ..services.channels import DELIVERY
from .actions import Action, Arguments


class Forward(Arguments):
    text: str = Field(min_length=1, max_length=2000)
    attach: bool = False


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
        if len(body.encode("utf-16-le")) > 4000:
            return "只支持转发一条不超过 2000 个字符的原文。"
        if (
            not link
            or not link.online
            or not cfg["owner_session"]
            or not cfg["actions"]
        ):
            return "请在渠道管理里绑定对应主号并开启跨平台操作。"
        limit = DELIVERY[kind].max_files
        if attach and (not cfg["media"] or not 1 <= len(files) <= limit):
            return f"请开启附件收发并附上 1 至 {limit} 个文件。"
        def destination(db):
            if not active(db):
                return None
            row = db.execute(
                """SELECT s.peer FROM bot_links b JOIN channel_sessions s
                ON b.owner_session=s.id AND b.account=s.account WHERE b.account=? AND b.revision=?
                AND b.enabled AND b.actions AND (?=0 OR b.media) AND s.enabled AND s.scene='friend'""",
                (link.account, cfg["revision"], attach),
            ).fetchone()
            return row["peer"] if row else None

        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            peer = destination(db)
            if not peer:
                return "绑定或权限已变化，没有发送。"
            if not db.execute(
                "INSERT OR IGNORE INTO action_receipts(request_id,action) VALUES (?,?)",
                (request_id, name),
            ).rowcount:
                return "这条消息已经处理过，不重复发送。"

        def valid(db):
            return destination(db) == peer

        ack = await link.send(peer, body, False, valid)
        receipt = f"已发到绑定的 {kind.title()} 私聊。消息编号 {ack}，未核实已读。正文摘录 {body[:300]}"
        for item in files if attach else ():
            try:
                file_ack = await link.send(peer, "", False, valid, attachment=item)
            except ValueError:
                return receipt + " 附件发送条件已变化，后续已停止，请勿重发已确认的文字。"
            except Exception:
                return receipt + f" 附件 {item.get('name','文件')} 待核对，后续已停发，不要重发前面的内容。"
            receipt += f" 附件 {item.get('name','文件')} 编号 {file_ack}。"
        return receipt

    return Action(
        name,
        "text 填用户指定原文，明确要求转发本轮附件才设 attach 为 true。",
        send,
        "发往绑定的主号私聊，可带附件",
        parameters=Forward,
    )
