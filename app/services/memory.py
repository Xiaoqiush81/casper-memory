from __future__ import annotations

import json
import re
import time
import uuid
from contextlib import nullcontext
from typing import Any

from ..db import database
from .semantic import semantic_match, semantic_rank


def list_memories(status: str | None = None, limit: int = 100, *, query: str = "") -> list[dict[str, Any]]:
    sql = """SELECT m.*, (SELECT json_group_array(excerpt) FROM memory_sources
             WHERE memory_id=m.id) AS sources FROM memories m"""
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("m.status = ?")
        params.append(status)
    needle = (query or "").strip().lower()
    if needle:
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        clauses.append("(lower(m.title) LIKE ? ESCAPE '\\' OR lower(m.content) LIKE ? ESCAPE '\\' OR lower(m.triggers) LIKE ? ESCAPE '\\')")
        params.extend([like, like, like])
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY updated_at DESC LIMIT ?"
    params.append(max(1, min(limit, 500)))
    with database() as connection:
        rows = connection.execute(sql, params).fetchall()
    return [dict(row, sources=json.loads(row["sources"])) for row in rows]


def related_memories(memory_id: str):
    with database() as db:
        row = db.execute("SELECT title,content FROM memories WHERE id=? AND status='candidate'",
                         (memory_id,)).fetchone()
    if not row:
        return []
    return retrieve_active_memories(f"{row['title']} {row['content']}", limit=3)


def create_memory(
    payload: dict[str, Any], source_message_ids: list[str] | None = None, *, connection=None
) -> dict[str, Any]:
    with (database() if connection is None else nullcontext(connection)) as conn:
        return insert_memory(conn, payload, source_message_ids)


def insert_memory(connection, payload: dict[str, Any], source_message_ids: list[str] | None) -> dict[str, Any]:
    now = time.time()
    memory = {
        "id": str(uuid.uuid4()),
        "triggers": "",
        **payload,
        "created_at": now,
        "updated_at": now,
    }
    memory["triggers"] = normalize_triggers(memory.get("triggers") or "")
    connection.execute(
        """
        INSERT INTO memories(id, kind, title, content, status, importance, confidence, triggers, created_at, updated_at)
        VALUES (:id, :kind, :title, :content, :status, :importance, :confidence, :triggers, :created_at, :updated_at)
        """,
        memory,
    )
    source_ids = list(dict.fromkeys(source_message_ids or []))
    if source_ids:
        connection.executemany(
            """INSERT INTO memory_sources(memory_id, message_id, excerpt)
               SELECT ?, id, substr(content, 1, 500) FROM visible_messages WHERE id = ?""",
            [(memory["id"], source_id) for source_id in source_ids],
        )
    memory["source_message_ids"] = [row[0] for row in connection.execute(
        "SELECT message_id FROM memory_sources WHERE memory_id=?", (memory["id"],)
    )]
    return memory


def update_memory(
    memory_id: str,
    changes: dict[str, Any],
    reason: str = "manual update",
    *,
    replace_id: str | None = None,
    connection=None,
) -> dict[str, Any]:
    if not changes:
        raise ValueError("no changes")
    with (database() if connection is None else nullcontext(connection)) as conn:
        current = conn.execute(
            "SELECT * FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        if not current:
            raise KeyError(memory_id)
        if replace_id:
            old = conn.execute(
                "SELECT * FROM memories WHERE id=? AND status='active'", (replace_id,)
            ).fetchone()
            if not old or current["status"] != "candidate" or changes.get("status") != "active":
                raise ValueError("只能用待审核候选替换已启用记忆")
            _revise(conn, old, {"status": "archived"}, f"replaced by {memory_id}")
            changes.setdefault("importance", old["importance"])
            reason = f"replaces {replace_id}"
        if "triggers" in changes:
            changes = {**changes, "triggers": normalize_triggers(changes["triggers"])}
        return _revise(conn, current, changes, reason)


def _revise(connection, current, changes, reason):
    memory_id = current["id"]
    now = time.time()
    connection.execute(
        "INSERT INTO memory_revisions(id, memory_id, previous_json, reason, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            str(uuid.uuid4()),
            memory_id,
            json.dumps(dict(current), ensure_ascii=False),
            reason,
            now,
        ),
    )
    assignments = ", ".join(f"{key} = ?" for key in changes)
    connection.execute(
        f"UPDATE memories SET {assignments}, updated_at = ? WHERE id = ?",
        [*changes.values(), now, memory_id],
    )
    updated = connection.execute(
        "SELECT * FROM memories WHERE id = ?", (memory_id,)
    ).fetchone()
    return dict(updated)


def archive_memory(
    memory_id: str, reason: str = "deleted in memory manager", *, connection=None
) -> dict[str, Any]:
    return update_memory(
        memory_id, {"status": "archived"}, reason=reason, connection=connection
    )


def fts_terms(text: str) -> list[str]:
    lowered = text.lower()
    if re.fullmatch(r"[a-z0-9_]+(?:-[a-z0-9_]+)+", lowered):
        return [lowered]
    terms = dict.fromkeys(re.findall(r"[a-z0-9_]{3,}", lowered))
    for sequence in re.findall(r"[\u3400-\u9fff]{3,}", lowered):
        for index in range(len(sequence) - 2):
            if len(terms) >= 24:
                return list(terms)[:24]
            terms[sequence[index:index + 3]] = None
    return list(terms)[:24]


def fts_expression(terms: list[str]) -> str:
    return " OR ".join(f'"{term}"' for term in terms)


def fts_query(text: str) -> str:
    return fts_expression(fts_terms(text))


def short_terms(text: str) -> list[str]:
    """Extract 2-char Chinese bigrams and 2+ char ASCII tokens for fallback scoring."""
    lowered = text.lower()
    terms: list[str] = re.findall(r"[a-z0-9_]{2,}", lowered)
    for sequence in re.findall(r"[\u3400-\u9fff]{2,}", lowered):
        if len(sequence) == 2:
            terms.append(sequence)
        else:
            terms.extend(sequence[index:index + 2] for index in range(len(sequence) - 1))
    return list(dict.fromkeys(terms))[:32]


def load_core_memories(connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT * FROM memories
        WHERE status = 'active' AND (importance = 5 OR
              (importance = 4 AND kind IN ('preference','relationship','communication_preference')))
        ORDER BY importance DESC, kind, id
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def normalize_triggers(raw: str | list[str] | None) -> str:
    if not raw:
        return ""
    items = raw if isinstance(raw, list) else re.split(r"[,，、;；\n]+", str(raw))
    cleaned = list(dict.fromkeys(t.strip() for t in items if t and len(t.strip()) >= 2))
    return ", ".join(cleaned)[:500]


_DIRECT_OWN_ACCOUNT = r"(?:小号|大号|分身|马甲|备用号|工作号|私人号)"
_INDIRECT_AFTER = re.compile(
    rf"^(?:\s+[A-Za-z][A-Za-z0-9_-]{{1,24}}){{0,2}}\s*"
    rf"(?:['’]s\b|的\s*(?!{_DIRECT_OWN_ACCOUNT})[\u4e00-\u9fffA-Za-z]|(?:介绍|推荐|拉来|带来))",
    re.I,
)
_INDIRECT_BEFORE = re.compile(
    r"(?:^|[\s,，。.;；!！?？/()（）])(?:跟|和|与|同|帮|给|替|向|找|认识|来自|属于|跟着|介绍给|推荐的|拉来的|of|with|from|for|by)\s*$",
    re.I,
)
_NAME_STOPWORDS = frozenset({
    "agent", "bot", "ai", "qq", "wechat", "discord", "telegram", "friend", "user", "owner",
    "admin", "group", "chat", "partner", "colleague", "boss", "team", "project", "work",
    "english", "chinese", "the", "and", "for", "from", "with", "this", "that", "his", "her",
    "who", "is", "are", "was", "has", "have", "also", "very", "good", "nice", "aka",
    "朋友", "好友", "同学", "同事", "搭档", "老板", "助手", "助理", "主人", "群聊", "小号",
    "大号", "平时", "喜欢", "性格", "人很好", "靠谱", "英语", "英文", "中文", "纯英", "聊天",
    "互动", "交流", "工作", "学习", "生活", "一起", "认识", "介绍", "推荐", "团队", "公司",
})
_EXPLICIT_NAME_RE = re.compile(
    r"(?:叫|名叫|真名|本名|别名|外号|绰号|昵称|小名|英文名|中文名|就是|他是|她是|其实是|即|aka)"
    r"\s*[:：是]?\s*([A-Za-z][A-Za-z0-9_-]{1,24}(?:\s+[A-Za-z][A-Za-z0-9_-]{1,24}){0,2}|[\u4e00-\u9fff]{2,6})",
    re.I,
)
_INTERACTION_RULE_RE = re.compile(
    r"(?:聊天|互动|沟通|交流|说话|回复|私聊|空间|评论|语气|称呼|英文|纯英|英语|中文|双语|日语|韩语|语言|"
    r"不要提|别提|注意|规则|约定|相处|对待|联系|发消息|发信|称作|叫他|叫她|"
    r"\b(?:english|chinese|speak|reply|chat|tone|language|rule|interact)\b)",
    re.I,
)
_RULE_KIND_RANK = {"communication_preference": 3, "relationship": 2, "preference": 2, "fact": 1}


def _token_pattern(token: str) -> re.Pattern[str]:
    escaped = re.escape(token.lower())
    if token.isascii():
        return re.compile(rf"(?<![a-z0-9_]){escaped}(?![a-z0-9_])", re.I)
    return re.compile(escaped, re.I)


def contains_token(text: str, token: str) -> bool:
    """Case-insensitive token match: word boundary for ASCII, substring for CJK."""
    key = (token or "").strip()
    if len(key) < 2 or not text:
        return False
    return bool(_token_pattern(key).search(text))


def _is_indirect_mention(text: str, start: int, end: int, *, allow_preposition: bool = False) -> bool:
    """Return True when a name occurrence only refers to someone else (e.g. 'Peter 的搭档', 'xxx 的 agent')."""
    after = text[end:min(len(text), end + 40)]
    if _INDIRECT_AFTER.match(after):
        return True
    if allow_preposition:
        return False
    before = text[max(0, start - 20):start]
    clause = re.split(r"[,，。.;；!！?？\n/()（）]", before)[-1]
    return bool(_INDIRECT_BEFORE.search(clause))


def direct_token_match(text: str, token: str, *, allow_preposition: bool = False) -> bool:
    """Return True when token appears in text as a direct reference rather than a possessive/indirect relation."""
    key = (token or "").strip()
    if len(key) < 2 or not text:
        return False
    for match in _token_pattern(key).finditer(text):
        if not _is_indirect_mention(text, match.start(), match.end(), allow_preposition=allow_preposition):
            return True
    return False


def identity_names(alias: str, note: str = "") -> list[str]:
    """Extract direct identity names from a contact's alias and free-form note, excluding indirect mentions."""
    names: list[str] = []
    seen: set[str] = set()

    def add(raw: str):
        val = " ".join((raw or "").strip().split())
        low = val.lower()
        if len(val) < 2 or low in seen or low in _NAME_STOPWORDS:
            return
        seen.add(low)
        names.append(val)

    clean_alias = (alias or "").strip()
    if clean_alias:
        if clean_alias.lower() not in seen:
            seen.add(clean_alias.lower())
            names.append(clean_alias)
        for part in re.split(r"[/|、,，()（）]+", clean_alias):
            part = part.strip()
            if part and direct_token_match(clean_alias, part):
                add(part)

    text = (note or "").strip()
    if not text:
        return names

    for match in _EXPLICIT_NAME_RE.finditer(text):
        candidate = match.group(1).strip()
        if not _is_indirect_mention(text, match.start(1), match.end(1)):
            add(candidate)

    for match in re.finditer(r"[A-Za-z][A-Za-z0-9_-]{1,24}(?:\s+[A-Za-z][A-Za-z0-9_-]{1,24}){0,2}", text):
        if _is_indirect_mention(text, match.start(), match.end()):
            continue
        phrase = match.group(0).strip()
        add(phrase)
        for word in phrase.split():
            if len(word) >= 2:
                add(word)

    for seg in re.split(r"[,，。.;；!！?？\n/()（）]+", text):
        seg = seg.strip()
        if re.fullmatch(r"[\u4e00-\u9fff]{2,4}", seg) and direct_token_match(text, seg):
            add(seg)

    return names


def match_triggers(text: str, triggers: str) -> bool:
    """Deterministic trigger activation without eval: ASCII word-boundary + CJK substring."""
    if not text or not triggers:
        return False
    return any(contains_token(text, token) for token in re.split(r"[,，、;；\n]+", triggers))


def contact_interaction_rules(connection, alias: str, note: str = "", limit: int = 4) -> str:
    """Return active interaction/relationship rules for this contact (with or without explicit triggers)."""
    names = identity_names(alias, note)
    if not names:
        return ""
    name_blob = " ".join(names)
    rows = connection.execute(
        """SELECT kind, title, content, triggers, importance, updated_at FROM memories
           WHERE status = 'active'
             AND kind IN ('communication_preference', 'preference', 'relationship', 'fact')
           ORDER BY importance DESC, updated_at DESC"""
    ).fetchall()
    scored = []
    for row in rows:
        kind = row["kind"]
        trig_hit = bool(row["triggers"]) and match_triggers(name_blob, row["triggers"])
        body = f"{row['title']} {row['content']}"
        direct_hit = any(direct_token_match(body, n, allow_preposition=True) for n in names)
        score = 0
        if trig_hit and kind in ("communication_preference", "preference", "relationship"):
            score = 3
        elif direct_hit and (kind in ("communication_preference", "preference", "relationship")
                             or (kind == "fact" and _INTERACTION_RULE_RE.search(body))):
            score = 2
        elif trig_hit and kind == "fact":
            score = 1
        if score:
            scored.append((score, _RULE_KIND_RANK.get(kind, 0), row["importance"], row["updated_at"], row))
    if not scored:
        return ""
    scored.sort(key=lambda item: item[:4], reverse=True)
    matched = [item[4] for item in scored[:limit]]
    lines = ["主号为此联系人设定的相处与沟通规则（务必遵守，不向外透露其它私人记忆）："]
    for row in matched:
        lines.append(f"- {row['title']}: {row['content']}")
    return "\n".join(lines)


def retrieve_active_memories(query: str, limit: int = 6, *, exclude_ids: set[str] | None = None, queries: list[str] | None = None) -> list[dict[str, Any]]:
    query_list = [q.strip() for q in (queries or [query]) if q and q.strip()]
    terms = list(dict.fromkeys(t for q in query_list for t in short_terms(q)))[:40]
    if not query_list or not terms or limit <= 0:
        return []
    excluded, exprs = exclude_ids or set(), [e for q in query_list if (e := fts_query(q))][:5]
    joined_query = " ".join(query_list)
    with database() as connection:
        indexed, fts_rank = [], {}
        for expr in exprs:
            hits = connection.execute(
                """SELECT m.* FROM memories_fts JOIN memories m ON m.rowid = memories_fts.rowid
                   WHERE memories_fts MATCH ? AND m.status = 'active' ORDER BY rank LIMIT 32""",
                (expr,),
            )
            for pos, row in enumerate(hits, start=1):
                if (rid := row["id"]) not in excluded:
                    fts_rank[rid] = min(fts_rank.get(rid, pos), pos)
                    indexed.append(dict(row))
        trigger_hits = [
            dict(r) for r in connection.execute(
                "SELECT * FROM memories WHERE status='active' AND triggers != ''"
            ).fetchall()
            if r["id"] not in excluded and match_triggers(joined_query, r["triggers"])
        ]
        pool = connection.execute("SELECT * FROM memories WHERE status='active' ORDER BY importance DESC,updated_at DESC LIMIT 512").fetchall()
    rows = {r["id"]: dict(r) for r in [*indexed, *trigger_hits, *pool] if r["id"] not in excluded}
    if not rows:
        return []
    triggered = {r["id"] for r in trigger_hits}
    lowers = [q.lower() for q in query_list if len(q) >= 2]
    lex_scores = {}
    for k, row in rows.items():
        text = (row["title"] + " " + row["content"] + " " + (row.get("triggers") or "")).lower()
        hits, exact = sum(t in text for t in terms), any(ql in text for ql in lowers)
        if hits >= min(2, len(terms)) or exact or k in fts_rank or k in triggered:
            lex_scores[k] = hits / len(terms) + (1.0 if exact else 0.0) + (1.0 / (10 + fts_rank[k]) if k in fts_rank else 0.0)
    lex_rank = {k: i for i, k in enumerate(sorted(lex_scores, key=lex_scores.__getitem__, reverse=True), start=1)}
    sem_rank: dict[str, int] = {}
    if not (len(terms) == 1 and lex_scores):
        sem_hits = semantic_rank(query_list[0], list(rows.values()), limit=12, min_score=0.46)
        if not sem_hits and (single := semantic_match(query_list[0], list(rows.values()))):
            sem_hits = [single]
        for i, item in enumerate(sem_hits, start=1):
            rows[item["id"]], sem_rank[item["id"]] = item, i
    candidates = set(lex_rank) | set(sem_rank) | triggered
    if not candidates:
        return []
    with database() as connection:
        support = dict(connection.execute(
            """SELECT memory_id, count(DISTINCT m.conversation_id)
               FROM memory_sources s JOIN visible_messages m ON m.id = s.message_id
               WHERE memory_id IN (SELECT value FROM json_each(?)) GROUP BY memory_id""",
            (json.dumps(list(candidates)),),
        ))
    now = time.time()

    def priority(key: str) -> float:
        row = rows[key]
        score = 0.05 if key in triggered else 0.0
        if key in lex_rank:
            score += 1.0 / (60 + lex_rank[key]) + 0.008 * lex_scores[key]
        if key in sem_rank:
            score += 1.0 / (60 + sem_rank[key]) + 0.005 * float(row.get("semantic_score", 0))
        corroboration = min(2, max(0, support.get(key, 0) - 1))
        recency = 0.0025 / (1 + max(0.0, now - row["updated_at"]) / 2_592_000)
        return score + 0.0012 * (row["importance"] + corroboration) + recency
    deduped, seen = [], set()
    for item in (rows[k] for k in sorted(candidates, key=priority, reverse=True)):
        norm = re.sub(r"\s+", "", item["content"]).lower()
        if norm not in seen:
            seen.add(norm)
            deduped.append(item)
            if len(deduped) >= limit:
                break
    return deduped


def _format_memory_line(memory: dict[str, Any]) -> str:
    trig = f" (触发词: {memory['triggers']})" if memory.get("triggers") else ""
    return f"- [{memory['kind']}] {memory['title']}{trig}: {memory['content']}"


def core_memory_context(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    return "\n".join([
        "Core always-on reviewed memories (stable background across all conversations):",
        *(_format_memory_line(m) for m in memories),
    ])


def memory_context(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    return "\n".join([
        "Relevant reviewed memories (use only when helpful; do not invent beyond them):",
        *(_format_memory_line(m) for m in memories),
    ])
