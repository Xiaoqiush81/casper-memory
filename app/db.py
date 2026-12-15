from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from .config import ROOT, get_settings


def connect(path: Path | None = None) -> sqlite3.Connection:
    database_path = path or get_settings().database_path
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def initialize(path: Path | None = None) -> None:
    with closing(connect(path)) as connection, connection:
        connection.executescript((ROOT / "app" / "schema.sql").read_text(encoding="utf-8"))
        # schema.sql configures WAL outside the transaction. Disable legacy
        # executescript pre-commits for the pending migrations and their ledger.
        connection.autocommit = False
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at REAL NOT NULL)"
        )
        migrations_dir = ROOT / "app" / "migrations"
        for migration in sorted(migrations_dir.glob("*.sql")):
            applied = connection.execute(
                "SELECT 1 FROM schema_migrations WHERE name = ?", (migration.name,)
            ).fetchone()
            if applied:
                continue
            connection.executescript(migration.read_text(encoding="utf-8"))
            connection.execute(
                "INSERT INTO schema_migrations(name, applied_at) VALUES (?, ?)",
                (migration.name, time.time()),
            )
        from .services.personality import sync_personality_file

        sync_personality_file(connection)


@contextmanager
def database(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    connection = connect(path)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
