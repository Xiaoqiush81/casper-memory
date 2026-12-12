"""Bounded history reads and conversation CRUD shared by HTTP and the chat runtime."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from ..db import database


def runtime_counts(database_path: Path | None = None) -> dict[str, int]:
    with database(database_path) as connection:
        return {
            "conversations": connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0],
            "messages": connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
            "memories": connection.execute("SELECT COUNT(*) FROM memories").fetchone()[0],
        }


def create_conversation(
    title: str = "新对话",
    database_path: Path | None = None,
    *,
    project_id: str | None = None,
) -> dict[str, object]:
    now = time.time()
    conversation = {
        "id": str(uuid.uuid4()),
        "source": "local",
        "external_id": None,
        "title": title.strip() or "新对话",
        "project_id": project_id or None,
        "created_at": now,
        "updated_at": now,
        "imported_at": now,
    }
    with database(database_path) as connection:
        connection.execute(
            """
            INSERT INTO conversations(id, source, external_id, title, project_id, created_at, updated_at, imported_at)
            VALUES (:id, :source, :external_id, :title, :project_id, :created_at, :updated_at, :imported_at)
            """,
            conversation,
        )
    return conversation


def update_conversation_record(
    conversation_id: str,
    *,
    title: str | None = None,
    project_id: str | None = None,
    update_project: bool = False,
    database_path: Path | None = None,
) -> dict[str, object]:
    assignments: list[str] = []
    params: list[object] = []
    if title is not None:
        cleaned = title.strip()
        if not cleaned:
            raise ValueError("对话名称不能为空")
        assignments.append("title = ?")
        params.append(cleaned)
    if update_project:
        assignments.append("project_id = ?")
        params.append(project_id or None)
    if not assignments:
        raise ValueError("没有需要更新的字段")
    assignments.append("updated_at = ?")
    params.append(time.time())
    params.append(conversation_id)
    with database(database_path) as connection:
        result = connection.execute(
            f"UPDATE conversations SET {', '.join(assignments)} WHERE id = ?",
            params,
        )
        if result.rowcount == 0:
            raise KeyError(conversation_id)
        row = connection.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
    return dict(row)


def rename_conversation(
    conversation_id: str, title: str, database_path: Path | None = None
) -> dict[str, object]:
    return update_conversation_record(conversation_id, title=title, database_path=database_path)


def conversation_page(
    limit: int = 50,
    before: str | None = None,
    database_path: Path | None = None,
    *,
    project_id: str | None = None,
) -> list[dict[str, object]]:
    clauses: list[str] = []
    parameters: list[object] = []
    if project_id == "__none__":
        clauses.append("project_id IS NULL")
    elif project_id:
        clauses.append("project_id = ?")
        parameters.append(project_id)
    if before:
        clauses.append("(updated_at, id) < (SELECT updated_at, id FROM conversations WHERE id = ?)")
        parameters.append(before)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with database(database_path) as connection:
        rows = connection.execute(
            f"""SELECT c.*, (SELECT COUNT(*) FROM visible_messages m
                             WHERE m.conversation_id = c.id) AS message_count
               FROM (SELECT * FROM conversations
                     {where_sql}
                     ORDER BY updated_at DESC, id DESC LIMIT ?) c
               ORDER BY c.updated_at DESC, c.id DESC""",
            (*parameters, max(1, min(limit, 200))),
        ).fetchall()
    return [dict(row) for row in rows]


def message_page(
    conversation_id: str, limit: int = 50, before: str | None = None,
    database_path: Path | None = None,
) -> list[dict[str, object]]:
    cursor_filter = "AND (created_at, id) < (SELECT created_at, id FROM messages WHERE id = ? AND conversation_id = ?)" if before else ""
    parameters = [conversation_id, before, conversation_id] if before else [conversation_id]
    with database(database_path) as connection:
        rows = connection.execute(
            f"""SELECT * FROM visible_messages WHERE conversation_id = ?
               {cursor_filter}
               ORDER BY created_at DESC, id DESC LIMIT ?""",
            (*parameters, max(1, min(limit, 200))),
        ).fetchall()
    messages = []
    for row in reversed(rows):
        message = dict(row)
        try:
            message["metadata"] = json.loads(message.pop("metadata_json"))
        except (json.JSONDecodeError, TypeError):
            message["metadata"] = {}
        messages.append(message)
    return messages
