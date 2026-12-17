"""Local, content-addressed uploads. Extract text once; send only on demand."""
import base64
import hashlib
import json
import re
import time
from contextlib import nullcontext
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..config import get_settings
from ..db import database

AUDIO = {'.mp3': 'audio/mpeg', '.ogg': 'audio/ogg', '.oga': 'audio/ogg',
         '.m4a': 'audio/mp4', '.webm': 'audio/webm', '.wav': 'audio/wav'}
TYPES = {**AUDIO, '.mp4': 'video/mp4', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
         '.webp': 'image/webp', '.gif': 'image/gif', '.txt': 'text/plain', '.md': 'text/markdown',
         '.json': 'application/json', '.csv': 'text/csv'}
MAX_UPLOAD_BYTES = 16 * 1024 * 1024


def image_name(content):
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image.gif"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image.png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image.jpg"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image.webp"
    raise ValueError("仅支持 PNG、JPEG、WebP")


def attachment_stream(item):
    # Guest outputs live only for this delivery and never enter the owner's library.
    return BytesIO(item["body"]) if "body" in item else attachment_path(item["id"]).open("rb")


def _validate_id(identifier: str):
    if not re.fullmatch(r'[a-f0-9]{64}', identifier):
        raise ValueError('无效附件 ID')


def attachment_path(identifier: str) -> Path:
    _validate_id(identifier)
    return get_settings().data_dir / 'attachments' / identifier


def _store_original(path: Path, content: bytes) -> None:
    try:
        if path.stat().st_size == len(content) and path.read_bytes() == content:
            return
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


BINARY = {".pdf": "application/pdf", ".zip": "application/zip",
          ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def save_attachment(stream, filename: str, *, generated=False) -> dict:
    name = Path(filename).name
    media_type = TYPES.get(Path(name).suffix.lower())
    if generated and not media_type:
        media_type = BINARY.get(Path(name).suffix.lower())
    if media_type is None:
        raise ValueError('支持图片、语音、MP4 和 UTF-8 TXT/MD/JSON/CSV 文件')
    content = stream.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError('单个附件最多 16 MB')
    if media_type == "video/mp4" and content[4:8] != b"ftyp":
        raise ValueError("不是有效的 MP4 文件")
    identifier = hashlib.sha256(content).hexdigest()
    path = attachment_path(identifier)
    with database() as db:
        existing = db.execute("SELECT id, name, media_type, size FROM attachments WHERE id=?", (identifier,)).fetchone()
        if existing:
            _store_original(path, content)
            if generated:
                return {**dict(existing), "name": name, "media_type": media_type}
            return {**dict(existing), "reused": True}

        text = None
        if not media_type.startswith(("image/", "audio/", "video/")) and media_type not in BINARY.values():
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise ValueError("文本文件请使用 UTF-8 编码") from error
        _store_original(path, content)
        result = db.execute(
            "INSERT OR IGNORE INTO attachments VALUES (?, ?, ?, ?, ?, ?)",
            (identifier, name, media_type, len(content), text, time.time()),
        )
        if result.rowcount:
            return {"id": identifier, "name": name, "media_type": media_type, "size": len(content), "reused": False}
        # A concurrent upload won the insert. Return its canonical metadata.
        return {**get_attachments([identifier], connection=db)[0], "reused": True}


def get_attachments(ids, *, connection=None):
    """Resolve once per batch, preserving request order and repeated output targets."""
    if not ids:
        return []
    for identifier in ids:
        _validate_id(identifier)
    with (database() if connection is None else nullcontext(connection)) as db:
        rows = db.execute("""
            SELECT a.id, a.name, a.media_type, a.size FROM json_each(?) f
            JOIN attachments a ON a.id=f.value ORDER BY f.key
        """, (json.dumps(ids),))
        items = [dict(row) for row in rows]
    if len(items) != len(ids):
        raise ValueError("附件不存在，请重新上传")
    return items


def get_attachment(identifier: str) -> dict:
    return get_attachments([identifier])[0]


def relevant_text(identifier: str, query: str, limit: int) -> tuple[str, int]:
    if len(query) > 512:
        query = query[:256] + " " + query[-256:]
    keywords = set()
    for term in re.findall(r'[a-z0-9_]{2,}|[\u3400-\u9fff]{2,}', query.lower()):
        if term.isascii():
            keywords.add(term)
        else:
            keywords.update(term[i:i + 2] for i in range(len(term) - 1))
    return _excerpt(get_settings().database_path, identifier, frozenset(keywords), limit)


@lru_cache(maxsize=32)
def _excerpt(path: Path, identifier: str, terms: frozenset[str], limit: int) -> tuple[str, int]:
    # The content hash identifies the file. Cache only the bounded result.
    with database(path) as db:
        row = db.execute('SELECT extracted_text FROM attachments WHERE id = ?', (identifier,)).fetchone()
    text = row['extracted_text'] or ''
    if len(text) <= limit:
        return text, len(text)
    # Small fixed chunks work for prose, long lines, JSON, and CSV alike.
    chunks = [text[i:i + 1200] for i in range(0, len(text), 1200)]
    scores = []
    for chunk in chunks:
        lowered = chunk.lower()
        scores.append(sum(term in lowered for term in terms))
    ranked = sorted(range(len(chunks)), key=lambda i: -scores[i])
    chosen = sorted(ranked[:max(1, limit // 1200)])
    return '\n[…片段分隔…]\n'.join(chunks[i] for i in chosen)[:limit], len(text)


def image_data_url(identifier: str) -> str:
    item = get_attachment(identifier)
    data = base64.b64encode(attachment_path(identifier).read_bytes()).decode('ascii')
    return f"data:{item['media_type']};base64,{data}"
