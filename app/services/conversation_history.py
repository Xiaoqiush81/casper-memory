"""Bounded history reads and conversation CRUD shared by HTTP and the chat runtime."""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

from ..db import database
from .context_budget import estimate_tokens
from .memory import short_terms
from .memory_extraction import store_candidate
from .recall import history_context, search_history


def runtime_counts(database_path: Path | None = None) -> dict[str, int]:
    with database(database_path) as connection:
        return {
            "conversations": connection.execute("SELECT COUNT(*) FROM active_conversations").fetchone()[0],
            "messages": connection.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id IN (SELECT id FROM active_conversations)"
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
            "SELECT * FROM active_conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
    return dict(row)


def rename_conversation(
    conversation_id: str, title: str, database_path: Path | None = None
) -> dict[str, object]:
    return update_conversation_record(conversation_id, title=title, database_path=database_path)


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
    if project_id == "__none__":
        clauses.append("project_id IS NULL")
    elif project_id:
        clauses.append("project_id = ?")
        parameters.append(project_id)
    if before:
        clauses.append("(updated_at, id) < (SELECT updated_at, id FROM active_conversations WHERE id = ?)")
        parameters.append(before)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with database(database_path) as connection:
        rows = connection.execute(
            f"""SELECT c.*, (SELECT COUNT(*) FROM chat_messages m
                             WHERE m.conversation_id = c.id) AS message_count
               FROM (SELECT * FROM active_conversations
                     {where_sql}
                     ORDER BY updated_at DESC, id DESC LIMIT ?) c
               ORDER BY c.updated_at DESC, c.id DESC""",
            (*parameters, max(1, min(limit, 200))),
        ).fetchall()
    return [dict(row) for row in rows]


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
                        *, pending: bool = False) -> dict:
    if not content.strip():
        raise ValueError("消息不能为空")
    with database() as db:
        if not db.execute("SELECT 1 FROM active_conversations WHERE id=?", (conversation_id,)).fetchone():
            raise KeyError(conversation_id)
        message = _insert_message(db, conversation_id, "user", content.strip(), {"attachments": attachments or []})
        if pending:
            db.execute("INSERT INTO message_state VALUES (?, 'pending')", (message["id"],))
        return message


def save_reply(chat: str, content: str, metadata: dict, drafts: list[dict], candidate=None) -> dict:
    # Publish the pending messages and their answer in the same transaction.
    with database() as db:
        db.executemany("DELETE FROM message_state WHERE message_id=? AND state='pending'",
                       [(draft["id"],) for draft in drafts])
        db.executemany("UPDATE memories SET last_used_at=? WHERE id=? AND status='active'",
                       [(time.time(), mid) for mid in metadata.get("memory_ids", [])])
        if candidate and store_candidate(db, *candidate):
            metadata["context_stats"]["proposed_memory"] = candidate[0].title
        return _insert_message(db, chat, "assistant", content, metadata)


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
            metadata["edited"] = True
            db.execute("UPDATE messages SET content=?, metadata_json=? WHERE id=?",
                       (text.strip(), json.dumps(metadata, ensure_ascii=False), message_id))
        db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (time.time(), chat))


def pending_messages(chat: str) -> list[dict]:
    with database() as db:
        rows = db.execute(
            """SELECT m.id,m.content,m.metadata_json FROM message_state s
               CROSS JOIN messages m ON m.id=s.message_id
               JOIN active_conversations c ON c.id=m.conversation_id
               WHERE s.state='pending' AND m.conversation_id=? ORDER BY m.created_at,m.id""", (chat,)
        )
        return [{"id": r["id"], "content": r["content"],
                     "attachments": json.loads(r["metadata_json"])["attachments"]} for r in rows]


def recent_history(conversation_id: str, limit: int = 24) -> list[dict[str, str]]:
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


def earlier_summary(conversation_id: str, before: str, query: str, spare: int) -> tuple[str, list[str]]:
    """Extract relevant earlier user statements without a second model call."""
    if spare < 48:
        return "", []
    matches = search_history(query, conversation_id, before=before) if query else []
    while matches:
        snippet = "\n\n" + history_context(matches, conversation_id)
        if estimate_tokens(snippet) <= min(spare, 384):
            return snippet, [item["id"] for item in matches]
        matches.pop()
    # No usable direct match. Keep recent decisions for vague follow-ups.
    with database() as db:
        rows = db.execute(
            """SELECT id, content AS text FROM visible_messages
               WHERE conversation_id=? AND role='user' AND (created_at,id) <
                   (SELECT created_at,id FROM messages WHERE id=?)
               ORDER BY created_at DESC,id DESC LIMIT 48""",
            (conversation_id, before),
        ).fetchall()
    terms = short_terms(query)
    ranked = []
    seen = {query.strip()}
    decision = re.compile("决定|约定|下一步|待办|以后|记住|改成|确定用")
    for row in rows:
        body = row["text"]
        # A decision may occur anywhere in a long message. Keep its surrounding clause.
        last = max((m.start() for m in decision.finditer(body, 600)), default=None)
        fragments = re.split(r"(?<=[。！？!?])|\n", body[:600])
        if last is not None:
            start = max(last - 30, body.rfind("。", last - 30, last) + 1)
            fragments.insert(0, body[start:last + 145].split("。", 1)[0])
        for sentence in fragments:
            text = sentence.strip()
            if len(text) < 6 or text in seen:
                continue
            seen.add(text)
            lower = text.lower()
            score = sum(term in lower for term in terms)
            if score or decision.search(text):
                ranked.append((score, row["id"], text[:180]))
    # Prefer newer evidence on ties. Keep the source text separate from reviewed facts.
    result = "\n\n[本窗口早期用户原话节选，仅供参考，以最新消息为准]"
    sources = []
    for _, source, text in sorted(ranked, key=lambda item: -item[0]):
        candidate = result + "\n- " + text
        if estimate_tokens(candidate) <= min(spare, 384):
            result = candidate
            sources.append(source)
            if len(sources) == 3:
                break
    return (result, sources) if sources else ("", [])
