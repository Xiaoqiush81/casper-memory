"""Comprehensive regression suite for P0-P2 backend memory enhancements."""
from __future__ import annotations

import asyncio
import io
import json
import time
from datetime import datetime

import pytest
from PIL import Image

from app.config import Settings
from app.db import database, initialize
from app.plugins import proactive
from app.services import billing, compaction, image_memory, memory, providers, recall, runtime
from app.services.activity import (
    Activity,
    list_activity_history,
    list_activity_notes,
    recover_stale_attempts,
    reflect_blocked,
    update_activity_note,
)
from app.services.attachments import save_attachment
from app.services.conversation_history import (
    append_user_message,
    change_message,
    create_conversation,
    save_reply,
)
from app.services.projects import create_project
from app.services.providers import ProviderReply


def _png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    monkeypatch.setenv("CASPER_SEMANTIC", "0")
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "summary,time,life")
    monkeypatch.setenv("CASPER_COMPACTION", "1")
    initialize(tmp_path / "casper.db")
    return tmp_path


# ---------------------------------------------------------------------------
# P0-1 · API Cache Optimization & Cost / Savings Diagnostics
# ---------------------------------------------------------------------------


def _make_settings(env, *, provider="openai-compatible", model="gpt-6-luna"):
    return Settings(
        data_dir=env,
        personality_path=env / "personality.json",
        app_token="",
        provider=provider,
        model=model,
        api_base="https://api.openai.com/v1",
        api_key="sk-test-dummy",
        currency="USD",
    )


def test_p0_cache_prefix_stability_checkpoint_invalidation_and_savings(env, monkeypatch):
    chat = create_conversation("缓存测试")["id"]
    settings = _make_settings(env, provider="openai-responses", model="gpt-6-luna")
    monkeypatch.setattr(runtime, "active_chat_settings", lambda: settings)
    captured_payloads = []

    async def fake_post(cfg, path, payload):
        captured_payloads.append((path, payload))
        return {
            "model": cfg.model,
            "output_text": f"收到第 {len(captured_payloads)} 轮",
            "usage": {
                "input_tokens": 1000,
                "output_tokens": 50,
                "input_tokens_details": {"cached_tokens": 800 if len(captured_payloads) > 1 else 0},
            },
        }

    monkeypatch.setattr(providers, "_post_json", fake_post)

    r1 = asyncio.run(runtime.run_turn(chat, "你好呀，今天聊聊天"))
    r2 = asyncio.run(runtime.run_turn(chat, "再问你一个小问题"))

    assert captured_payloads[0][0] == "/responses"
    assert captured_payloads[0][1]["prompt_cache_key"] == captured_payloads[1][1]["prompt_cache_key"]
    # System prefix must be byte-identical across turns.
    assert captured_payloads[0][1]["input"][0]["content"] == captured_payloads[1][1]["input"][0]["content"]
    assert r1.context_stats["cache"]["prefix_reused"] is False
    assert r2.context_stats["cache"]["prefix_reused"] is True
    assert r2.context_stats["cache"]["status"] == "prefix_matched"

    # Saved cost & hit rate accounting.
    assert r2.usage["cache_hit_rate"] == pytest.approx(0.8)
    assert r2.usage["saved_cost"] > 0
    summary = billing.billing_summary(group="model")
    assert summary["saved_cost_usd"] > 0
    assert summary["cache_hit_rate"] == pytest.approx(800 / 2000)
    assert summary["groups"][0]["saved_cost_usd"] > 0

    # Editing an earlier message must invalidate the saved checkpoint.
    change_message(chat, r1.user_message_id, "改过的第一句话")
    r3 = asyncio.run(runtime.run_turn(chat, "第三轮"))
    assert r3.context_stats["cache"]["prefix_reused"] is False


# ---------------------------------------------------------------------------
# P0-2 · Historical Image Indexing & Autonomous Re-Read ("那条裙子"验收)
# ---------------------------------------------------------------------------


def test_p0_historical_image_backfill_search_and_autonomous_reread(env, monkeypatch):
    # Conversation 1 (3 months ago): user uploads a red dress photo, hesitates, decides not to buy.
    old_chat = create_conversation("挑裙子")["id"]
    dress = save_attachment(io.BytesIO(_png_bytes((220, 40, 60))), "red_dress.png")
    three_months_ago = time.time() - 92 * 86400

    with database() as db:
        # Simulate a legacy historical message before message_images existed!
        db.execute(
            "INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)",
            (
                "msg-dress-1",
                old_chat,
                "user",
                "爸爸你看这条酒红色碎花裙子怎么样，腰线很好看但有点贵，纠结要不要买\n\n[附件：red_dress.png]",
                three_months_ago,
                json.dumps({"attachments": [dress]}, ensure_ascii=False),
            ),
        )
        db.execute(
            "INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)",
            (
                "msg-dress-2",
                old_chat,
                "assistant",
                "这条酒红色裙子很衬气色，要是预算紧可以先观望几天。",
                three_months_ago + 10,
                "{}",
            ),
        )
        db.execute(
            "INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)",
            (
                "msg-dress-3",
                old_chat,
                "user",
                "后来想想还是太贵了，最后没买，省下来吃顿好的！",
                three_months_ago + 60,
                "{}",
            ),
        )

    # Also test project isolation: an image in a history_only project must NOT leak across windows.
    secret_proj = create_project("私密项目", history_only=True)["id"]
    secret_chat = create_conversation("私密图", project_id=secret_proj)["id"]
    secret_img = save_attachment(io.BytesIO(_png_bytes((10, 10, 10))), "secret_dress.png")
    append_user_message(secret_chat, "这条裙子只在私密项目里看", [secret_img])

    # New conversation 3 months later.
    new_chat = create_conversation("三个月后")["id"]
    settings = _make_settings(env)
    monkeypatch.setattr(runtime, "active_chat_settings", lambda: settings)

    # Verify backfill + search respects isolation.
    items, handles = image_memory.search_images(new_chat, "三个月前那条裙子")
    assert len(items) == 1
    assert items[0]["name"] == "red_dress.png"
    assert items[0]["handle"] in handles

    # Simulate model autonomously calling SEARCH_IMAGES -> VIEW_IMAGE -> final answer.
    seen_vision_inputs = []
    step = {"n": 0}

    async def fake_generate(cfg, hist, sys_ctx):
        step["n"] += 1
        if step["n"] == 1:
            return ProviderReply("SEARCH_IMAGES: 裙子", cfg.provider, cfg.model, 100, 10)
        if step["n"] == 2:
            last = hist[-1]["content"]
            assert items[0]["handle"] in last
            return ProviderReply(f"VIEW_IMAGE: {items[0]['handle']}", cfg.provider, cfg.model, 120, 10)
        seen_vision_inputs.append(hist[-1].get("images", []))
        assert "没买" in hist[-1]["content"] or "纠结" in hist[-1]["content"]
        return ProviderReply("记得呀，是那条酒红色碎花裙子，你当时嫌有点贵纠结了半天，最后没买。", cfg.provider, cfg.model, 200, 40)

    monkeypatch.setattr("app.services.orchestration.generate_reply", fake_generate)
    res = asyncio.run(runtime.run_turn(new_chat, "还记得我当时给你看的那条裙子吗"))
    assert "酒红色" in res.message["content"]
    assert "没买" in res.message["content"]
    assert seen_vision_inputs and len(seen_vision_inputs[0]) == 1

    # Missing image query returns explicit honest not-found notice.
    none_items, _ = image_memory.search_images(new_chat, "恐龙化石照片")
    assert none_items == []
    assert "找不到" in image_memory.format_image_catalog(none_items)

    # Deleted message's image cannot be read anymore.
    change_message(old_chat, "msg-dress-1", None)
    after_del, _ = image_memory.search_images(new_chat, "裙子")
    assert after_del == []


# ---------------------------------------------------------------------------
# P1-1 · Incremental Long-Conversation Compaction & Auto-Invalidation
# ---------------------------------------------------------------------------


def test_p1_incremental_compaction_invalidation_and_fallback(env, monkeypatch):
    chat = create_conversation("超长对话")["id"]
    for i in range(14):
        append_user_message(chat, f"第 {i} 轮：我们约定周末去海边看日落，顺便聊聊那条裙子和开心的小玩笑。" * 6)
        save_reply(chat, f"好的第 {i} 轮，我记下周末看日落的约定啦，到时候带相机。" * 6, {}, [])

    settings = _make_settings(env)
    compact_calls = []

    async def fake_compact_reply(cfg, hist, sys_ctx):
        compact_calls.append(hist[-1]["content"])
        return ProviderReply("临时摘要：情绪愉快，约定周末海边看日落并带相机，聊了裙子和小玩笑。", cfg.provider, cfg.model, 500, 80)

    monkeypatch.setattr(providers, "generate_reply", fake_compact_reply)
    c1 = asyncio.run(compaction.maybe_compact(chat, settings, watermark=400, keep_recent=8))
    assert c1 is not None
    assert c1["summary_version"] == 1
    assert c1["covered_count"] == 20  # 28 total - 8 tail
    assert len(compact_calls) == 1

    # Calling again without enough new tokens must reuse existing compaction (0 extra calls).
    c1_reused = asyncio.run(compaction.maybe_compact(chat, settings, watermark=400, keep_recent=8))
    assert c1_reused["summary_version"] == 1
    assert len(compact_calls) == 1

    # Add more turns -> incremental v2 compaction incorporates prior summary.
    for i in range(14, 20):
        append_user_message(chat, f"新增第 {i} 轮：改主意了，周日改去爬山看星星，不去看海了。" * 6)
        save_reply(chat, f"收到第 {i} 轮，最新决定改为周日爬山看星星。" * 6, {}, [])
    c2 = asyncio.run(compaction.maybe_compact(chat, settings, watermark=400, keep_recent=8))
    assert c2["summary_version"] == 2
    assert c2["covered_count"] == 32
    assert "此前已压缩的更早对话摘要" in compact_calls[-1]

    # Must NEVER touch reviewed long-term memories.
    assert memory.list_memories() == []

    # Editing an earlier covered message invalidates compaction.
    with database() as db:
        first_id = db.execute("SELECT id FROM messages WHERE conversation_id=? ORDER BY created_at ASC LIMIT 1", (chat,)).fetchone()[0]
    change_message(chat, first_id, "编辑后的早期消息")
    with database() as db:
        assert compaction.active_compaction_summary(db, chat) is None

    # Compaction failure must fall back gracefully without raising.
    async def failing_reply(*args, **kwargs):
        raise RuntimeError("upstream timeout")

    monkeypatch.setattr(providers, "generate_reply", failing_reply)
    assert asyncio.run(compaction.maybe_compact(chat, settings, watermark=400, keep_recent=8)) is None


# ---------------------------------------------------------------------------
# P1-2 · Hybrid Memory Recall & P2-1 Continuity
# ---------------------------------------------------------------------------


def test_p1_p2_hybrid_recall_vague_references_and_latest_correction(env):
    # Query variant extraction & vague pronoun resolution.
    assert "裙子" in recall.topic_query("还记得我当时给你看的那条裙子吗")
    hist = [{"role": "user", "content": "周末想去看那条碎花裙子"}, {"role": "assistant", "content": "好呀"}]
    assert "裙子" in recall.topic_query("后来买了吗", hist)
    variants = recall.query_variants("还记得上次纠结的那条碎花裙子吗")
    assert any("碎花裙子" in v or "裙子" in v for v in variants)
    multi = recall.query_variants("还记得我当时给你看的那条裙子吗？能帮我看看当时照片里裙子是什么颜色吗？")
    assert "裙子" in multi

    # Space-separated two-word Chinese query + multi-turn follow-up expansion + negative image filter.
    old_chat = create_conversation("三个月前挑裙子")["id"]
    dress = save_attachment(io.BytesIO(_png_bytes((190, 20, 40))), "dress_check.png")
    old_ts = time.time() - 92 * 86400
    with database() as db:
        db.execute(
            "INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)",
            ("m-q-1", old_chat, "user", "你看这条裙子卖680块，纠结要不要买", old_ts, json.dumps({"attachments": [dress]})),
        )
        db.execute(
            "INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)",
            ("m-q-2", old_chat, "assistant", "颜色好看但确实偏贵", old_ts + 10, "{}"),
        )
        db.execute(
            "INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)",
            ("m-q-3", old_chat, "user", "后来想了一晚上还是没买，留着秋天旅游", old_ts + 60, "{}"),
        )
    new_chat = create_conversation("三个月后")["id"]
    hits_two = recall.search_history("裙子 纠结", new_chat)
    assert any(h["id"] == "m-q-1" for h in hits_two)
    expanded = recall.expand_sources(new_chat, ["m-q-1"], after=3)
    rendered = recall.history_context(expanded, new_chat)
    assert "还是没买" in rendered
    miss_imgs, _ = image_memory.search_images(new_chat, "上个月 冰岛极光")
    assert miss_imgs == []

    # Latest-correction ordering + deduplication in hybrid RRF recall.
    m_old = memory.create_memory(
        {"kind": "fact", "title": "周末出行计划", "content": "周末原计划周五出发去海边", "status": "active", "importance": 3, "confidence": 0.9}
    )
    time.sleep(0.02)
    m_new = memory.create_memory(
        {"kind": "fact", "title": "周末出行计划更新", "content": "周末出行已改到周六出发去海边", "status": "active", "importance": 3, "confidence": 0.95}
    )
    hits = memory.retrieve_active_memories("周末出行去海边哪天出发", queries=["周末出行去海边", "周末出行"])
    assert hits and hits[0]["id"] == m_new["id"]
    assert m_old["id"] in {h["id"] for h in hits}


# ---------------------------------------------------------------------------
# P2-2 · Autonomous Activity Internal Reflection, Master Switch & Recovery
# ---------------------------------------------------------------------------


def test_p2_autonomous_reflection_master_switch_and_restart_recovery(env, monkeypatch):
    chat = create_conversation("日常")["id"]
    append_user_message(chat, "这周三别忘了提醒我交体检报告")
    save_reply(chat, "好嘞记下啦", {}, [])

    now = datetime(2026, 12, 18, 14, 0)
    monkeypatch.setattr(proactive, "datetime", type("Clock", (), {"now": staticmethod(lambda: now)}))
    with database() as db:
        db.execute("UPDATE conversations SET updated_at = 0")
        db.execute(
            "INSERT OR REPLACE INTO runtime_preferences VALUES ('activity', ?)",
            (Activity(enabled=False, reflect=True, all_day=True).model_dump_json(),),
        )
        assert reflect_blocked(db, Activity(enabled=False, reflect=True, all_day=True), now) == "已关闭"

    # Simulate a crashed pending attempt from 20 minutes ago -> must recover to 'expired'.
    with database() as db:
        db.execute(
            "INSERT INTO activity_attempts(day,started,kind,outcome,details) VALUES (?,?,'reflect','pending','{}')",
            ("2026-12-18", time.time() - 1200),
        )
        assert recover_stale_attempts(db) == 1
        row = db.execute("SELECT outcome FROM activity_attempts WHERE kind='reflect'").fetchone()
        assert row[0] == "expired"

    # Enable reflection and verify it creates an internal note WITHOUT sending messages or creating memories.
    with database() as db:
        db.execute("DELETE FROM activity_attempts")
        db.execute(
            "INSERT OR REPLACE INTO runtime_preferences VALUES ('activity', ?)",
            (Activity(enabled=True, reflect=True, all_day=True, reflect_limit=2).model_dump_json(),),
        )
    settings = _make_settings(env)
    monkeypatch.setattr(proactive, "active_chat_settings", lambda: settings)

    async def fake_reflect_reply(cfg, hist, sys_ctx):
        return ProviderReply('{"kind":"todo","content":"周三记得跟进小猪交体检报告"}', cfg.provider, cfg.model, 150, 30)

    monkeypatch.setattr(proactive, "generate_reply", fake_reflect_reply)
    note = asyncio.run(proactive.reflect())
    assert note is not None
    assert note["kind"] == "todo"
    assert "体检报告" in note["content"]
    assert memory.list_memories() == []  # Never silently writes long-term memory!

    notes = list_activity_notes("open")
    assert len(notes) == 1
    updated = update_activity_note(note["id"], "done")
    assert updated["status"] == "done"
    history = list_activity_history()
    assert any(h["kind"] == "reflect" and h["outcome"] == "saved" for h in history)
