from __future__ import annotations

from typing import Any

from ..db import database
from .personality import load_personality_file, save_personality_file


def _entries(connection):
    return [dict(row) for row in connection.execute("SELECT * FROM subject_state ORDER BY category, key")]


def list_subject_state() -> list[dict[str, Any]]:
    with database() as connection:
        return _entries(connection)


def subject_context(connection) -> str:
    entries = _entries(connection)
    if not entries:
        return ""
    lines = ["Stable reviewed subject state:"]
    for entry in entries:
        lines.append(f"- [{entry['category']}/{entry['key']}] {entry['value']}")
    return "\n".join(lines)


def update_subject_state(key: str, value: str, reason: str) -> dict[str, Any]:
    document = load_personality_file()
    for entry in document.entries:
        if entry.key == key:
            entry.value = value
            save_personality_file(document, reason)
            return next(item for item in list_subject_state() if item["key"] == key)
    raise KeyError(key)
