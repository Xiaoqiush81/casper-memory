"""Deterministic prefix fingerprinting, checkpoint tracking and invalidation for prompt caching."""
from __future__ import annotations

from contextvars import ContextVar
import hashlib
import json
import time
from typing import Any

from ..db import database

active_cache_key: ContextVar[str] = ContextVar("casper_cache_key", default="")


def _sha256(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def cache_key(conversation_id: str, route: str, model: str) -> str:
    """Stable short routing key for OpenAI prompt_cache_key affinity."""
    return "casper-" + _sha256([conversation_id, route, model])[:24]


def completed_pairs(history: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Extract contiguous completed (user, assistant) pairs preceding the current user message."""
    prior = history[:-1]
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    index = 0
    while index + 1 < len(prior):
        u, a = prior[index], prior[index + 1]
        if u.get("role") == "user" and a.get("role") == "assistant" and (a.get("content") or "").strip():
            pairs.append((u, a))
            index += 2
        else:
            index += 1
    return pairs


def _wire_item(item: dict[str, Any]) -> list[Any]:
    return [
        item.get("role", ""),
        item.get("content", ""),
        list(item.get("images", ())),
    ]


def evaluate_checkpoint(
    db,
    conversation_id: str,
    route: str,
    model: str,
    system: str,
    history: list[dict[str, Any]],
    history_start: str = "",
) -> dict[str, Any]:
    """Compute prefix hashes and compare against the saved checkpoint for diagnostics."""
    system_hash = _sha256([route, model, system])
    pairs = completed_pairs(history)
    running = hashlib.sha256(system_hash.encode("ascii"))
    pair_hashes: list[str] = [system_hash]
    for user_msg, asst_msg in pairs:
        running.update(json.dumps([_wire_item(user_msg), _wire_item(asst_msg)], ensure_ascii=False).encode("utf-8"))
        pair_hashes.append(running.hexdigest())
    prefix_hash = pair_hashes[-1]
    anchor_id = history[-2].get("id", "") if len(history) >= 2 else ""

    saved = db.execute(
        "SELECT route, model, system_hash, prefix_hash, anchor_message_id, history_start, pair_count "
        "FROM cache_checkpoints WHERE conversation_id = ?",
        (conversation_id,),
    ).fetchone()

    reused = False
    reason = "first_turn"
    if saved:
        if saved["route"] != route or saved["model"] != model:
            reason = "model_changed"
        elif saved["system_hash"] != system_hash:
            reason = "system_changed"
        elif saved["prefix_hash"] == prefix_hash or saved["prefix_hash"] in pair_hashes:
            reused = True
            reason = "prefix_matched"
        elif saved["history_start"] and history_start and saved["history_start"] != history_start:
            reason = "window_shifted"
        else:
            reason = "history_changed"

    return {
        "cache_key": cache_key(conversation_id, route, model),
        "system_hash": system_hash[:16],
        "prefix_hash": prefix_hash[:16],
        "full_system_hash": system_hash,
        "full_prefix_hash": prefix_hash,
        "anchor_message_id": anchor_id,
        "history_start": history_start,
        "pair_count": len(pairs),
        "prefix_reused": reused,
        "checkpoint_status": reason,
    }


def save_checkpoint(
    conversation_id: str,
    route: str,
    model: str,
    info: dict[str, Any],
    *,
    connection=None,
) -> None:
    if not info:
        return
    sql = """
        INSERT INTO cache_checkpoints(
            conversation_id, route, model, system_hash, prefix_hash,
            anchor_message_id, history_start, pair_count, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(conversation_id) DO UPDATE SET
            route=excluded.route,
            model=excluded.model,
            system_hash=excluded.system_hash,
            prefix_hash=excluded.prefix_hash,
            anchor_message_id=excluded.anchor_message_id,
            history_start=excluded.history_start,
            pair_count=excluded.pair_count,
            updated_at=excluded.updated_at
    """
    params = (
        conversation_id,
        route,
        model,
        info["full_system_hash"],
        info["full_prefix_hash"],
        info.get("anchor_message_id", ""),
        info.get("history_start", ""),
        int(info.get("pair_count", 0)),
        time.time(),
    )
    if connection is not None:
        connection.execute(sql, params)
    else:
        with database() as db:
            db.execute(sql, params)


def invalidate_checkpoint(conversation_id: str, *, connection=None) -> None:
    if connection is not None:
        connection.execute("DELETE FROM cache_checkpoints WHERE conversation_id = ?", (conversation_id,))
    else:
        with database() as db:
            db.execute("DELETE FROM cache_checkpoints WHERE conversation_id = ?", (conversation_id,))
