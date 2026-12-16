"""Bounded reply files. No path or asset reference from the model is ever read."""

import io
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .attachments import BINARY, MAX_UPLOAD_BYTES, TYPES, image_name, save_attachment
from .channels import DELIVERY

GUIDE = """
当本轮明确要求交付文件时，先简短说明，再在回复末尾用以下独立行交付，每份一组，最多 {limit} 份。不加代码围栏。
FILE: 清单.md
实际完整正文
END_FILE
可用 txt/md/csv/json，或由小家把纯文本排成 docx、PDF、PNG 文字卡片。zip 正文必须为 JSON 对象，键为简单文件名，值为文本。文件名不带路径。
不得虚构链接、已发状态或图片。没有画图能力时说明限制。仅讨论文件或阅读附件时不要交付。
"""
NAME = re.compile(r'[^\\/:*?"<>|\x00-\x1f]{1,90}')
BLOCK = re.compile(r"^FILE: *([^\n]+)\n(.*?)^END_FILE[ \t]*$", re.MULTILINE | re.DOTALL)


def valid_name(name):
    return (
        NAME.fullmatch(name)
        and name.strip(" .") == name
        and not re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name.split(".")[0])
    )


def task_outputs(directory, limit):
    """Collect this task's flat drop folder as a single bounded batch."""
    results = []
    remaining = MAX_UPLOAD_BYTES
    for path in directory.iterdir():
        suffix = path.suffix.lower()
        mime = TYPES.get(suffix) or BINARY.get(suffix)
        if (len(results) >= limit or not mime or not valid_name(path.name)
                or path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1):
            raise ValueError("不支持的文件或数量超限")
        with path.open("rb") as stream:
            body = stream.read(remaining + 1)
        if not body or len(body) > remaining:
            raise ValueError("空文件或总大小超限")
        remaining -= len(body)
        if mime.startswith("image/"):
            if TYPES[Path(image_name(body)).suffix] != mime:
                raise ValueError("图片格式不符")
        elif suffix not in BINARY:
            body.decode("utf-8-sig")
        results.append(dict(name=path.name, media_type=mime, size=len(body), body=body))
    return results


def archive(files):
    out = io.BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body)
    return out.getvalue()


def document(body):
    paragraphs = "".join(
        '<w:p><w:r><w:t xml:space="preserve">' + escape(line) + "</w:t></w:r></w:p>"
        for line in body.splitlines()
    )
    return archive(
        {
            "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
            "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
            "word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            + paragraphs
            + "</w:body></w:document>",
        }
    )


def pages(body, suffix):
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("msyh.ttc", 30)
    lines = []
    for line in body.expandtabs(4).splitlines():
        lines.extend([line[i : i + 30] for i in range(0, len(line), 30)] or [""])
    if len(lines) > (26 if suffix == ".png" else 260):
        raise ValueError
    sheets = []
    for start in range(0, len(lines), 26):
        sheet = Image.new("RGB", (1080, 1480), "#f4fbff")
        draw = ImageDraw.Draw(sheet)
        draw.rounded_rectangle((68, 58, 184, 66), 4, fill="#159cb4")
        draw.multiline_text(
            (68, 110), "\n".join(lines[start : start + 26]), "#153753", font, spacing=14
        )
        sheets.append(sheet)
    out = io.BytesIO()
    if suffix == ".png":
        sheets[0].save(out, "PNG")
    else:
        sheets[0].save(
            out, "PDF", resolution=130, save_all=True, append_images=sheets[1:]
        )
    return out.getvalue()


def encode(name, body):
    suffix = Path(name).suffix.lower()
    if not valid_name(name) or not body.strip() or len(body) > 250_000:
        raise ValueError
    if suffix == ".zip":
        files = json.loads(body)
        if (
            not isinstance(files, dict)
            or not 1 <= len(files) <= 32
            or not all(valid_name(k) and isinstance(v, str) for k, v in files.items())
        ):
            raise ValueError
        return archive(files)
    if suffix == ".docx":
        return document(body)
    if suffix in (".pdf", ".png"):
        return pages(body, suffix)
    if suffix == ".json":
        json.loads(body)
    if suffix not in (".txt", ".md", ".csv", ".json"):
        raise ValueError
    return body.encode()


def collect(reply, limit=DELIVERY["home"].max_files):
    reply = reply.replace("\r\n", "\n")
    marker = re.search("^FILE:", reply, re.MULTILINE)
    if not marker:
        return reply, []
    blocks = reply[marker.start() :]
    items = BLOCK.findall(blocks)
    try:
        if not 1 <= len(items) <= limit or BLOCK.sub("", blocks).strip():
            raise ValueError
        files = [(name.strip(), encode(name.strip(), body)) for name, body in items]
        media = [
            save_attachment(io.BytesIO(data), name, generated=True)
            for name, data in files
        ]
    except (ValueError, OSError, RecursionError):
        return "这次没能生成完整附件，请缩短内容或换个格式。", []
    return reply[: marker.start()].strip() or "文件整理好了。", media
