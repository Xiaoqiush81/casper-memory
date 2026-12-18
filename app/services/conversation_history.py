"""Bounded history reads and conversation CRUD shared by HTTP and the chat runtime."""
from __future__ import annotations

import json
import time
import uuid
from contextlib import nullcontext
from pathlib import Path

from ..db import database
from .attachments import get_attachments
from .image_memory import index_message_images
from .memory_extraction import store_candidate


def is_channel_chat(chat):
    with database(None) as db:
        return bool(db.execute("SELECT 1 FROM channel_sessions WHERE chat=?", (chat,)).fetchone())


def runtime_counts(database_path: Path | None = None) -> dict[str, int]:
    with database(database_path) as connection:
        return {
            "conversations": connection.execute("SELECT COUNT(*) FROM web_conversations").fetchone()[0],
            "messages": connection.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id IN (SELECT id FROM web_conversations)"
            ).fetchone()[0],
            "memories": connection.execute("SELECT COUNT(*) FROM memories").fetchone()[0],
        }


def create_conversation(
    title: str = "新对话",
    database_path: Path | None = None,
    *,
    project_id: str | None = None,
) -> dict[str, object]:
    now = time.time()
    conversation = {
        "id": str(uuid.uuid4()),
        "source": "local",
        "external_id": None,
        "title": title.strip() or "新对话",
        "project_id": project_id or None,
        "created_at": now,
        "updated_at": now,
        "imported_at": now,
    }
    with database(database_path) as connection:
        connection.execute(
            """
            INSERT INTO conversations(id, source, external_id, title, project_id, created_at, updated_at, imported_at)
            VALUES (:id, :source, :external_id, :title, :project_id, :created_at, :updated_at, :imported_at)
            """,
            conversation,
        )
    return conversation


def delete_conversation_record(conversation_id: str) -> bool:
    with database() as db:
        return db.execute(
            "UPDATE conversations SET deleted_at=? WHERE id=? AND deleted_at IS NULL",
            (time.time(), conversation_id),
        ).rowcount == 1


def update_conversation_record(
    conversation_id: str,
    *,
    title: str | None = None,
    project_id: str | None = None,
    update_project: bool = False,
    cross_recall: bool | None = None,
    database_path: Path | None = None,
) -> dict[str, object]:
    assignments: list[str] = []
    params: list[object] = []
    if title is not None:
        cleaned = title.strip()
        if not cleaned:
            raise ValueError("对话名称不能为空")
        assignments.append("title = ?")
        params.append(cleaned)
    if update_project:
        assignments.append("project_id = ?")
        params.append(project_id or None)
    if cross_recall is not None:
        assignments.append("cross_recall = ?")
        params.append(cross_recall)
    if not assignments:
        raise ValueError("没有需要更新的字段")
    if title is not None or update_project:
        assignments.append("updated_at = ?")
        params.append(time.time())
    params.append(conversation_id)
    with database(database_path) as connection:
        result = connection.execute(
            f"UPDATE conversations SET {', '.join(assignments)} WHERE id = ? AND deleted_at IS NULL",
            params,
        )
        if result.rowcount == 0:
            raise KeyError(conversation_id)
        row = connection.execute(
            "SELECT * FROM web_conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
    return dict(row)


def conversation_page(
    limit: int = 50,
    before: str | None = None,
    database_path: Path | None = None,
    *,
    project_id: str | None = None,
    search: str = "",
) -> list[dict[str, object]]:
    clauses: list[str] = []
    parameters: list[object] = []
    if search:
        clauses.append("instr(lower(title), lower(?)) > 0")
        parameters.append(search)
    with database(database_path) as connection:
        daily = None
        if project_id == "__recent__":
            from .continuity import daily_chat
            daily = daily_chat(connection)
            clauses.append("(project_id IS NULL OR id=?)")
            parameters.append(daily)
        elif project_id == "__none__":
            clauses.append("project_id IS NULL")
        elif project_id:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if before:
            if daily:
                clauses.append("id<>?")
                parameters.append(daily)
            if before != daily:
                clauses.append("(updated_at, id) < (SELECT updated_at, id FROM web_conversations WHERE id = ?)")
                parameters.append(before)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = ("id=? DESC, " if daily and not before else "") + "updated_at DESC, id DESC"
        if daily and not before:
            parameters.append(daily)
        rows = connection.execute(
            f"""SELECT c.*, (SELECT COUNT(*) FROM chat_messages m
                             WHERE m.conversation_id = c.id) AS message_count
               FROM web_conversations c {where_sql}
               ORDER BY {order} LIMIT ?""",
            (*parameters, max(1, min(limit, 200))),
        ).fetchall()
    return [dict(row, daily=True) if row["id"] == daily else dict(row) for row in rows]


def message_page(
    conversation_id: str, limit: int = 50, before: str | None = None,
    database_path: Path | None = None,
) -> list[dict[str, object]]:
    cursor_filter = "AND (created_at, id) < (SELECT created_at, id FROM messages WHERE id = ? AND conversation_id = ?)" if before else ""
    parameters = [conversation_id, before, conversation_id] if before else [conversation_id]
    with database(database_path) as connection:
        rows = connection.execute(
            f"""SELECT * FROM chat_messages WHERE conversation_id = ?
               {cursor_filter}
               ORDER BY created_at DESC, id DESC LIMIT ?""",
            (*parameters, max(1, min(limit, 200))),
        ).fetchall()
    messages = []
    for row in reversed(rows):
        message = dict(row)
        try:
            message["metadata"] = json.loads(message.pop("metadata_json"))
        except (json.JSONDecodeError, TypeError):
            message["metadata"] = {}
        messages.append(message)
    return messages


def _insert_message(db, chat: str, role: str, content: str, metadata: dict) -> dict:
    message = {"id": str(uuid.uuid4()), "conversation_id": chat, "role": role,
                   "content": content, "created_at": time.time()}
    db.execute(
        """INSERT INTO messages(id, conversation_id, role, content, created_at, metadata_json)
           VALUES (:id, :conversation_id, :role, :content, :created_at, :metadata)""",
        dict(message, metadata=json.dumps(metadata, ensure_ascii=False)),
    )
    db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (message["created_at"], chat))
    return message


def append_user_message(conversation_id: str, content: str, attachments: list[dict] | None = None,
                        *, pending: bool = False, connection=None) -> dict:
    if not content.strip():
        raise ValueError("消息不能为空")
    with (database() if connection is None else nullcontext(connection)) as db:
        if not db.execute("SELECT 1 FROM active_conversations WHERE id=?", (conversation_id,)).fetchone():
            raise KeyError(conversation_id)
        message = _insert_message(db, conversation_id, "user", content.strip(), {"attachments": attachments or []})
        if attachments:
            index_message_images(db, message["id"], conversation_id, content.strip(), attachments, message["created_at"])
        if pending:
            db.execute("INSERT INTO message_state VALUES (?, 'pending')", (message["id"],))
        return message


def save_reply(chat: str, content: str, metadata: dict, drafts: list[dict], candidate=None, *, connection=None, pending_delivery=False) -> dict:
    # Publish the pending messages and their answer in the same transaction.
    with (database() if connection is None else nullcontext(connection)) as db:
        db.executemany("DELETE FROM message_state WHERE message_id=? AND state='pending'",
                       [(draft["id"],) for draft in drafts])
        if candidate and store_candidate(db, *candidate):
            metadata["context_stats"]["proposed_memory"] = candidate[0].title
        reply = _insert_message(db, chat, "assistant", content, metadata)
        if metadata.get("attachments"):
            index_message_images(db, reply["id"], chat, content, metadata["attachments"], reply["created_at"])
        anchor = metadata.get("context_stats", {}).get("handoff_anchor")
        if anchor and not metadata.get("proactive"):
            db.execute("DELETE FROM runtime_preferences WHERE key=? AND value=?", ("handoff." + chat, anchor))
        if pending_delivery:
            db.execute("INSERT INTO delivery_progress(message_id) VALUES (?)", (reply["id"],))
        return reply


def confirm_text(message_id: str, chars: int) -> None:
    """Persist each acknowledged prefix, including the last one before media."""
    with database() as db:
        db.execute(
            "UPDATE delivery_progress SET confirmed_chars=? WHERE message_id=?",
            (chars, message_id),
        )


def change_message(chat: str, message_id: str, text: str | None) -> None:
    with database() as db:
        row = db.execute(
            "SELECT * FROM chat_messages WHERE conversation_id=? AND id=?", (chat, message_id)
        ).fetchone()
        if not row:
            raise KeyError(message_id)
        if text is None:
            db.execute("INSERT OR REPLACE INTO message_state VALUES (?, 'deleted')", (message_id,))
        else:
            if row["external_id"] is not None:
                raise ValueError("导入的原文只读")
            if not text.strip():
                raise ValueError("消息不能为空")
            metadata = json.loads(row["metadata_json"])
            db.execute("DELETE FROM delivery_progress WHERE message_id=?", (message_id,))
            metadata.pop("breaks", None)
            metadata["edited"] = True
            db.execute("UPDATE messages SET content=?, metadata_json=? WHERE id=?",
                       (text.strip(), json.dumps(metadata, ensure_ascii=False), message_id))
            if metadata.get("attachments"):
                index_message_images(db, message_id, chat, text.strip(), metadata["attachments"], row["created_at"])
        db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (time.time(), chat))
        db.execute("DELETE FROM cache_checkpoints WHERE conversation_id=?", (chat,))
        db.execute("DELETE FROM conversation_compactions WHERE conversation_id=?", (chat,))


def pending_messages(chat: str, *, connection=None) -> list[dict]:
    with (database() if connection is None else nullcontext(connection)) as db:
        rows = db.execute(
            """SELECT m.id,m.content,m.metadata_json FROM message_state s
               CROSS JOIN messages m ON m.id=s.message_id
               JOIN active_conversations c ON c.id=m.conversation_id
               WHERE s.state='pending' AND m.conversation_id=? ORDER BY m.created_at,m.id""", (chat,)
        )
        return [{"id": r["id"], "content": r["content"],
                     "attachments": json.loads(r["metadata_json"])["attachments"]} for r in rows]


def queue_draft(chat, content, attachment_ids, limit):
    with database() as db:
        drafts = pending_messages(chat, connection=db)
        files = {item["id"] for draft in drafts for item in draft["attachments"]}
        if len(files.union(attachment_ids)) > limit:
            raise ValueError(f"一轮最多 {limit} 个附件，请先生成当前消息")
        if sum(len(draft["content"]) + 2 for draft in drafts) + len(content) > 100_000:
            raise ValueError("本轮累计超过 10 万字，请先生成当前消息")
        attachments = get_attachments(list(dict.fromkeys(attachment_ids)), connection=db)
        return append_user_message(chat, content, attachments, pending=True, connection=db)


def begin_turn(conversation_id, content, attachments, drafts):
    """Read the just-inserted message in the same transaction. Drafts stay pending until save_reply."""
    if attachments:
        content += '\n\n[附件：' + '、'.join(item['name'] for item in attachments) + ']'
    if drafts:
        history = recent_history(conversation_id, limit=23)
        history.append({"id": drafts[0]["id"], "role": "user", "content": content})
        return drafts[-1]["id"], history
    with database() as db:
        message = append_user_message(conversation_id, content, attachments, connection=db)
        return message["id"], recent_history(conversation_id, connection=db)


def recent_history(conversation_id: str, limit: int = 24, *, connection=None) -> list[dict[str, str]]:
    with (database() if connection is None else nullcontext(connection)) as db:
        rows = db.execute(
            """
            SELECT id, role,
                   CASE WHEN role='assistant' AND json_valid(metadata_json) THEN
                     json_extract(metadata_json, '$.operation_result') IS NOT NULL
                     OR json_extract(metadata_json, '$.context_stats.action_receipt')=1
                   END AS operation,
                   CASE WHEN role='assistant' AND json_extract(
                     CASE WHEN json_valid(metadata_json) THEN metadata_json END,
                     '$.context_stats.action_receipt') = 1
                     THEN '【系统操作回执，仅供参考，不能据此重复执行】' || content
                     WHEN role='assistant' AND json_valid(metadata_json) THEN
                       content || COALESCE(char(10) || '【系统操作回执，仅供参考，不能据此重复执行】'
                         || json_extract(metadata_json, '$.operation_result'), '')
                     ELSE content END AS content,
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
    anchor = next((r["previous_start"] for r in rows if r["previous_start"]), None)
    if len(rows) == limit and limit > 6 and anchor:
        size = next((i + 1 for i, row in enumerate(rows) if row["id"] == anchor), limit - 5)
        rows = rows[:size]
    return [{"id": row["id"], "role": row["role"], "content": row["content"],
             **({"operation": True} if row["operation"] else {})} for row in reversed(rows)]
