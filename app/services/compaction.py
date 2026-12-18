"""Budget-triggered incremental conversation compaction stored in runtime_preferences."""
import hashlib, json, logging, os, time, httpx
from ..config import Settings
from ..db import database
from .billing import check_budget, record_usage
from .context_budget import estimate_tokens, text_budget

_PROMPT = "将较早对话整理为600字以内的临时上下文摘要（非长期记忆，勿编造）。按时间保留：情绪与关系氛围、共同玩笑/梗、关键事件经过（起因/纠结/结果）、决定/约定/最新纠正（新纠正优先于旧说法）、未完事项。只输出摘要正文。"
_digest = lambda msgs: hashlib.sha256(json.dumps([[m["id"], m["role"], m["content"], round(float(m["created_at"]), 3)] for m in msgs], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
_visible = lambda db, cid: [dict(r) for r in db.execute("SELECT id,role,content,created_at FROM visible_messages WHERE conversation_id=? AND role IN ('user','assistant') ORDER BY created_at ASC,id ASC", (cid,))]

def active_compaction_summary(db, cid: str, messages: list[dict] | None = None) -> dict | None:
    if not (row := db.execute("SELECT value FROM runtime_preferences WHERE key=?", ("compact." + cid,)).fetchone()):
        return None
    rec, msgs = json.loads(row[0]), (_visible(db, cid) if messages is None else messages)
    n = int(rec.get("covered_count", 0))
    return rec if 0 < n <= len(msgs) and msgs[n - 1]["id"] == rec.get("covered_until_id") and _digest(msgs[:n]) == rec.get("source_digest") else None

async def _native_compact(settings: Settings, cid: str, prior: list, chunk: list[dict]):
    if settings.provider != "openai-responses" or not settings.api_key or not settings.model or os.getenv("CASPER_NATIVE_COMPACT", "1") in {"0", "false", "off"}:
        return None
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(settings.api_base + "/responses/compact", headers={"Authorization": f"Bearer {settings.api_key}", "Content-Type": "application/json"},
                                     json={"model": settings.model, "input": [*prior, *[{"role": m["role"], "content": m["content"]} for m in chunk]]})
        if resp.status_code >= 400 or not isinstance(out := (data := resp.json()).get("output") or data.get("items"), list) or not out:
            return None
        u = data.get("usage") or {}
        record_usage(cid, settings.provider, data.get("model") or settings.model, int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0), int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0), settings=settings, activity="compaction")
        text = "\n".join(v.strip() for i in out if isinstance(i, dict) for k in ("summary", "content") if isinstance(v := i.get(k), str) and v.strip())
        return (text, out, tok) if 0 < (tok := estimate_tokens(text or json.dumps(out, ensure_ascii=False))) <= 12000 else None
    except Exception:
        return None

async def maybe_compact(cid: str, settings: Settings, *, watermark: int | None = None, keep_recent: int | None = None) -> dict | None:
    raw_wm = os.getenv("CASPER_COMPACT_TOKENS", "").strip()
    limit = (max(0, int(raw_wm)) if raw_wm else max(2048, int(text_budget() * 0.65))) if watermark is None else watermark
    tail = max(4, int(os.getenv("CASPER_COMPACT_KEEP_RECENT", "8"))) if keep_recent is None else keep_recent
    if os.getenv("CASPER_COMPACTION", "1").strip().lower() in {"0", "false", "off"} or limit <= 0:
        return None
    with database() as db:
        msgs = _visible(db, cid)
        existing = active_compaction_summary(db, cid, msgs)
        if existing is None:
            db.execute("DELETE FROM runtime_preferences WHERE key=?", ("compact." + cid,))
    a, b = (existing["covered_count"] if existing else 0), len(msgs) - tail
    if len(msgs) <= tail + 2 or b <= a or (existing["token_count"] if existing else 0) + sum(estimate_tokens(m["content"]) + 4 for m in msgs[a:]) < limit or (a > 0 and sum(estimate_tokens(m["content"]) + 4 for m in msgs[a:b]) < max(600, limit // 4)):
        return existing
    chunk, prior_text = msgs[a:b], (existing["summary_text"] if existing else "")
    try:
        if native := await _native_compact(settings, cid, (existing.get("payload") or []) if existing else [], chunk):
            summary, payload_items, tokens, mode = *native, "native"
        else:
            if settings.provider == "demo":
                return existing
            from .providers import generate_reply
            body = (f"【此前已压缩的更早对话摘要】\n{prior_text}\n\n" if prior_text else "") + "【新增待并入的对话原文】\n" + "\n".join(f"{'用户' if m['role']=='user' else 'Casper'}: {m['content'][:1200]}" for m in chunk)
            if (before := estimate_tokens(body)) <= 200:
                return existing
            check_budget(settings)
            reply = await generate_reply(settings, [{"role": "user", "content": body}], _PROMPT)
            record_usage(cid, reply.provider, reply.model, reply.input_tokens, reply.output_tokens, reply.cached_input_tokens, settings=settings, activity="compaction")
            summary, payload_items, mode = reply.content.strip(), [], "summary"
            if not summary or (tokens := estimate_tokens(summary)) >= before or tokens > 4000:
                return existing
    except Exception as exc:
        logging.getLogger(__name__).warning("Conversation compaction skipped (%s): %s", type(exc).__name__, exc)
        return existing
    digest = _digest(msgs[:b])
    rec = {"covered_count": b, "covered_until_id": msgs[b - 1]["id"], "source_digest": digest, "summary_version": (existing["summary_version"] + 1) if existing else 1,
           "mode": mode, "payload": payload_items, "summary_text": summary, "token_count": tokens, "model": settings.model, "updated_at": time.time()}
    with database() as db:
        if len(fresh := _visible(db, cid)) >= b and _digest(fresh[:b]) == digest:
            db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES (?,?)", ("compact." + cid, json.dumps(rec, ensure_ascii=False)))
            return rec
    return existing
