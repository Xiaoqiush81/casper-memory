"""Bound text sent to models, without changing the source history."""
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ContextPart:
    label: str
    text: str
    sources: list[str] = field(default_factory=list)

    def metadata(self):
        return {"label": self.label, "tokens": estimate_tokens(self.text), "sources": self.sources}


class ContextParts:
    """One budget and one source report for built-ins and plugins."""

    header = "[本轮参考资料]\n"
    boundary = "\n\n[当前用户消息，请只回应这一条]\n"

    def __init__(self, remaining):
        self.remaining = remaining - estimate_tokens(self.header + self.boundary)
        self.reports = []
        self.texts = []

    @property
    def available(self):
        return self.remaining - (1 if self.texts else 0)

    def add(self, part):
        report = part.metadata()
        if not part.text or report["tokens"] > self.available:
            return False
        self.remaining = self.available - report["tokens"]
        self.texts.append(part.text)
        self.reports.append(report)
        return True

    def fit(self, label, items, render, *, history_source=True):
        while items:
            sources = [m["id"] for m in items] if history_source else []
            if self.add(ContextPart(label, render(items), sources)):
                break
            items.pop()

    def render(self):
        return self.header + "\n\n".join(self.texts) + self.boundary if self.texts else ""


def estimate_tokens(text: str) -> int:
    """Offline approximation for mixed Chinese and ASCII, excluding image tokens."""
    ascii_chars = len(text.encode("ascii", "ignore"))
    return (ascii_chars + 3) // 4 + len(text) - ascii_chars


def text_budget():
    return int(os.getenv("CASPER_TEXT_TOKENS", "16384"))


class InputTooLong(ValueError):
    """Current input was stored but could not fit before inference."""


def reference_budget(history, system):
    """Keep the current question and up to 4k tokens of recent turns ahead of extras."""
    recent = sum(estimate_tokens(m["content"]) + 4 for m in history[:-1])
    fixed = estimate_tokens(system) + estimate_tokens(history[-1]["content"]) + 4
    budget = text_budget()
    if fixed > budget:
        raise InputTooLong(
            f"本轮消息和系统提示约需 {fixed} 个文本 token，超过预算 {budget}。"
            "原文已保留，尚未调用模型。请缩短本轮内容或调整文本预算。"
        )
    return max(0, budget - fixed - min(recent, 4096))


def bounded_history(history: list[dict], system: str = "", supplements: str = "", *, reserved_tokens: int = 0) -> tuple[list[dict], dict]:
    budget = int(os.getenv('CASPER_HISTORY_CHARS', '24000'))
    token_budget = text_budget()
    fixed = estimate_tokens(system) + estimate_tokens(supplements) + reserved_tokens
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


def fit_result(result, room):
    """Shorten tool evidence without implying the excerpt was the complete result."""
    if room < 64:
        raise ValueError("补查或复核空间不足，当前问题已保留。若已委派，请先检查任务结果，避免重复执行。")
    if estimate_tokens(result) > room:
        note = "\n[结果已节选，未展示的内容不能当作已核实]"
        limit = room - estimate_tokens(note) - 1
        lo, hi = 0, len(result)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if estimate_tokens(result[:mid]) <= limit:
                lo = mid
            else:
                hi = mid - 1
        result = result[:lo] + note
    return result


def followup_history(history, system, result, *, request=None, previous=()):
    """Reserve the current question and latest result before older evidence."""
    prefix = [{"role": "assistant", "content": request}] if request else []
    question = estimate_tokens(history[-1]["content"]) + 4 if history else 0
    room = text_budget() - estimate_tokens(system) - question - 4
    room -= sum(estimate_tokens(m["content"]) + 4 for m in prefix)
    result = fit_result(result, room)
    remaining = room - estimate_tokens(result)
    if sum(estimate_tokens(m["content"]) + 4 for m in previous) <= remaining:
        prefix = [*previous, *prefix]
    extra = [*prefix, {"role": "user", "content": result}]
    reserved = sum(estimate_tokens(m["content"]) + 4 for m in extra)
    retained, _ = bounded_history(history, system, reserved_tokens=reserved)
    return retained + extra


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
