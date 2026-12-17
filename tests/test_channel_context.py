import json

import pytest

from app.services.channel_context import guest_prompt
from app.services.context_budget import InputTooLong, estimate_tokens


def test_huge_history_keeps_tail_and_current_without_overrun(monkeypatch):
    monkeypatch.setenv("CASPER_TEXT_TOKENS", "16384")
    turns = [
        {"role": "user", "content": f"成员{i} " + "大" * 10000 + f"末尾{i}"} for i in range(40)
    ]
    turns.append({"role": "user", "content": "最新问题"})
    prompt, stats = guest_prompt("测试", turns)
    data = json.loads(prompt.split("\n", 1)[1])
    assert data[-2:] == turns[-2:]
    assert data[0]["content"].startswith("成员38") and data[0]["content"].endswith("末尾38")
    assert "省略" in data[0]["content"]
    assert stats["estimated"] == estimate_tokens(prompt) <= 16384
    assert stats["omitted"] == 38 and stats["excerpt"]


def test_escaped_current_turn_is_never_truncated(monkeypatch):
    monkeypatch.setenv("CASPER_TEXT_TOKENS", "512")
    with pytest.raises(InputTooLong):
        guest_prompt("", [{"role": "user", "content": "\n" * 1500}])


def test_github_results_share_the_budget_with_chat(monkeypatch):
    monkeypatch.setenv("CASPER_TEXT_TOKENS", "300")
    turns = [{"role": "user", "content": "无关旧消息" * 100}, {"role": "user", "content": "请核对这个问题"}]
    prompt, stats = guest_prompt("协作", turns, ["旧查询", "最新查询" + "资料" * 10000])
    assert "请核对这个问题" in prompt and "最新查询" in prompt and "已节选" in prompt
    assert "旧查询" not in prompt and "无关旧消息" not in prompt
    assert stats["estimated"] == estimate_tokens(prompt) <= 300
