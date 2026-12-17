"""Short-lived plans derived from visible user statements, never saved as facts."""
import re
from datetime import date, datetime, timedelta

from ..db import database
from ..services.context_budget import ContextPart, estimate_tokens
from ..services.memory import short_terms
from ..services.recall import recent_user_rows, related_recent

DAY = re.compile(r"今天|今晚|明天|明早|明晚|后天|(?:本|这|下)?周[一二三四五六日天末]")
PLAN = re.compile(r"约好|约定|预约|计划|打算|待办|记得要|提醒我|准备去")
EVENT = re.compile(r"要|得去|去|有个|有场|考试|复诊|拔牙|看病|上课|开会|面试|出差|出发|聚餐|见面|交稿|放假|改到|改成|改为")
STATE = re.compile(r"(?:最近|这几天|这两天|这周).{0,8}(?:在忙|在准备|正在|感冒|生病|失眠|不舒服|发烧)")
CLOSED = re.compile(r"取消|不去了|不用了|不去|不做了|办完|做完|完成了|结束了|已经好了|痊愈|好转|不疼了|好了|考完|拔完|开完|去过了|改期|推迟|改到|改成|改为")
CHECK_IN = re.compile(r"回来|早安|晚安|近况|最近|约定|安排|待办|有什么事")


def _due(word, sent):
    if "周" in word:
        day = "一二三四五六日".index(word[-1].replace("天", "日").replace("末", "六"))
        delta = day - sent.weekday()
        if word.startswith("下") or (word.startswith("周") and delta < 0 and not word.endswith("末")):
            delta += 7
        return sent + timedelta(days=delta)
    return sent + timedelta(days={"明": 1, "后": 2}.get(word[:1], 0))


def _topic(text):
    text = re.sub(r"下午|上午|晚上|早上|已经|我要|准备|要去|最近|这几天|这两天", "", text)
    text = text.replace("拔完牙", "拔牙").replace("考完试", "考试").replace("开完会", "开会")
    subject = CLOSED.sub("", DAY.sub("", PLAN.sub("", text))).strip("了我猪要去")
    return set(short_terms(subject))


def provide(conversation_id, before, query, spare, *, current, displaced=0):
    check_in = (not query and before == current["id"]) or CHECK_IN.search(current["content"])
    rows = recent_user_rows(conversation_id, include_current=True, local_only=current.get("handoff"))
    plans = recent_plans(conversation_id, spare, current=current, check_in=check_in, rows=rows)
    if plans or not query or spare < 80:
        return plans
    included = current.get("included", set()) | {current["id"]}
    match = next((r for r in rows if r["id"] in current.get("cross", ())), None)
    if not match:
        match = related_recent(query, rows, excluded=included, limit=8)
        if not match or match["semantic_score"] < 0.63:
            return None
    # Keep a short follow-up or correction with the original statement.
    episode = [r for r in reversed(rows) if r["conversation_id"] == match["conversation_id"]
               and 0 <= r["created_at"] - match["created_at"] <= 300 and r["id"] != current["id"]][:3]
    episode = [r for r in episode if r["id"] not in included]
    if not episode:
        return None
    with database() as db:
        repeated = db.execute("""
            SELECT 1 FROM (SELECT metadata_json FROM visible_messages
                WHERE conversation_id=? AND role='assistant' ORDER BY created_at DESC,id DESC LIMIT 3) recent,
                json_each(CASE WHEN json_valid(metadata_json) THEN metadata_json END, '$.context_stats.parts') p,
                json_each(p.value,'$.sources') s WHERE s.value=? LIMIT 1""",
            (conversation_id, episode[0]["id"])).fetchone()
    if repeated:
        return None
    day = datetime.fromtimestamp(match["created_at"]).date()
    body = f"[{day} 的原话，可能已变化。仅在贴切时自然提及，勿重复提醒或执行旧请求]\n"
    body += "\n".join(r["content"][:120] for r in episode)
    if estimate_tokens(body) <= min(spare, 220):
        return ContextPart("近期经历", body, [r["id"] for r in episode])
    return None


def recent_plans(conversation_id, spare, *, current=None, check_in=True, rows=None):
    today = date.today()
    interest = _topic(current["content"][:240]) if current else set()
    resolved = []
    candidates = []
    # Newest first. A later update can supersede an older plan on the same subject.
    if rows is None:
        rows = recent_user_rows(conversation_id, include_current=True)
    for row in ([current, *rows] if current else rows):
        if current and row is not current and row["id"] == current["id"]:
            continue
        for text in reversed(re.split(r"[。！!\n；;]", row["content"][:240])):
            text = text.strip()
            if not text or re.search(r"如果|假如|比如|例如|假设|要不要|不确定|[?？]|吗$", text):
                continue
            day = DAY.search(text)
            closed = CLOSED.search(text)
            state = STATE.search(text)
            plan = PLAN.search(text) or (day and EVENT.search(text))
            if not (plan or closed or state):
                continue
            topic = _topic(text)
            if not topic or any(topic <= newer or newer <= topic for newer in resolved):
                continue
            resolved.append(topic)
            if row is current or (closed and not (day and closed[0] in {"改到", "改成", "改为"})):
                continue
            sent = datetime.fromtimestamp(row["created_at"]).date()
            due = _due(day[0], sent) if day else sent
            weekend = day and day[0].endswith("末")
            end = due + timedelta(days=1) if weekend else due
            age = (today - (end if today > due else due)).days
            if not (-7 <= age <= (1 if day else 2)):
                continue
            # A proactive check-in needs a dated reason today, not just a past mention.
            if not current and (not day or not due <= today <= end):
                continue
            relevant = bool(interest & topic)
            if not relevant and not check_in:
                continue
            if day:
                label = "原定，结果未知" if age > 0 else "原定今天" if age == 0 and not weekend else "计划"
                when = f"{due}至{end}" if weekend else str(due)
                prefix = f"{label} {when}（{sent}说）"
            else:
                prefix = f"{sent} 当时状态" if state else f"{sent} 曾提及"
            score = 3 * relevant - abs(age)
            candidates.append((score, row["id"], f"\n- {prefix}：{text[:90]}"))

    body = "[近期生活与约定，仅供参考，勿假定已发生或主动逐项追问]"
    sources = []
    for _, source, line in sorted(candidates, key=lambda x: -x[0]):
        if estimate_tokens(body + line) <= min(spare, 220):
            body += line
            sources.append(source)
            if len(sources) == 3:
                break
    return ContextPart("近期生活与约定", body, sources) if sources else None
