"""One model turn, optional display boundaries and an ephemeral push caption."""
import re
from dataclasses import dataclass

from ..db import database

BREAK = "[[BUBBLE]]"
CAPTION = "PUSH_TEXT:"


MAX_NATURAL_BUBBLES = 12


def _split_long_paragraph(paragraph: str, cap: int) -> list[str]:
    """Gently split a long wall of conversational text at sentence boundaries."""
    if len(paragraph) <= 150 or cap <= 1:
        return [paragraph]
    if re.search(r"[\n\r|<>#]|`{3,}|~{3,}|https?://|^\s*(?:[-*+>]|\d+[.)、])", paragraph):
        return [paragraph]
    sentences = [s.strip() for s in re.findall(r"[^。！？!?]+[。！？!?]*", paragraph) if s.strip()]
    if len(sentences) <= 1:
        return [paragraph]
    groups = []
    buf = ""
    for sentence in sentences:
        if buf and len(buf) + len(sentence) > 110 and len(groups) + 1 < cap:
            groups.append(buf)
            buf = sentence
        else:
            buf = (buf + sentence) if buf else sentence
    if buf:
        groups.append(buf)
    return groups if len(groups) > 1 else [paragraph]


@dataclass(frozen=True)
class ReplyStyle:
    bubbles: int = 1
    caption: bool = False

    @property
    def multi(self) -> bool:
        return self.bubbles == 0 or self.bubbles > 1

    @property
    def cap(self) -> int:
        if self.bubbles == 0:
            return MAX_NATURAL_BUBBLES
        return max(1, min(self.bubbles, MAX_NATURAL_BUBBLES))

    def instructions(self):
        lines = []
        if self.multi:
            limit_hint = "按正常聊天节奏自然分成多条（不硬凑条数，也别把多个意思糊成一大坨）" if self.bubbles == 0 else f"优先分成不同气泡，最多 {self.bubbles} 条"
            lines.append(f"小家与 QQ 聊天已开启自然分条。日常聊天里，先回应、再接话或追问等独立语意{limit_hint}。"
                         f"两条之间必须单独一行写 {BREAK}，例如：\n第一条内容\n{BREAK}\n第二条内容\n"
                         "不要输出示例占位文字。单个意思用一条，颜文字跟随前句。代码、表格和连贯长文保持完整。")
        if self.caption:
            lines.append(f"可在最终回复末尾另起一行写 {CAPTION} 后接给小猪的锁屏短句，最多 36 字。"
                         "要自然，避免具体隐私、健康、地点、人名、链接与敏感信息。如有记忆候选，通知行放在候选前。")
        return "".join("\n" + line for line in lines)

    def parse(self, text):
        if not (self.multi or self.caption):
            return text, [], ""
        cap = self.cap
        chunks = [[]]
        has_content = False
        caption = ""
        fence = None
        for line in text.splitlines(keepends=True):
            clean = line.strip()
            if fence is not None:
                if clean.startswith(fence) and not clean.strip(fence[0]):
                    fence = None
            elif match := re.match(r"^(\x60{3,}|~{3,})", clean):
                fence = match[1]
            elif clean.startswith(CAPTION):
                if self.caption:
                    caption = clean[len(CAPTION):].strip()
                continue
            elif clean == BREAK:
                if has_content:
                    has_content = False
                    if len(chunks) < cap:
                        chunks.append([])
                    else:
                        chunks[-1].append("\n")
                continue
            has_content |= bool(clean)
            chunks[-1].append(line)
        blocks = [part for chunk in chunks if (part := "".join(chunk).strip())]
        if not blocks:
            raise ValueError("模型没有返回可显示的正文")
        # Accept separate chat paragraphs when the model omitted the marker,
        # and split overly dense single paragraphs on sentence boundaries.
        if self.multi and len(blocks) == 1 and len(blocks[0]) <= 1600:
            parts = [p.strip() for p in re.split(r"[ \t]*\r?\n[ \t]*\r?\n(?:[ \t]*\r?\n)*| {2,}\r?\n", blocks[0]) if p.strip()]
            structured = lambda p: bool(re.search(r"[\n\r|<>#]|`{3,}|~{3,}|https?://|^\s*(?:[-*+>]|\d+[.)、])", p))
            if 1 < len(parts) <= cap + 2 and all(
                2 <= len(part) <= 360 and re.search(r"[a-zA-Z0-9一-鿿]", part) and not structured(part)
                for part in parts
            ):
                blocks = parts
                if len(blocks) > cap:
                    blocks[cap - 1:] = ["\n\n".join(blocks[cap - 1:])]
            elif len(parts) == 1:
                blocks = _split_long_paragraph(blocks[0], cap)
        offsets = []
        body = blocks[0]
        for block in blocks[1:]:
            offsets.append(len(body.encode("utf-16-le")) // 2)
            body += "\n\n" + block
        if len(caption) > 36 or re.search(r"https?://|www\.|MEMORY_CANDIDATE|SEARCH_HISTORY|PUSH_TEXT|\[\[|[\x00-\x1f]", caption, re.I):
            caption = ""
        return body, offsets, caption


def reply_style():
    with database() as db:
        row = db.execute("SELECT value FROM runtime_preferences WHERE key='bubbles'").fetchone()
        caption = db.execute("SELECT 1 FROM push_subscriptions WHERE style='casper' LIMIT 1").fetchone()
    return ReplyStyle(int(row[0]) if row else 1, bool(caption))


def bubbles(message):
    # The PWA's break offsets count UTF-16 code units, including emoji pairs.
    body = message["content"].encode("utf-16-le")
    start = 0
    for end in message["breaks"]:
        yield body[start : end * 2].decode("utf-16-le")
        start = (end + 2) * 2
    yield body[start:].decode("utf-16-le")
