from __future__ import annotations

import argparse
import io
import json
import re
import time
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

import ijson

from ..db import database, initialize

_CONVERSATIONS_FILE_RE = re.compile(r"^conversations(?:[-_]\d+)?\.json$", re.IGNORECASE)


def _parse_timestamp(value: Any, fallback: float) -> float:
    if value is None or isinstance(value, bool):
        return fallback
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return fallback
    return parsed if parsed > 0 else fallback


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, dict):
        return ""
    raw_parts = content.get("parts")
    if isinstance(raw_parts, str):
        parts: list[Any] = [raw_parts]
    elif isinstance(raw_parts, list):
        parts = raw_parts
    else:
        parts = []
    rendered: list[str] = []
    for part in parts:
        if isinstance(part, str):
            rendered.append(part)
        elif isinstance(part, dict):
            if isinstance(part.get("text"), str):
                rendered.append(part["text"])
            else:
                rendered.append(json.dumps(part, ensure_ascii=False))
    if rendered:
        return "\n".join(item for item in rendered if item).strip()
    text = content.get("text")
    return text.strip() if isinstance(text, str) else ""


def _read_conversations(stream: BinaryIO) -> Iterator[dict[str, Any]]:
    # Validate the root without materializing the whole export. One conversation
    # is the processing unit, including its branch mapping.
    # ZIP members and upload spools are seekable. Preserve UTF-8 BOM support
    # without materializing JSON or closing the caller-owned stream.
    if stream.read(3) != b"\xef\xbb\xbf":
        stream.seek(0)
    events = ijson.parse(stream, use_float=True)
    first = next(events, None)
    if first != ("", "start_array", None):
        raise ValueError("ChatGPT 导出文件顶层应为数组")
    yield from ijson.items(events, "item")


def _load_export(payload: bytes | BinaryIO, filename: str) -> Iterator[dict[str, Any]]:
    stream = io.BytesIO(payload) if isinstance(payload, bytes) else payload
    if filename.lower().endswith(".zip"):
        with zipfile.ZipFile(stream) as archive:
            candidates = [
                name for name in archive.namelist()
                if _CONVERSATIONS_FILE_RE.match(Path(name).name)
            ]
            if not candidates:
                raise ValueError("ZIP 中没有找到 conversations.json")
            for name in sorted(candidates):
                with archive.open(name) as member:
                    yield from _read_conversations(member)
    else:
        yield from _read_conversations(stream)


def _project_for_import(connection, item, project_cache, created_at, updated_at):
    key = item.get("conversation_template_id")
    if not isinstance(key, str) or not key.startswith("g-p-"):
        return None
    if key in project_cache:
        return project_cache[key]
    existing = connection.execute("SELECT id FROM projects WHERE external_id=?", (key,)).fetchone()
    if existing:
        project_id = existing["id"]
    else:
        project_id = str(uuid.uuid4())
        name = str(item.get("project_name") or f"导入项目 · {key[-6:]}")
        connection.execute(
            """INSERT INTO projects(id, external_id, name, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)""",
            (project_id, key, name, created_at, updated_at),
        )
    project_cache[key] = project_id
    return project_id


def import_export(payload: bytes | BinaryIO, filename: str, database_path: Path | None = None) -> dict[str, int]:
    conversations = _load_export(payload, filename)
    now = time.time()
    imported_conversations = 0
    imported_messages = 0
    skipped_messages = 0
    project_cache: dict[str, str] = {}

    with database(database_path) as connection:
        for item in conversations:
            if not isinstance(item, dict):
                continue
            external_id = str(item.get("id") or item.get("conversation_id") or "")
            if not external_id:
                raise ValueError("导出中缺少对话 ID，无法可靠合并")
            title = item.get("title") or "未命名对话"
            created_at = _parse_timestamp(item.get("create_time"), now)
            source_time = _parse_timestamp(item.get("update_time"), 0)
            updated_at = source_time or created_at

            existing = connection.execute(
                "SELECT id, source_updated_at FROM conversations WHERE source='chatgpt' AND external_id=?",
                (external_id,),
            ).fetchone()
            previous_time = (existing["source_updated_at"] or 0) if existing else 0
            stale = source_time < previous_time
            if existing:
                conversation_id = existing["id"]
                if source_time > previous_time:
                    connection.execute(
                        "UPDATE conversations SET updated_at=MAX(updated_at,?), source_updated_at=? WHERE id=?",
                        (source_time, source_time, conversation_id),
                    )
            else:
                project_id = _project_for_import(connection, item, project_cache, created_at, updated_at)
                conversation_id = str(uuid.uuid4())
                connection.execute(
                    """INSERT INTO conversations(id, source, external_id, title, project_id,
                                                  created_at, updated_at, imported_at, source_updated_at)
                       VALUES (?, 'chatgpt', ?, ?, ?, ?, ?, ?, ?)""",
                    (conversation_id, external_id, title, project_id, created_at, updated_at, now, source_time),
                )
                imported_conversations += 1

            known = {row["external_id"]: row for row in connection.execute(
                """SELECT m.id, m.external_id, b.node_id, b.selected FROM messages m
                   LEFT JOIN chatgpt_message_branches b ON b.message_id=m.id
                   WHERE m.conversation_id=? AND m.external_id IS NOT NULL""", (conversation_id,)
            )} if existing else {}
            raw_mapping = item.get("mapping")
            mapping = raw_mapping if isinstance(raw_mapping, dict) else {}
            selected_nodes = set()
            current_node = item.get("current_node")
            has_selection = current_node in mapping
            while current_node in mapping:
                if current_node in selected_nodes:
                    raise ValueError("ChatGPT 对话分支包含循环，导入已取消")
                selected_nodes.add(current_node)
                node_entry = mapping[current_node]
                current_node = node_entry.get("parent") if isinstance(node_entry, dict) else None
            branches = []
            for node_id, node in mapping.items():
                if not isinstance(node, dict):
                    continue
                message = node.get("message")
                if not isinstance(message, dict):
                    continue
                message_external_id = str(message.get("id") or node.get("id") or node_id)
                previous = known.get(message_external_id)
                selected = int(not stale and node_id in selected_nodes)
                if previous:
                    skipped_messages += 1
                    if not stale and has_selection and (previous["node_id"], previous["selected"]) != (node_id, selected):
                        branches.append((previous["id"], node_id, selected))
                    continue
                content = _text_from_content(message.get("content"))
                if not content:
                    continue
                author = message.get("author")
                role = (author.get("role") if isinstance(author, dict) else None) or "unknown"
                role = str(role).lower()
                if role not in {"system", "user", "assistant", "tool"}:
                    role = "unknown"
                message_id = str(uuid.uuid4())
                result = connection.execute(
                    """
                    INSERT OR IGNORE INTO messages(
                        id, conversation_id, external_id, parent_external_id,
                        role, content, created_at, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        message_id,
                        conversation_id,
                        message_external_id,
                        node.get("parent"),
                        role,
                        content,
                        _parse_timestamp(message.get("create_time"), created_at),
                        json.dumps(message.get("metadata") or {}, ensure_ascii=False),
                    ),
                )
                if not result.rowcount:
                    skipped_messages += 1
                    continue
                imported_messages += 1
                if has_selection or stale:
                    branches.append((message_id, node_id, selected))
            if branches:
                connection.executemany(
                    """INSERT INTO chatgpt_message_branches(message_id, node_id, selected)
                       VALUES (?, ?, ?) ON CONFLICT(message_id) DO UPDATE SET
                       node_id = excluded.node_id, selected = excluded.selected""",
                    branches,
                )

    return {
        "conversations": imported_conversations,
        "messages": imported_messages,
        "duplicates": skipped_messages,
    }


def import_export_path(path: Path, database_path: Path | None = None) -> dict[str, int]:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"找不到导出文件：{file_path}")
    with file_path.open("rb") as stream:
        return import_export(stream, file_path.name, database_path)


def _cli() -> None:
    parser = argparse.ArgumentParser(description="直接从本地 JSON/ZIP 导入 ChatGPT 导出包")
    parser.add_argument("path", type=Path, help="本地 conversations.json 或 ChatGPT 导出 .zip 路径")
    parser.add_argument("--db", type=Path, default=None, help="可选：指定 SQLite 数据库路径")
    args = parser.parse_args()
    initialize(args.db)
    started = time.perf_counter()
    result = import_export_path(args.path, args.db)
    elapsed = time.perf_counter() - started
    print(
        f"导入完成（{elapsed:.1f}s）：{result['conversations']} 段新对话、"
        f"{result['messages']} 条新消息、跳过 {result['duplicates']} 条重复消息"
    )


if __name__ == "__main__":
    _cli()
