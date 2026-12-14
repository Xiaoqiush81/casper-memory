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
            lines.append(f"可以自然地分成 1 至 {self.bubbles} 条聊天气泡，气泡之间单独一行写 {BREAK}。"
                         "不必强行分条，代码、表格和连贯长文保持完整。")
        if self.caption:
            lines.append(f"可在最终回复末尾另起一行写 {CAPTION} 后接给小猪的锁屏短句，最多 36 字。"
                         "要自然，避免具体隐私、健康、地点、人名、链接与敏感信息。如有记忆候选，通知行放在候选前。")
        return "".join("\n" + line for line in lines)

    def parse(self, text):
        if not (self.bubbles > 1 or self.caption):
            return text, [], ""
        chunks = [[]]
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
                if len(chunks) < self.bubbles:
                    chunks.append([])
                else:
                    chunks[-1].append("\n")
                continue
            chunks[-1].append(line)
        blocks = ["".join(chunk).strip() for chunk in chunks if "".join(chunk).strip()]
        if not blocks:
            raise ValueError("模型没有返回可显示的正文")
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
