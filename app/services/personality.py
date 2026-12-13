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
    _validate_keys(document)
    return document


def _validate_keys(document):
    keys = set()
    for entry in document.entries:
        if entry.key in keys:
            raise ValueError(f"人格设定键重复：{entry.key}，请合并两条设定再保存")
        keys.add(entry.key)


def sync_personality_file(connection: sqlite3.Connection, path: Path | None = None) -> None:
    _sync(connection, load_personality_file(path), "synced from personality file")


def _sync(connection, document, reason):
    # subject_state is the live projection of the personality file, not its revision log.
    now = time.time()
    previous = {r["key"]: r for r in connection.execute("SELECT * FROM subject_state")}
    incoming = {e.key: e for e in document.entries}
    for key, row in previous.items():
        entry = incoming.get(key)
        if entry and (entry.category, entry.value) == (row["category"], row["value"]):
            continue
        connection.execute(
            """INSERT INTO subject_state_revisions
               (id,state_key,previous_value,previous_version,reason,created_at) VALUES (?,?,?,?,?,?)""",
            (str(uuid.uuid4()), key, row["value"], row["version"],
             reason if entry else "removed from personality file", now),
        )
        if not entry:
            connection.execute("DELETE FROM subject_state WHERE key=?", (key,))
    connection.executemany(
        """INSERT INTO subject_state(key,category,value,version,updated_at) VALUES (?,?,?,1,?)
           ON CONFLICT(key) DO UPDATE SET category=excluded.category, value=excluded.value,
           version=version+1, updated_at=excluded.updated_at
           WHERE category != excluded.category OR value != excluded.value""",
        [(e.key, e.category, e.value, now) for e in document.entries],
    )


def personality_payload() -> dict[str, Any]:
    settings = get_settings()
    document = load_personality_file(settings.personality_path)
    return {
        "path": str(settings.personality_path),
        "document": document.model_dump(),
    }


def save_personality_file(document: PersonalityDocument, reason="synced from personality file") -> dict[str, Any]:
    from ..db import database

    _validate_keys(document)
    target = get_settings().personality_path
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _sync(connection, document, reason)
        try:
            temporary.write_text(document.model_dump_json(indent=2) + "\n", encoding="utf-8")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return personality_payload()
