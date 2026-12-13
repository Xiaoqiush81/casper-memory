from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from ..db import database
from .semantic import semantic_match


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


def load_core_memories(limit: int = 20) -> list[dict[str, Any]]:
    """Pin core facts and high-priority personal preferences in stable order."""
    with database() as connection:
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
) -> list[dict[str, Any]]:
    terms = short_terms(query)
    if not terms or limit <= 0:
        return []
    excluded = exclude_ids or set()
    expression = fts_query(query)
    with database() as connection:
        # Index hits also cover older records outside the bounded semantic pool.
        indexed = connection.execute("""
            SELECT m.* FROM memories_fts JOIN memories m ON m.rowid=memories_fts.rowid
            WHERE memories_fts MATCH ? AND m.status='active' ORDER BY rank LIMIT 32
        """, (expression,)).fetchall() if expression else []
        pool = connection.execute("""
            SELECT * FROM memories WHERE status='active'
            ORDER BY importance DESC, updated_at DESC LIMIT 500
        """).fetchall()
    rows = {r["id"]: dict(r) for r in [*indexed, *pool] if r["id"] not in excluded}
    scored = {}
    for key, row in rows.items():
        text = (row["title"] + " " + row["content"]).lower()
        hits = sum(t in text for t in terms)
        if hits >= min(2, len(terms)) or query.lower() in text:
            scored[key] = hits / len(terms) + (query.lower() in text)
    # Exact short names are unambiguous. Otherwise a semantic hit can outrank weak word overlap.
    if rows and not (len(terms) == 1 and scored):
        match = semantic_match(query, list(rows.values()))
        if match:
            key = match["id"]
            rows[key] = match
            scored[key] = scored.get(key, 0) + match["semantic_score"]
    if not scored:
        return []
    with database() as connection:
        support = dict(connection.execute("""
            SELECT memory_id,count(DISTINCT m.conversation_id)
            FROM memory_sources s JOIN visible_messages m ON m.id=s.message_id
            WHERE memory_id IN (SELECT value FROM json_each(?)) GROUP BY memory_id
        """, (json.dumps(list(scored)),)))
    now = time.time()

    def priority(key):
        row = rows[key]
        age_days = max(0, now - row["updated_at"]) / 86400
        corroboration = min(2, max(0, support.get(key, 0) - 1))
        return scored[key] + 0.04 * (row["importance"] + corroboration) + 0.08 / (1 + age_days / 30)

    return [rows[k] for k in sorted(scored, key=priority, reverse=True)[:limit]]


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
