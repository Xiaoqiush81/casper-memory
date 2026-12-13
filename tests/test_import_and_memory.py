from __future__ import annotations

import io
import json
import sqlite3
import zipfile

import pytest

import app.services.memory as memory_service
import app.services.subject as subject_service
from app.db import initialize
from app.services.import_chatgpt import import_export


def test_chatgpt_import_is_idempotent(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    export = [
        {
            "id": "conversation-1",
            "title": "测试对话",
            "create_time": 10,
            "update_time": 12,
            "mapping": {
                "root": {"id": "root", "parent": None, "message": None},
                "a": {
                    "id": "a",
                    "parent": "root",
                    "message": {
                        "id": "message-1",
                        "author": {"role": "user"},
                        "content": {"parts": ["咪"]},
                        "create_time": 11,
                        "metadata": {},
                    },
                },
            },
        }
    ]
    payload = json.dumps(export, ensure_ascii=False).encode()

    first = import_export(payload, "conversations.json", path)
    second = import_export(payload, "conversations.json", path)

    assert first == {"conversations": 1, "messages": 1, "duplicates": 0}
    assert second == {"conversations": 0, "messages": 0, "duplicates": 1}
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT content FROM messages").fetchone()[0] == "咪"


def test_chatgpt_zip_export_imports_conversations_json(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    export = [{
        "id": "zip-conversation",
        "title": "压缩包里的对话",
        "mapping": {
            "message": {
                "id": "message",
                "parent": None,
                "message": {
                    "id": "zip-message",
                    "author": {"role": "assistant"},
                    "content": {"parts": ["卷宗导入成功"]},
                    "create_time": 1,
                },
            }
        },
    }]
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr(
            "chatgpt-export/conversations.json",
            json.dumps(export, ensure_ascii=False),
        )

    result = import_export(payload.getvalue(), "chatgpt-export.zip", path)

    assert result == {"conversations": 1, "messages": 1, "duplicates": 0}
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT content FROM messages").fetchone()[0] == "卷宗导入成功"


def test_fts_trigram_finds_chinese(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT INTO memories(id, kind, title, content, status, importance, confidence, created_at, updated_at)
            VALUES ('m1', 'project', 'PigLink 刷新事故', '网页刷新后消息曾经无法读取', 'active', 4, 0.9, 1, 1)
            """
        )
        row = connection.execute(
            "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ?",
            ('"刷新后消息"',),
        ).fetchone()
    assert row is not None


def test_retrieval_splits_chinese_query_into_trigrams(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    initialize(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            INSERT INTO memories(id, kind, title, content, status, importance, confidence, created_at, updated_at)
            VALUES ('m1', 'fact', '测试记忆', '小猪正在验证本地记忆检索闭环', 'active', 3, 0.8, 1, 1)
            """
        )
    monkeypatch.setattr(memory_service, "database", lambda: __import__("app.db", fromlist=["database"]).database(path))
    results = memory_service.retrieve_active_memories("我们正在验证什么闭环？")
    assert [item["id"] for item in results] == ["m1"]


def test_subject_state_updates_create_revision(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "persona.json"))
    path = tmp_path / "casper.db"
    initialize(path)
    updated = subject_service.update_subject_state(
        "relationship.tone",
        "自然、严格而且会陪小猪把事情做完。",
        "test correction",
    )

    assert updated["version"] == 2
    with sqlite3.connect(path) as connection:
        revision = connection.execute(
            "SELECT previous_version, reason FROM subject_state_revisions"
        ).fetchone()
    assert revision == (1, "test correction")


def test_configurable_personality_file_syncs_with_revision(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    personality_path = tmp_path / "custom-personality.json"
    personality_path.write_text(json.dumps({
        "version": 1,
        "entries": [{
            "key": "identity.core",
            "category": "identity",
            "value": "初始人格",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(personality_path))

    initialize(path)
    personality_path.write_text(json.dumps({
        "version": 1,
        "entries": [{
            "key": "identity.core",
            "category": "identity",
            "value": "修改后人格",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    initialize(path)

    with sqlite3.connect(path) as connection:
        value, version = connection.execute(
            "SELECT value, version FROM subject_state WHERE key = 'identity.core'"
        ).fetchone()
        reason = connection.execute(
            "SELECT reason FROM subject_state_revisions WHERE state_key = 'identity.core'"
        ).fetchone()[0]
    assert (value, version) == ("修改后人格", 2)
    assert reason == "synced from personality file"


def test_imported_messages_are_immutable(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    export = [{
        "id": "immutable-conversation",
        "title": "来源",
        "mapping": {
            "m": {
                "id": "m",
                "parent": None,
                "message": {
                    "id": "immutable-message",
                    "author": {"role": "user"},
                    "content": {"parts": ["原文"]},
                    "create_time": 1,
                },
            }
        },
    }]
    import_export(json.dumps(export, ensure_ascii=False).encode(), "conversations.json", path)

    with sqlite3.connect(path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("UPDATE messages SET content = '篡改' WHERE external_id = 'immutable-message'")


def test_personality_validation_and_removal(tmp_path, monkeypatch):
    import pytest
    from app.services.personality import load_personality_file, save_personality_file

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    initialize()
    doc = load_personality_file()
    removed = doc.entries.pop()
    save_personality_file(doc)
    assert removed.key not in {e["key"] for e in subject_service.list_subject_state()}
    saved = load_personality_file()
    doc.entries.append(doc.entries[0])
    with pytest.raises(ValueError, match="重复"):
        save_personality_file(doc)
    assert load_personality_file() == saved
