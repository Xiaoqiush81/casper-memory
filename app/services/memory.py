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
        **payload,
        "created_at": now,
        "updated_at": now,
    }
    connection.execute(
        """
        INSERT INTO memories(id, kind, title, content, status, importance, confidence, created_at, updated_at)
        VALUES (:id, :kind, :title, :content, :status, :importance, :confidence, :created_at, :updated_at)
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


def retrieve_active_memories(
    query: str,
    limit: int = 6,
    *,
    exclude_ids: set[str] | None = None,
    queries: list[str] | None = None,
) -> list[dict[str, Any]]:
    query_list = [q.strip() for q in (queries or [query]) if q and q.strip()]
    if not query_list or limit <= 0:
        return []
    primary_query = query_list[0]
    terms = list(dict.fromkeys(t for q in query_list for t in short_terms(q)))[:40]
    if not terms:
        return []
    excluded = exclude_ids or set()
    expressions = [expr for q in query_list if (expr := fts_query(q))]
    with database() as connection:
        indexed_rows: list[dict[str, Any]] = []
        fts_rank: dict[str, int] = {}
        for expr in expressions[:3]:
            hits = connection.execute("""
                SELECT m.* FROM memories_fts JOIN memories m ON m.rowid=memories_fts.rowid
                WHERE memories_fts MATCH ? AND m.status='active' ORDER BY rank LIMIT 32
            """, (expr,)).fetchall()
            for rank_pos, row in enumerate(hits, start=1):
                rid = row["id"]
                if rid in excluded:
                    continue
                if rid not in fts_rank or rank_pos < fts_rank[rid]:
                    fts_rank[rid] = rank_pos
                indexed_rows.append(dict(row))
        pool = connection.execute("""
            SELECT * FROM memories WHERE status='active'
            ORDER BY importance DESC, updated_at DESC LIMIT 512
        """).fetchall()
    rows = {r["id"]: dict(r) for r in [*indexed_rows, *pool] if r["id"] not in excluded}
    if not rows:
        return []

    # Lane 1: Lexical scoring (FTS5 + multi-angle bigram/substring overlap).
    lexical_scores: dict[str, float] = {}
    q_lowers = [q.lower() for q in query_list]
    for key, row in rows.items():
        text = (row["title"] + " " + row["content"]).lower()
        hits = sum(t in text for t in terms)
        exact = any(ql in text for ql in q_lowers if len(ql) >= 2)
        if hits >= min(2, len(terms)) or exact or key in fts_rank:
            base = hits / len(terms) + (1.0 if exact else 0.0)
            if key in fts_rank:
                base += 1.0 / (10 + fts_rank[key])
            lexical_scores[key] = base
    lexical_order = sorted(lexical_scores, key=lexical_scores.__getitem__, reverse=True)
    lexical_rank = {key: idx for idx, key in enumerate(lexical_order, start=1)}

    # Lane 2: Semantic top-K ranking (skip only for unambiguous single short exact hit).
    sem_rank: dict[str, int] = {}
    if not (len(terms) == 1 and lexical_scores):
        sem_hits = semantic_rank(primary_query, list(rows.values()), limit=12, min_score=0.46)
        if not sem_hits:
            single = semantic_match(primary_query, list(rows.values()))
            if single:
                sem_hits = [single]
        for rank_pos, item in enumerate(sem_hits, start=1):
            key = item["id"]
            rows[key] = item
            sem_rank[key] = rank_pos

    candidates = set(lexical_rank) | set(sem_rank)
    if not candidates:
        return []

    with database() as connection:
        support = dict(connection.execute("""
            SELECT memory_id,count(DISTINCT m.conversation_id)
            FROM memory_sources s JOIN visible_messages m ON m.id=s.message_id
            WHERE memory_id IN (SELECT value FROM json_each(?)) GROUP BY memory_id
        """, (json.dumps(list(candidates)),)))
    now = time.time()

    def rrf_priority(key: str) -> float:
        row = rows[key]
        score = 0.0
        if key in lexical_rank:
            score += 1.0 / (60 + lexical_rank[key]) + 0.008 * lexical_scores[key]
        if key in sem_rank:
            score += 1.0 / (60 + sem_rank[key]) + 0.005 * float(row.get("semantic_score", 0))
        age_days = max(0.0, now - row["updated_at"]) / 86400
        corroboration = min(2, max(0, support.get(key, 0) - 1))
        # Small bounded boosts: importance, corroboration, recency (newer corrections win ties).
        score += 0.0012 * (row["importance"] + corroboration) + 0.0025 / (1 + age_days / 30)
        return score

    ranked = [rows[k] for k in sorted(candidates, key=rrf_priority, reverse=True)]
    # Deduplicate near-identical content and keep the newest revision first.
    deduped: list[dict[str, Any]] = []
    seen_bodies: set[str] = set()
    for item in ranked:
        norm = re.sub(r"\s+", "", item["content"]).lower()
        if norm in seen_bodies:
            continue
        seen_bodies.add(norm)
        deduped.append(item)
        if len(deduped) >= limit:
            break
    return deduped


def core_memory_context(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    lines = ["Core always-on reviewed memories (stable background across all conversations):"]
    for memory in memories:
        lines.append(f"- [{memory['kind']}] {memory['title']}: {memory['content']}")
    return "\n".join(lines)


def memory_context(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    lines = ["Relevant reviewed memories (use only when helpful; do not invent beyond them):"]
    for memory in memories:
        lines.append(f"- [{memory['kind']}] {memory['title']}: {memory['content']}")
    return "\n".join(lines)
