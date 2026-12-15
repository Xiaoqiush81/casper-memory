"""Explicit owner-to-owner messages only. Destination comes from the authenticated panel."""

import json
import re

from ..db import database
from .actions import Action

EXCLUSIVE = True


def offer(text, images, active, files=()):
    match = re.fullmatch(
        r"(?:请|帮我|把这段话|把这条消息|麻烦你|爸爸|粑粑|[，,\s])*"
        r"(?:发送到|发到|转到|发给)(?:我(?:的)?)?\s*(TG|Telegram|DC|Discord)"
        r"(?:私聊|主号)?[：:]\s*(.+)",
        text.strip(),
        re.DOTALL | re.IGNORECASE,
    )
    if not match or len(files) > 4:
        return
    from ..bots.routes import links

    kind = "telegram" if match[1].lower() in ("tg", "telegram") else "discord"
    body = match[2].strip()
    link = links.get(kind)
    name = kind + ".send"
    cfg = link.config() if link else None

    async def send(request_id, args):
        if args or not body or len(body.encode("utf-16-le")) > 4000:
            return "只支持转发一条不超过 2000 个字符的原文。"
        if not link or not link.online or not cfg["owner_session"] or not cfg["actions"]:
            return "请在渠道管理里绑定对应主号并开启跨平台操作。"
        if files and not cfg["media"]:
            return "目标渠道未开启附件收发。"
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
        for item in files:
            await link.send(dest["peer"], "", False, valid, attachment=item)
        return "已发到绑定的 " + kind.title() + " 私聊。"

    return Action(name, json.dumps({"action": "call", "name": name, "args": {}}), send)
