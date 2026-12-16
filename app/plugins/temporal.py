"""Local clock and visible activity, only when time matters for this turn."""
import re
from datetime import datetime

from ..db import database
from ..services.context_budget import ContextPart, estimate_tokens
from ..services.recall import history_scope

TIME_QUERY = re.compile(
    r"时间|几点|几号|多久|星期|周几|礼拜|[上本下]周|[昨今明前后]天|昨晚|今晚|明早|"
    r"早安|晚安|早上|下午|晚上|凌晨|现在|刚才|上次|隔了|回来|睡醒|日期|时区|"
    r"\b(?:time|today|yesterday|tomorrow|how long)\b", re.IGNORECASE
)


def _elapsed(now, stamp):
    minutes = max(0, int((now.timestamp() - stamp) // 60))
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days}天{hours}小时"
    if hours:
        return f"{hours}小时{mins}分钟"
    return f"{mins}分钟" if minutes else "不足1分钟"


def provide(conversation_id, before, query, spare, *, current, displaced=0):
    now = datetime.now().astimezone()
    requested = TIME_QUERY.search(current["content"])

    def recent(stamp):
        return now.timestamp() - stamp < 1800 and datetime.fromtimestamp(stamp).date() == now.date()

    with database() as db:
        # The current id is the first draft when the user sends a batch.
        previous = db.execute("""
            SELECT role,created_at FROM visible_messages
            WHERE conversation_id=? AND role IN ('user','assistant')
              AND (created_at,id) < (SELECT created_at,id FROM messages WHERE id=?)
            ORDER BY created_at DESC,id DESC LIMIT 2
        """, (conversation_id, current["id"])).fetchall()
        activity = previous[0]["created_at"] if previous else None
        if not requested and activity is not None and recent(activity):
            return None

        # One indexed lookup per allowed window, without reading message bodies.
        scope, params = ("0", {}) if current.get("handoff") else history_scope(db, conversation_id)
        peer = db.execute(f"""
            SELECT max((SELECT m.created_at FROM visible_messages m
                        WHERE m.conversation_id=c.id AND m.role IN ('user','assistant')
                        ORDER BY m.created_at DESC,m.id DESC LIMIT 1))
            FROM active_conversations c WHERE {scope}
        """, dict(params, chat=conversation_id)).fetchone()[0]
    if not requested and activity is None and (peer is None or recent(peer)):
        return None
    weekday = "一二三四五六日"[now.weekday()]
    lines = [f"本地时间 {now:%Y-%m-%d %H:%M} 周{weekday} UTC{now:%z}"]
    if activity is not None:
        day = "，已跨日" if datetime.fromtimestamp(activity).date() < now.date() else ""
        lines.append(f"本窗上次互动距今{_elapsed(now, activity)}{day}")
        user = next((r["created_at"] for r in previous if r["role"] == "user"), None)
        if user is not None and user != activity:
            lines.append(f"本窗上次用户发言距今{_elapsed(now, user)}")
    if peer is not None and (activity is None or peer > activity):
        lines.append(f"其他可见窗口最近互动距今{_elapsed(now, peer)}")
    while lines:
        text = "；".join(lines)
        if estimate_tokens(text) <= spare:
            return ContextPart("时间感知", text)
        lines.pop()
