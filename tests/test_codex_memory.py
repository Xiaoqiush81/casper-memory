from __future__ import annotations

import asyncio
import time
import uuid

import app.services.codex_memory as codex_memory
from app.db import database, initialize
from app.mcp_server import mcp


def _use_database(monkeypatch, path):
    monkeypatch.setattr(
        codex_memory,
        "database",
        lambda: database(path),
    )
    import app.services.memory as memory_service
    import app.services.subject as subject_service

    monkeypatch.setattr(memory_service, "database", lambda: database(path))
    monkeypatch.setattr(subject_service, "database", lambda: database(path))


def test_codex_reads_context_and_conversation(tmp_path, monkeypatch):
    path = tmp_path / "casper.db"
    initialize(path)
    _use_database(monkeypatch, path)
    now = time.time()
    conversation_id = str(uuid.uuid4())
    message_id = str(uuid.uuid4())
    with database(path) as connection:
        connection.execute(
            "INSERT INTO conversations(id, source, external_id, title, created_at, updated_at, imported_at) VALUES (?, 'local', NULL, ?, ?, ?, ?)",
            (conversation_id, "兔子洞", now, now, now),
        )
        connection.execute(
            "INSERT INTO messages VALUES (?, ?, NULL, NULL, 'user', ?, ?, '{}')",
            (message_id, conversation_id, "小猪喜欢奶油晨光", now),
        )
        connection.execute(
            """
            INSERT INTO memories(id, kind, title, content, status, importance, confidence, created_at, updated_at)
            VALUES (?, 'preference', '主题偏好', '小猪喜欢奶油晨光', 'active', 4, 0.9, ?, ?)
            """,
            (str(uuid.uuid4()), now, now),
        )

    context = codex_memory.get_home_context("奶油晨光")
    assert context["memories"][0]["title"] == "主题偏好"
    assert codex_memory.list_recent_conversations()[0]["id"] == conversation_id
    result = codex_memory.read_conversation(conversation_id)
    assert result["messages"][0]["id"] == message_id


def test_codex_can_only_propose_candidate_memory(tmp_path, monkeypatch):
    path = tmp_path / "casper.db"
    initialize(path)
    _use_database(monkeypatch, path)

    result = codex_memory.propose_shared_runtime_memory("称呼", "优先称小猪", importance=5)

    assert result["status"] == "candidate"
    with database(path) as connection:
        stored = connection.execute(
            "SELECT status FROM memories WHERE id = ?", (result["id"],)
        ).fetchone()
    assert stored["status"] == "candidate"


def test_mcp_requires_explicit_shared_memory_promotion():
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}

    assert "submit_memory_candidate" not in tools
    shared_tool = tools["propose_shared_runtime_memory"]
    assert "explicit share/sync request" in shared_tool.description
    assert 'ordinary "remember this"' in shared_tool.description
