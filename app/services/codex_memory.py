from __future__ import annotations

from pydantic import ValidationError

from ..db import database
from ..models import MemoryCreate
from .memory import create_memory, retrieve_active_memories
from .recall import shared_scope
from .subject import list_subject_state


def get_home_context(query: str, memory_limit: int = 6) -> dict:
    """Get stable subject state and active memories relevant to the current task."""
    return {
        "subject_state": list_subject_state(),
        "memories": retrieve_active_memories(query, _bounded(memory_limit, 1, 20)),
    }


def search_reviewed_memories(query: str, limit: int = 10) -> list[dict]:
    """Search reviewed active memories. Use a concrete natural-language query."""
    return retrieve_active_memories(query, _bounded(limit, 1, 50))


def list_recent_conversations(limit: int = 10) -> list[dict]:
    """List recent local or imported conversations with stable conversation IDs."""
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


def read_conversation(conversation_id: str, limit: int = 100) -> dict:
    """Read the latest messages from one conversation in chronological order."""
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


def propose_shared_runtime_memory(
    title: str,
    content: str,
    kind: str = "fact",
    importance: int = 3,
    confidence: float = 0.7,
    source_message_ids: list[str] | None = None,
) -> dict:
    """Propose shared Runtime memory only after an explicit share/sync request.

    Do not use this for an ordinary "remember this" request. Codex local memory is the
    default destination. This tool only creates a review candidate and cannot activate it.
    """
    try:
        candidate = MemoryCreate(
            title=title.strip(), content=content.strip(), kind=kind.strip() or "fact",
            importance=importance, confidence=confidence, status="candidate",
        )
    except ValidationError as error:
        raise ValueError(str(error.errors(include_input=False, include_url=False))) from None
    return create_memory(candidate.model_dump(), source_message_ids)


def _bounded(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(value, maximum))
