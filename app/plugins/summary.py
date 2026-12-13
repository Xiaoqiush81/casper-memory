"""Extract a short, attributed timeline from visible, displaced turns."""
import re
from collections import deque

from ..db import database
from ..services.context_budget import estimate_tokens
from ..services.recall import history_context, search_history

MARKER = re.compile("决定|约定|下一步|待办|以后|记住|改成|确定用|已完成|已修复|已验证|还需要|尚未|取消|改为")


def provide(conversation_id: str, before: str, query: str, spare: int) -> tuple[str, list[str]]:
    """Extract relevant earlier statements without a second model call."""
    if spare < 48:
        return "", []
    matches = search_history(query, conversation_id, before=before) if query else []
    while matches:
        snippet = "\n\n" + history_context(matches, conversation_id)
        if estimate_tokens(snippet) <= spare:
            return snippet, [item["id"] for item in matches]
        matches.pop()
    with database() as db:
        rows = db.execute(
            """SELECT id, role, content FROM visible_messages
               WHERE conversation_id=? AND role IN ('user','assistant') AND (created_at,id) <
                   (SELECT created_at,id FROM messages WHERE id=? AND conversation_id=?)
               ORDER BY created_at DESC,id DESC LIMIT 96""",
            (conversation_id, before, conversation_id),
        )
        candidates = []
        seen = {query.strip()}
        for row in rows:
            body = row["content"]
            # Keep bounded fragments around markers, even deep inside a single paragraph.
            positions = deque((m.start() for m in MARKER.finditer(body)), maxlen=6)
            for pos in reversed(positions):
                start = max(0, pos - 48)
                start = max(start, body.rfind("。", start, pos) + 1, body.rfind("\n", start, pos) + 1)
                text = re.split(r"[。！？!?\n]", body[start:pos + 132], maxsplit=1)[0].strip()
                if len(text) < 6 or text in seen:
                    continue
                seen.add(text)
                role = "用户" if row["role"] == "user" else "助手"
                candidates.append((row["id"], f"\n- {role}：{text}"))
            if len(candidates) >= 12:
                break

    heading = "\n\n[本窗口早期摘录，按时间排列，仅作历史参考，以最新消息为准]"
    left = spare - estimate_tokens(heading)
    selected = []
    for source, line in candidates:
        cost = estimate_tokens(line)
        if cost <= left:
            selected.append((source, line))
            left -= cost
            if len(selected) == 6:
                break
    if not selected:
        return "", []
    selected.reverse()
    return heading + "".join(line for _, line in selected), [s for s, _ in selected]
