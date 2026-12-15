import asyncio
import hashlib
import io
from types import SimpleNamespace

from app.db import initialize
from app.services import attachments, semantic, streaming


def test_reupload_repairs_incomplete_and_missing_originals(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    initialize(tmp_path / "casper.db")
    data = b"complete-content"
    identifier = hashlib.sha256(data).hexdigest()
    path = attachments.attachment_path(identifier)
    path.parent.mkdir(exist_ok=True)
    for damaged in (data[:2], b"x" * len(data), None):
        if damaged is None:
            path.unlink()
        else:
            path.write_bytes(damaged)
        item = attachments.save_attachment(io.BytesIO(data), "test.txt")
        assert item["id"] == identifier and path.read_bytes() == data
        assert list(path.parent.iterdir()) == [path]


def test_disconnect_keeps_one_generation_and_notification(monkeypatch):
    from app import main

    async def scenario():
        resume = asyncio.Event()
        delivered = []
        completed = []

        async def generate(chat, *args):
            streaming._output.get()("first")
            await resume.wait()
            streaming._output.get()("late")
            completed.append(chat)
            return SimpleNamespace(message={"id": "reply"}, caption="", user_message_id="m", provider="demo", model="test",
                                   context_stats={}, usage=None, memories=[], worker_used=False, worker_thread_id=None)

        monkeypatch.setattr(main, "run_turn", generate)
        monkeypatch.setattr(main, "deliver", lambda chat, **kwargs: delivered.append(chat))
        events = streaming.stream_reply(main._chat_reply, "A", "hello").body_iterator
        await anext(events)
        assert "first" in await anext(events)
        await events.aclose()
        resume.set()
        await streaming.drain_turns()
        assert completed == delivered == ["A"]
        assert not streaming._running

    asyncio.run(scenario())


def test_encoder_recovers_after_failed_init(tmp_path, monkeypatch):
    directory = tmp_path / "models/bge-small-zh-v1.5"
    directory.mkdir(parents=True)
    (directory / "model.onnx").touch()
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_SEMANTIC", "1")
    calls = []

    def load(path):
        calls.append(path)
        if len(calls) == 1:
            raise OSError("temporary")
        return SimpleNamespace(match=lambda query, rows: rows)

    monkeypatch.setattr(semantic, "Encoder", load)
    assert semantic.semantic_match("q", [1]) is None
    assert semantic.semantic_match("q", [1]) == [1]
    assert semantic.semantic_match("q", [1]) == [1]
    assert len(calls) == 2


def test_failed_migration_rolls_back_and_can_be_retried(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing

    import pytest

    from app import db

    path = tmp_path / "db.sqlite"
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    db.initialize(path)
    migrations = tmp_path / "app" / "migrations"
    migrations.mkdir(parents=True)
    (migrations.parent / "schema.sql").write_text("", encoding="utf8")
    monkeypatch.setattr(db, "ROOT", tmp_path)
    file = migrations / "999_test.sql"
    sql = "ALTER TABLE conversations ADD COLUMN probe TEXT;"
    file.write_text(sql + " INSERT INTO missing_table VALUES (1);", encoding="utf8")
    with pytest.raises(sqlite3.OperationalError, match="missing_table"):
        db.initialize(path)
    with closing(db.connect(path)) as conn:
        assert not conn.execute("SELECT 1 FROM pragma_table_info('conversations') WHERE name='probe'").fetchone()
        assert not conn.execute("SELECT 1 FROM schema_migrations WHERE name=?", (file.name,)).fetchone()
    file.write_text(sql, encoding="utf8")
    db.initialize(path)
    db.initialize(path)
    with closing(db.connect(path)) as conn:
        assert conn.execute("SELECT 1 FROM pragma_table_info('conversations') WHERE name='probe'").fetchone()
        assert conn.execute("SELECT 1 FROM schema_migrations WHERE name=?", (file.name,)).fetchone()
