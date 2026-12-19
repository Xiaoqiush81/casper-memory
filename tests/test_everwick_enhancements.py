"""Regression coverage for P0–P2 memory enhancements (cache, image re-read, compaction, hybrid recall, reflection)."""
import asyncio, io, json, time
from datetime import datetime
from PIL import Image
import pytest
from app.config import Settings
from app.db import database, initialize
from app.plugins import proactive
from app.services import activity, billing, compaction, image_memory, memory, providers, recall, runtime
from app.services.attachments import save_attachment
from app.services.conversation_history import append_user_message, change_message, create_conversation, save_reply

def _png(rgb=(190, 20, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), rgb).save(buf, format="PNG")
    return buf.getvalue()

@pytest.fixture()
def env(tmp_path, monkeypatch):
    for k, v in [("CASPER_DATA_DIR", str(tmp_path)), ("CASPER_PERSONALITY_PATH", str(tmp_path / "p.json")), ("CASPER_SEMANTIC", "0"), ("CASPER_CONTEXT_PLUGINS", "summary"), ("CASPER_COMPACTION", "1")]:
        monkeypatch.setenv(k, v)
    initialize(tmp_path / "casper.db")
    return Settings(data_dir=tmp_path, personality_path=tmp_path / "p.json", app_token="", provider="openai-responses",
                    model="gpt-5.4", api_base="https://api.openai.com/v1", api_key="sk-test", input_price=2.5, cached_input_price=0.25, output_price=15.0)

def test_p0_cache_and_historical_image_reread(env, monkeypatch):
    # P0-1: Stable prefix + cache key + savings + edit invalidation.
    chat, seen = create_conversation("缓存验证")["id"], []
    async def fake_reply(settings, history, system_context):
        seen.append((system_context, runtime.active_cache_key.get()))
        return providers.ProviderReply("收到。", settings.provider, settings.model, input_tokens=4000, output_tokens=80, cached_input_tokens=3000 if len(seen) > 1 else 0)
    monkeypatch.setattr(runtime, "active_chat_settings", lambda *a, **k: env)
    monkeypatch.setattr("app.services.orchestration.generate_reply", fake_reply)
    r1, r2 = asyncio.run(runtime.run_turn(chat, "第一句")), asyncio.run(runtime.run_turn(chat, "第二句"))
    assert seen[0] == seen[1] and seen[0][1].startswith("casper-") and not r1.context_stats["cache"]["prefix_reused"] and r2.context_stats["cache"]["prefix_reused"]
    assert billing.billing_summary()["saved_cost_usd"] > 0 and r2.usage["cache_hit_rate"] == 0.75
    with database() as db:
        mid = db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user' LIMIT 1", (chat,)).fetchone()[0]
    change_message(chat, mid, "改过的第一句")
    assert asyncio.run(runtime.run_turn(chat, "第三句")).context_stats["cache"]["status"] == "first_turn"

    # P0-2: Direct image search, re-read with multi-turn follow-up, privacy boundary, not-found filter & 3-step flow.
    old, secret, new = create_conversation("三个月前挑裙子")["id"], create_conversation("私密")["id"], create_conversation("三个月后")["id"]
    with database() as db:
        db.execute("UPDATE conversations SET cross_recall=0 WHERE id=?", (secret,))
    dress, priv, ts = save_attachment(io.BytesIO(_png()), "dress.png"), save_attachment(io.BytesIO(_png((10, 10, 10))), "s.png"), time.time() - 92 * 86400
    with database() as db:
        db.executemany("INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)", [
            ("m-d1", old, "user", "你看这条裙子卖680块，纠结要不要买", ts, json.dumps({"attachments": [dress]})),
            ("m-d2", old, "assistant", "颜色显白但偏贵", ts + 10, "{}"),
            ("m-d3", old, "user", "后来想了一晚上还是没买，留着秋天旅游", ts + 60, "{}"),
            ("m-s1", secret, "user", "私密裙子", ts, json.dumps({"attachments": [priv]})),
        ])
    # Bare photo preceded by descriptive message must match via prev_text; corrupt GIF must not crash enrich_history_images.
    bare_chat = create_conversation("日常随手拍")["id"]
    bare_img = save_attachment(io.BytesIO(_png((40, 120, 200))), "bare.png")
    bad_gif = save_attachment(io.BytesIO(b"GIF89a-corrupt"), "bad.gif")
    with database() as db:
        db.executemany("INSERT INTO messages(id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)", [
            ("m-prev", bare_chat, "user", "你看我刚试的这条波点连衣裙", ts + 100, "{}"),
            ("m-bare", bare_chat, "user", "[附件：bare.png]", ts + 105, json.dumps({"attachments": [bare_img]})),
            ("m-bad", new, "user", "坏图测试", ts + 200, json.dumps({"attachments": [bad_gif]})),
        ])
    assert any(i["attachment_id"] == bare_img["id"] for i in image_memory.search_images(new, "波点")[0])
    bad_hist = [{"id": "m-bad", "role": "user", "content": "坏图测试"}, {"id": "m-now", "role": "user", "content": "下一句"}]
    with database() as db:
        image_memory.enrich_history_images(db, new, bad_hist, vision_enabled=True)
    assert "[历史图片 handle=" in bad_hist[0]["content"]

    items, handles = image_memory.search_images(new, "三个月前 裙子")
    assert [i["attachment_id"] for i in items] == [dress["id"]] and image_memory.search_images(new, "上个月 冰岛极光")[0] == []
    h, attached = items[0]["handle"], set()
    part, imgs, _ = image_memory.read_historical_image(new, h, handle_map=handles, attached_ids=attached, vision_enabled=True)
    assert part and len(imgs) == 1 and "还是没买" in part.text
    assert image_memory.read_historical_image(new, h, handle_map=handles, attached_ids=attached, vision_enabled=True)[1] == []
    assert image_memory.read_historical_image(new, image_memory.image_handle(priv["id"]), handle_map={}, attached_ids=set(), vision_enabled=True)[0] is None
    calls = []
    async def scripted(settings, history, system_context):
        calls.append(history)
        return providers.ProviderReply(["SEARCH_IMAGES: 裙子", f"VIEW_IMAGE: {h}", "红色裙子680块，最后没买。"][len(calls) - 1], settings.provider, settings.model)
    monkeypatch.setattr("app.services.orchestration.generate_reply", scripted)
    res = asyncio.run(runtime.run_turn(new, "还记得我当时给你看的那条裙子吗？能帮我看看当时照片里裙子是什么颜色吗？"))
    assert "没买" in res.message["content"] and len(calls) == 3 and calls[-1][-1].get("images")

def test_p1_p2_compaction_hybrid_recall_and_reflection(env, monkeypatch):
    chat, c_calls = create_conversation("长对话")["id"], []
    for i in range(14):
        append_user_message(chat, f"第{i}轮：周六去海边，预算800。" * 6)
        save_reply(chat, f"记下第{i}轮海边安排。" * 6, {}, [])
    async def fake_compact(settings, history, system):
        c_calls.append(history[-1]["content"])
        return providers.ProviderReply(f"压缩摘要v{len(c_calls)}：周六海边计划。", settings.provider, settings.model, input_tokens=900, output_tokens=90)
    monkeypatch.setattr(providers, "generate_reply", fake_compact)
    assert asyncio.run(compaction.maybe_compact(chat, env, watermark=400, keep_recent=8))["summary_version"] == 1
    assert asyncio.run(compaction.maybe_compact(chat, env, watermark=400, keep_recent=8))["summary_version"] == 1 and len(c_calls) == 1
    for i in range(14, 20):
        append_user_message(chat, f"第{i}轮改主意：周日改去爬山看星星。" * 6)
        save_reply(chat, f"收到第{i}轮改为爬山。" * 6, {}, [])
    assert asyncio.run(compaction.maybe_compact(chat, env, watermark=400, keep_recent=8))["summary_version"] == 2 and "此前已压缩的更早对话摘要" in c_calls[-1] and not memory.list_memories()
    with database() as db:
        first_id = db.execute("SELECT id FROM messages WHERE conversation_id=? ORDER BY created_at ASC LIMIT 1", (chat,)).fetchone()[0]
    change_message(chat, first_id, "改过的早期消息")
    with database() as db:
        assert compaction.active_compaction_summary(db, chat) is None
    monkeypatch.setattr(providers, "generate_reply", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("timeout")))
    assert asyncio.run(compaction.maybe_compact(chat, env, watermark=400, keep_recent=8)) is None
    assert "裙子" in recall.query_variants("还记得我当时给你看的那条裙子吗？能帮我看看当时照片里裙子是什么颜色吗？")
    m1 = memory.create_memory({"kind": "fact", "title": "出行计划", "content": "周末原计划周五去海边", "status": "active", "importance": 3, "confidence": 0.9})
    with database() as db:
        db.execute("UPDATE memories SET updated_at=? WHERE id=?", (time.time() - 30 * 86400, m1["id"]))
    m2 = memory.create_memory({"kind": "fact", "title": "出行计划", "content": "周末改到周六去海边", "status": "active", "importance": 3, "confidence": 0.95})
    assert memory.retrieve_active_memories("周末去海边哪天", queries=["周末去海边"])[0]["id"] == m2["id"]
    now = datetime(2026, 12, 18, 14, 0)
    monkeypatch.setattr(proactive, "datetime", type("C", (), {"now": staticmethod(lambda: now)}))
    with database() as db:
        db.execute("UPDATE conversations SET updated_at=0")
        db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES ('activity',?)", (activity.Activity(enabled=True, reflect=True, all_day=True).model_dump_json(),))
        db.execute("INSERT INTO activity_attempts(day,started,kind,outcome,details) VALUES ('2026-12-18',1,'reflect','pending','{}')")
    monkeypatch.setattr(proactive, "active_chat_settings", lambda: env)
    async def fake_reflect(settings, history, system):
        return providers.ProviderReply('{"kind":"todo","content":"提醒交体检报告"}', settings.provider, settings.model, input_tokens=200, output_tokens=30)
    monkeypatch.setattr(proactive, "generate_reply", fake_reflect)
    note = asyncio.run(proactive.reflect())
    assert note and note["kind"] == "todo" and len(activity.list_activity_notes("open")) == 1 and any(h["outcome"] == "expired" for h in activity.list_activity_history())
    # Older open note must not be truncated by many newer done notes.
    with database() as db:
        for i in range(15):
            db.execute(
                "INSERT INTO activity_attempts(day,started,kind,outcome,details) VALUES ('2026-12-18',?,'reflect','saved',?)",
                (now.timestamp() + 10 + i, json.dumps({"kind": "todo", "content": f"已完成{i}", "status": "done"})),
            )
    assert [n["id"] for n in activity.list_activity_notes("open", limit=5)] == [note["id"]]
    assert activity.update_activity_note(note["id"], "done")["status"] == "done" and len(memory.list_memories()) == 2
    with database() as db:
        db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES ('activity',?)", (activity.Activity(enabled=False, reflect=True, browse=True, all_day=True).model_dump_json(),))
        assert activity.reflect_blocked(db, activity.policy(db), now) == "已关闭"


def test_people_contact_resolution_triggers_and_memory_tools(env, monkeypatch):
    from fastapi import HTTPException
    from app import qq, qq_account
    from app.plugins import actions, memory_tools, qq_actions
    from app.plugins.space_tools import Space
    from app.services import contacts, memory_extraction, turn_context

    owner_chat = create_conversation("主号")["id"]
    msg_id = append_user_message(owner_chat, "以后跟 Peter 聊天互动的时候要纯英交流")["id"]
    binding = qq.Binding("10001", "10002", owner_chat)
    monkeypatch.setenv("CASPER_QQ_CHAT", owner_chat)
    monkeypatch.setattr(qq, "owner", lambda: binding)

    # 1) Indirect mention alone ("Peter 的搭档") must NOT match "Peter".
    contacts.upsert("10001", contacts.NewContact(
        scene="friend", peer="20002", alias="Miles", note="也是 Peter 的搭档", enabled=True,
    ))
    with database() as db:
        assert qq_actions.contact(db, binding, "Peter") is None
        score, cands = contacts.resolve_contacts(db, "10001", "Peter", exclude_chat=owner_chat)
        assert score == 1 and [r["alias"] for r in cands] == ["Miles"]

    # 2) Direct identity ("Spidy" -> "他是 Peter Parker，是朋友的 agent") beats indirect mention ("Miles").
    contacts.upsert("10001", contacts.NewContact(
        scene="friend", peer="20001", alias="Spidy", note="他是 Peter Parker，是朋友的 agent", enabled=True,
    ))
    with database() as db:
        for query_name in ("Spidy", "spidy", "SPIDY", "Peter", "Peter Parker"):
            found = qq_actions.contact(db, binding, query_name)
            assert found and found[2] == "20001", query_name
        sys_ctx = turn_context.build_system_context(db, [], "")
        assert "Spidy" in sys_ctx and "Peter Parker" in sys_ctx
        assert "Spidy" in contacts.contact_aliases_for_query(db, "以后跟 Peter 聊天用纯英文")
        assert "Miles" not in contacts.contact_aliases_for_query(db, "Peter 是谁")
        assert "Peter" in contacts.contact_aliases_for_query(db, "给 spidy 发个早安")

    # 3) Triggerless existing memory bridges owner query, guest chat, and Qzone interaction without leaking private facts.
    memory.create_memory({
        "title": "Peter沟通习惯", "content": "以后跟 Peter 聊天互动的时候要纯英交流", "kind": "fact",
        "status": "active", "importance": 3, "confidence": 0.9, "triggers": "",
    })
    memory.create_memory({
        "title": "主人私密备忘", "content": "银行卡密码在书桌抽屉，绝不对外透露", "kind": "fact",
        "status": "active", "importance": 4, "confidence": 0.9, "triggers": "",
    })
    ctx = turn_context.prepare_context(
        owner_chat, "帮我给 spidy 发个消息打招呼",
        [{"id": msg_id, "role": "user", "content": "帮我给 spidy 发个消息打招呼"}], [], [], env,
    )
    assert any("纯英交流" in m["content"] for m in ctx.memories)
    with database() as db:
        spidy_rules = memory.contact_interaction_rules(db, "Spidy", "他是 Peter Parker，是朋友的 agent")
        miles_rules = memory.contact_interaction_rules(db, "Miles", "也是 Peter 的搭档")
    assert "纯英交流" in spidy_rules and "银行卡密码" not in spidy_rules
    assert "纯英交流" not in miles_rules

    # 4) Space.peer shares unified scoring and attaches contact interaction rules on Qzone read/detail.
    async def fake_qzone(action, params):
        if action == "get_friend_list":
            return [
                {"user_id": 20001, "remark": "Spidy", "nickname": "Web"},
                {"user_id": 20002, "remark": "Miles", "nickname": "Brooklyn"},
            ]
        if action == "get_qzone_msg_list":
            return {"total": 1, "msglist": [{"tid": "t1", "uin": 20001, "nickname": "Web", "content": "Day one on QQ", "time": "2026-12-19", "images": [], "comment_num": 0}]}
        if action == "get_qzone_msg_detail":
            return {"tid": "t1", "content": "Day one on QQ", "comments": [], "comment_num": 0}
        raise AssertionError(action)

    monkeypatch.setattr(qq_account, "read_account", fake_qzone)
    space_tool = Space(binding, lambda db: True, ())
    assert asyncio.run(space_tool.peer("spidy")) == "20001"
    assert asyncio.run(space_tool.peer("Peter")) == "20001"
    page_data, _ = asyncio.run(space_tool.page("说说", {"target": "Peter"}, None))
    assert "纯英交流" in page_data.get("相处约定", "") and "银行卡密码" not in page_data.get("相处约定", "")
    detail_data, _ = asyncio.run(space_tool.detail({"post": page_data["最近说说"][0]["post"]}, None))
    assert "纯英交流" in detail_data.get("相处约定", "")

    # 5) Two genuine direct matches ("Spidy" + "Pete") surface candidates instead of guessing; exact alias still wins.
    contacts.upsert("10001", contacts.NewContact(
        scene="friend", peer="20003", alias="Pete", note="真名 Peter，大学同学", enabled=True,
    ))
    with database() as db:
        assert qq_actions.contact(db, binding, "Peter") is None
        score, cands = contacts.resolve_contacts(db, "10001", "Peter", exclude_chat=owner_chat)
        assert score == 2 and {r["alias"] for r in cands} == {"Spidy", "Pete"}
        assert qq_actions.contact(db, binding, "spidy")[2] == "20001"
    with pytest.raises(HTTPException) as exc:
        space_tool.people = None
        async def fake_qzone_two(action, params):
            if action == "get_friend_list":
                return [
                    {"user_id": 20001, "remark": "Spidy", "nickname": "Web"},
                    {"user_id": 20003, "remark": "Pete", "nickname": "Pete"},
                ]
            return await fake_qzone(action, params)
        monkeypatch.setattr(qq_account, "read_account", fake_qzone_two)
        asyncio.run(space_tool.peer("Peter"))
    assert "Spidy" in exc.value.detail and "Pete" in exc.value.detail

    # 6) Owner memory tools: direct save with provenance, partial update preserving omitted fields,
    #    same-title topic guard, atomic rollback on failure, soft-delete, and ordinary candidate flow.
    tools = {a.name: a for a in memory_tools.offer("", [], lambda db: True, chat=owner_chat)}
    save_res = asyncio.run(tools["memory.save"].execute("req-m1", {
        "title": "Spidy交流语言",
        "content": "和 Spidy (Peter Parker) 聊天、评论或互动一律纯英文",
        "kind": "communication_preference",
        "triggers": "Spidy, Peter, Peter Parker",
        "importance": 5,
    }))
    assert "已记住" in save_res
    listed = json.loads(asyncio.run(tools["memory.list"].execute("req-m2", {"query": "Spidy交流语言"})).text)
    assert len(listed["items"]) == 1
    short_id = listed["items"][0]["id"]
    with database() as db:
        src_count = db.execute("SELECT count(*) FROM memory_sources WHERE memory_id LIKE ?", (short_id + "%",)).fetchone()[0]
    assert src_count == 1

    # Partial update via dispatch (only content passed) must keep triggers, importance, kind intact!
    partial = asyncio.run(actions.dispatch(
        tools, "req-m3",
        json.dumps({"action": "call", "name": "memory.save", "args": {"memory_id": short_id, "content": "和 Spidy (Peter Parker) 聊天及空间互动全程纯英文"}}),
    ))
    assert "已更新" in partial.text
    updated_row = next(m for m in memory.list_memories("active") if m["id"].startswith(short_id))
    assert updated_row["triggers"] == "Spidy, Peter, Peter Parker"
    assert updated_row["importance"] == 5 and updated_row["kind"] == "communication_preference"

    # Same title with unrelated topic must NOT overwrite existing memory.
    asyncio.run(tools["memory.save"].execute("req-trip1", {"title": "旅行计划", "content": "今年秋天想去京都看红叶"}))
    asyncio.run(tools["memory.save"].execute("req-trip2", {"title": "旅行计划", "content": "明年春天去冰岛看极光"}))
    trips = [m for m in memory.list_memories("active") if m["title"] == "旅行计划"]
    assert len(trips) == 2

    # Atomic claim + write: if write raises, action_receipts rolls back so the same request_id can retry.
    orig_insert = memory_tools.insert_memory
    def boom(*a, **kw):
        raise RuntimeError("simulated disk glitch")
    monkeypatch.setattr(memory_tools, "insert_memory", boom)
    with pytest.raises(RuntimeError):
        asyncio.run(tools["memory.save"].execute("req-retry", {"title": "临时故障测试", "content": "失败后必须允许重试"}))
    monkeypatch.setattr(memory_tools, "insert_memory", orig_insert)
    retry_res = asyncio.run(tools["memory.save"].execute("req-retry", {"title": "临时故障测试", "content": "失败后必须允许重试"}))
    assert "已记住" in retry_res and "不会重复写入" not in retry_res

    # Ordinary chat without explicit save command still produces a candidate (not silently active).
    plain_msg = append_user_message(owner_chat, "我最近很喜欢喝冰美式")["id"]
    clean, cand = memory_extraction.split_candidate(
        '好呀，冰美式很提神。\nMEMORY_CANDIDATE: {"kind":"preference","title":"咖啡偏好","content":"我最近很喜欢喝冰美式"}',
        [{"id": plain_msg, "content": "我最近很喜欢喝冰美式"}],
    )
    assert clean == "好呀，冰美式很提神。" and cand is not None
    with database() as db:
        assert memory_extraction.store_candidate(db, cand[0], cand[1])
    assert any(m["title"] == "咖啡偏好" for m in memory.list_memories("candidate"))
    assert not any(m["title"] == "咖啡偏好" for m in memory.list_memories("active"))

    # Soft delete retains revision history and respects idempotency.
    del_res = asyncio.run(tools["memory.delete"].execute("req-m4", {"memory_id": short_id, "reason": "主人要求忘掉"}))
    assert "已归档删除" in del_res
    assert "不会重复执行" in asyncio.run(tools["memory.delete"].execute("req-m4", {"title": "主人私密备忘"}))
    assert not any(m["title"] == "Spidy交流语言" for m in memory.list_memories("active"))
    assert any(m["title"] == "Spidy交流语言" for m in memory.list_memories("archived"))
    with database() as db:
        revs = db.execute("SELECT reason FROM memory_revisions WHERE memory_id LIKE ? ORDER BY created_at", (short_id + "%",)).fetchall()
    assert len(revs) >= 2 and revs[-1]["reason"] == "主人要求忘掉"


def test_large_archive_and_contact_scaling_without_hard_caps(env, monkeypatch):
    from app.plugins import memory_tools
    from app.services import contacts

    owner_chat = create_conversation("主号缩放")["id"]
    monkeypatch.setenv("CASPER_QQ_CHAT", owner_chat)

    # Seed 540 active memories; oldest ones carry a trigger and a triggerless contact rule.
    old_ts = 1_700_000_000.0
    with database() as db:
        db.execute(
            "INSERT INTO memories(id,kind,title,content,status,importance,confidence,triggers,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("old-trig", "fact", "远古触发记忆", "给 Orion 发消息时附带星图编号", "active", 1, 0.9, "OrionStar", old_ts, old_ts),
        )
        db.execute(
            "INSERT INTO memories(id,kind,title,content,status,importance,confidence,triggers,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("old-rule", "communication_preference", "老朋友约定", "以后跟 Nova 聊天互动都要用简洁短句", "active", 1, 0.9, "", old_ts, old_ts),
        )
        db.executemany(
            "INSERT INTO memories(id,kind,title,content,status,importance,confidence,triggers,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(f"pad-{i}", "fact", f"普通填充{i}", f"无关日常内容第{i}条", "active", 4, 0.9, "", old_ts + 100 + i, old_ts + 100 + i) for i in range(540)],
        )

    # 1) memory.list searches full table before limiting (old 100 cap lifted).
    tools = {a.name: a for a in memory_tools.offer("", [], lambda db: True, chat=owner_chat)}
    found = json.loads(asyncio.run(tools["memory.list"].execute("req-big-list", {"query": "星图编号"})).text)
    assert [m["title"] for m in found["items"]] == ["远古触发记忆"]

    # 2) retrieve_active_memories finds old trigger memory beyond 512 pool cap.
    hits = memory.retrieve_active_memories("今天问下 OrionStar 的事情", limit=5)
    assert any(h["id"] == "old-trig" for h in hits)

    # 3) contact_interaction_rules finds old triggerless rule beyond 128 cap.
    with database() as db:
        rules = memory.contact_interaction_rules(db, "小诺", "他是 Nova，老同学")
    assert "简洁短句" in rules

    # 4) >55 contacts: stable directory stays capped at 30, while contact #56 is dynamically matched & alias-expanded.
    for i in range(55):
        contacts.upsert("10001", contacts.NewContact(
            scene="friend", peer=str(30000 + i), alias=f"Friend{i}", note=f"普通联系人{i}", enabled=True,
        ))
    contacts.upsert("10001", contacts.NewContact(
        scene="friend", peer="39999", alias="XiaoNuo", note="他是 Nova，老同学", enabled=True,
    ))
    with database() as db:
        stable_dir = contacts.owner_directory_context(db, limit=30)
        assert "Friend0" in stable_dir and "XiaoNuo" not in stable_dir and "按需补充" in stable_dir
        dyn_dir = contacts.matched_contacts_context(db, "帮我问下 Nova 最近怎么样", skip=30)
        assert "XiaoNuo" in dyn_dir
        aliases = contacts.contact_aliases_for_query(db, "帮我问下 Nova 最近怎么样")
        assert "XiaoNuo" in aliases
