"""Budget-triggered incremental conversation compaction with graceful fallback.

Compaction produces a temporary conversation context digest stored in
`conversation_compactions`. It NEVER rewrites raw messages and NEVER writes to
or activates reviewed long-term `memories`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Any

import httpx

from ..config import Settings
from ..db import database
from .billing import check_budget, record_usage
from .context_budget import estimate_tokens, text_budget

log = logging.getLogger(__name__)

_COMPACT_PROMPT = (
    "请将以下较早的对话整理为简洁、忠实原意的临时上下文压缩摘要（这不是长期记忆，不编造任何未说过的信息）。\n"
    "请按时间线索保留：\n"
    "1. 情绪状态、相处氛围与关系动态\n"
    "2. 双方提到的玩笑、昵称或共同梗\n"
    "3. 关键事件经过（起因、纠结的点、最终结果）\n"
    "4. 明确的决定、约定、偏好变化与用户的最新纠正（新纠正优先于旧说法）\n"
    "5. 尚未解决的问题与待跟进事项\n"
    "控制在 600 字以内，只输出摘要正文。"
)


def _watermark() -> int:
    raw = os.getenv("CASPER_COMPACT_TOKENS", "").strip()
    if raw:
        return max(0, int(raw))
    return max(2048, int(text_budget() * 0.65))


def _keep_recent() -> int:
    return max(4, int(os.getenv("CASPER_COMPACT_KEEP_RECENT", "8")))


def _enabled() -> bool:
    return os.getenv("CASPER_COMPACTION", "1").strip().lower() not in {"0", "false", "off"}


def source_digest(messages: list[dict[str, Any]]) -> str:
    payload = [
        [m["id"], m["role"], m["content"], round(float(m["created_at"]), 3)]
        for m in messages
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def load_valid_compaction(db, conversation_id: str, all_messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return saved compaction only if its covered prefix matches the exact current source digest."""
    row = db.execute(
        "SELECT * FROM conversation_compactions WHERE conversation_id = ?",
        (conversation_id,),
    ).fetchone()
    if not row:
        return None
    covered = int(row["covered_count"])
    if covered <= 0 or covered > len(all_messages):
        return None
    prefix = all_messages[:covered]
    if prefix[-1]["id"] != row["covered_until_id"] or source_digest(prefix) != row["source_digest"]:
        return None
    return dict(row)


def invalidate_compaction(conversation_id: str, *, connection=None) -> None:
    if connection is not None:
        connection.execute("DELETE FROM conversation_compactions WHERE conversation_id = ?", (conversation_id,))
    else:
        with database() as db:
            db.execute("DELETE FROM conversation_compactions WHERE conversation_id = ?", (conversation_id,))


def _all_visible_messages(db, conversation_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        """SELECT id, role, content, created_at FROM visible_messages
           WHERE conversation_id = ? AND role IN ('user', 'assistant')
           ORDER BY created_at ASC, id ASC""",
        (conversation_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _render_chunk(prior_summary: str, messages: list[dict[str, Any]]) -> str:
    parts = []
    if prior_summary:
        parts.append(f"【此前已压缩的更早对话摘要】\n{prior_summary}")
    lines = ["【新增待并入的对话原文】"]
    for m in messages:
        who = "用户" if m["role"] == "user" else "Casper"
        lines.append(f"{who}: {m['content'][:1200]}")
    parts.append("\n".join(lines))
    return "\n\n".join(parts)


async def _native_responses_compact(
    settings: Settings,
    conversation_id: str,
    prior_items: list[dict[str, Any]],
    new_messages: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], int] | None:
    """Try OpenAI Responses native /responses/compact when available."""
    if settings.provider != "openai-responses" or not settings.api_key or not settings.model:
        return None
    if os.getenv("CASPER_NATIVE_COMPACT", "1").strip().lower() in {"0", "false", "off"}:
        return None
    items = [*prior_items, *[{"role": m["role"], "content": m["content"]} for m in new_messages]]
    payload = {"model": settings.model, "input": items}
    headers = {"Authorization": f"Bearer {settings.api_key}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(settings.api_base + "/responses/compact", json=payload, headers=headers)
        if resp.status_code >= 400:
            return None
        data = resp.json()
        output = data.get("output") or data.get("items") or []
        if not isinstance(output, list) or not output:
            return None
        usage = data.get("usage") or {}
        record_usage(
            conversation_id, settings.provider, data.get("model") or settings.model,
            int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0),
            int((usage.get("input_tokens_details") or {}).get("cached_tokens") or 0),
            settings=settings, activity="compaction",
        )
        texts = []
        for item in output:
            if isinstance(item, dict):
                if isinstance(item.get("summary"), str) and item["summary"].strip():
                    texts.append(item["summary"].strip())
                elif isinstance(item.get("content"), str) and item["content"].strip():
                    texts.append(item["content"].strip())
        summary_text = "\n".join(texts).strip()
        serialized = json.dumps(output, ensure_ascii=False)
        tokens = estimate_tokens(summary_text or serialized)
        if tokens <= 0 or tokens > 12000:
            return None
        return summary_text, output, tokens
    except Exception as exc:  # noqa: BLE001
        log.debug("Native compaction unavailable (%s); falling back to structured summary", type(exc).__name__)
        return None


async def _llm_summary_compact(
    settings: Settings,
    conversation_id: str,
    prior_summary: str,
    new_messages: list[dict[str, Any]],
) -> tuple[str, int] | None:
    """Fallback structured summary compaction via the active provider."""
    if settings.provider == "demo":
        return None
    from .providers import generate_reply

    source_text = _render_chunk(prior_summary, new_messages)
    before_tokens = estimate_tokens(source_text)
    if before_tokens <= 200:
        return None
    check_budget(settings)
    reply = await generate_reply(
        settings,
        [{"role": "user", "content": source_text}],
        _COMPACT_PROMPT,
    )
    record_usage(
        conversation_id, reply.provider, reply.model,
        reply.input_tokens, reply.output_tokens, reply.cached_input_tokens,
        settings=settings, activity="compaction",
    )
    summary = reply.content.strip()
    after_tokens = estimate_tokens(summary)
    if not summary or after_tokens >= before_tokens or after_tokens > 4000:
        return None
    return summary, after_tokens


async def maybe_compact(
    conversation_id: str,
    settings: Settings,
    *,
    watermark: int | None = None,
    keep_recent: int | None = None,
) -> dict[str, Any] | None:
    """Check context budget and incrementally compact older turns if needed.

    Always safe to call before `prepare_context`: never raises on compaction failure.
    """
    if not _enabled():
        return None
    limit = _watermark() if watermark is None else watermark
    if limit <= 0:
        return None
    tail = _keep_recent() if keep_recent is None else keep_recent

    with database() as db:
        all_msgs = _all_visible_messages(db, conversation_id)
        existing = load_valid_compaction(db, conversation_id, all_msgs)
        if existing is None and db.execute(
            "SELECT 1 FROM conversation_compactions WHERE conversation_id = ?", (conversation_id,)
        ).fetchone():
            invalidate_compaction(conversation_id, connection=db)

    total = len(all_msgs)
    if total <= tail + 2:
        return existing

    a = existing["covered_count"] if existing else 0
    b = total - tail
    if b <= a:
        return existing

    # Estimate effective prompt tokens (prior summary + uncovered messages).
    prior_tokens = existing["token_count"] if existing else 0
    uncovered_tokens = sum(estimate_tokens(m["content"]) + 4 for m in all_msgs[a:])
    new_chunk_tokens = sum(estimate_tokens(m["content"]) + 4 for m in all_msgs[a:b])
    if prior_tokens + uncovered_tokens < limit:
        return existing
    if a > 0 and new_chunk_tokens < max(600, limit // 4):
        return existing

    new_chunk = all_msgs[a:b]
    prior_summary = existing["summary_text"] if existing else ""
    prior_items = json.loads(existing["payload_json"]) if existing and existing.get("payload_json") else []
    next_version = (existing["summary_version"] + 1) if existing else 1

    try:
        native = await _native_responses_compact(settings, conversation_id, prior_items, new_chunk)
        if native is not None:
            summary_text, payload_items, after_tokens = native
            mode = "native"
        else:
            llm = await _llm_summary_compact(settings, conversation_id, prior_summary, new_chunk)
            if llm is None:
                return existing
            summary_text, after_tokens = llm
            payload_items = []
            mode = "summary"
    except Exception as exc:  # noqa: BLE001 - compaction must never break normal chat
        log.warning("Conversation compaction skipped (%s): %s", type(exc).__name__, exc)
        return existing

    digest = source_digest(all_msgs[:b])
    until_id = all_msgs[b - 1]["id"]
    now = time.time()
    record = {
        "conversation_id": conversation_id,
        "covered_count": b,
        "covered_until_id": until_id,
        "source_digest": digest,
        "summary_version": next_version,
        "mode": mode,
        "payload_json": json.dumps(payload_items, ensure_ascii=False),
        "summary_text": summary_text,
        "token_count": after_tokens,
        "model": settings.model,
        "updated_at": now,
    }
    with database() as db:
        # Re-verify nothing edited the covered prefix while the compaction call was in flight.
        fresh = _all_visible_messages(db, conversation_id)
        if len(fresh) >= b and source_digest(fresh[:b]) == digest:
            db.execute(
                """INSERT INTO conversation_compactions(
                       conversation_id, covered_count, covered_until_id, source_digest,
                       summary_version, mode, payload_json, summary_text, token_count, model, updated_at
                   ) VALUES (
                       :conversation_id, :covered_count, :covered_until_id, :source_digest,
                       :summary_version, :mode, :payload_json, :summary_text, :token_count, :model, :updated_at
                   )
                   ON CONFLICT(conversation_id) DO UPDATE SET
                       covered_count=excluded.covered_count,
                       covered_until_id=excluded.covered_until_id,
                       source_digest=excluded.source_digest,
                       summary_version=excluded.summary_version,
                       mode=excluded.mode,
                       payload_json=excluded.payload_json,
                       summary_text=excluded.summary_text,
                       token_count=excluded.token_count,
                       model=excluded.model,
                       updated_at=excluded.updated_at""",
                record,
            )
            return record
    return existing


def active_compaction_summary(db, conversation_id: str) -> dict[str, Any] | None:
    """Read valid persisted compaction for injection into turn context."""
    all_msgs = _all_visible_messages(db, conversation_id)
    return load_valid_compaction(db, conversation_id, all_msgs)
