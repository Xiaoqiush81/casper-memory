"""Direct historical image search & on-demand original re-read over visible messages."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta

from ..db import database
from .animation import vision_asset
from .attachments import attachment_path
from .context_budget import ContextPart
from .memory import short_terms
from .recall import expand_sources, history_context, history_scope

_ATTACH_RE = re.compile(r"\n\n\[附件：[^\]]+\]\s*$")
_DATE_RE = re.compile(
    r"(20\d{2})[-年/.](\d{1,2})(?:[-月/.](\d{1,2}))?|([一二两三四五六七八九十\d]+)\s*个?月前"
    r"|([一二两三四五六七八九十\d]+)\s*天前|(\d{1,2})月(?:(\d{1,2})[日号]?)?|昨天|上周"
)
_CN_NUM = dict(zip("一二两三四五六七八九十", [1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10]))
_STOP_TERMS = {"图片", "照片", "截图", "以前", "之前", "当时", "那个", "那张", "这条", "那条", "个月", "上个", "最近"}
_IMG_JOIN = """FROM visible_messages m JOIN active_conversations c ON c.id = m.conversation_id,
    json_each(CASE WHEN json_valid(m.metadata_json) THEN m.metadata_json ELSE '{}' END, '$.attachments') je
    JOIN attachments a ON a.id = json_extract(je.value, '$.id')
    WHERE m.metadata_json LIKE '%"image/%' AND a.media_type LIKE 'image/%'"""


def image_handle(attachment_id: str) -> str:
    return attachment_id[:10]


def _scope_sql(db, chat: str) -> tuple[str, dict]:
    scope, params = history_scope(db, chat, channels=True)
    return (f"(m.conversation_id = :chat OR ({scope}))" if scope != "0" else "m.conversation_id = :chat"), dict(params, chat=chat)


def _safe_vision_asset(attachment_id: str, media_type: str) -> str | None:
    if not attachment_path(attachment_id).is_file():
        return None
    try:
        return vision_asset(attachment_id, media_type)
    except Exception:
        return None


def enrich_history_images(db, cid: str, history: list[dict], *, vision_enabled: bool, current_images=()):
    prior, attached, handles = history[:-1], set(current_images), {}
    ids = list(dict.fromkeys(m["id"] for m in prior if m.get("id")))
    if not ids:
        return attached, handles

    by_msg: dict[str, list[dict]] = {}
    sql = f"SELECT m.id AS mid, a.id AS aid, m.created_at, a.name, a.media_type {_IMG_JOIN} AND m.id IN (SELECT value FROM json_each(?)) ORDER BY m.created_at ASC"
    for row in db.execute(sql, (json.dumps(ids),)):
        by_msg.setdefault(row["mid"], []).append(dict(row))

    window = max(0, min(6, int(os.getenv("CASPER_IMAGE_WINDOW", "2"))))
    cap = max(0, min(4, int(os.getenv("CASPER_AUTO_HISTORY_IMAGES", "2"))))
    turns = count = 0
    for msg in reversed(prior):
        imgs = by_msg.get(msg.get("id"))
        if not imgs:
            continue
        for item in imgs:
            handles[image_handle(item["aid"])] = (msg["id"], item["aid"])
        resolved = []
        if vision_enabled and turns < window and count < cap:
            for item in imgs:
                if item["aid"] not in attached and (asset := _safe_vision_asset(item["aid"], item["media_type"])):
                    resolved.append(asset)
                    attached.add(item["aid"])
        if resolved:
            msg["images"], turns, count = resolved, turns + 1, count + len(resolved)
        else:
            tags = [
                f"[历史图片 handle={image_handle(i['aid'])} 名称={i['name']} 日期={datetime.fromtimestamp(i['created_at']).strftime('%Y-%m-%d')}]"
                for i in imgs
            ]
            msg["content"] += "\n" + " ".join(tags)
    return attached, handles


def _parse_cn_int(token: str) -> int:
    return int(token) if token.isdigit() else _CN_NUM.get(token, 1)


def _date_range(query: str, now: datetime) -> tuple[float, float] | None:
    match = _DATE_RE.search(query or "")
    if not match:
        return None
    if (match[1] or match[6]) and 1 <= (month := int(match[2] or match[6])) <= 12:
        year = int(match[1]) if match[1] else (now.year if month <= now.month else now.year - 1)
        if match[3]:
            start = datetime(year, month, min(28 if month == 2 else 30, max(1, int(match[3]))))
            return (start - timedelta(days=2)).timestamp(), (start + timedelta(days=3)).timestamp()
        return datetime(year, month, 1).timestamp(), datetime(year + (month == 12), month % 12 + 1, 1).timestamp()
    if match[4] or match[5]:
        span, days = (45, _parse_cn_int(match[4]) * 30) if match[4] else (3, _parse_cn_int(match[5]))
        center = now - timedelta(days=days)
        return (center - timedelta(days=span)).timestamp(), (center + timedelta(days=span)).timestamp()
    if match[0] == "昨天":
        day = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return day.timestamp(), (day + timedelta(days=2)).timestamp()
    return (now - timedelta(days=14)).timestamp(), (now - timedelta(days=4)).timestamp()


def search_images(chat: str, query: str, *, attached_ids: set[str] | None = None, limit: int = 6):
    attached, bounds = attached_ids or set(), _date_range(query, datetime.now())
    cleaned = re.sub(r"^(?:找|查|翻|看|搜)?(?:一下)?(?:历史)?(?:图片|照片|截图)?[：:\s]*", "", (query or "").strip())
    cleaned = re.sub(r"(?:上个月|上月|这个月|本月|昨天|前天|上周|这周|最近)", " ", _DATE_RE.sub(" ", cleaned)).strip()
    terms = [t for t in short_terms(cleaned) if t not in _STOP_TERMS]

    with database() as db:
        where, params = _scope_sql(db, chat)
        rows = db.execute(
            f"""SELECT m.id AS mid, a.id AS aid, m.conversation_id, m.created_at, a.name, c.title, m.content,
                       (SELECT substr(p.content, 1, 160) FROM visible_messages p WHERE p.conversation_id = m.conversation_id
                        AND (p.created_at, p.id) < (m.created_at, m.id) AND p.role IN ('user', 'assistant')
                        ORDER BY p.created_at DESC, p.id DESC LIMIT 1) AS prev_text,
                       (SELECT substr(n.content, 1, 180) FROM visible_messages n WHERE n.conversation_id = m.conversation_id
                        AND (n.created_at, n.id) > (m.created_at, m.id) AND n.role IN ('user', 'assistant')
                        ORDER BY n.created_at ASC, n.id ASC LIMIT 1) AS next_text
                {_IMG_JOIN} AND {where} ORDER BY m.created_at DESC LIMIT 200""",
            params,
        ).fetchall()

    scored = []
    for row in rows:
        if not attachment_path(row["aid"]).is_file():
            continue
        caption = re.sub(r"\s+", " ", _ATTACH_RE.sub("", row["content"] or "").strip())[:120] or row["name"]
        blob = " ".join(filter(None, [caption, row["name"], row["title"], row["content"], row["prev_text"], row["next_text"]])).lower()
        score = 2.0 if bounds and bounds[0] <= row["created_at"] <= bounds[1] else 0.0
        if bounds and not score and not terms:
            continue
        if terms:
            if not (hits := sum(t in blob for t in terms)):
                continue
            score += hits / len(terms) * 3.0 + (1.5 if cleaned and cleaned.lower() in blob else 0.0)
        elif not bounds:
            score = 1.0
        if score > 0:
            scored.append((score + (0.25 if row["conversation_id"] == chat else 0.0), row, caption))

    scored.sort(key=lambda pair: (pair[0], pair[1]["created_at"]), reverse=True)
    top = scored[:limit]
    handles = {image_handle(r["aid"]): (r["mid"], r["aid"]) for _, r, _ in top}
    items = [
        {
            "handle": image_handle(r["aid"]), "message_id": r["mid"], "attachment_id": r["aid"],
            "name": r["name"], "caption": cap, "already_attached": r["aid"] in attached,
            "date": datetime.fromtimestamp(r["created_at"]).strftime("%Y-%m-%d %H:%M"),
            "conversation_title": "本窗口" if r["conversation_id"] == chat else r["title"][:60],
            "next_excerpt": (r["next_text"] or "")[:120],
        }
        for _, r, cap in top
    ]
    return items, handles


def read_historical_image(chat: str, handle: str, *, handle_map: dict, attached_ids: set[str], vision_enabled: bool):
    clean = ((handle or "").strip().split() or [""])[0]
    target = handle_map.get(clean)
    if not clean or (not target and not re.fullmatch(r"[a-f0-9]{8,64}", clean)):
        return None, [], "无效的图片 handle，请先用 SEARCH_IMAGES 查找。"

    with database() as db:
        where, params = _scope_sql(db, chat)
        cond = "m.id = :mid AND a.id = :aid" if target else "a.id LIKE :prefix"
        params.update({"mid": target[0], "aid": target[1]} if target else {"prefix": clean + "%"})
        row = db.execute(
            f"SELECT m.id AS mid, a.id AS aid, a.name, a.media_type {_IMG_JOIN} AND {cond} AND {where} ORDER BY m.created_at DESC LIMIT 1",
            params,
        ).fetchone()
    if not row:
        return None, [], "这张图片不存在、已被删除或超出当前会话可见范围。"
    aid, mid = row["aid"], row["mid"]
    if aid in attached_ids:
        return None, [], "这张图片已经在本轮上下文中，直接查看即可，无需重复读取。"
    try:
        raw = attachment_path(aid).read_bytes()
    except OSError:
        return None, [], "原图文件已丢失，无法回读。"
    if hashlib.sha256(raw).hexdigest() != aid:
        return None, [], "原图文件校验不一致，已拒绝读取。"

    ctx = history_context(expand_sources(chat, [mid], after=3), chat)
    if not vision_enabled:
        part = ContextPart("历史图片上下文", f"当前模型不支持看图，仅返回原图 {row['name']} 的关联对话：\n{ctx}", [mid])
        return part, [], part.text
    if not (asset := _safe_vision_asset(aid, row["media_type"])):
        return None, [], "原图文件损坏或画面过大，无法送入看图。"
    attached_ids.add(aid)
    body = f"已重新读取历史原图 {row['name']}（handle={image_handle(aid)}），图片已附带在本轮视觉输入中。\n{ctx}"
    return ContextPart("回读历史图片", body, [mid]), [asset], body


def make_image_lookup(chat: str, handle_map: dict, attached_ids: set[str], vision_enabled: bool, reports: list, check_budget):
    def _lookup(action: str, arg: str) -> tuple[str, list[str]]:
        check_budget()
        if action == "search":
            items, found = search_images(chat, arg, attached_ids=attached_ids)
            handle_map.update(found)
            if not items:
                text = "没有找到符合条件的历史图片。如确实找不到，请如实告知用户，不要编造图片内容。"
            else:
                lines = ["找到以下历史图片（如需查看某张原图细节，请单独输出一行 VIEW_IMAGE: handle）："]
                for i in items:
                    tag = "（本轮已在上下文中）" if i["already_attached"] else ""
                    lines.append(f"- handle={i['handle']} | {i['date']} | {i['conversation_title']} | {i['name']}{tag}")
                    if i["caption"]:
                        lines.append(f"  当时消息：{i['caption']}")
                    if i["next_excerpt"]:
                        lines.append(f"  后续回复：{i['next_excerpt']}")
                text = "\n".join(lines)
            reports.append(ContextPart("检索历史图片", text, [i["message_id"] for i in items]).metadata())
            return text, []

        part, new_imgs, text = read_historical_image(
            chat, arg, handle_map=handle_map, attached_ids=attached_ids, vision_enabled=vision_enabled,
        )
        if part:
            reports.append(part.metadata())
        return text, new_imgs

    return _lookup
