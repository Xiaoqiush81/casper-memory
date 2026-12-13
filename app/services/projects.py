"""Lightweight ChatGPT-style Projects for grouping conversations and per-project instructions."""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any

from ..db import database


def list_projects(database_path: Path | None = None) -> list[dict[str, Any]]:
    with database(database_path) as connection:
        rows = connection.execute(
            """
            SELECT p.*, COUNT(c.id) AS conversation_count
            FROM projects p
            LEFT JOIN active_conversations c ON c.project_id = p.id
            GROUP BY p.id
            ORDER BY p.updated_at DESC, p.name ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_project(project_id: str, database_path: Path | None = None) -> dict[str, Any] | None:
    with database(database_path) as connection:
        row = connection.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
    return dict(row) if row else None


def create_project(
    name: str,
    instructions: str = "",
    *,
    history_only: bool = False,
    external_id: str | None = None,
    database_path: Path | None = None,
) -> dict[str, Any]:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("项目名称不能为空")
    now = time.time()
    project = {
        "id": str(uuid.uuid4()),
        "external_id": external_id,
        "history_only": history_only,
        "name": cleaned,
        "instructions": instructions.strip(),
        "created_at": now,
        "updated_at": now,
    }
    with database(database_path) as connection:
        connection.execute(
            """
            INSERT INTO projects(id, external_id, history_only, name, instructions, created_at, updated_at)
            VALUES (:id, :external_id, :history_only, :name, :instructions, :created_at, :updated_at)
            """,
            project,
        )
    return {**project, "conversation_count": 0}


def update_project(
    project_id: str,
    *,
    name: str | None = None,
    instructions: str | None = None,
    history_only: bool | None = None,
    database_path: Path | None = None,
) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("项目名称不能为空")
        changes["name"] = cleaned
    if instructions is not None:
        changes["instructions"] = instructions.strip()
    if history_only is not None:
        changes["history_only"] = history_only
    if not changes:
        raise ValueError("没有需要更新的字段")
    with database(database_path) as connection:
        existing = connection.execute(
            "SELECT id FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if not existing:
            raise KeyError(project_id)
        assignments = ", ".join(f"{key} = ?" for key in changes)
        connection.execute(
            f"UPDATE projects SET {assignments}, updated_at = ? WHERE id = ?",
            [*changes.values(), time.time(), project_id],
        )
        row = connection.execute(
            """
            SELECT p.*, COUNT(c.id) AS conversation_count
            FROM projects p
            LEFT JOIN active_conversations c ON c.project_id = p.id
            WHERE p.id = ?
            GROUP BY p.id
            """,
            (project_id,),
        ).fetchone()
    return dict(row)


def delete_project(project_id: str, database_path: Path | None = None) -> None:
    """Delete a project while preserving all its conversations as uncategorized."""
    with database(database_path) as connection:
        result = connection.execute(
            "DELETE FROM projects WHERE id = ?", (project_id,)
        )
        if result.rowcount == 0:
            raise KeyError(project_id)


def project_context(conversation_id: str, database_path: Path | None = None) -> str:
    """Return stable per-project instructions when the conversation belongs to a project."""
    with database(database_path) as connection:
        row = connection.execute(
            """
            SELECT p.name, p.instructions
            FROM active_conversations c
            JOIN projects p ON p.id = c.project_id
            WHERE c.id = ?
            """,
            (conversation_id,),
        ).fetchone()
    if not row or not row["instructions"]:
        return ""
    return f"Project instructions ({row['name']}):\n{row['instructions']}"
