"""Index historical image attachments and let models search & re-read originals on demand."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta
from typing import Any

from ..db import database
from .animation import vision_asset
from .attachments import attachment_path
from .context_budget import ContextPart
from .memory import short_terms
from .recall import expand_sources, history_context, history_scope

_ATTACH_SUFFIX = re.compile(r"\n\n\[附件：[^\]]+\]\s*$")
_DATE_YMD = re.compile(r"(20\d{2})[-年/.](\d{1,2})(?:[-月/.](\d{1,2}))?")
_DATE_MD = re.compile(r"(\d{1,2})月(?:(\d{1,2})[日号]?)?")
_REL_MONTHS = re.compile(r"([一二两三四五六七八九十\d]+)\s*个?月前")
_REL_DAYS = re.compile(r"([一二两三四五六七八九十\d]+)\s*天前")
_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn_int(token: str) -> int:
    if token.isdigit():
        return int(token)
    return _CN_NUM.get(token, 1)


def _clean_caption(content: str, filename: str) -> str:
    text = _ATTACH_SUFFIX.sub("", content or "").strip()
    text = re.sub(r"\s+", " ", text)[:200]
    if text and filename and filename not in text:
        return f"{text} ({filename})"[:240]
    return (text or filename or "图片")[:240]


def image_handle(attachment_id: str) -> str:
    return attachment_id[:10]


def index_message_images(
    db,
    message_id: str,
    conversation_id: str,
    content: str,
    attachments: list[dict[str, Any]],
    created_at: float,
) -> int:
    """Persist stable message <-> image links for newly saved or edited messages."""
    added = 0
    for item in attachments or ():
        if not str(item.get("media_type", "")).startswith("image/"):
            continue
        aid = item.get("id")
        if not aid:
            continue
        caption = _clean_caption(content, item.get("name", ""))
        db.execute(
            """INSERT INTO message_images(message_id, attachment_id, conversation_id, created_at, caption)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(message_id, attachment_id) DO UPDATE SET caption=excluded.caption""",
            (message_id, aid, conversation_id, created_at, caption),
        )
        added += 1
    return added


def backfill_message_images(db, *, conversation_id: str | None = None) -> int:
    """Adapt all existing historical messages with image attachments without re-uploading."""
    where = "WHERE m.conversation_id = ?" if conversation_id else ""
    params = (conversation_id,) if conversation_id else ()
    rows = db.execute(
        f"""SELECT m.id, m.conversation_id, m.content, m.created_at, m.metadata_json
            FROM messages m {where}
            WHERE json_valid(m.metadata_json)
              AND json_extract(m.metadata_json, '$.attachments') IS NOT NULL
              AND m.metadata_json LIKE '%"image/%'
              AND NOT EXISTS (SELECT 1 FROM message_images mi WHERE mi.message_id = m.id)""",
        params,
    ).fetchall() if not conversation_id else db.execute(
        """SELECT m.id, m.conversation_id, m.content, m.created_at, m.metadata_json
           FROM messages m
           WHERE m.conversation_id = ?
             AND json_valid(m.metadata_json)
             AND json_extract(m.metadata_json, '$.attachments') IS NOT NULL
             AND m.metadata_json LIKE '%"image/%'
             AND NOT EXISTS (SELECT 1 FROM message_images mi WHERE mi.message_id = m.id)""",
        params,
    ).fetchall()
    added = 0
    for row in rows:
        try:
            meta = json.loads(row["metadata_json"])
        except ValueError:
            continue
        added += index_message_images(
            db, row["id"], row["conversation_id"], row["content"], meta.get("attachments") or [], row["created_at"]
        )
    return added


def message_image_rows(db, message_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not message_ids:
        return {}
    rows = db.execute(
        """SELECT mi.message_id, mi.attachment_id, mi.created_at, mi.caption, a.name, a.media_type, a.size
           FROM message_images mi
           JOIN attachments a ON a.id = mi.attachment_id
           WHERE mi.message_id IN (SELECT value FROM json_each(?))
           ORDER BY mi.created_at ASC""",
        (json.dumps(list(dict.fromkeys(message_ids))),),
    ).fetchall()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["message_id"], []).append(dict(row))
    return grouped


def enrich_history_images(
    db,
    conversation_id: str,
    history: list[dict[str, Any]],
    *,
    vision_enabled: bool,
    current_images: list[str] = (),
) -> tuple[set[str], dict[str, tuple[str, str]]]:
    """Attach recent window images within budget; leave lightweight markers for older images.

    Returns (attached_attachment_ids, marker_handle_map).
    """
    backfill_message_images(db, conversation_id=conversation_id)
    prior = history[:-1]
    if not prior:
        return set(current_images), {}
    ids = [m["id"] for m in prior if m.get("id")]
    by_msg = message_image_rows(db, ids)
    if not by_msg:
        return set(current_images), {}

    window = max(0, min(6, int(os.getenv("CASPER_IMAGE_WINDOW", "2"))))
    max_auto_images = max(0, min(4, int(os.getenv("CASPER_AUTO_HISTORY_IMAGES", "2"))))
    attached = set(current_images)
    handle_map: dict[str, tuple[str, str]] = {}

    # Walk newest prior turns first to choose up to `window` recent image turns.
    recent_indices: set[int] = set()
    if vision_enabled and window > 0 and max_auto_images > 0:
        img_turns = 0
        auto_count = 0
        for idx in range(len(prior) - 1, -1, -1):
            mid = prior[idx].get("id")
            imgs = by_msg.get(mid) if mid else None
            if not imgs:
                continue
            if img_turns >= window or auto_count >= max_auto_images:
                break
            recent_indices.add(idx)
            img_turns += 1
            auto_count += len(imgs)

    for idx, msg in enumerate(prior):
        mid = msg.get("id")
        imgs = by_msg.get(mid) if mid else None
        if not imgs:
            continue
        if idx in recent_indices:
            resolved = []
            for item in imgs:
                aid = item["attachment_id"]
                handle_map[image_handle(aid)] = (mid, aid)
                if aid in attached:
                    continue
                path = attachment_path(aid)
                if not path.is_file():
                    continue
                try:
                    resolved.append(vision_asset(aid, item["media_type"]))
                    attached.add(aid)
                except Exception:
                    continue
            if resolved:
                msg["images"] = resolved
                continue
        # Older images (or when vision is off): append compact text index marker.
        markers = []
        for item in imgs:
            aid = item["attachment_id"]
            h = image_handle(aid)
            handle_map[h] = (mid, aid)
            day = datetime.fromtimestamp(item["created_at"]).strftime("%Y-%m-%d")
            markers.append(f"[历史图片 handle={h} 名称={item['name']} 日期={day}]")
        if markers:
            msg["content"] = msg["content"] + "\n" + " ".join(markers)

    return attached, handle_map


def _date_range(query: str, now: datetime) -> tuple[float, float] | None:
    if m := _DATE_YMD.search(query):
        year, month = int(m[1]), int(m[2])
        if 1 <= month <= 12:
            if m[3]:
                day = min(28 if month == 2 else 30, max(1, int(m[3])))
                start = datetime(year, month, day)
                return (start - timedelta(days=2)).timestamp(), (start + timedelta(days=3)).timestamp()
            start = datetime(year, month, 1)
            end = datetime(year + (month == 12), (month % 12) + 1, 1)
            return start.timestamp(), end.timestamp()
    if m := _REL_MONTHS.search(query):
        months = _cn_int(m[1])
        center = now - timedelta(days=months * 30)
        return (center - timedelta(days=45)).timestamp(), (center + timedelta(days=45)).timestamp()
    if m := _REL_DAYS.search(query):
        days = _cn_int(m[1])
        center = now - timedelta(days=days)
        return (center - timedelta(days=3)).timestamp(), (center + timedelta(days=3)).timestamp()
    if "昨天" in query:
        day = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return day.timestamp(), (day + timedelta(days=2)).timestamp()
    if "上周" in query:
        return (now - timedelta(days=14)).timestamp(), (now - timedelta(days=4)).timestamp()
    if m := _DATE_MD.search(query):
        month = int(m[1])
        if 1 <= month <= 12:
            year = now.year if month <= now.month else now.year - 1
            start = datetime(year, month, 1)
            end = datetime(year + (month == 12), (month % 12) + 1, 1)
            return start.timestamp(), end.timestamp()
    return None


def search_images(
    chat: str,
    query: str,
    *,
    attached_ids: set[str] | None = None,
    limit: int = 6,
) -> tuple[list[dict[str, Any]], dict[str, tuple[str, str]]]:
    """Search authorized historical images by keyword, date, conversation, or surrounding turns."""
    attached = attached_ids or set()
    now = datetime.now()
    date_bounds = _date_range(query, now)
    cleaned_q = re.sub(r"^(?:找|查|翻|看|搜)?(?:一下)?(?:历史)?(?:图片|照片|截图)?[：:\s]*", "", (query or "").strip())
    for pat in (_DATE_YMD, _REL_MONTHS, _REL_DAYS, _DATE_MD):
        cleaned_q = pat.sub(" ", cleaned_q)
    cleaned_q = re.sub(r"(?:上个月|上月|这个月|本月|昨天|前天|上周|这周|最近)", " ", cleaned_q).strip()
    terms = [
        t for t in short_terms(cleaned_q)
        if t not in {"图片", "照片", "截图", "以前", "之前", "当时", "那个", "那张", "这条", "那条", "个月", "上个", "最近"}
    ]
    broad = not terms and not date_bounds

    with database() as db:
        backfill_message_images(db)
        scope, params = history_scope(db, chat, channels=True)
        where_scope = f"(mi.conversation_id = :chat OR ({scope}))" if scope != "0" else "mi.conversation_id = :chat"
        rows = db.execute(
            f"""SELECT mi.message_id, mi.attachment_id, mi.conversation_id, mi.created_at, mi.caption,
                       a.name, a.media_type, a.size, c.title AS conversation_title,
                       m.content AS message_content,
                       (SELECT substr(n.content, 1, 200) FROM visible_messages n
                        WHERE n.conversation_id = mi.conversation_id
                          AND (n.created_at, n.id) > (m.created_at, m.id)
                          AND n.role IN ('user', 'assistant')
                        ORDER BY n.created_at ASC, n.id ASC LIMIT 1) AS next_content,
                       (SELECT substr(p.content, 1, 160) FROM visible_messages p
                        WHERE p.conversation_id = mi.conversation_id
                          AND (p.created_at, p.id) < (m.created_at, m.id)
                          AND p.role IN ('user', 'assistant')
                        ORDER BY p.created_at DESC, p.id DESC LIMIT 1) AS prev_content
                FROM message_images mi
                JOIN visible_messages m ON m.id = mi.message_id
                JOIN active_conversations c ON c.id = mi.conversation_id
                JOIN attachments a ON a.id = mi.attachment_id
                WHERE {where_scope}
                ORDER BY mi.created_at DESC
                LIMIT 200""",
            dict(params, chat=chat),
        ).fetchall()

    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        item = dict(row)
        if not attachment_path(item["attachment_id"]).is_file():
            continue
        blob = " ".join(
            filter(None, [
                item["caption"],
                item["name"],
                item["conversation_title"],
                item["message_content"],
                item["prev_content"],
                item["next_content"],
            ])
        ).lower()
        score = 0.0
        if date_bounds:
            lo, hi = date_bounds
            if lo <= item["created_at"] <= hi:
                score += 2.0
            elif not terms:
                continue
        if terms:
            hits = sum(t in blob for t in terms)
            if hits == 0:
                continue
            score += hits / len(terms) * 3.0
            if cleaned_q and cleaned_q.lower() in blob:
                score += 1.5
        if broad:
            score = 1.0
        if score <= 0:
            continue
        if item["conversation_id"] == chat:
            score += 0.25
        scored.append((score, item))

    scored.sort(key=lambda pair: (pair[0], pair[1]["created_at"]), reverse=True)
    chosen = [item for _, item in scored[:limit]]
    handle_map: dict[str, tuple[str, str]] = {}
    results = []
    for item in chosen:
        aid = item["attachment_id"]
        h = image_handle(aid)
        handle_map[h] = (item["message_id"], aid)
        results.append({
            "handle": h,
            "message_id": item["message_id"],
            "attachment_id": aid,
            "date": datetime.fromtimestamp(item["created_at"]).strftime("%Y-%m-%d %H:%M"),
            "conversation_title": "本窗口" if item["conversation_id"] == chat else item["conversation_title"][:60],
            "name": item["name"],
            "caption": item["caption"][:120],
            "next_excerpt": (item["next_content"] or "")[:120],
            "already_attached": aid in attached,
        })
    return results, handle_map


def format_image_catalog(items: list[dict[str, Any]]) -> str:
    if not items:
        return "没有找到符合条件的历史图片。如确实找不到，请如实告知用户，不要编造图片内容。"
    lines = ["找到以下历史图片（如需查看某张原图细节，请单独输出一行 VIEW_IMAGE: handle）："]
    for item in items:
        tag = "（本轮已在上下文中，无需重复读取）" if item["already_attached"] else ""
        line = f"- handle={item['handle']} | {item['date']} | {item['conversation_title']} | {item['name']}{tag}"
        if item["caption"]:
            line += f"\n  当时消息：{item['caption']}"
        if item["next_excerpt"]:
            line += f"\n  后续回复：{item['next_excerpt']}"
        lines.append(line)
    return "\n".join(lines)


def read_historical_image(
    chat: str,
    handle: str,
    *,
    handle_map: dict[str, tuple[str, str]],
    attached_ids: set[str],
    vision_enabled: bool,
) -> tuple[ContextPart | None, list[str], str]:
    """Re-verify permissions, hash and visibility, then return original image + ±1 turn context."""
    clean = (handle or "").strip().split()[0] if handle else ""
    if not clean:
        return None, [], "请提供有效的图片 handle。"
    target = handle_map.get(clean)
    with database() as db:
        backfill_message_images(db)
        scope, params = history_scope(db, chat, channels=True)
        where_scope = f"(mi.conversation_id = :chat OR ({scope}))" if scope != "0" else "mi.conversation_id = :chat"
        if target:
            mid, aid = target
            row = db.execute(
                f"""SELECT mi.message_id, mi.attachment_id, a.name, a.media_type, a.size
                    FROM message_images mi
                    JOIN visible_messages m ON m.id = mi.message_id
                    JOIN active_conversations c ON c.id = mi.conversation_id
                    JOIN attachments a ON a.id = mi.attachment_id
                    WHERE mi.message_id = :mid AND mi.attachment_id = :aid AND {where_scope}""",
                dict(params, chat=chat, mid=mid, aid=aid),
            ).fetchone()
        else:
            if not re.fullmatch(r"[a-f0-9]{8,64}", clean):
                return None, [], "无效的图片 handle，请先用 SEARCH_IMAGES 查找。"
            row = db.execute(
                f"""SELECT mi.message_id, mi.attachment_id, a.name, a.media_type, a.size
                    FROM message_images mi
                    JOIN visible_messages m ON m.id = mi.message_id
                    JOIN active_conversations c ON c.id = mi.conversation_id
                    JOIN attachments a ON a.id = mi.attachment_id
                    WHERE mi.attachment_id LIKE :prefix AND {where_scope}
                    ORDER BY mi.created_at DESC LIMIT 1""",
                dict(params, chat=chat, prefix=clean + "%"),
            ).fetchone()

    if not row:
        return None, [], "这张图片不存在、已被删除或超出当前会话可见范围。"
    aid = row["attachment_id"]
    mid = row["message_id"]
    if aid in attached_ids:
        return None, [], "这张图片已经在本轮上下文中，直接查看即可，无需重复读取。"
    path = attachment_path(aid)
    if not path.is_file():
        return None, [], "原图文件已丢失，无法回读。"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != aid:
        return None, [], "原图文件校验不一致，已拒绝读取。"

    sources = expand_sources(chat, [mid], after=3)
    context_text = history_context(sources, chat) if sources else ""
    if not vision_enabled:
        part = ContextPart("历史图片上下文", f"当前模型不支持看图，仅返回原图 {row['name']} 的关联对话：\n{context_text}", [mid])
        return part, [], part.text

    asset = vision_asset(aid, row["media_type"])
    attached_ids.add(aid)
    body = f"已重新读取历史原图 {row['name']}（handle={image_handle(aid)}），图片已附带在本轮视觉输入中。\n{context_text}"
    part = ContextPart("回读历史图片", body, [mid])
    return part, [asset], body
