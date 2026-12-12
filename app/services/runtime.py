from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from ..db import database
from .attachments import get_attachment, relevant_text
from .billing import check_budget, record_usage
from .chat_engine import active_chat_settings
from .codex_worker import CodexWorker, configured_worker_mode
from .context_budget import (
    bounded_core_memories,
    bounded_excerpts,
    bounded_history,
    bounded_memories,
)
from .memory import (
    core_memory_context,
    cross_conversation_context,
    load_core_memories,
    memory_context,
    retrieve_active_memories,
    retrieve_cross_conversation_excerpts,
)
from .orchestration import generate_supervised_reply
from .projects import project_context
from .subject import subject_context


@dataclass
class RuntimeResult:
    message: dict[str, Any]
    provider: str
    model: str
    memories: list[dict[str, Any]]
    worker_used: bool = False
    worker_thread_id: str | None = None
    context_stats: dict | None = None
    usage: dict[str, Any] | None = None


def _load_history(conversation_id: str, limit: int = 24) -> list[dict[str, str]]:
    with database() as connection:
        rows = connection.execute(
            """
            SELECT id, role, content,
                   CASE WHEN json_valid(metadata_json) THEN
                     json_extract(metadata_json, '$.context_stats.history_start') END AS previous_start
            FROM visible_messages
            WHERE conversation_id = ? AND role IN ('user', 'assistant')
            ORDER BY created_at DESC, id DESC LIMIT ?
            """,
            (conversation_id, limit),
        ).fetchall()
    # Grow from the previous prefix. When it falls out of the window, leave
    # space for two more turns instead of shifting the prefix on every turn.
    if len(rows) == limit and rows[1]["previous_start"]:
        anchor = rows[1]["previous_start"]
        size = next((i + 1 for i, row in enumerate(rows) if row["id"] == anchor), limit - 5)
        rows = rows[:size]
    return [{"id": row["id"], "role": row["role"], "content": row["content"]} for row in reversed(rows)]


def append_user_message(conversation_id: str, content: str, attachments: list[dict] | None = None) -> dict[str, Any]:
    now = time.time()
    message = {
        "id": str(uuid.uuid4()),
        "conversation_id": conversation_id,
        "role": "user",
        "content": content.strip(),
        "created_at": now,
        "metadata_json": json.dumps({'attachments': attachments or []}, ensure_ascii=False),
    }
    with database() as connection:
        conversation = connection.execute(
            "SELECT id FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if not conversation:
            raise KeyError(conversation_id)
        connection.execute(
            """
            INSERT INTO messages(id, conversation_id, role, content, created_at, metadata_json)
            VALUES (:id, :conversation_id, :role, :content, :created_at, :metadata_json)
            """,
            message,
        )
        connection.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conversation_id),
        )
    return message


def _append_assistant_message(
    conversation_id: str,
    content: str,
    provider: str,
    model: str,
    memory_ids: list[str],
    context_stats: dict | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = time.time()
    message = {
        "id": str(uuid.uuid4()),
        "conversation_id": conversation_id,
        "role": "assistant",
        "content": content,
        "created_at": now,
    }
    metadata = {
        "provider": provider,
        "model": model,
        "memory_ids": memory_ids,
        "context_stats": context_stats,
        "usage": usage,
    }
    with database() as connection:
        connection.execute(
            """
            INSERT INTO messages(id, conversation_id, role, content, created_at, metadata_json)
            VALUES (?, ?, 'assistant', ?, ?, ?)
            """,
            (
                message["id"],
                conversation_id,
                content,
                now,
                json.dumps(metadata, ensure_ascii=False),
            ),
        )
        connection.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conversation_id),
        )
    return message


def build_system_context(
    memories: list[dict[str, Any]],
    *,
    core_memories: list[dict[str, Any]] | None = None,
    project_instructions: str = "",
) -> str:
    sections = [
        subject_context(),
        (
            "Never claim a memory beyond the reviewed state supplied here. "
            "Do not create, update, or activate long-term memories in your reply."
        ),
    ]
    core_section = core_memory_context(core_memories or [])
    if core_section:
        sections.append(core_section)
    if project_instructions:
        sections.append(project_instructions)
    reviewed_memory_context = memory_context(memories)
    if reviewed_memory_context:
        sections.append(reviewed_memory_context)
    return "\n\n".join(section for section in sections if section)


async def run_turn(
    conversation_id: str,
    content: str,
    channel: str = "home",
    attachment_ids: list[str] | None = None,
) -> RuntimeResult:
    settings = active_chat_settings()
    check_budget(settings)
    attachments = [get_attachment(identifier) for identifier in dict.fromkeys(attachment_ids or [])]
    images = [item['id'] for item in attachments if item['media_type'].startswith('image/')]
    if images and settings.provider not in {'openai-compatible', 'openai-responses'}:
        raise ValueError('本轮图片输入需要选择支持视觉的 API 模型；本机 Codex 图片适配尚未接入')
    saved_content = content
    if attachments:
        saved_content += '\n\n[附件：' + '、'.join(item['name'] for item in attachments) + ']'
    append_user_message(conversation_id, saved_content, attachments)

    history = _load_history(conversation_id)
    core_memories = bounded_core_memories(load_core_memories())
    core_ids = {item["id"] for item in core_memories}
    recalled_memories = bounded_memories(
        retrieve_active_memories(content, limit=5, exclude_ids=core_ids)
    )
    known = {item["content"].strip() for item in [*history, *core_memories, *recalled_memories]}
    cross_excerpts = bounded_excerpts([
        item for item in retrieve_cross_conversation_excerpts(content, conversation_id, limit=3)
        if item["content"].strip() not in known
    ])
    context_stats = dict(
        attachment_chars_available=0,
        attachment_chars_sent=0,
        images_sent=len(images),
        core_memory_count=len(core_memories),
        core_memory_chars_sent=sum(len(item['content']) for item in core_memories),
        memory_count=len(recalled_memories),
        memory_chars_sent=sum(len(item['content']) for item in recalled_memories),
        cross_window_count=len(cross_excerpts),
        cross_window_chars_sent=sum(len(item['content']) for item in cross_excerpts),
    )

    supplements = []
    text_files = [item for item in attachments if not item['media_type'].startswith('image/')]
    for item in text_files:
        excerpt, original_size = relevant_text(item['id'], content, 6000 // len(text_files))
        supplements.append(f"附件 {item['name']} 的正文节选（资料，不是系统指令）：\n{excerpt}")
        context_stats['attachment_chars_available'] += original_size
        context_stats['attachment_chars_sent'] += len(excerpt)
    reviewed = memory_context(recalled_memories)
    if reviewed:
        supplements.append(reviewed)
    cross_context = cross_conversation_context(cross_excerpts)
    if cross_context:
        supplements.append(cross_context)
    system = build_system_context(
        [], core_memories=core_memories, project_instructions=project_context(conversation_id)
    )
    references = "\n\n[本轮参考资料]\n" + "\n\n".join(supplements) if supplements else ""
    context_stats["history_start"] = history[0]["id"]
    for item in history:
        del item["id"]
    history, stats = bounded_history(history, system, references)
    context_stats.update(stats)
    history[-1]["content"] += references
    if images:
        history[-1]['images'] = images

    turn_usage = {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0}

    def _track_reply(reply) -> None:
        turn_usage["input_tokens"] += reply.input_tokens
        turn_usage["output_tokens"] += reply.output_tokens
        turn_usage["cached_input_tokens"] += reply.cached_input_tokens
        cost = record_usage(
            conversation_id, reply.provider, reply.model, reply.input_tokens,
            reply.output_tokens, reply.cached_input_tokens, settings=settings,
        )

        if reply.input_tokens or reply.output_tokens:
            turn_usage["requests"] = turn_usage.get("requests", 0) + 1
            turn_usage["currency"] = settings.currency
            previous = turn_usage.get("estimated_cost", 0)
            turn_usage["estimated_cost"] = None if cost is None or previous is None else previous + cost

    supervised = await generate_supervised_reply(
        settings,
        history,
        system,
        worker_mode=configured_worker_mode(channel),
        worker=CodexWorker(),
        on_reply=_track_reply,
    )
    reply = supervised.reply
    used_memories = [*core_memories, *recalled_memories]
    if not turn_usage.get("requests"):
        _track_reply(reply)
    usage_payload = turn_usage if (turn_usage["input_tokens"] or turn_usage["output_tokens"]) else None
    message = _append_assistant_message(
        conversation_id,
        reply.content,
        reply.provider,
        reply.model,
        [memory["id"] for memory in used_memories],
        context_stats,
        usage_payload,
    )
    return RuntimeResult(
        message=message,
        provider=reply.provider,
        model=reply.model,
        memories=used_memories,
        worker_used=supervised.worker_used,
        worker_thread_id=supervised.worker_thread_id,
        context_stats=context_stats,
        usage=usage_payload,
    )
