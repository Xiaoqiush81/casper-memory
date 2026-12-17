import asyncio
import io

from app.db import initialize
from app.services import attachments, runtime, providers
from app.services.context_budget import bounded_history, bounded_memories
from app.services.orchestration import SupervisedReply


def test_local_file_reuse_and_relevant_excerpt(tmp_path, monkeypatch):
    monkeypatch.setenv('CASPER_DATA_DIR', str(tmp_path))
    initialize(tmp_path / 'casper.db')
    content = ('ordinary text ' * 2000 + '\nFrutiger Aero design reference\n').encode()
    first = attachments.save_attachment(io.BytesIO(content), 'notes.txt')
    second = attachments.save_attachment(io.BytesIO(content), 'renamed.txt')
    assert first['id'] == second['id'] and second['reused']
    assert len(list((tmp_path / 'attachments').iterdir())) == 1
    excerpt, total = attachments.relevant_text(first['id'], 'Frutiger Aero', 2400)
    assert 'Frutiger Aero' in excerpt and len(excerpt) <= 2400 < total
    hits = attachments._excerpt.cache_info().hits
    assert attachments.relevant_text(second['id'], 'aero FRUTIGER', 2400) == (excerpt, total)
    assert attachments._excerpt.cache_info().hits == hits + 1


def test_batch_metadata_in_request_order_and_one_connection(tmp_path, monkeypatch):
    from unittest.mock import patch

    import pytest

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    initialize(tmp_path / "casper.db")
    with patch.object(attachments, "database", wraps=attachments.database) as connections:
        ids = [attachments.save_attachment(io.BytesIO(bytes([i])), f"{i}.txt")["id"] for i in range(4)]
        assert connections.call_count == 4
        files = attachments.get_attachments([*reversed(ids), ids[0]])
        assert [item["id"] for item in files] == [*reversed(ids), ids[0]]
        assert connections.call_count == 5
        with pytest.raises(ValueError, match="附件不存在"):
            attachments.get_attachments([ids[0], "0" * 64])


def test_history_budget_preserves_latest_and_source(monkeypatch):
    monkeypatch.setenv('CASPER_HISTORY_CHARS', '100')
    history = [{'role': 'user', 'content': 'a' * 80}, {'role': 'assistant', 'content': 'b' * 80},
               {'role': 'user', 'content': 'current question'}]
    selected, stats = bounded_history(history)
    assert len(selected) == 2 and stats['history_messages_omitted'] == 1
    selected[-1]['content'] += ' attachment excerpt'
    assert history[-1]['content'] == 'current question'
    assert len(bounded_memories([{'content': 'x' * 20000}])[0]['content']) < 1600


def test_image_protocols_do_not_encode_images_as_text(monkeypatch):
    monkeypatch.setattr(providers, 'image_data_url', lambda _: 'data:image/png;base64,example')
    history = [{'role': 'user', 'content': 'look', 'images': ['image-id']}]
    assert providers.api_history(history)[0]['content'][1]['type'] == 'image_url'
    assert providers.api_history(history, responses=True)[0]['content'][1]['type'] == 'input_image'


def test_text_budget_reserves_references_and_keeps_question(monkeypatch):
    monkeypatch.setenv("CASPER_TEXT_TOKENS", "20")
    history = [{"content": "上一轮"}, {"content": "现在呢"}]
    assert len(bounded_history(history)[0]) == 2
    selected, stats = bounded_history(history, "系统", "参考" * 10)
    assert selected == history[-1:]
    assert stats["estimated_text_tokens"] == 29


def test_uploaded_text_is_not_resent_on_next_turn(tmp_path, monkeypatch):
    from app.db import database
    monkeypatch.setenv('CASPER_DATA_DIR', str(tmp_path))
    initialize(tmp_path / 'casper.db')
    with database() as db:
        db.execute("INSERT INTO conversations(id, source, external_id, title, created_at, updated_at, imported_at) VALUES ('c', 'local', NULL, 'test', 1, 1, 1)")
    item = attachments.save_attachment(io.BytesIO(b'UNIQUE_FILE_BODY'), 'notes.txt')
    captured = []
    async def generate(settings, history, context, **kwargs):
        captured.append(history)
        return SupervisedReply(providers.ProviderReply('received', 'demo', 'demo'))
    monkeypatch.setattr(runtime, 'generate_supervised_reply', generate)
    asyncio.run(runtime.run_turn('c', 'read this', attachment_ids=[item['id']]))
    asyncio.run(runtime.run_turn('c', 'next question'))
    assert 'UNIQUE_FILE_BODY' in captured[0][-1]['content']
    assert all('UNIQUE_FILE_BODY' not in message['content'] for message in captured[1])


def test_review_budget_preserves_question_and_caps_report(monkeypatch):
    from app.services.context_budget import estimate_tokens, followup_history
    monkeypatch.setenv("CASPER_TEXT_TOKENS", "300")
    question = {"role": "user", "content": "问题" * 80}
    items = followup_history([question], "系统", "报告" * 600)
    assert items[0] == question and "节选" in items[-1]["content"]
    assert 2 + sum(estimate_tokens(m["content"]) + 4 for m in items) <= 300


def test_task_outputs_reject_invalid_batch_and_external_link(tmp_path, monkeypatch):
    import pytest
    from app.services import exports

    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "report.txt").write_bytes(b"123")
    (folder / "second.md").write_bytes(b"456")
    with pytest.raises(ValueError):
        exports.task_outputs(folder, 1)
    monkeypatch.setattr(exports, "MAX_UPLOAD_BYTES", 5)
    with pytest.raises(ValueError):
        exports.task_outputs(folder, 4)
    monkeypatch.setattr(exports, "MAX_UPLOAD_BYTES", 16)
    source = tmp_path / "other.txt"
    source.write_bytes(b"outside")
    (folder / "alias.txt").hardlink_to(source)
    with pytest.raises(ValueError):
        exports.task_outputs(folder, 4)
