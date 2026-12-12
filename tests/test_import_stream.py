import io
import json
import sqlite3
import zipfile

import pytest
from ijson.common import JSONError

from app.db import initialize
from app.services.import_chatgpt import import_export, import_export_path


def test_merge_preserves_local_edits_and_latest_branch(tmp_path):
    path = tmp_path / "merge.db"
    initialize(path)
    item = {"id": "chat", "title": "original", "conversation_template_id": "g-p-example",
            "mapping": {}, "current_node": "a", "update_time": 100}
    def export():
        return json.dumps([item]).encode()

    item["mapping"]["a"] = {"message": {"content": "first", "author": {"role": "user"}}}
    old = export()
    import_export(old, "old.json", path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE conversations SET title='custom',project_id=NULL")
    item["mapping"]["b"] = {"message": {"content": "second", "author": {"role": "user"}}}
    item.update(current_node="b", update_time=200)
    assert import_export(export(), "new.json", path)["messages"] == 1
    assert import_export(old, "old.json", path)["messages"] == 0
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT title,project_id FROM conversations").fetchall() == [("custom", None)]
        assert db.execute("SELECT content FROM visible_messages").fetchall() == [("second",)]
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone() == (2,)


def test_stream_import_skips_attachments_and_keeps_memories_separate(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("conversations.json", '[{"id":"one","mapping":{}}]')
        archive.writestr("image.bin", b"attachment" * 1000)
    stream.seek(0)
    assert import_export(stream, "export.zip", path)["conversations"] == 1
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0


def test_import_export_path_handles_sharded_zip_and_ignores_unrelated_json(tmp_path):
    db_path = tmp_path / "test.db"
    zip_path = tmp_path / "chatgpt-export.zip"
    initialize(db_path)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("conversations-000.json", '[{"id":"c1","title":"第一段","create_time":"bad","mapping":{"m1":{"id":"m1","message":{"id":"m1","author":{"role":"user"},"content":"纯文本内容"}}}}]')
        archive.writestr("conversations-001.json", '[{"id":"c2","title":"第二段","mapping":{}}]')
        archive.writestr("conversation_summaries.json", '{"not":"an array"}')
        archive.writestr("conversations_meta.json", '{"not":"conversations"}')
    result = import_export_path(zip_path, db_path)
    assert result == {"conversations": 2, "messages": 1, "duplicates": 0}


def test_corrupt_late_json_rolls_back_earlier_conversations(tmp_path):
    path = tmp_path / "test.db"
    initialize(path)
    with pytest.raises(JSONError):
        import_export(io.BytesIO(b'[{"id":"one","mapping":{}}, broken]'), "export.json", path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
