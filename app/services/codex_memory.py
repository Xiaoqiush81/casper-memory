from __future__ import annotations

from typing import Any

from ..db import database
from .memory import create_memory, retrieve_active_memories
from .recall import shared_scope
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
            f"""
            SELECT c.id, c.source, c.title, c.created_at, c.updated_at,
                   COUNT(m.id) AS message_count
            FROM active_conversations c
            LEFT JOIN visible_messages m ON m.conversation_id = c.id
            WHERE {shared_scope()}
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
            f"""SELECT id, source, title, created_at, updated_at FROM active_conversations c
                WHERE id=? AND {shared_scope()}""",
            (conversation_id,),
        ).fetchone()
        if not conversation:
            raise ValueError("conversation not found")
        rows = connection.execute(
            """
            SELECT id, role, content, created_at
            FROM visible_messages
            WHERE conversation_id = ?
            ORDER BY created_at DESC, id DESC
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

    return create_memory({
        "kind": clean_kind, "title": clean_title, "content": clean_content,
        "status": "candidate", "importance": importance, "confidence": confidence,
    }, source_message_ids)


def _bounded(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(value, maximum))
