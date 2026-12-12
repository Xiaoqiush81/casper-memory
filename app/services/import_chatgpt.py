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
            external_id = str(item.get("id") or item.get("conversation_id") or uuid.uuid4())
            title = item.get("title") or "未命名对话"
            created_at = _parse_timestamp(item.get("create_time"), now)
            updated_at = _parse_timestamp(item.get("update_time"), created_at)

            project_id: str | None = None
            template_id = item.get("conversation_template_id")
            if isinstance(template_id, str) and template_id.startswith("g-p-"):
                project_id = project_cache.get(template_id)
                if project_id is None:
                    existing_proj = connection.execute(
                        "SELECT id FROM projects WHERE external_id = ?", (template_id,)
                    ).fetchone()
                    if existing_proj:
                        project_id = existing_proj["id"]
                    else:
                        project_id = str(uuid.uuid4())
                        default_name = f"项目 · {str(title).strip()[:16] or template_id[-6:]}"
                        connection.execute(
                            """
                            INSERT INTO projects(id, external_id, name, instructions, created_at, updated_at)
                            VALUES (?, ?, ?, '', ?, ?)
                            """,
                            (project_id, template_id, default_name, created_at, updated_at),
                        )
                    project_cache[template_id] = project_id

            existing = connection.execute(
                "SELECT id FROM conversations WHERE source = ? AND external_id = ?",
                ("chatgpt", external_id),
            ).fetchone()
            conversation_id = existing["id"] if existing else str(uuid.uuid4())
            connection.execute(
                """
                INSERT INTO conversations(id, source, external_id, title, project_id, created_at, updated_at, imported_at)
                VALUES (?, 'chatgpt', ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, external_id) DO UPDATE SET
                    title = excluded.title,
                    project_id = COALESCE(conversations.project_id, excluded.project_id),
                    updated_at = MAX(conversations.updated_at, excluded.updated_at)
                """,
                (conversation_id, external_id, title, project_id, created_at, updated_at, now),
            )
            if not existing:
                imported_conversations += 1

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
            for node_id, node in mapping.items():
                if not isinstance(node, dict):
                    continue
                message = node.get("message")
                if not isinstance(message, dict):
                    continue
                content = _text_from_content(message.get("content"))
                if not content:
                    continue
                author = message.get("author")
                role = (author.get("role") if isinstance(author, dict) else None) or "unknown"
                role = str(role).lower()
                if role not in {"system", "user", "assistant", "tool"}:
                    role = "unknown"
                message_external_id = str(message.get("id") or node.get("id") or uuid.uuid4())
                result = connection.execute(
                    """
                    INSERT OR IGNORE INTO messages(
                        id, conversation_id, external_id, parent_external_id,
                        role, content, created_at, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        conversation_id,
                        message_external_id,
                        node.get("parent"),
                        role,
                        content,
                        _parse_timestamp(message.get("create_time"), created_at),
                        json.dumps(message.get("metadata") or {}, ensure_ascii=False),
                    ),
                )
                if result.rowcount:
                    imported_messages += 1
                else:
                    skipped_messages += 1
                if has_selection:
                    connection.execute(
                        """INSERT INTO chatgpt_message_branches(message_id, node_id, selected)
                           SELECT id, ?, ? FROM messages
                           WHERE conversation_id = ? AND external_id = ?
                           ON CONFLICT(message_id) DO UPDATE SET
                               node_id = excluded.node_id, selected = excluded.selected""",
                        (node_id, int(node_id in selected_nodes), conversation_id, message_external_id),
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
