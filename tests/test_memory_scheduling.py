from __future__ import annotations

import asyncio
import sqlite3

from app.db import initialize
from app.services import memory as memory_service
from app.services import providers, runtime
from app.services.conversation_history import create_conversation
from app.services.orchestration import SupervisedReply
from app.services.subject import update_subject_state


def _setup_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    path = tmp_path / "casper.db"
    initialize(path)
    return path


def test_semantic_fallback_respects_review_and_core_exclusions(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    record = dict(title="草木", content="喜欢松树", kind="fact", importance=3, confidence=1)
    memory_service.create_memory(dict(record, status="candidate"))
    active = memory_service.create_memory(dict(record, status="active"))
    calls = []

    def match(query, rows):
        calls.append(query)
        assert [row["id"] for row in rows] == [active["id"]]
        return dict(rows[0], semantic_score=0.6)

    monkeypatch.setattr(memory_service, "semantic_match", match)
    recall = memory_service.retrieve_active_memories
    assert recall("松树") and not calls
    assert recall("常青植物")[0]["semantic_score"] == 0.6
    assert not recall("常青植物", exclude_ids={active["id"]})


def test_short_term_noise_and_history_prefix(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    memory_service.create_memory(dict(title="龙胆", content="具有记忆功能", kind="project",
                                      status="active", importance=3, confidence=1))
    assert not memory_service.retrieve_active_memories("记忆库架构 计费 缓存命中")
    assert memory_service.retrieve_active_memories("记忆")
    conv = create_conversation("prefix")
    histories = []

    async def generate(settings, history, context, **kwargs):
        histories.append(history)
        return SupervisedReply(providers.ProviderReply("ok", "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    for i in range(15):
        asyncio.run(runtime.run_turn(conv["id"], str(i)))
    assert [len(h) for h in histories[-3:]] == [19, 21, 23]
    assert histories[-1][:19] == histories[-3]


def test_early_summary_is_scoped_and_fits_budget(tmp_path, monkeypatch):
    from app.plugins.summary import provide as earlier_summary
    _setup_db(tmp_path, monkeypatch)
    chat = create_conversation("one")["id"]
    runtime.append_user_message(create_conversation("two")["id"], "决定使用其他配色。")
    runtime.append_user_message(chat, "决定使用奶油晨光配色。")
    current = runtime.append_user_message(chat, "配色怎么定的？")
    assert earlier_summary(chat, current["id"], "配色", 0) is None
    part = earlier_summary(chat, current["id"], "配色", 200)
    assert len(part.sources) == 1 and "奶油晨光" in part.text and "其他配色" not in part.text


def test_deep_recall_and_scoped_followup(tmp_path, monkeypatch):
    from app.services import orchestration
    from app.plugins.summary import provide as earlier_summary
    from app.services.projects import create_project
    from app.services.recall import search_history

    _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    first = runtime.append_user_message(chat, "背景" * 500 + "星河暗号是蓝莓。")
    for i in range(55):
        runtime.append_user_message(chat, f"无关的对话内容 {i}")
    assert earlier_summary(chat, first["id"], "星河暗号", 384) is None
    peer = create_conversation()["id"]
    runtime.append_user_message(peer, "上次决定下一步整理相册。")
    other = create_conversation(project_id=create_project("独立", history_only=True)["id"])["id"]
    runtime.append_user_message(other, "星河暗号是苹果。")
    assert search_history("继续", chat, opening=True)[0]["conversation_id"] == peer
    assert not search_history("星河暗号", chat)
    calls = []

    async def generate(settings, history, context):
        calls.append(history[-1]["content"])
        reply = "SEARCH_HISTORY: 星河暗号" if len(calls) == 1 else "蓝莓"
        return providers.ProviderReply(reply, "demo", "demo", 20, 5, 0)

    monkeypatch.setattr(orchestration, "generate_reply", generate)
    result = asyncio.run(runtime.run_turn(chat, "那个口令呢？"))
    assert len(calls) == 2 and "蓝莓" in calls[1] and "苹果" not in calls[1]
    assert result.context_stats["parts"][-1]["sources"] == [first["id"]]
    assert result.usage["requests"] == 2 and result.usage["input_tokens"] == 40
    part = earlier_summary(chat, result.message["id"], "星河暗号", 384)
    assert "蓝莓" in part.text and first["id"] in part.sources


def test_extract_reviewed_sources_and_paging(tmp_path, monkeypatch):
    from app.services import memory_extraction as extraction
    _setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("CASPER_PROVIDER", "openai-compatible")
    conv = create_conversation("extract")
    for i in range(13):
        runtime.append_user_message(conv["id"], f"原话{i}")

    async def generate(settings, history, context):
        return providers.ProviderReply('[{"title":"偏好","content":"例子","source":1}]', "demo", "demo")

    monkeypatch.setattr(extraction, "generate_reply", generate)
    first = asyncio.run(extraction.extract_candidates(conv["id"]))
    second = asyncio.run(extraction.extract_candidates(conv["id"], first["before"]))
    assert (first["read"], second["read"], second["created"]) == (12, 1, 0)
    candidate, = memory_service.list_memories("candidate")
    assert set(candidate["sources"]) == {"原话12", "原话0"}
    assert asyncio.run(extraction.extract_candidates(conv["id"]))["read"] == 0
    assert not memory_service.retrieve_active_memories("例子")


def test_four_layer_scheduling_and_two_char_chinese_recall(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    # L2 core memory (importance=5)
    core = memory_service.create_memory({
        "kind": "preference",
        "title": "日常称呼",
        "content": "日常叫用户小猪或猪咪，喜欢简洁直接的沟通。",
        "status": "active",
        "importance": 5,
        "confidence": 1.0,
    })
    # L3 dynamic memory (importance=3, 2-char Chinese keyword "咖啡")
    dynamic = memory_service.create_memory({
        "kind": "fact",
        "title": "饮品偏好",
        "content": "小猪下午喜欢喝冰美式咖啡，不加糖。",
        "status": "active",
        "importance": 3,
        "confidence": 0.9,
    })

    # Previous conversation for L4 cross-window recall
    old_conv = create_conversation("宅邸部署计划")
    runtime.append_user_message(old_conv["id"], "上次我们决定把 Cloudflare Worker 的超时阈值调到 30 秒。")
    new_conv = create_conversation("新窗口")

    captured: list[tuple[str, list[dict]]] = []

    async def fake_generate(settings, history, system_context, **kwargs):
        captured.append((system_context, history))
        reply = providers.ProviderReply("收到咪", "demo", "demo", 500, 40, 350)
        if kwargs.get("on_reply"):
            kwargs["on_reply"](reply)
        return SupervisedReply(reply)

    monkeypatch.setattr(runtime, "generate_supervised_reply", fake_generate)

    # Turn 1: generic greeting in a brand-new window still gets L1 + L2 core memory
    result1 = asyncio.run(runtime.run_turn(new_conv["id"], "早安"))
    sys1, hist1 = captured[0]
    assert "日常叫用户小猪或猪咪" in sys1
    assert "冰美式咖啡" not in sys1
    assert "冰美式咖啡" not in hist1[-1]["content"]
    assert result1.usage == {
        "input_tokens": 500, "output_tokens": 40, "cached_input_tokens": 350,
        "requests": 1, "currency": "USD", "estimated_cost": None,
    }

    # Turn 2: 2-char Chinese query ("咖啡") + cross-window task query ("Cloudflare")
    result2 = asyncio.run(runtime.run_turn(new_conv["id"], "我下午想喝咖啡，顺便继续看 Cloudflare Worker 的设置"))
    sys2, hist2 = captured[1]
    # Prompt cache stability: system prefix is byte-identical across turns when core memory is unchanged
    assert sys2 == sys1
    # L3 recalls 2-char Chinese memory without duplicating L2 core memory
    assert "冰美式咖啡" in hist2[-1]["content"]
    assert "日常称呼" not in hist2[-1]["content"]
    # L4 recalls cross-window task snippet from old_conv
    assert "宅邸部署计划" in hist2[-1]["content"]
    assert "超时阈值调到 30 秒" in hist2[-1]["content"]
    # L2 + L3 tracked cleanly without duplicates
    ids = [m["id"] for m in result2.memories]
    assert ids == [core["id"], dynamic["id"]]
    assert any(p["label"] == "跨窗" and len(p["sources"]) == 1 for p in result2.context_stats["parts"])


def test_memory_correction_invalidates_prefix_and_records_revision(tmp_path, monkeypatch):
    db_path = _setup_db(tmp_path, monkeypatch)
    core = memory_service.create_memory({
        "kind": "fact",
        "title": "作息",
        "content": "平时晚上 11 点睡觉。",
        "status": "active",
        "importance": 5,
        "confidence": 0.9,
    })
    conv = create_conversation("日常")
    prefixes: list[str] = []

    async def fake_generate(settings, history, system_context, **kwargs):
        prefixes.append(system_context)
        return SupervisedReply(providers.ProviderReply("ok", settings.provider, settings.model or "m"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", fake_generate)

    # Turn 1 before correction
    asyncio.run(runtime.run_turn(conv["id"], "你好"))
    assert "11 点睡觉" in prefixes[0]

    # Correction updates memory and records reason in memory_revisions
    memory_service.update_memory(
        core["id"],
        {"content": "最近改成晚上 12 点半睡觉。"},
        reason="用户纠正了最新作息",
    )
    update_subject_state("relationship.tone", "温柔、简洁、直接。", "用户偏好更直接的表达")

    # Turn 2 after correction: prefix changes -> old prompt cache invalidates immediately
    asyncio.run(runtime.run_turn(conv["id"], "再确认一下"))
    assert prefixes[1] != prefixes[0]
    assert "12 点半睡觉" in prefixes[1]
    assert "11 点睡觉" not in prefixes[1]

    # Both memory and subject revisions explain why it changed
    with sqlite3.connect(db_path) as connection:
        mem_rev = connection.execute(
            "SELECT previous_json, reason FROM memory_revisions WHERE memory_id = ?",
            (core["id"],),
        ).fetchone()
        subj_rev = connection.execute(
            "SELECT reason FROM subject_state_revisions WHERE state_key = 'relationship.tone'"
        ).fetchone()
    assert mem_rev is not None and "11 点睡觉" in mem_rev[0] and mem_rev[1] == "用户纠正了最新作息"
    assert subj_rev == ("用户偏好更直接的表达",)


def test_switching_model_keeps_subject_and_core_memory_identical(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    memory_service.create_memory({
        "kind": "preference",
        "title": "关系边界",
        "content": "换模型不换人，关系连续。",
        "status": "active",
        "importance": 5,
        "confidence": 1.0,
    })
    conv = create_conversation("换模型测试")
    prefixes: list[str] = []

    async def fake_generate(settings, history, system_context, **kwargs):
        prefixes.append(system_context)
        return SupervisedReply(providers.ProviderReply("ok", settings.provider, settings.model or "m"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", fake_generate)
    monkeypatch.setenv("CASPER_PROVIDER", "demo")
    asyncio.run(runtime.run_turn(conv["id"], "hi"))
    monkeypatch.setenv("CASPER_PROVIDER", "openai-responses")
    monkeypatch.setenv("CASPER_MODEL", "gpt-5.6-sol")
    asyncio.run(runtime.run_turn(conv["id"], "hi again"))

    assert prefixes[0] == prefixes[1]
    assert "换模型不换人" in prefixes[1]

def test_pending_turn_uses_only_current_text_and_survives_failure(tmp_path, monkeypatch):
    import pytest
    from app.services.conversation_history import change_message, message_page, pending_messages
    from app.services.recall import search_history

    _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    peer = create_conversation()["id"]
    for text in ["旧的密码", "删除测试", "最后一条"]:
        runtime.append_user_message(chat, text, pending=True)
    first, second, last = pending_messages(chat)
    change_message(chat, first["id"], "新校验词")
    change_message(chat, second["id"], None)
    assert not search_history("校验词", peer)
    assert not pending_messages(peer)
    calls = []

    async def generate(settings, history, system, **kwargs):
        calls.append(history[-1]["content"])
        if len(calls) == 1:
            raise RuntimeError("offline")
        return SupervisedReply(providers.ProviderReply("ok", "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    with pytest.raises(RuntimeError, match="offline"):
        asyncio.run(runtime.run_turn(chat, None))
    assert len(pending_messages(chat)) == 2
    asyncio.run(runtime.run_turn(chat, None))
    assert calls == ["新校验词\n\n最后一条"] * 2
    assert [m["content"] for m in message_page(chat)] == ["新校验词", "最后一条", "ok"]
    assert not pending_messages(chat)
    assert search_history("校验词", peer)
    assert not search_history("旧的密", peer)
    change_message(chat, first["id"], None)
    assert not search_history("校验词", peer)


def test_global_recall_opening_and_two_way_project_isolation(tmp_path, monkeypatch):
    from app.services.projects import create_project, update_project
    from app.services.recall import opening_history, reply_sources, search_history, topic_query
    from app.services.conversation_history import save_reply

    _setup_db(tmp_path, monkeypatch)
    project = create_project("旧事")["id"]
    peer = create_conversation(project_id=project)["id"]
    chat = create_conversation()["id"]
    origin = runtime.append_user_message(peer, "第一次聊到龙胆，我们决定整理相册。")
    runtime.append_user_message(peer, "下一步整理相册目录。")
    assert search_history("还记得龙胆吗？", chat)[0]["id"] == origin["id"]
    assert topic_query("那她呢", [{"role":"user","content":"还记得龙胆吗"}, {}]) == "龙胆"
    followup = topic_query("那我常用的网名里那个数字和它有什么关系？一句话。",
                           [{"role": "user", "content": "我的生日是哪天？"}, {}])
    assert "生日" in followup and "网名" in followup
    assert opening_history(chat)
    from app.services.conversation_history import update_conversation_record
    update_conversation_record(peer, cross_recall=False)
    assert not opening_history(chat) and not search_history("龙胆", chat)
    update_conversation_record(peer, cross_recall=True)
    runtime.append_user_message(peer, "又聊到龙胆。")
    assert search_history("第一次聊到龙胆是什么时候？", chat)[0]["id"] == origin["id"]
    reply = save_reply(chat, "木星计划下周完成", {"context_stats":{"cross_sources":[origin["id"]]}}, [])
    assert "相册目录" in reply_sources(chat, reply["id"])[0]["next"]["content"]
    update_project(project, history_only=True)
    assert not reply_sources(chat, reply["id"])
    assert not search_history("龙胆", chat)
    assert not search_history("木星计划", peer)
    assert not opening_history(chat)


def test_semantic_evidence_competes_with_partial_words(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    for text in ("最早的项目", "龙胆陪我很久了"):
        memory_service.create_memory(dict(title=text, content=text, kind="fact",
                                          status="active", importance=3, confidence=1))
    def match(query, rows):
        return dict(next(r for r in rows if "龙胆" in r["title"]), semantic_score=0.8)
    monkeypatch.setattr(memory_service, "semantic_match", match)
    assert "龙胆" in memory_service.retrieve_active_memories("最早的陪伴角色是谁", 1)[0]["content"]


def test_chat_proposal_is_sourced_and_review_only(tmp_path, monkeypatch):
    path = _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    marker = '\nMEMORY_CANDIDATE: {"kind":"preference","title":"颜色","content":"我喜欢薄荷绿"}'

    async def generate(*args, **kwargs):
        return SupervisedReply(providers.ProviderReply("好呀" + marker, "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    first = runtime.append_user_message(chat, "我喜欢薄荷绿", pending=True)
    runtime.append_user_message(chat, "还有别的颜色吗", pending=True)
    reply = asyncio.run(runtime.run_turn(chat, None))
    assert reply.message["content"] == "好呀"
    assert reply.context_stats["proposed_memory"] == "颜色"
    unrelated = asyncio.run(runtime.run_turn(chat, "早安"))
    assert "proposed_memory" not in unrelated.context_stats
    other = asyncio.run(runtime.run_turn(chat, "我喜欢薄荷绿"))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT status,content FROM memories").fetchall() == [("candidate", "我喜欢薄荷绿")]
        assert {row[0] for row in db.execute("SELECT message_id FROM memory_sources")} == {
            first["id"], other.user_message_id
        }


def test_review_replaces_only_selected_memory(tmp_path, monkeypatch):
    path = _setup_db(tmp_path, monkeypatch)
    base = dict(kind="preference", title="手账颜色", confidence=0.9)
    old = memory_service.create_memory(dict(base, content="手账用蓝色", importance=5, status="active"))
    new = memory_service.create_memory(dict(base, content="手账用绿色", importance=3, status="candidate"))
    monkeypatch.setattr(memory_service, "semantic_match", lambda *args: None)
    assert memory_service.related_memories(new["id"])[0]["id"] == old["id"]
    updated = memory_service.update_memory(new["id"], {"status": "active"}, replace_id=old["id"])
    assert updated["importance"] == 5
    assert [m["id"] for m in memory_service.list_memories("active")] == [new["id"]]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM memory_revisions").fetchone()[0] == 2


def test_long_decision_and_automatic_scope(tmp_path, monkeypatch):
    from app.services import codex_memory
    from app.services.conversation_history import update_conversation_record
    from app.plugins.summary import provide as earlier_summary
    from app.services.recall import search_history

    _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    peer = create_conversation()["id"]
    runtime.append_user_message(chat, "记录。" * 3100 + "我们决定蓝色花盆交给翠团子。" + "记录。" * 200)
    cursor = runtime.append_user_message(chat, "继续")["id"]
    assert "翠团子" in earlier_summary(chat, cursor, "", 384).text
    assert "翠团子" in search_history("蓝色花盆", peer)[0]["content"]
    update_conversation_record(chat, cross_recall=False)
    assert chat not in {c["id"] for c in codex_memory.recent_conversations()}
    assert not search_history("蓝色花盆", peer)
    assert search_history("蓝色花盆", chat, before=cursor)


def test_invalid_candidate_marker_preserves_text():
    from app.services.memory_extraction import split_candidate
    body = "格式说明\nMEMORY_CANDIDATE: 示例\n正文仍在这里"
    assert split_candidate(body, []) == (body, None)


def test_specific_topic_beats_generic_project(tmp_path, monkeypatch):
    from app.services.recall import search_history

    _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    peer = create_conversation()["id"]
    runtime.append_user_message(peer, "这里讨论缓存命中和成本。")
    runtime.append_user_message(peer, "记忆库的布局需要调整。")
    assert "缓存命中" in search_history("记忆库的缓存命中率怎么样", chat)[0]["content"]


def test_context_plugin_tracks_visible_history_and_can_be_disabled(tmp_path, monkeypatch):
    from app import plugins
    from app.config import get_settings
    from app.services.conversation_history import change_message, recent_history, save_reply
    from app.services.turn_context import prepare_context

    _setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("CASPER_HISTORY_CHARS", "30")
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "summary")
    chat = create_conversation()["id"]
    old = runtime.append_user_message(chat, "背景" * 200 + "决定使用薄荷绿。")
    save_reply(chat, "已完成首页改色。下一步调整侧边栏。" + "背景" * 100, {}, [])
    runtime.append_user_message(chat, "继续")

    def build():
        return prepare_context(chat, "继续", recent_history(chat), [], [], get_settings())

    ctx = build()
    text = ctx.history[-1]["content"]
    assert ctx.stats["plugins"]["summary"] == "included"
    assert ctx.stats["parts"][-1]["plugin"] == "summary"
    assert "薄荷绿" in text and "助手：已完成首页改色" in text
    assert text.endswith("继续") and ctx.stats["parts"][-1]["tokens"] > 0
    change_message(chat, old["id"], "决定使用淡紫色。")
    text = build().history[-1]["content"]
    assert "淡紫色" in text and "薄荷绿" not in text
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "")
    assert build().history[-1]["content"] == "继续"
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "broken,renamed")
    monkeypatch.setattr(plugins, "CONTEXT_PLUGINS", {"broken": ".missing", "renamed": ".summary"})
    ctx = build()
    assert ctx.stats["plugins"] == {"broken": "error", "renamed": "included"}
    assert {"label": "broken", "error": "ModuleNotFoundError"} in ctx.stats["parts"]
    assert "淡紫色" in ctx.history[-1]["content"]
    from app.services.recall import reply_sources
    reply = save_reply(chat, "收到", {"context_stats": ctx.stats}, [])
    assert old["id"] in {row["id"] for row in reply_sources(chat, reply["id"])}


def test_followups_keep_receipt_without_reviving_old_tasks(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.services.conversation_history import confirm_text, save_reply
    from app.services.turn_context import prepare_context

    _setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "summary")
    monkeypatch.setenv("CASPER_HISTORY_CHARS", "400")
    chat = create_conversation()["id"]
    other = create_conversation()["id"]
    runtime.append_user_message(other, "还没看到头像？这锅是粑粑的。")
    runtime.append_user_message(chat, "头像决定改为海月。")
    save_reply(chat, "还没看到头像？这锅是粑粑的。", {"operation_result": "仅受理头像，未核实"}, [])
    runtime.append_user_message(chat, "旧闲聊" * 200)
    runtime.append_user_message(chat, "发条说说")
    receipt = "小号说说已受理，主号可见范围未核实"
    result = save_reply(chat, "已提交。", {"operation_result": receipt}, [], pending_delivery=True)
    assert receipt not in str(runtime.recent_history(chat))
    confirm_text(result["id"], len("已提交。"))

    def ask(text):
        runtime.append_user_message(chat, text)
        return prepare_context(chat, text, runtime.recent_history(chat), [], [], get_settings())

    first = ask("那我怎么看嘛？")
    for question in ["还是没看到呀", "我这边还没看到", "然后呢"]:
        save_reply(chat, "在小号空间看。", {}, [])
        ctx = ask(question)
        assert first.system == ctx.system
        assert receipt in str(ctx.history)
        assert "头像" not in str(ctx.history)
        assert "这锅" not in str(ctx.history)
        assert not ctx.stats["cross_window_chars_sent"]
    evidence = ctx.lookup("头像")
    assert "海月" in evidence and "仅受理头像，未核实" in evidence
    ctx = ask("我之前那个头像呢？")
    assert "海月" in ctx.lookup("小猪之前的头像")
    assert "海月" in ask("还记得头像吗？").history[-1]["content"]


def test_no_unrelated_timeline_or_weak_match_on_topic_change(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.services.turn_context import prepare_context

    _setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("CASPER_HISTORY_CHARS", "80")
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "summary")
    chat = create_conversation()["id"]
    runtime.append_user_message(chat, "头像决定换成月亮。")
    runtime.append_user_message(chat, "闲聊" * 100)
    runtime.append_user_message(create_conversation()["id"], "今天的头像改好了。")
    for question in ["今天的作业好难", "咪", "晚安"]:
        runtime.append_user_message(chat, question)
        ctx = prepare_context(chat, question, runtime.recent_history(chat), [], [], get_settings())
        assert "头像" not in str(ctx.history)
        assert ctx.stats["plugins"]["summary"] == "empty"


def test_summary_revises_only_matching_user_decisions(tmp_path, monkeypatch):
    from app.plugins.summary import provide
    from app.services.conversation_history import change_message

    _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    original = runtime.append_user_message(chat, "首页决定用蓝色。")
    side = runtime.append_user_message(chat, "侧栏决定用绿色。")
    final = runtime.append_user_message(chat, "首页改为奶油色。")
    cursor = runtime.append_user_message(chat, "继续")["id"]
    part = provide(chat, cursor, "", 384)
    assert part.sources == [side["id"], final["id"]]
    assert "蓝色" not in part.text and "绿色" in part.text and "奶油色" in part.text
    change_message(chat, final["id"], None)
    assert original["id"] in provide(chat, cursor, "", 384).sources


def test_time_context_clock_scope_and_prefix(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    from app.config import get_settings
    from app.plugins import temporal
    from app.services.conversation_history import recent_history, save_reply, update_conversation_record
    from app.services.turn_context import prepare_context

    path = _setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "time")
    chat = create_conversation()["id"]
    peer = create_conversation()["id"]
    prior = runtime.append_user_message(chat, "睡觉啦")
    reply = save_reply(chat, "晚安", {}, [])
    other = runtime.append_user_message(peer, "咪")
    latest = runtime.append_user_message(chat, "咪")
    now = datetime(2026, 12, 13, 9, 12)
    with sqlite3.connect(path) as db:
        for item, minutes in [(prior, 612), (reply, 610), (other, 20), (latest, 0)]:
            db.execute("UPDATE messages SET created_at=? WHERE id=?",
                       ((now - timedelta(minutes=minutes)).timestamp(), item["id"]))

    class Clock(datetime):
        @classmethod
        def now(cls):
            return now

    monkeypatch.setattr(temporal, "datetime", Clock)

    def build():
        return prepare_context(chat, "咪", recent_history(chat), [], [], get_settings())

    first = build()
    text = first.history[-1]["content"]
    assert "周日" in text and "已跨日" in text and "10小时12分钟" in text
    assert "其他可见窗口最近互动距今20分钟" in text
    update_conversation_record(peer, cross_recall=False)
    now += timedelta(minutes=1)
    second = build()
    assert first.system == second.system and first.history[:-1] == second.history[:-1]
    assert "09:13" in second.history[-1]["content"] and "其他可见窗口" not in second.history[-1]["content"]
    assert recent_history(chat)[-1]["content"] == "咪"


def test_life_tracks_dates_updates_visibility_and_expiry(tmp_path, monkeypatch):
    from datetime import date, datetime, time, timedelta

    from app.plugins.life import provide
    from app.services.conversation_history import change_message, update_conversation_record

    path = _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    peer = create_conversation()["id"]
    today = date.today()

    def past(text, days):
        item = runtime.append_user_message(peer, text)
        stamp = datetime.combine(today - timedelta(days=days), time(12)).timestamp()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE messages SET created_at=? WHERE id=?", (stamp, item["id"]))
        return item["id"]

    past("明天要去拔牙。", 2)
    moved = past("拔牙改到明天下午。", 1)
    past("明天有考试。", 1)
    past("明天去看电影。", 4)
    past("这几天感冒了。", 1)
    runtime.append_user_message(peer, "考试取消了。感冒好了。")
    runtime.append_user_message(peer, "比如明天要去开会。明天去上课吗？今天好开心。")
    current = runtime.append_user_message(chat, "今天有什么安排？")

    def build():
        return provide(chat, current["id"], "", 220, current=current)

    part = build()
    assert part.sources == [moved] and f"原定今天 {today}" in part.text
    update_conversation_record(peer, cross_recall=False)
    assert build() is None
    update_conversation_record(peer, cross_recall=True)
    change_message(peer, moved, "拔牙取消了。")
    assert build() is None


def test_life_distinguishes_shared_location_and_weekend(tmp_path, monkeypatch):
    from datetime import date, timedelta

    from app.plugins.life import provide

    _setup_db(tmp_path, monkeypatch)
    chat = create_conversation()["id"]
    runtime.append_user_message(chat, "明天去医院拿药。")
    runtime.append_user_message(chat, "明天去医院拔牙。")
    runtime.append_user_message(chat, "周末去看电影。")
    current = runtime.append_user_message(chat, "拔牙取消了。还有什么安排？")
    part = provide(chat, current["id"], "", 220, current=current)
    saturday = date.today() + timedelta(days=5 - date.today().weekday())
    assert f"{saturday}至{saturday + timedelta(days=1)}" in part.text
    assert "拿药" in part.text and "拔牙" not in part.text


def test_proactive_check_in_is_opt_in_once_and_skips_stale_turns(tmp_path, monkeypatch):
    from datetime import datetime
    from app.plugins import proactive
    from app.services.chat_engine import set_active_engine
    from app.services.conversation_history import message_page, save_reply

    path = _setup_db(tmp_path, monkeypatch)
    set_active_engine("codex")
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "life")
    chat = create_conversation()["id"]
    calls = []

    class Clock(datetime):
        @classmethod
        def now(cls):
            return datetime.now().replace(hour=12)

    # Keep message timestamps on the same simulated noon as the idle check.
    from types import SimpleNamespace
    from app.services import conversation_history
    monkeypatch.setattr(conversation_history, "time", SimpleNamespace(time=lambda: Clock.now().timestamp()))

    async def generate(settings, history, system):
        calls.append(history)
        assert "拔牙" in history[-1]["content"]
        if len(calls) == 2:
            runtime.append_user_message(create_conversation()["id"], "另一个窗口正在说话")
        if len(calls) == 3:
            runtime.append_user_message(chat, "今天改期啦")
        if len(calls) == 4:
            from app.plugins import set_enabled
            set_enabled("life", False)
        return providers.ProviderReply("拔牙的事还顺利吗？", "codex-cli", "test", 40, 10)

    def idle():
        with sqlite3.connect(path) as db:
            db.execute("UPDATE conversations SET updated_at=0")
            db.execute("DELETE FROM activity_attempts")

    monkeypatch.setattr(proactive, "datetime", Clock)
    monkeypatch.setattr(proactive, "generate_reply", generate)
    runtime.append_user_message(chat, "早安")
    save_reply(chat, "早", {}, [])
    idle()
    assert not asyncio.run(proactive.check_in())
    proactive.configure(chat)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO runtime_preferences VALUES ('activity', ?)", ('{"wait_reply":false}',))
    assert not asyncio.run(proactive.check_in()) and not calls
    runtime.append_user_message(chat, "今天下午要去拔牙。")
    save_reply(chat, "收到", {}, [])
    idle()
    assert asyncio.run(proactive.check_in()) == chat
    with sqlite3.connect(path) as db:
        db.execute("UPDATE conversations SET updated_at=0")
    assert not asyncio.run(proactive.check_in()) and len(calls) == 1
    idle()
    assert not asyncio.run(proactive.check_in()) and len(calls) == 2
    idle()
    assert not asyncio.run(proactive.check_in()) and len(calls) == 3
    messages = message_page(chat)
    assert len(messages) == 6 and messages[-1]["role"] == "user"
    assert messages[-2]["metadata"]["proactive"]
    runtime.append_user_message(chat, "今天下午要去拔牙。")
    save_reply(chat, "收到", {}, [])
    idle()
    assert not asyncio.run(proactive.check_in()) and len(calls) == 4
    assert proactive.target() is None
    assert message_page(chat)[-1]["content"] == "收到"


def test_long_history_and_pending_batch_budget(tmp_path, monkeypatch):
    import pytest
    from app.services.recall import topic_query

    path = _setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("CASPER_SEMANTIC", "0")
    monkeypatch.setenv("CASPER_TEXT_TOKENS", "16384")
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "summary,time,life")
    sent = []

    async def capture(settings, history, context, **kwargs):
        sent.append(history)
        return SupervisedReply(providers.ProviderReply("ok", "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", capture)
    chat = create_conversation("long history")["id"]
    for i in range(40):
        prefix = "项目最终确定使用松绿色。" if not i else str(i)
        runtime.append_user_message(chat, prefix.ljust(10000, "甲"))
    result = asyncio.run(runtime.run_turn(chat, "继续"))
    assert result.context_stats["estimated_text_tokens"] <= 16384
    assert "松绿色" in sent[-1][-1]["content"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM messages WHERE length(content)=10000").fetchone()[0] == 40

    chat = create_conversation("batch")["id"]
    batch = [str(i).ljust(298, "乙") + str(i) for i in range(40)]
    for text in batch:
        runtime.append_user_message(chat, text, pending=True)
    joined = "\n\n".join(batch)
    query = topic_query(joined)
    assert len(query) <= 512 and query.startswith("0乙") and query.endswith("乙39")
    result = asyncio.run(runtime.run_turn(chat, None))
    assert result.context_stats["estimated_text_tokens"] <= 16384
    assert sent[-1][-1]["content"].endswith(joined)
    assert not runtime.pending_messages(chat)

    for i in range(40):
        runtime.append_user_message(chat, "丙" * 10000, pending=True)
    with pytest.raises(ValueError, match="超过预算"):
        asyncio.run(runtime.run_turn(chat, None))
    assert len(sent) == 2
    assert len(runtime.pending_messages(chat)) == 40


def test_plugin_controls_and_check_in(tmp_path, monkeypatch):
    import pytest
    import httpx
    from app.main import app
    from app.plugins import enabled_plugins, proactive, add_context_parts
    from app.services.context_budget import ContextParts

    _setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("CASPER_APP_TOKEN", "test-token")
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "summary,life,unknown,")
    chat = create_conversation("settings")["id"]
    proactive.configure(chat)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            assert (await c.get("/api/plugins")).status_code == 401
            c.headers["Authorization"] = "Bearer test-token"
            assert (await c.get("/api/plugins")).json()["check_in_chat"] == chat
            assert (await c.put("/api/plugins/time", json={"enabled": True})).status_code == 400
            assert (await c.put("/api/plugins/unknown", json={"enabled": True})).status_code == 404
            assert (await c.put("/api/plugins/life", json={"enabled": "false"})).status_code == 422
            data = (await c.put("/api/plugins/life", json={"enabled": False})).json()
            assert data["check_in_chat"] is None
            assert (await c.put("/api/push/proactive", json={"chat": chat})).status_code == 400
            assert (await c.put("/api/push/proactive", json={"chat": None})).status_code == 200

    asyncio.run(exercise())
    assert enabled_plugins() == {"summary"}
    with pytest.raises(ValueError):
        proactive.configure(chat)
    assert add_context_parts(ContextParts(0), chat, None, "", 0, {}) == {
        "summary": "no_budget", "time": "disabled", "life": "disabled",
    }
    from app.plugins import set_enabled
    set_enabled("life", True)
    assert enabled_plugins() == {"summary", "life"} and proactive.target() is None
