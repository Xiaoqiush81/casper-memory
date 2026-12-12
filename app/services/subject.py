from __future__ import annotations

import time
import uuid
from typing import Any

from ..db import database


def list_subject_state() -> list[dict[str, Any]]:
    with database() as connection:
        rows = connection.execute(
            "SELECT * FROM subject_state ORDER BY category, key"
        ).fetchall()
    return [dict(row) for row in rows]


def subject_context() -> str:
    entries = list_subject_state()
    if not entries:
        return ""
    lines = ["Stable reviewed subject state:"]
    for entry in entries:
        lines.append(f"- [{entry['category']}/{entry['key']}] {entry['value']}")
    return "\n".join(lines)


def update_subject_state(key: str, value: str, reason: str) -> dict[str, Any]:
    with database() as connection:
        current = connection.execute(
            "SELECT * FROM subject_state WHERE key = ?", (key,)
        ).fetchone()
        if not current:
            raise KeyError(key)
        connection.execute(
            """
            INSERT INTO subject_state_revisions(
                id, state_key, previous_value, previous_version, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                key,
                current["value"],
                current["version"],
                reason,
                time.time(),
            ),
        )
        connection.execute(
            "UPDATE subject_state SET value = ?, version = version + 1, updated_at = ? WHERE key = ?",
            (value, time.time(), key),
        )
        updated = connection.execute(
            "SELECT * FROM subject_state WHERE key = ?", (key,)
        ).fetchone()
    return dict(updated)
