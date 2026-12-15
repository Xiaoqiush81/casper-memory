"""One model turn, optional display boundaries and an ephemeral push caption."""
import re
from dataclasses import dataclass

from ..db import database

BREAK = "[[BUBBLE]]"
CAPTION = "PUSH_TEXT:"


@dataclass(frozen=True)
class ReplyStyle:
    bubbles: int = 1
    caption: bool = False

    def instructions(self):
        lines = []
        if self.bubbles > 1:
            lines.append(f"小家聊天已开启自然分条。日常聊天里，先回应、再接话或追问等独立语意优先分成不同气泡，最多 {self.bubbles} 条。"
                         f"两条之间必须单独一行写 {BREAK}，例如：\n第一条内容\n{BREAK}\n第二条内容\n"
                         "不要输出示例占位文字。单个意思用一条，颜文字跟随前句。代码、表格和连贯长文保持完整。")
        if self.caption:
            lines.append(f"可在最终回复末尾另起一行写 {CAPTION} 后接给小猪的锁屏短句，最多 36 字。"
                         "要自然，避免具体隐私、健康、地点、人名、链接与敏感信息。如有记忆候选，通知行放在候选前。")
        return "".join("\n" + line for line in lines)

    def parse(self, text):
        if not (self.bubbles > 1 or self.caption):
            return text, [], ""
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
                    if len(chunks) < self.bubbles:
                        chunks.append([])
                    else:
                        chunks[-1].append("\n")
                continue
            has_content |= bool(clean)
            chunks[-1].append(line)
        blocks = [part for chunk in chunks if (part := "".join(chunk).strip())]
        if not blocks:
            raise ValueError("模型没有返回可显示的正文")
        # Accept short, separate chat paragraphs when the model omitted the marker.
        # Never cut on punctuation or reinterpret structured text as chat.
        if self.bubbles > 1 and len(blocks) == 1 and len(blocks[0]) <= 240:
            parts = re.split(r"\r?\n[ \t]*\r?\n", blocks[0])
            if 1 < len(parts) <= 4 and all(
                2 <= len(part) <= 80 and re.search(r"[a-zA-Z0-9一-鿿]", part)
                and not re.search(r"[\n\r`~|<>#]|https?://|^\s*(?:[-*+>]|\d+[.)、])", part)
                for part in parts
            ):
                blocks = parts
                if len(blocks) > self.bubbles:
                    blocks[self.bubbles - 1:] = ["\n\n".join(blocks[self.bubbles - 1:])]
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


# QQ displays literal text. Keep code, URLs and emoticons intact.
_QQ_MARKUP = re.compile(
    r"^(?P<fence>`{3,}|~{3,})[^\n]*\n(?P<body>[\s\S]*?)^(?P=fence)[ \t]*$"
    r"|`(?P<inline>[^`\n]+)`"
    r"|\[(?P<title>[^\]\n]+)\]\((?P<url>https?://[^\s)]+)\)"
    r"|https?://[^\s]+"
    r"|(?<!\w)__(?P<emphasis>[^\s_\n]+(?: [^_\n]+)?)__(?!\w)"
    r"|\*\*(?=\S)(?P<strong>[^*\n]+?)(?<!\s)\*\*"
    r"|^(?P<heading>#{1,6})[ \t]+(?=\S)",
    re.MULTILINE,
)


def qq_text(text):
    def plain(m):
        if m["fence"]:
            return m["body"].removesuffix("\n")
        if m["url"]:
            return m["title"] + " " + m["url"]
        if m["heading"]:
            return ""
        if m["emphasis"] and m["emphasis"].isascii() and m["emphasis"].isidentifier():
            return m[0]
        return m["inline"] or m["strong"] or m["emphasis"] or m[0]

    return _QQ_MARKUP.sub(plain, text) or text


def bubbles(message):
    # The PWA's break offsets count UTF-16 code units, including emoji pairs.
    body = message["content"].encode("utf-16-le")
    start = 0
    for end in message["breaks"]:
        yield body[start : end * 2].decode("utf-16-le")
        start = (end + 2) * 2
    yield body[start:].decode("utf-16-le")
