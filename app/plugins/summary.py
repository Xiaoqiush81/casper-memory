"""Extract a short, attributed timeline from visible, displaced turns."""
import re
from collections import deque
from functools import lru_cache

from ..db import database
from ..services.context_budget import ContextPart, estimate_tokens
from ..services.recall import history_context, search_history

MARKER = re.compile("最终确定|最终用|改用|决定|约定|下一步|待办|以后|记住|改成|确定用|已完成|已修复|已验证|还需要|尚未|取消|改为")


def _fragments(body):
    positions = deque((m.start() for m in MARKER.finditer(body)), maxlen=6)
    for pos in reversed(positions):
        start = max(0, pos - 48)
        start = max(start, body.rfind("。", start, pos) + 1, body.rfind("\n", start, pos) + 1)
        yield re.split(r"(?<=[。！？!?\n])", body[start:pos + 132], maxsplit=1)[0].strip().rstrip("。")


@lru_cache(maxsize=512)
def _cached_fragments(body):
    # Cache extraction only. Each turn rechecks visibility and resolves revisions anew.
    return tuple(_fragments(body))


def provide(conversation_id: str, before: str, query: str, spare: int, *, displaced=0, current=None) -> ContextPart | None:
    """Extract relevant earlier statements without a second model call."""
    spare = min(spare, 384 + min(384, displaced // 16))
    if spare < 48:
        return None
    matches = search_history(query, conversation_id, before=before, automatic=True) if query else []
    while matches:
        snippet = history_context(matches, conversation_id)
        if estimate_tokens(snippet) <= spare:
            return ContextPart("早期原话", snippet, [item["id"] for item in matches])
        matches.pop()
    # A timeline is useful for resuming displaced work, not for filling unused space.
    if query or (current and not current.get("resume_timeline")):
        return None
    return _timeline(conversation_id, before, spare)


def _timeline(conversation_id, before, spare):
    with database() as db:
        rows = db.execute(
            """SELECT id, role, content FROM visible_messages
               WHERE conversation_id=? AND role IN ('user','assistant')
                   AND (role='user' OR json_extract(CASE WHEN json_valid(metadata_json) THEN metadata_json END,
                                                    '$.operation_result') IS NULL)
                   AND (created_at,id) <
                   (SELECT created_at,id FROM messages WHERE id=? AND conversation_id=?)
               ORDER BY created_at DESC,id DESC LIMIT 384""",
            (conversation_id, before, conversation_id),
        )
        candidates = []
        seen = set()
        replaced = set()
        scanned = 0
        for row in rows:
            body = row["content"]
            scanned += len(body)
            if scanned > 1_000_000 and scanned > len(body):
                break
            fragments = _cached_fragments(body) if len(body) <= 4096 else _fragments(body)
            for text in fragments:
                if len(text) < 6 or text in seen:
                    continue
                # Collapse only explicit user revisions of the same named subject.
                if row["role"] == "user":
                    change = re.fullmatch(r"([\w· ]{2,24}?)(最终确定|最终用|改用|改成|改为|决定用|确定用)([^，,]+)", text)
                    if change and not text.endswith(("吗", "吧", "呢", "？", "?")):
                        subject = change[1].strip()
                        if subject in replaced:
                            continue
                        if change[2].startswith(("改", "最终")):
                            replaced.add(subject)
                seen.add(text)
                role = "用户" if row["role"] == "user" else "助手"
                candidates.append((row["id"], f"\n- {role}：{text}"))
            if len(candidates) >= 12:
                break

    heading = "[本窗口进展摘要，按时间排列；区分旧计划和最新决定，助手说法不代表用户确认]"
    left = spare - estimate_tokens(heading)
    selected = []
    for index, (_, line) in enumerate(candidates):
        cost = estimate_tokens(line)
        if cost <= left:
            selected.append(index)
            left -= cost
            if len(selected) == 6:
                break
    if not selected:
        return None
    selected.sort(reverse=True)
    return ContextPart("进展摘要", heading + "".join(candidates[i][1] for i in selected),
                       [candidates[i][0] for i in selected])
