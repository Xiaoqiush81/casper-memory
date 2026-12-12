from __future__ import annotations

import asyncio
import json

from app.db import initialize
from app.services import projects as project_service
from app.services import providers, runtime
from app.services.conversation_history import (
    conversation_page,
    create_conversation,
    update_conversation_record,
)
from app.services.import_chatgpt import import_export
from app.services.orchestration import SupervisedReply


def test_chatgpt_import_restores_projects_and_preserves_renames(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "casper.db"
    initialize(db_path)

    payload = json.dumps([
        {
            "id": "conv-1",
            "title": "数学补习计划",
            "conversation_template_id": "g-p-1111111111111111",
            "mapping": {},
        },
        {
            "id": "conv-2",
            "title": "历史学习窗口",
            "conversation_template_id": "g-p-1111111111111111",
            "mapping": {},
        },
        {
            "id": "conv-3",
            "title": "散步闲聊",
            "conversation_template_id": None,
            "mapping": {},
        },
    ], ensure_ascii=False).encode("utf-8")

    import_export(payload, "conversations.json", db_path)
    listed = project_service.list_projects(db_path)
    assert len(listed) == 1
    assert listed[0]["conversation_count"] == 2

    # Rename project and re-import: custom name must be preserved
    project_service.update_project(listed[0]["id"], name="学习兔子洞", database_path=db_path)
    import_export(payload, "conversations.json", db_path)
    listed_after = project_service.list_projects(db_path)
    assert listed_after[0]["name"] == "学习兔子洞"

    # Filtering by project_id and __none__
    in_project = conversation_page(project_id=listed[0]["id"], database_path=db_path)
    uncategorized = conversation_page(project_id="__none__", database_path=db_path)
    assert len(in_project) == 2
    assert [c["title"] for c in uncategorized] == ["散步闲聊"]

    # Deleting a project preserves its conversations
    project_service.delete_project(listed[0]["id"], database_path=db_path)
    assert len(conversation_page(project_id="__none__", database_path=db_path)) == 3


def test_project_instructions_enter_system_context(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    initialize(tmp_path / "casper.db")
    project = project_service.create_project("学习兔子洞", "回答尽量分步骤并举例。")
    conv = create_conversation("高数问题", project_id=project["id"])
    captured: list[str] = []

    async def fake_generate(settings, history, system_context, **kwargs):
        captured.append(system_context)
        return SupervisedReply(providers.ProviderReply("ok", "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", fake_generate)
    asyncio.run(runtime.run_turn(conv["id"], "导数怎么理解"))
    assert "学习兔子洞" in captured[0]
    assert "回答尽量分步骤并举例" in captured[0]

    # Moving conversation out of project removes project instructions
    update_conversation_record(conv["id"], project_id=None, update_project=True)
    asyncio.run(runtime.run_turn(conv["id"], "换个话题"))
    assert "回答尽量分步骤并举例" not in captured[1]
