import asyncio
import json
from datetime import datetime, timedelta

import pytest

from app import push_routes
from app.db import database, initialize
from app.plugins import proactive
from app.services import runtime, streaming
from app.services.activity import Activity, blocked, browse_count, counts, recent_web_greeting
from app.services.conversation_history import append_user_message, create_conversation, message_page, save_reply, change_message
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


def test_unlimited_activity_keeps_interval_and_counts(chat):
    now = datetime.now()
    rules = Activity(all_day=True, limit=0)
    with pytest.raises(ValueError):
        Activity(limit=-1)
    with database() as db:
        db.execute("UPDATE conversations SET updated_at=0")
        db.execute("INSERT INTO activity_attempts(day,started) VALUES (?,?)",
                   (now.date().isoformat(), now.timestamp()))
        assert blocked(db, rules, now, chat) == "联系间隔内"
        assert not blocked(db, rules, now + timedelta(minutes=rules.cooldown), chat)
        assert counts(db, now) == (1, 0)


@pytest.mark.parametrize("limit", [0, 8, 24])
def test_activity_settings_round_trip(chat, limit):
    from app.plugin_routes import Preferences, save_preferences, settings
    rules = Activity(start=22, start_minute=15, end=6, end_minute=40, all_day=True, limit=limit)
    save_preferences(Preferences(activity=rules, bubbles=2))
    result = settings()
    assert result["activity"]["rules"] == rules.model_dump()
    assert result["check_in_chat"] is None


def test_free_activity_does_not_double_publish(chat, monkeypatch):
    from app.services.chat_engine import set_active_engine
    set_active_engine("codex")
    proactive.configure(chat)
    append_user_message(chat, "早")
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
    first = append_user_message(chat, "封面决定用海盐蓝。")
    for i in range(110):
        append_user_message(chat, f"日常闲聊 {i}")
    cursor = append_user_message(chat, "继续")["id"]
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


def test_natural_bubbles_and_qq_citation_cleaning():
    from app.qq_delivery import qq_text, wants_sources
    from app.services.reply_style import bubbles

    # Natural mode (0) supports >4 bubbles and splits long dense chat paragraphs.
    six = "\n[[BUBBLE]]\n".join(f"第{i}条消息" for i in range(1, 7))
    body, breaks, _ = ReplyStyle(0).parse(six)
    assert len(list(bubbles({"content": body, "breaks": breaks}))) == 6

    dense = ("今天出门去公园散步了，风特别舒服，太阳也暖洋洋的。" * 4) + ("晚上打算回家煮一锅番茄牛腩，顺便把之前没看完的电影补完。" * 3)
    dbody, dbreaks, _ = ReplyStyle(0).parse(dense)
    assert len(dbreaks) >= 1
    assert ReplyStyle(1).parse(dense)[1] == []

    # Inline web-search citations are stripped by default, or moved neatly to the end on request.
    cited = "今天北京晴转多云 ([中国天气网](https://www.weather.com.cn/?utm_source=openai))。最高气温 18 度（[新浪天气](https://weather.sina.com.cn/a)）。"
    assert qq_text(cited) == "今天北京晴转多云。最高气温 18 度。"
    with_sources = qq_text(cited, keep_sources=True)
    assert with_sources.startswith("今天北京晴转多云。最高气温 18 度。\n\n参考来源：\n")
    assert "中国天气网 https://www.weather.com.cn/" in with_sources
    assert "utm_source" not in with_sources
    assert not wants_sources("今天北京天气怎么样")
    assert wants_sources("查一下今天北京天气，顺便附来源链接")


@pytest.fixture
def quiet_rooms(chat, monkeypatch):
    from app.plugins import group_glance
    monkeypatch.setenv("CASPER_QQ_ACCOUNT", "11111")
    monkeypatch.setattr(group_glance, "_pending", {})
    monkeypatch.setattr(group_glance, "_topic", None)
    with database() as db:
        db.execute("UPDATE conversations SET updated_at=0")
        db.execute("INSERT INTO runtime_preferences VALUES ('activity', ?)",
                   (Activity(mode="chat", all_day=True).model_dump_json(),))
    return group_glance


def test_idle_history_read_once_and_trace_without_chat_text(quiet_rooms, monkeypatch):
    from app import qq, qq_account
    from app.services import contacts
    from app.services.channel_log import read_logs

    monkeypatch.setenv("CASPER_QQ_ENABLED", "1")
    monkeypatch.setattr(qq, "status", {"connected":True,"matched":True})
    contacts.upsert("11111", contacts.NewContact(
        scene="group", alias="绘画群", peer="20001", enabled=True, trigger="glance"))
    calls = []

    async def fetch(action, params):
        assert action == "get_group_msg_history" and params["group_id"] == 20001
        return {"messages":[dict(group_id=20001, message_id=7, user_id=20202, time=1,
            message=[{"type":"text","data":{"text":"练习水彩"}}])]}

    async def read(texts):
        calls.append(texts)
        return "水彩"

    monkeypatch.setattr(qq_account, "read_account", fetch)
    monkeypatch.setattr(quiet_rooms, "read", read)
    asyncio.run(proactive.browse())
    with database() as db:
        db.execute("UPDATE activity_attempts SET started=started-3600 WHERE kind='browse'")
    asyncio.run(proactive.browse())
    rows = read_logs("11111", source="activity", q="绘画群")["items"]
    assert [r["state"] for r in rows] == ["unchanged","ready"]
    assert len(calls) == 1 and rows[1]["count"] == 1 and rows[1]["elapsed"] >= 0
    assert "练习水彩" not in str(rows)


def test_idle_glance_stays_private_and_respects_recall(chat, monkeypatch, quiet_rooms):
    from app import channel_routes, qq
    from app.plugins import group_glance
    from app.services import contacts
    from app.services.chat_engine import set_active_engine
    from app.services.codex_runner import CodexResult, CodexRunner

    set_active_engine("codex")
    proactive.configure(chat)
    append_user_message(chat, "小家私事")
    save_reply(chat, "私聊内容", {}, [])
    user = qq.owner()
    room = contacts.NewContact(scene="group", alias="音乐", peer="12345",
                               enabled=True, trigger="glance", remember=False)
    sid = contacts.upsert(user.account, room)
    with pytest.raises(ValueError):
        contacts.Policy(alias="音乐", trigger="glance", proactive=True)

    def post(mid, body):
        event = dict(post_type="message", self_id=11111, message_type="group", user_id=20202,
                     group_id=12345, message_id=mid, sender={"card": "群友名字"},
                     message=[{"type": "at", "data": {"qq": "11111"}},
                              {"type": "text", "data": {"text": body}}])
        assert qq.route(user, event) is None

    calls = []

    def read(self, prompt, **options):
        assert options["isolated"] and options["sandbox"] == "read-only"
        assert "最后一首" in prompt and "太早的消息" not in prompt
        assert all(s not in prompt for s in ("小家私事", "私聊内容", "群友名字", "20202"))
        calls.append("read")
        return CodexResult("游戏原声")

    async def greet(settings, history, system):
        prompt = "\n".join(m["content"] for m in history)
        assert "游戏原声" in prompt and "私聊内容" in prompt
        assert "最后一首" not in prompt and "群友名字" not in prompt
        calls.append("greet")
        if len(calls) > 2:
            qq.recall_notice(dict(self_id=11111, notice_type="group_recall",
                                  user_id=20202, group_id=12345, message_id=51), user.account)
        return ProviderReply("最近喜欢什么游戏原声？", "codex-cli", "test", 30, 10)

    monkeypatch.setattr(CodexRunner, "run", read)
    monkeypatch.setattr(proactive, "generate_reply", greet)
    with database() as db:
        db.execute("UPDATE runtime_preferences SET value=? WHERE key='activity'",
                   (Activity(mode="chat", all_day=True, limit=4, wait_reply=False).model_dump_json(),))
    post(1, "太早的消息")
    for i in range(2, 22):
        post(i, "最后一首")
    asyncio.run(proactive.browse())
    assert not asyncio.run(proactive.check_in()) and not calls
    with database() as db:
        db.execute("UPDATE conversations SET updated_at=0")
    asyncio.run(proactive.browse())
    assert calls == ["read"] and len(message_page(chat)) == 2
    assert asyncio.run(proactive.check_in()) == chat
    assert calls == ["read", "greet"]
    with database() as db:
        assert not group_glance.take_topic(db)
        assert counts(db, datetime.now()) == (1, 1)
        assert browse_count(db, datetime.now()) == 1
    assert not channel_routes.contact_history(sid)
    post(51, "最后一首")
    with database() as db:
        db.execute("UPDATE conversations SET updated_at=0")
        db.execute("UPDATE activity_attempts SET started=0")
    asyncio.run(proactive.browse())
    assert not asyncio.run(proactive.check_in())
    assert calls == ["read", "greet"] * 2
    assert len(message_page(chat)) == 3
    from app.plugin_routes import Preferences, save_preferences
    post(52, "最后一首")
    save_preferences(Preferences(activity=Activity(browse=False), bubbles=2))
    post(53, "关闭期间")
    save_preferences(Preferences(activity=Activity(browse=True), bubbles=2))
    with database() as db:
        assert not group_glance.take(db)
    post(54, "最后一首")
    channel_routes.edit_contact(sid, contacts.Policy(alias="音乐", trigger="observe", enabled=True))
    with database() as db:
        assert not group_glance.take(db)


def test_idle_glance_rotates_rooms_and_skips_empty_or_expired_batches(chat, monkeypatch, quiet_rooms):
    from app.plugins import group_glance
    from app.services import contacts
    from app.services.codex_runner import CodexResult, CodexRunner

    rooms = [contacts.upsert("11111", contacts.NewContact(
        scene="group", alias="模拟群", peer=str(20000+i), enabled=True, trigger="glance"
    )) for i in range(2)]
    calls = []

    def read(self, prompt, **options):
        calls.append(prompt)
        return CodexResult("SKIP" if len(calls) == 1 else "合唱")

    monkeypatch.setattr(CodexRunner, "run", read)

    def tick():
        with database() as db:
            db.execute("UPDATE activity_attempts SET started=0 WHERE kind='browse'")
        asyncio.run(proactive.browse())
        with database() as db:
            return group_glance.take_topic(db)

    one, two = rooms
    group_glance.offer(one, "0", "早前的消息")
    group_glance._pending[one]["0"] = (-3601, "早前的消息")
    group_glance.offer(two, "1", "唱歌")
    group_glance.offer(two, "2", "撤回")
    group_glance.discard(two, "2")
    assert not tick()
    assert len(calls) == 1 and "唱歌" in calls[0] and "撤回" not in calls[0]
    group_glance.offer(one, "3", "第一个群")
    group_glance.offer(two, "4", "第二个群")
    assert tick().session == one
    group_glance.offer(one, "5", "又有新消息")
    assert tick().session == two
    assert "第二个群" not in calls[1] and "第一个群" not in calls[2]
    with database() as db:
        db.execute("INSERT INTO runtime_preferences VALUES ('qq_paused:11111','1')")
    assert not tick() and len(calls) == 3


def test_quiet_activity_has_its_own_clock_and_never_contacts_anyone(chat, quiet_rooms, monkeypatch):
    from app.services import contacts
    from app.services.activity import snapshot

    sid = contacts.upsert("11111", contacts.NewContact(
        scene="group", alias="音乐", peer="22334", enabled=True, trigger="glance"))
    calls = []

    async def read(texts):
        calls.append(texts)
        with database() as db:
            assert not recent_web_greeting(db, datetime.now())
        return "游戏音乐"

    monkeypatch.setattr(quiet_rooms, "read", read)
    assert not proactive.target()
    asyncio.run(proactive.browse())
    assert snapshot(None)["browsed"] == 0
    quiet_rooms.offer(sid, "1", "音乐")
    asyncio.run(proactive.browse())
    assert snapshot(None)["browsed"] == 1 and snapshot(None)["attempts"] == 0
    quiet_rooms.offer(sid, "2", "合唱")
    asyncio.run(proactive.browse())
    assert calls == [["音乐"]]

    def configure(**options):
        with database() as db:
            db.execute("UPDATE runtime_preferences SET value=? WHERE key='activity'",
                       (Activity(all_day=True, **options).model_dump_json(),))

    proactive.configure(chat)
    with database() as db:
        db.execute("UPDATE activity_attempts SET started=0")
        db.execute("INSERT INTO activity_attempts(day,started,outcome) VALUES (?,0,'skipped')",
                   (datetime.now().date().isoformat(),))
    for options in [dict(browse_limit=1), dict(browse=False), dict(paused_until=datetime.now().timestamp()+60)]:
        configure(**options)
        asyncio.run(proactive.browse())
        assert len(calls) == 1
    configure(browse_limit=0)
    assert snapshot(chat)["status"] == "今日尝试已达上限"
    asyncio.run(proactive.browse())
    assert not asyncio.run(proactive.check_in())
    assert calls == [["音乐"], ["合唱"]]
    assert snapshot(chat)["browsed"] == 2 and not message_page(chat)
    quiet_rooms.discard(sid, "2")
    with database() as db:
        assert not quiet_rooms.take_topic(db)


def test_chat_with_backtick_emoticon_and_hard_break():
    style = ReplyStyle(4)
    for first in ("好呀 (´･ω･\x60)", "看一下 \x60demo.py\x60"):
        for sep in ("  \n", "\n\n"):
            assert style.parse(first + sep + "等你呀")[1] == [len(first)]
