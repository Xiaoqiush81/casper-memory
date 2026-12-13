"""Bound text sent to models, without changing the source history."""
import os


def estimate_tokens(text: str) -> int:
    """Offline approximation for mixed Chinese and ASCII, excluding image tokens."""
    ascii_chars = len(text.encode("ascii", "ignore"))
    return (ascii_chars + 3) // 4 + len(text) - ascii_chars


def text_budget():
    return int(os.getenv("CASPER_TEXT_TOKENS", "16384"))


def reference_budget(history, system):
    """Keep the current question and up to 4k tokens of recent turns ahead of extras."""
    recent = sum(estimate_tokens(m["content"]) + 4 for m in history[:-1])
    fixed = estimate_tokens(system) + estimate_tokens(history[-1]["content"]) + 4
    return max(0, text_budget() - fixed - min(recent, 4096))


def bounded_history(history: list[dict], system: str = "", supplements: str = "") -> tuple[list[dict], dict]:
    budget = int(os.getenv('CASPER_HISTORY_CHARS', '24000'))
    token_budget = text_budget()
    fixed = estimate_tokens(system) + estimate_tokens(supplements)
    tokens = fixed
    total = sum(len(item['content']) for item in history)
    selected = []
    used = 0
    for item in reversed(history):
        size = len(item['content'])
        # Never silently cut the user's current question.
        cost = estimate_tokens(item["content"]) + 4
        if selected and (used + size > budget or tokens + cost > token_budget):
            break
        selected.append(dict(item))
        tokens += cost
        used += size
    selected.reverse()
    return selected, {
        "history_chars_available": total, "history_chars_sent": used,
        "history_messages_omitted": len(history) - len(selected),
        "text_token_budget": token_budget, "estimated_text_tokens": tokens,
        "system_tokens": estimate_tokens(system), "reference_tokens": estimate_tokens(supplements),
        "history_tokens": tokens - fixed,
    }


def _bounded_items(
    items: list[dict], *, budget: int, item_limit: int, suffix: str
) -> list[dict]:
    remaining = budget
    result = []
    for item in items:
        if remaining <= 0:
            break
        raw = item['content']
        content = raw[:min(item_limit, remaining)]
        remaining -= len(content)
        if len(content) < len(raw):
            content += suffix
        result.append({**item, 'content': content})
    return result


def bounded_core_memories(memories: list[dict]) -> list[dict]:
    budget = int(os.getenv('CASPER_CORE_MEMORY_CHARS', '1500'))
    return _bounded_items(memories, budget=budget, item_limit=600, suffix=' [核心记忆节选]')


def bounded_memories(memories: list[dict]) -> list[dict]:
    budget = int(os.getenv('CASPER_MEMORY_CHARS', '2500'))
    return _bounded_items(memories, budget=budget, item_limit=1500, suffix=' [记忆节选，原文保留在记忆库]')


def bounded_excerpts(excerpts: list[dict]) -> list[dict]:
    budget = int(os.getenv('CASPER_CROSS_WINDOW_CHARS', '1200'))
    return _bounded_items(excerpts, budget=budget, item_limit=400, suffix='…')
