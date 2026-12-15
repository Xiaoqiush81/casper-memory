"""Build bounded, isolated chat prompts without importing an owner or a transport."""

import json
import os

from .context_budget import InputTooLong, estimate_tokens, text_budget


def guest_prompt(context, turns):
    """Budget the serialized prompt, including escaping. Preserve the current turn verbatim."""
    remaining = text_budget() - estimate_tokens(context + "\n[]")
    chars = int(os.getenv("CASPER_HISTORY_CHARS", "24000"))
    selected = []
    excerpt = False

    def encode(turn):
        return json.dumps(turn, ensure_ascii=False, separators=(",", ":"))

    for turn in reversed(turns):
        raw = turn["content"]
        line = encode(turn)
        cost = estimate_tokens(line) + 1
        if cost > remaining or (selected and len(raw) > chars):
            if not selected:
                raise InputTooLong("当前消息超过本轮文本预算，请拆分后发送")
            # A single oversized prior message used to erase all continuity. Keep its
            # attribution and closing decision together, marked as an incomplete excerpt.
            size = min(chars, remaining, len(raw) - 1, 1200)
            while size >= 160:
                head = min(180, size // 3)
                content = raw[:head] + "\n[中间已省略，仅供参考]\n" + raw[-(size - head - 20) :]
                line = encode({**turn, "content": content})
                if estimate_tokens(line) + 1 <= remaining:
                    selected.append(line)
                    excerpt = True
                    break
                size //= 2
            break
        selected.append(line)
        remaining -= cost
        chars -= len(raw)
    prompt = context + "\n[" + ",".join(reversed(selected)) + "]"
    return prompt, {
        "estimated": estimate_tokens(prompt),
        "omitted": len(turns) - len(selected),
        "excerpt": excerpt,
    }
