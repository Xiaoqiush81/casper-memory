import asyncio
import json
from datetime import datetime, timedelta

import pytest

from app import push_routes
from app.db import database, initialize
from app.plugins import proactive
from app.services import runtime, streaming
from app.services.activity import Activity, blocked, counts
from app.services.conversation_history import create_conversation, message_page, save_reply, change_message
from app.services.orchestration import SupervisedReply
from app.services.providers import ProviderReply
from app.services.reply_style import ReplyStyle


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "life")
    monkeypatch.setenv("CASPER_SEMANTIC", "0")
    initialize(tmp_path / "casper.db")
    return create_conversation("test")["id"]


def test_activity_clock_and_legacy_limit(chat):
    now = datetime(2026, 12, 14, 23)
    rules = Activity(start=22, end=2)
    assert not rules.quiet(now) and not rules.quiet(now + timedelta(hours=2))
    assert rules.quiet(now + timedelta(hours=3))
    assert Activity(start=22, end=2, paused_until=now.timestamp()+5).quiet(now)
    with database() as db:
        db.execute("INSERT INTO runtime_preferences VALUES ('proactive_attempt', '2026-12-14')")
        assert blocked(db, rules, now, chat) == "今日尝试已达上限"
        assert counts(db, now + timedelta(days=1)) == (0, 0)


def test_minute_windows_and_all_day(chat):
    now = datetime(2026, 12, 14, 23, 45)
    legacy = Activity.model_validate_json('{"start":9,"end":21}')
    assert legacy.quiet(now) and not legacy.all_day
    rules = Activity(start=23, start_minute=45, end=0, end_minute=15)
    assert rules.quiet(now - timedelta(seconds=1))
    assert not rules.quiet(now) and not rules.quiet(now + timedelta(minutes=29))
    assert rules.quiet(now + timedelta(minutes=30))
    assert not Activity(start=23, start_minute=40, end=23, end_minute=50).quiet(now)
    with pytest.raises(ValueError):
        Activity(start=0, end=0)
    with pytest.raises(ValueError):
        Activity(end_minute=60)
    rules = Activity(all_day=True, start=0, end=0)
    assert all(not rules.quiet(now + timedelta(minutes=i)) for i in range(1440))
    assert Activity(all_day=True, paused_until=now.timestamp()+60).quiet(now)
    with database() as db:
        db.execute("INSERT INTO activity_attempts(day,started) VALUES (?,?)", ("2026-12-14", now.timestamp()))
        assert blocked(db, rules, now, chat) == "今日尝试已达上限"


def test_activity_settings_round_trip(chat):
    from app.plugin_routes import Preferences, save_preferences, settings
    rules = Activity(start=22, start_minute=15, end=6, end_minute=40, all_day=True)
    save_preferences(Preferences(activity=rules, bubbles=2))
    result = settings()
    assert result["activity"]["rules"] == rules.model_dump()
    assert result["check_in_chat"] is None


def test_free_activity_does_not_double_publish(chat, monkeypatch):
    from app.services.chat_engine import set_active_engine
    set_active_engine("codex")
    proactive.configure(chat)
    runtime.append_user_message(chat, "早")
    save_reply(chat, "早", {}, [])
    now = datetime.now().replace(hour=12)
    monkeypatch.setattr(proactive, "datetime", type("Clock", (), {"now": lambda: now}))
    with database() as db:
        db.execute("UPDATE conversations SET updated_at=0")
        db.execute("INSERT INTO runtime_preferences VALUES ('activity', ?)",
                   (Activity(mode="free", limit=3).model_dump_json(),))
        db.execute("INSERT INTO runtime_preferences VALUES ('bubbles', '3')")
    calls = []
    async def generate(*args):
        calls.append(1)
        await asyncio.sleep(0)
        return ProviderReply("咪\n[[BUBBLE]]\n在嘛", "codex-cli", "test", 40, 10)
    monkeypatch.setattr(proactive, "generate_reply", generate)
    async def race():
        return await asyncio.gather(proactive.check_in(), proactive.check_in())
    assert asyncio.run(race()).count(chat) == 1
    assert message_page(chat)[-1]["metadata"]["breaks"] == [1]
    with database() as db:
        assert counts(db, now) == (1, 1)
        db.execute("UPDATE conversations SET updated_at=0")
    now += timedelta(hours=2)
    assert not asyncio.run(proactive.check_in()) and len(calls) == 1


def test_device_privacy_and_caption(chat, monkeypatch):
    payloads = {}
    monkeypatch.setattr(push_routes, "signing_key", lambda: None)
    def send(subscription_info, data, **kwargs):
        payloads[subscription_info["endpoint"]] = json.loads(data)
    monkeypatch.setattr(push_routes, "webpush", send)
    for mode in ("private", "casper", "preview"):
        url = "https://web.push.apple.com/" + mode
        sub = push_routes.Subscription(endpoint=url, keys={"p256dh":"key","auth":"test"})
        assert push_routes.subscribe(sub)["style"] == "private"
        push_routes.change_style(push_routes.PushStyle(endpoint=url, style=mode))
        assert push_routes.subscribe(sub)["style"] == mode
    async def generate(settings, history, system, **kwargs):
        assert "PUSH_TEXT:" in system
        return SupervisedReply(ProviderReply("你好🐷\n[[BUBBLE]]\n好久不见\nPUSH_TEXT: 咪！", "demo", "test"))
    monkeypatch.setattr(runtime, "generate_supervised_reply", generate)
    with database() as db:
        db.execute("INSERT INTO runtime_preferences VALUES ('bubbles', '2')")
    result = asyncio.run(runtime.run_turn(chat, "测试"))
    message = result.message
    assert message["breaks"] == [4] and message["content"] == "你好🐷\n\n好久不见"
    assert len(message_page(chat)) == 2
    assert message_page(chat)[-1]["metadata"]["breaks"] == message["breaks"]
    assert push_routes.deliver(chat, message=message, caption=result.caption) == 3
    assert [p.get("body") for p in payloads.values()] == [None, "咪！", "你好🐷 好久不见"]
    assert all(p["id"] == message["id"] for p in payloads.values())
    change_message(chat, message["id"], "改过")
    assert "breaks" not in message_page(chat)[-1]["metadata"]


def test_public_preview_and_fences():
    text = "早安\n[[BUBBLE]]\n咪\nPUSH_TEXT: https://example.com"
    visible = []
    token = streaming._output.set(visible.append)
    try:
        emit = streaming.preview_sink()
        for c in text:
            emit(c)
        assert "".join(visible) == "早安\n\n咪"
    finally:
        streaming._output.reset(token)
    style = ReplyStyle(3, True)
    assert style.parse(text) == ("早安\n\n咪", [2], "")
    code = "~~~txt\n[[BUBBLE]]\nPUSH_TEXT: example\n~~~"
    assert style.parse(code) == (code, [], "")


def test_incremental_summary_rechecks_scope_and_edits(chat):
    from app.plugins.summary import provide, _cached_fragments
    first = runtime.append_user_message(chat, "封面决定用海盐蓝。")
    for i in range(110):
        runtime.append_user_message(chat, f"日常闲聊 {i}")
    cursor = runtime.append_user_message(chat, "继续")["id"]
    part = provide(chat, cursor, "", 200)
    assert first["id"] in part.sources and "海盐蓝" in part.text
    hits = _cached_fragments.cache_info().hits
    change_message(chat, first["id"], "封面改为浅紫色。")
    edited = provide(chat, cursor, "", 200)
    assert "海盐蓝" not in edited.text and "浅紫色" in edited.text
    assert _cached_fragments.cache_info().hits > hits
    change_message(chat, first["id"], None)
    assert provide(chat, cursor, "", 200) is None

def test_chat_paragraphs_and_marker_limits():
    style = ReplyStyle(2)
    assert style.parse("你好🐷\n\n回家啦？") == ("你好🐷\n\n回家啦？", [4], "")
    assert style.parse("早安\n\n吃饭啦？\n\n等你。")[1] == [2]
    assert style.parse("[[BUBBLE]]\n咪\n[[BUBBLE]]\n[[BUBBLE]]\n见到你啦")[1] == [1]
    for text in ["一句话。第二句。", "好呀\n\n(ﾟωﾟ)", "示例\n\nhttps://example.org",
                 "1. 原因\n\n2. 方法", "第一行\n第二行\n\n末尾", "~~~txt\n\n你好\n~~~"]:
        assert style.parse(text) == (text, [], "")
    assert ReplyStyle(1).parse("早安\n\n吃饭啦？")[1] == []
