from __future__ import annotations

import time
import uuid
from typing import Any

from ..db import database
from .memory import retrieve_active_memories
from .subject import list_subject_state


def home_context(query: str, memory_limit: int = 6) -> dict[str, Any]:
    """Return reviewed identity/state plus active memories relevant to a task."""
    return {
        "subject_state": list_subject_state(),
        "memories": retrieve_active_memories(query, _bounded(memory_limit, 1, 20)),
    }


def search_memories(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search only reviewed, active memories."""
    return retrieve_active_memories(query, _bounded(limit, 1, 50))


def recent_conversations(limit: int = 10) -> list[dict[str, Any]]:
    with database() as connection:
        rows = connection.execute(
            """
            SELECT c.id, c.source, c.title, c.created_at, c.updated_at,
                   COUNT(m.id) AS message_count
            FROM conversations c
            LEFT JOIN messages m ON m.conversation_id = c.id
            GROUP BY c.id
            ORDER BY c.updated_at DESC
            LIMIT ?
            """,
            (_bounded(limit, 1, 50),),
        ).fetchall()
    return [dict(row) for row in rows]


def conversation_messages(conversation_id: str, limit: int = 100) -> dict[str, Any]:
    with database() as connection:
        conversation = connection.execute(
            "SELECT id, source, title, created_at, updated_at FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        if not conversation:
            raise ValueError("conversation not found")
        rows = connection.execute(
            """
            SELECT id, role, content, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT ?
            """,
            (conversation_id, _bounded(limit, 1, 500)),
        ).fetchall()
    return {
        "conversation": dict(conversation),
        "messages": [dict(row) for row in reversed(rows)],
    }


def propose_memory(
    title: str,
    content: str,
    kind: str = "fact",
    importance: int = 3,
    confidence: float = 0.7,
    source_message_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Create a candidate memory. Activation always remains a human review action."""
    clean_title = title.strip()
    clean_content = content.strip()
    clean_kind = kind.strip() or "fact"
    if not clean_title or len(clean_title) > 160:
        raise ValueError("title must contain 1 to 160 characters")
    if not clean_content or len(clean_content) > 20_000:
        raise ValueError("content must contain 1 to 20000 characters")
    if len(clean_kind) > 40:
        raise ValueError("kind must be at most 40 characters")
    if not 1 <= importance <= 5:
        raise ValueError("importance must be between 1 and 5")
    if not 0 <= confidence <= 1:
        raise ValueError("confidence must be between 0 and 1")

    now = time.time()
    memory = {
        "id": str(uuid.uuid4()),
        "kind": clean_kind,
        "title": clean_title,
        "content": clean_content,
        "status": "candidate",
        "importance": importance,
        "confidence": confidence,
        "created_at": now,
        "updated_at": now,
    }
    source_ids = list(dict.fromkeys(source_message_ids or []))
    with database() as connection:
        connection.execute(
            """
            INSERT INTO memories(
                id, kind, title, content, status, importance, confidence, created_at, updated_at
            ) VALUES (
                :id, :kind, :title, :content, :status, :importance, :confidence, :created_at, :updated_at
            )
            """,
            memory,
        )
        if source_ids:
            placeholders = ",".join("?" for _ in source_ids)
            existing = connection.execute(
                f"SELECT id, content FROM messages WHERE id IN ({placeholders})",
                source_ids,
            ).fetchall()
            connection.executemany(
                "INSERT INTO memory_sources(memory_id, message_id, excerpt) VALUES (?, ?, ?)",
                [(memory["id"], row["id"], row["content"][:500]) for row in existing],
            )
    return {**memory, "source_message_ids": [row["id"] for row in existing] if source_ids else []}


def _bounded(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(value, maximum))
