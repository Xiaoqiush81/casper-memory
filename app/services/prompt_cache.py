"""Prefix checkpoints and stable routing keys for API prompt caching."""
from contextvars import ContextVar
import hashlib, json
from ..db import database

active_cache_key: ContextVar[str] = ContextVar("casper_cache_key", default="")

def _sha(payload) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()).hexdigest()

def evaluate_checkpoint(db, cid: str, route: str, model: str, system: str, history: list[dict], history_start: str = "") -> dict:
    sys_h, i, prior = _sha([route, model, system])[:16], 0, history[:-1]
    running, hashes = hashlib.sha256(sys_h.encode("ascii")), [sys_h]
    while i + 1 < len(prior):
        u, a = prior[i], prior[i + 1]
        if u.get("role") == "user" and a.get("role") == "assistant" and (a.get("content") or "").strip():
            running.update(json.dumps([[m.get("role", ""), m.get("content", ""), list(m.get("images", ()))] for m in (u, a)], ensure_ascii=False).encode())
            hashes.append(running.hexdigest()[:16])
            i += 2
        else:
            i += 1
    row = db.execute("SELECT value FROM runtime_preferences WHERE key=?", ("cache." + cid,)).fetchone()
    saved = json.loads(row[0]) if row else None
    status = ("first_turn" if not saved else "model_changed" if (saved.get("route"), saved.get("model")) != (route, model) else
              "system_changed" if saved.get("system_hash") != sys_h else "prefix_matched" if saved.get("prefix_hash") in hashes else
              "window_shifted" if saved.get("history_start") and history_start and saved["history_start"] != history_start else "history_changed")
    return {"cache_key": "casper-" + _sha([cid, route, model])[:24], "system_hash": sys_h, "prefix_hash": hashes[-1],
            "history_start": history_start, "pair_count": len(hashes) - 1, "prefix_reused": status == "prefix_matched", "status": status}

def save_checkpoint(cid: str, route: str, model: str, info: dict | None) -> None:
    if info:
        with database() as db:
            db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES (?,?)", ("cache." + cid, json.dumps({**info, "route": route, "model": model})))
