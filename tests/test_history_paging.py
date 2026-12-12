import json

from app.db import database, initialize
from app.services.conversation_history import conversation_page, message_page
from app.services.import_chatgpt import import_export


def test_pages_cover_tied_timestamps_without_duplicates(tmp_path):
    path = tmp_path / "history.db"
    initialize(path)
    with database(path) as db:
        for i in range(125):
            key = f"{i:03}"
            db.execute("INSERT INTO conversations(id, source, external_id, title, created_at, updated_at, imported_at) VALUES (?, 'local', NULL, ?, 1, 1, 1)", (key, key))
            db.execute("INSERT INTO messages(id, conversation_id, role, content, created_at) VALUES (?, '000', 'user', ?, 1)", (key, key))
    conversations, messages = [], []
    before = None
    while page := conversation_page(50, before, path):
        conversations.extend(row["id"] for row in page)
        before = page[-1]["id"]
    before = None
    while page := message_page("000", 50, before, path):
        messages = [row["id"] for row in page] + messages
        before = page[0]["id"]
    assert conversations == [f"{i:03}" for i in reversed(range(125))]
    assert messages == list(reversed(conversations))
    assert message_page("001", 50, "060", path) == []


def test_selected_branch_excludes_sibling_but_preserves_source(tmp_path):
    path = tmp_path / "branches.db"
    initialize(path)
    def node(parent, text, timestamp):
        return {"parent": parent, "message": {"id": f"msg-{text}", "author": {"role": "assistant"},
                "create_time": timestamp, "content": {"parts": [text]}}}
    export = [{"id": "branch-test", "current_node": "b", "mapping": {
        "root": {"message": None}, "a": node("root", "start", 1),
        "b": node("a", "chosen", 2), "c": node("a", "other", 3)}}]
    raw = b"\xef\xbb\xbf" + json.dumps(export).encode()
    assert import_export(raw, "conversations.json", path)["messages"] == 3
    conversation_id = conversation_page(database_path=path)[0]["id"]
    assert [m["content"] for m in message_page(conversation_id, database_path=path)] == ["start", "chosen"]
    with database(path) as db:
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
    export[0]["current_node"] = "c"
    assert import_export(json.dumps(export).encode(), "conversations.json", path)["duplicates"] == 3
    assert [m["content"] for m in message_page(conversation_id, database_path=path)] == ["start", "other"]
