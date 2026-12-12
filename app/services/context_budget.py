"""Bound text sent to models, without changing the source history."""
import os


def bounded_history(history: list[dict]) -> tuple[list[dict], dict]:
    budget = int(os.getenv('CASPER_HISTORY_CHARS', '24000'))
    total = sum(len(item['content']) for item in history)
    selected = []
    used = 0
    for item in reversed(history):
        size = len(item['content'])
        # Never silently cut the user's current question.
        if selected and used + size > budget:
            break
        selected.append(dict(item))
        used += size
    selected.reverse()
    return selected, {'history_chars_available': total, 'history_chars_sent': used,
                      'history_messages_omitted': len(history) - len(selected)}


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
