"""Budget-triggered incremental conversation compaction stored in runtime_preferences."""
import hashlib
import json
import logging
import os
import time
import httpx

from ..config import Settings
from ..db import database
from .billing import check_budget, record_usage
from .context_budget import estimate_tokens, text_budget

log = logging.getLogger(__name__)
_PROMPT = (
    "将较早对话整理为600字以内的临时上下文摘要（非长期记忆，勿编造）。"
    "按时间保留：情绪与关系氛围、共同玩笑/梗、关键事件经过（起因/纠结/结果）、"
    "决定/约定/最新纠正（新纠正优先于旧说法）、未完事项。只输出摘要正文。"
)


def _digest(messages: list[dict]) -> str:
    payload = [[m["id"], m["role"], m["content"], round(float(m["created_at"]), 3)] for m in messages]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _visible_messages(db, cid: str) -> list[dict]:
    rows = db.execute(
        "SELECT id, role, content, created_at FROM visible_messages "
        "WHERE conversation_id = ? AND role IN ('user', 'assistant') ORDER BY created_at ASC, id ASC",
        (cid,),
    )
    return [dict(r) for r in rows]


def active_compaction_summary(db, cid: str, messages: list[dict] | None = None) -> dict | None:
    row = db.execute("SELECT value FROM runtime_preferences WHERE key = ?", ("compact." + cid,)).fetchone()
    if not row:
        return None
    rec = json.loads(row[0])
    msgs = _visible_messages(db, cid) if messages is None else messages
    n = int(rec.get("covered_count", 0))
    if 0 < n <= len(msgs) and msgs[n - 1]["id"] == rec.get("covered_until_id") and _digest(msgs[:n]) == rec.get("source_digest"):
        return rec
    return None


async def _native_compact(settings: Settings, cid: str, prior: list, chunk: list[dict]):
    if settings.provider != "openai-responses" or not settings.api_key or not settings.model:
        return None
    if os.getenv("CASPER_NATIVE_COMPACT", "1").strip().lower() in {"0", "false", "off"}:
        return None
    items = [*prior, *[{"role": m["role"], "content": m["content"]} for m in chunk]]
    headers = {"Authorization": f"Bearer {settings.api_key}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(settings.api_base + "/responses/compact", json={"model": settings.model, "input": items}, headers=headers)
        if resp.status_code >= 400:
            return None
        data = resp.json()
        out = data.get("output") or data.get("items") or []
        if not isinstance(out, list) or not out:
            return None
        u = data.get("usage") or {}
        record_usage(
            cid, settings.provider, data.get("model") or settings.model,
            int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0),
            int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0),
            settings=settings, activity="compaction",
        )
        texts = [v.strip() for i in out if isinstance(i, dict) for k in ("summary", "content") if isinstance(v := i.get(k), str) and v.strip()]
        summary = "\n".join(texts)
        tokens = estimate_tokens(summary or json.dumps(out, ensure_ascii=False))
        return (summary, out, tokens) if 0 < tokens <= 12000 else None
    except Exception:
        return None


async def maybe_compact(cid: str, settings: Settings, *, watermark: int | None = None, keep_recent: int | None = None) -> dict | None:
    if os.getenv("CASPER_COMPACTION", "1").strip().lower() in {"0", "false", "off"}:
        return None
    raw_wm = os.getenv("CASPER_COMPACT_TOKENS", "").strip()
    limit = (max(0, int(raw_wm)) if raw_wm else max(2048, int(text_budget() * 0.65))) if watermark is None else watermark
    tail = max(4, int(os.getenv("CASPER_COMPACT_KEEP_RECENT", "8"))) if keep_recent is None else keep_recent
    if limit <= 0:
        return None

    with database() as db:
        msgs = _visible_messages(db, cid)
        existing = active_compaction_summary(db, cid, msgs)
        if existing is None:
            db.execute("DELETE FROM runtime_preferences WHERE key = ?", ("compact." + cid,))

    start, end = (existing["covered_count"] if existing else 0), len(msgs) - tail
    if len(msgs) <= tail + 2 or end <= start:
        return existing
    prior_tokens = existing["token_count"] if existing else 0
    if prior_tokens + sum(estimate_tokens(m["content"]) + 4 for m in msgs[start:]) < limit:
        return existing
    if start > 0 and sum(estimate_tokens(m["content"]) + 4 for m in msgs[start:end]) < max(600, limit // 4):
        return existing

    chunk, prior_text = msgs[start:end], (existing["summary_text"] if existing else "")
    try:
        if native := await _native_compact(settings, cid, (existing.get("payload") or []) if existing else [], chunk):
            summary, payload_items, tokens, mode = *native, "native"
        else:
            if settings.provider == "demo":
                return existing
            from .providers import generate_reply

            prefix = f"【此前已压缩的更早对话摘要】\n{prior_text}\n\n" if prior_text else ""
            lines = [f"{'用户' if m['role'] == 'user' else 'Casper'}: {m['content'][:1200]}" for m in chunk]
            body = prefix + "【新增待并入的对话原文】\n" + "\n".join(lines)
            if (before_tokens := estimate_tokens(body)) <= 200:
                return existing
            check_budget(settings)
            reply = await generate_reply(settings, [{"role": "user", "content": body}], _PROMPT)
            record_usage(
                cid, reply.provider, reply.model, reply.input_tokens, reply.output_tokens,
                reply.cached_input_tokens, settings=settings, activity="compaction",
            )
            summary, payload_items, mode = reply.content.strip(), [], "summary"
            tokens = estimate_tokens(summary)
            if not summary or tokens >= before_tokens or tokens > 4000:
                return existing
    except Exception as exc:
        log.warning("Conversation compaction skipped (%s): %s", type(exc).__name__, exc)
        return existing

    digest = _digest(msgs[:end])
    rec = {
        "covered_count": end, "covered_until_id": msgs[end - 1]["id"], "source_digest": digest,
        "summary_version": (existing["summary_version"] + 1) if existing else 1, "mode": mode,
        "payload": payload_items, "summary_text": summary, "token_count": tokens,
        "model": settings.model, "updated_at": time.time(),
    }
    with database() as db:
        fresh = _visible_messages(db, cid)
        if len(fresh) >= end and _digest(fresh[:end]) == digest:
            db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES (?, ?)", ("compact." + cid, json.dumps(rec, ensure_ascii=False)))
            return rec
    return existing
