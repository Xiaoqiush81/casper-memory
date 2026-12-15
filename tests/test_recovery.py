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
        assert not conn.execute(
            "SELECT 1 FROM pragma_table_info('conversations') WHERE name='probe'"
        ).fetchone()
        assert not conn.execute(
            "SELECT 1 FROM schema_migrations WHERE name=?", (file.name,)
        ).fetchone()
    file.write_text(sql, encoding="utf8")
    db.initialize(path)
    db.initialize(path)
    with closing(db.connect(path)) as conn:
        assert conn.execute(
            "SELECT 1 FROM pragma_table_info('conversations') WHERE name='probe'"
        ).fetchone()
        assert conn.execute(
            "SELECT 1 FROM schema_migrations WHERE name=?", (file.name,)
        ).fetchone()


def test_home_and_bots_load_without_qq(tmp_path):
    import os
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    source = Path(__file__).parents[1] / "app"
    shutil.copytree(
        source,
        tmp_path / "app",
        ignore=shutil.ignore_patterns(
            "qq*.py", "channel_routes.py", "space_post.py", "__pycache__", "static"
        ),
    )
    (tmp_path / "app/static").mkdir()
    (tmp_path / "config").mkdir()
    shutil.copy(source.parent / "config/personality.default.json", tmp_path / "config")
    env = dict(
        os.environ,
        CASPER_DATA_DIR=str(tmp_path / "data"),
        CASPER_PERSONALITY_PATH=str(tmp_path / "test.json"),
        CASPER_BOTS_ENABLED="0",
        CASPER_QQ_ENABLED="0",
        CASPER_CODEX_MODE="disabled",
        CASPER_SEMANTIC="0",
        CASPER_ACTION_PLUGINS="images,bots,space,account",
    )
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio
from app import main, db
from app.bots import link
from app.plugins import actions
from app.services import runtime
from app.services.conversation_history import create_conversation
from app.services.orchestration import SupervisedReply
from app.services.providers import ProviderReply
db.initialize()
import sys
assert not any(name.startswith("app.qq") for name in sys.modules)
assert not {"account", "space"} & actions.ACTION_PLUGINS.keys()
async def reply(*args,**kw):
    return SupervisedReply(ProviderReply("OK","demo","demo"))
runtime.generate_supervised_reply=reply
turn=asyncio.run(runtime.run_turn(create_conversation("test")["id"],"hello"))
assert turn.message["content"]=="OK"
""",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
        timeout=30,
    )
