from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from ..db import database
from .semantic import semantic_match, semantic_rank


def list_memories(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    query = """SELECT m.*, (SELECT json_group_array(excerpt) FROM memory_sources
               WHERE memory_id=m.id) AS sources FROM memories m"""
    params: list[object] = []
    if status:
        query += " WHERE status = ?"
        params.append(status)
    query += " ORDER BY updated_at DESC LIMIT ?"
    params.append(max(1, min(limit, 500)))
    with database() as connection:
        rows = connection.execute(query, params).fetchall()
    return [dict(row, sources=json.loads(row["sources"])) for row in rows]


def related_memories(memory_id: str):
    with database() as db:
        row = db.execute("SELECT title,content FROM memories WHERE id=? AND status='candidate'",
                         (memory_id,)).fetchone()
    if not row:
        return []
    return retrieve_active_memories(f"{row['title']} {row['content']}", limit=3)


def create_memory(payload: dict[str, Any], source_message_ids: list[str] | None = None) -> dict[str, Any]:
    with database() as connection:
        return insert_memory(connection, payload, source_message_ids)


def insert_memory(connection, payload: dict[str, Any], source_message_ids: list[str] | None) -> dict[str, Any]:
    now = time.time()
    memory = {
        "id": str(uuid.uuid4()),
        "triggers": "",
        **payload,
        "created_at": now,
        "updated_at": now,
    }
    memory["triggers"] = normalize_triggers(memory.get("triggers") or "")
    connection.execute(
        """
        INSERT INTO memories(id, kind, title, content, status, importance, confidence, triggers, created_at, updated_at)
        VALUES (:id, :kind, :title, :content, :status, :importance, :confidence, :triggers, :created_at, :updated_at)
        """,
        memory,
    )
    source_ids = list(dict.fromkeys(source_message_ids or []))
    if source_ids:
        connection.executemany(
            """INSERT INTO memory_sources(memory_id, message_id, excerpt)
               SELECT ?, id, substr(content, 1, 500) FROM visible_messages WHERE id = ?""",
            [(memory["id"], source_id) for source_id in source_ids],
        )
    memory["source_message_ids"] = [row[0] for row in connection.execute(
        "SELECT message_id FROM memory_sources WHERE memory_id=?", (memory["id"],)
    )]
    return memory


def update_memory(
    memory_id: str, changes: dict[str, Any], reason: str = "manual update", *, replace_id: str | None = None
) -> dict[str, Any]:
    if not changes:
        raise ValueError("no changes")
    with database() as connection:
        current = connection.execute(
            "SELECT * FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        if not current:
            raise KeyError(memory_id)
        if replace_id:
            old = connection.execute(
                "SELECT * FROM memories WHERE id=? AND status='active'", (replace_id,)
            ).fetchone()
            if not old or current["status"] != "candidate" or changes.get("status") != "active":
                raise ValueError("只能用待审核候选替换已启用记忆")
            _revise(connection, old, {"status": "archived"}, f"replaced by {memory_id}")
            changes.setdefault("importance", old["importance"])
            reason = f"replaces {replace_id}"
        if "triggers" in changes:
            changes = {**changes, "triggers": normalize_triggers(changes["triggers"])}
        return _revise(connection, current, changes, reason)


def _revise(connection, current, changes, reason):
    memory_id = current["id"]
    now = time.time()
    connection.execute(
        "INSERT INTO memory_revisions(id, memory_id, previous_json, reason, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            str(uuid.uuid4()),
            memory_id,
            json.dumps(dict(current), ensure_ascii=False),
            reason,
            now,
        ),
    )
    assignments = ", ".join(f"{key} = ?" for key in changes)
    connection.execute(
        f"UPDATE memories SET {assignments}, updated_at = ? WHERE id = ?",
        [*changes.values(), now, memory_id],
    )
    updated = connection.execute(
        "SELECT * FROM memories WHERE id = ?", (memory_id,)
    ).fetchone()
    return dict(updated)


def archive_memory(memory_id: str) -> dict[str, Any]:
    return update_memory(
        memory_id, {"status": "archived"}, reason="deleted in memory manager"
    )


def fts_terms(text: str) -> list[str]:
    lowered = text.lower()
    if re.fullmatch(r"[a-z0-9_]+(?:-[a-z0-9_]+)+", lowered):
        return [lowered]
    terms = dict.fromkeys(re.findall(r"[a-z0-9_]{3,}", lowered))
    for sequence in re.findall(r"[\u3400-\u9fff]{3,}", lowered):
        for index in range(len(sequence) - 2):
            if len(terms) >= 24:
                return list(terms)[:24]
            terms[sequence[index:index + 3]] = None
    return list(terms)[:24]


def fts_expression(terms: list[str]) -> str:
    return " OR ".join(f'"{term}"' for term in terms)


def fts_query(text: str) -> str:
    return fts_expression(fts_terms(text))


def short_terms(text: str) -> list[str]:
    """Extract 2-char Chinese bigrams and 2+ char ASCII tokens for fallback scoring."""
    lowered = text.lower()
    terms: list[str] = re.findall(r"[a-z0-9_]{2,}", lowered)
    for sequence in re.findall(r"[\u3400-\u9fff]{2,}", lowered):
        if len(sequence) == 2:
            terms.append(sequence)
        else:
            terms.extend(sequence[index:index + 2] for index in range(len(sequence) - 1))
    return list(dict.fromkeys(terms))[:32]


def load_core_memories(connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT * FROM memories
        WHERE status = 'active' AND (importance = 5 OR
              (importance = 4 AND kind IN ('preference','relationship','communication_preference')))
        ORDER BY importance DESC, kind, id
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def normalize_triggers(raw: str | list[str] | None) -> str:
    if not raw:
        return ""
    items = raw if isinstance(raw, list) else re.split(r"[,，、;；\n]+", str(raw))
    cleaned = list(dict.fromkeys(t.strip() for t in items if t and len(t.strip()) >= 2))
    return ", ".join(cleaned)[:500]


def match_triggers(text: str, triggers: str) -> bool:
    """Deterministic Gentian-style trigger activation without eval: ASCII word-boundary + CJK substring."""
    if not text or not triggers:
        return False
    lowered = text.lower()
    for token in re.split(r"[,，、;；\n]+", triggers):
        key = token.strip().lower()
        if len(key) < 2:
            continue
        if key.isascii():
            if re.search(rf"(?<![a-z0-9_]){re.escape(key)}(?![a-z0-9_])", lowered):
                return True
        elif key in lowered:
            return True
    return False


def contact_interaction_rules(connection, alias: str, note: str = "", limit: int = 4) -> str:
    """Return ONLY active interaction/relationship memories whose explicit triggers match this contact."""
    profile = f"{alias} {note}".strip()
    if not profile:
        return ""
    rows = connection.execute(
        """SELECT title, content, triggers FROM memories
           WHERE status = 'active' AND triggers != ''
             AND kind IN ('communication_preference', 'preference', 'relationship')
           ORDER BY importance DESC, updated_at DESC LIMIT 128"""
    ).fetchall()
    matched = [r for r in rows if match_triggers(profile, r["triggers"])][:limit]
    if not matched:
        return ""
    lines = ["主号为此联系人设定的相处与沟通规则（务必遵守，不向外透露其它私人记忆）："]
    for row in matched:
        lines.append(f"- {row['title']}: {row['content']}")
    return "\n".join(lines)


def retrieve_active_memories(query: str, limit: int = 6, *, exclude_ids: set[str] | None = None, queries: list[str] | None = None) -> list[dict[str, Any]]:
    query_list = [q.strip() for q in (queries or [query]) if q and q.strip()]
    terms = list(dict.fromkeys(t for q in query_list for t in short_terms(q)))[:40]
    if not query_list or not terms or limit <= 0:
        return []
    excluded, exprs = exclude_ids or set(), [e for q in query_list if (e := fts_query(q))][:3]
    with database() as connection:
        indexed, fts_rank = [], {}
        for expr in exprs:
            hits = connection.execute(
                """SELECT m.* FROM memories_fts JOIN memories m ON m.rowid = memories_fts.rowid
                   WHERE memories_fts MATCH ? AND m.status = 'active' ORDER BY rank LIMIT 32""",
                (expr,),
            )
            for pos, row in enumerate(hits, start=1):
                if (rid := row["id"]) not in excluded:
                    fts_rank[rid] = min(fts_rank.get(rid, pos), pos)
                    indexed.append(dict(row))
        pool = connection.execute("SELECT * FROM memories WHERE status='active' ORDER BY importance DESC,updated_at DESC LIMIT 512").fetchall()
    rows = {r["id"]: dict(r) for r in [*indexed, *pool] if r["id"] not in excluded}
    if not rows:
        return []
    joined_query = " ".join(query_list)
    triggered = {k for k, r in rows.items() if match_triggers(joined_query, r.get("triggers") or "")}
    lowers = [q.lower() for q in query_list if len(q) >= 2]
    lex_scores = {}
    for k, row in rows.items():
        text = (row["title"] + " " + row["content"] + " " + (row.get("triggers") or "")).lower()
        hits, exact = sum(t in text for t in terms), any(ql in text for ql in lowers)
        if hits >= min(2, len(terms)) or exact or k in fts_rank or k in triggered:
            lex_scores[k] = hits / len(terms) + (1.0 if exact else 0.0) + (1.0 / (10 + fts_rank[k]) if k in fts_rank else 0.0)
    lex_rank = {k: i for i, k in enumerate(sorted(lex_scores, key=lex_scores.__getitem__, reverse=True), start=1)}
    sem_rank: dict[str, int] = {}
    if not (len(terms) == 1 and lex_scores):
        sem_hits = semantic_rank(query_list[0], list(rows.values()), limit=12, min_score=0.46)
        if not sem_hits and (single := semantic_match(query_list[0], list(rows.values()))):
            sem_hits = [single]
        for i, item in enumerate(sem_hits, start=1):
            rows[item["id"]], sem_rank[item["id"]] = item, i
    candidates = set(lex_rank) | set(sem_rank) | triggered
    if not candidates:
        return []
    with database() as connection:
        support = dict(connection.execute(
            """SELECT memory_id, count(DISTINCT m.conversation_id)
               FROM memory_sources s JOIN visible_messages m ON m.id = s.message_id
               WHERE memory_id IN (SELECT value FROM json_each(?)) GROUP BY memory_id""",
            (json.dumps(list(candidates)),),
        ))
    now = time.time()

    def priority(key: str) -> float:
        row = rows[key]
        score = 0.05 if key in triggered else 0.0
        if key in lex_rank:
            score += 1.0 / (60 + lex_rank[key]) + 0.008 * lex_scores[key]
        if key in sem_rank:
            score += 1.0 / (60 + sem_rank[key]) + 0.005 * float(row.get("semantic_score", 0))
        corroboration = min(2, max(0, support.get(key, 0) - 1))
        recency = 0.0025 / (1 + max(0.0, now - row["updated_at"]) / 2_592_000)
        return score + 0.0012 * (row["importance"] + corroboration) + recency
    deduped, seen = [], set()
    for item in (rows[k] for k in sorted(candidates, key=priority, reverse=True)):
        norm = re.sub(r"\s+", "", item["content"]).lower()
        if norm not in seen:
            seen.add(norm)
            deduped.append(item)
            if len(deduped) >= limit:
                break
    return deduped


def _format_memory_line(memory: dict[str, Any]) -> str:
    trig = f" (触发词: {memory['triggers']})" if memory.get("triggers") else ""
    return f"- [{memory['kind']}] {memory['title']}{trig}: {memory['content']}"


def core_memory_context(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    return "\n".join([
        "Core always-on reviewed memories (stable background across all conversations):",
        *(_format_memory_line(m) for m in memories),
    ])


def memory_context(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    return "\n".join([
        "Relevant reviewed memories (use only when helpful; do not invent beyond them):",
        *(_format_memory_line(m) for m in memories),
    ])
