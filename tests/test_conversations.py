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
