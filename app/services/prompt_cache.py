"""Prefix checkpoints and stable routing keys for API prompt caching."""
from contextvars import ContextVar
import hashlib
import json

from ..db import database

active_cache_key: ContextVar[str] = ContextVar("casper_cache_key", default="")


def _sha(payload) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def evaluate_checkpoint(db, cid: str, route: str, model: str, system: str, history: list[dict], history_start: str = "") -> dict:
    sys_hash = _sha([route, model, system])[:16]
    running, hashes, prior, index = hashlib.sha256(sys_hash.encode("ascii")), [sys_hash], history[:-1], 0
    while index + 1 < len(prior):
        u, a = prior[index], prior[index + 1]
        if u.get("role") == "user" and a.get("role") == "assistant" and (a.get("content") or "").strip():
            pair = [[m.get("role", ""), m.get("content", ""), list(m.get("images", ()))] for m in (u, a)]
            running.update(json.dumps(pair, ensure_ascii=False).encode("utf-8"))
            hashes.append(running.hexdigest()[:16])
            index += 2
        else:
            index += 1

    row = db.execute("SELECT value FROM runtime_preferences WHERE key = ?", ("cache." + cid,)).fetchone()
    saved = json.loads(row[0]) if row else None
    if not saved:
        status = "first_turn"
    elif (saved.get("route"), saved.get("model")) != (route, model):
        status = "model_changed"
    elif saved.get("system_hash") != sys_hash:
        status = "system_changed"
    elif saved.get("prefix_hash") in hashes:
        status = "prefix_matched"
    elif saved.get("history_start") and history_start and saved["history_start"] != history_start:
        status = "window_shifted"
    else:
        status = "history_changed"

    return {
        "cache_key": "casper-" + _sha([cid, route, model])[:24],
        "system_hash": sys_hash, "prefix_hash": hashes[-1], "history_start": history_start,
        "pair_count": len(hashes) - 1, "prefix_reused": status == "prefix_matched", "status": status,
    }


def save_checkpoint(cid: str, route: str, model: str, info: dict | None) -> None:
    if not info:
        return
    payload = json.dumps({**info, "route": route, "model": model})
    with database() as db:
        db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES (?, ?)", ("cache." + cid, payload))
