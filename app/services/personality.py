from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from ..config import ROOT, get_settings
from ..models import PersonalityDocument

DEFAULT_PERSONALITY = ROOT / "config" / "personality.default.json"


def _ensure_personality_file(path: Path) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if not DEFAULT_PERSONALITY.exists():
        raise FileNotFoundError(f"缺少默认人格模板：{DEFAULT_PERSONALITY}")
    path.write_text(DEFAULT_PERSONALITY.read_text(encoding="utf-8"), encoding="utf-8")


def load_personality_file(path: Path | None = None) -> PersonalityDocument:
    target = path or get_settings().personality_path
    _ensure_personality_file(target)
    payload = json.loads(target.read_text(encoding="utf-8"))
    document = PersonalityDocument.model_validate(payload)
    keys = [entry.key for entry in document.entries]
    if len(keys) != len(set(keys)):
        raise ValueError("人格文件包含重复 key")
    return document


def sync_personality_file(connection: sqlite3.Connection, path: Path | None = None) -> None:
    document = load_personality_file(path)
    now = time.time()
    for entry in document.entries:
        current = connection.execute(
            "SELECT * FROM subject_state WHERE key = ?", (entry.key,)
        ).fetchone()
        if current is None:
            connection.execute(
                """
                INSERT INTO subject_state(key, category, value, version, updated_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                (entry.key, entry.category, entry.value, now),
            )
            continue
        if current["category"] == entry.category and current["value"] == entry.value:
            continue
        connection.execute(
            """
            INSERT INTO subject_state_revisions(
                id, state_key, previous_value, previous_version, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                entry.key,
                current["value"],
                current["version"],
                "synced from personality file",
                now,
            ),
        )
        connection.execute(
            """
            UPDATE subject_state
            SET category = ?, value = ?, version = version + 1, updated_at = ?
            WHERE key = ?
            """,
            (entry.category, entry.value, now, entry.key),
        )


def personality_payload() -> dict[str, Any]:
    settings = get_settings()
    document = load_personality_file(settings.personality_path)
    return {
        "path": str(settings.personality_path),
        "document": document.model_dump(),
    }


def save_personality_file(document: PersonalityDocument) -> dict[str, Any]:
    from ..db import database

    target = get_settings().personality_path
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(
        json.dumps(document.model_dump(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, target)
    with database() as connection:
        sync_personality_file(connection, target)
    return personality_payload()
