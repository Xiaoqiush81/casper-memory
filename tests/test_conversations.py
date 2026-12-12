import json
import time

from app import db, main
from app.models import ConversationUpdate
from app.services import conversation_history


def test_conversation_rename_and_message_metadata(tmp_path, monkeypatch) -> None:
    path = tmp_path / "test.db"
    db.initialize(path)
    monkeypatch.setattr(conversation_history, "database", lambda _: db.database(path))
    now = time.time()
    with db.database(path) as connection:
        connection.execute(
            "INSERT INTO conversations(id, title, created_at, updated_at, imported_at) VALUES (?, ?, ?, ?, ?)",
            ("c1", "新对话", now, now, now),
        )
        connection.execute(
            "INSERT INTO messages(id, conversation_id, role, content, created_at, metadata_json) VALUES (?, ?, ?, ?, ?, ?)",
            ("m1", "c1", "assistant", "咪", now, json.dumps({"model": "test-model"})),
        )

    updated = main.update_conversation("c1", ConversationUpdate(title="宅邸施工"))
    messages = main.list_messages("c1")

    assert updated["title"] == "宅邸施工"
    assert messages[0]["metadata"]["model"] == "test-model"
    assert "metadata_json" not in messages[0]


def test_deleted_chat_leaves_history_and_recall_but_keeps_original(tmp_path, monkeypatch):
    from app.services import recall

    path = tmp_path / "chats.db"
    db.initialize(path)
    for module in (conversation_history, recall):
        monkeypatch.setattr(module, "database", lambda _=None: db.database(path))
    chat = conversation_history.create_conversation("旧窗口")["id"]
    peer = conversation_history.create_conversation("保留")["id"]
    conversation_history.append_user_message(chat, "明天做蓝莓蛋糕。")
    conversation_history.append_user_message(chat, "待回复", pending=True)
    assert recall.search_history("蓝莓蛋糕", peer)
    assert conversation_history.delete_conversation_record(chat)
    assert [row["id"] for row in conversation_history.conversation_page()] == [peer]
    assert not conversation_history.message_page(chat)
    assert not conversation_history.pending_messages(chat)
    assert not recall.search_history("蓝莓蛋糕", peer)
    with db.database(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2
