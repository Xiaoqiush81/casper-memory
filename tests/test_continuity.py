import pytest

from app.config import get_settings
from app.db import database, initialize
from app.services.continuity import exchange, selection
from app.services.conversation_history import (
    append_user_message,
    create_conversation,
    recent_history,
    save_reply,
    update_conversation_record,
)
from app.services.turn_context import prepare_context


@pytest.fixture
def chats(tmp_path, monkeypatch):
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    monkeypatch.setenv("CASPER_CROSS_WINDOW_RECALL", "1")
    monkeypatch.setattr("app.bots.configured_bots", lambda: {"telegram": "22222", "discord": "33333"})
    initialize()
    ids = [
        create_conversation(name)["id"]
        for name in ("A", "B", "QQ", "Telegram", "Discord", "好友")
    ]
    with database() as db:
        for i, (account, chat) in enumerate(
            zip(["11111", "telegram:22222", "discord:33333", "11111"], ids[2:]), 1
        ):
            db.execute(
                "INSERT INTO channel_sessions(id,account,scene,peer,chat,enabled) VALUES(?,?,'friend',?,?,1)",
                (i, account, str(10000 + i), chat),
            )
            if i in (2, 3):
                db.execute(
                    "INSERT INTO bot_links(account,owner_session) VALUES(?,?)",
                    (account, i),
                )
            db.execute(
                "UPDATE conversations SET cross_recall=? WHERE id=?", (i == 1, chat)
            )
    for key, val in {
        "ENABLED": "1", "ACCOUNT": "11111", "PEER": "10001", "CHAT": ids[2]
    }.items():
        monkeypatch.setenv("CASPER_QQ_" + key, val)
    return ids


def ask(chat, text):
    append_user_message(chat, text)
    return prepare_context(chat, text, recent_history(chat), [], [], get_settings())


def test_chinese_index_tracks_edits_and_deletes(chats):
    chat = chats[0]
    mid = append_user_message(chat, "主题是海月")["id"]

    def matches(term):
        with database() as db:
            return db.execute(
                """SELECT m.id FROM history_terms t JOIN messages m ON m.rowid=t.rowid
                WHERE history_terms MATCH ?""",
                (term,),
            ).fetchone()

    assert matches("海月")[0] == mid
    with database() as db:
        db.execute("UPDATE messages SET content='改成松饼' WHERE id=?", (mid,))
    assert not matches("海月") and matches("松饼")[0] == mid
    with database() as db:
        db.execute("DELETE FROM messages WHERE id=?", (mid,))
    assert not matches("松饼")


def test_only_selected_window_sees_snapshot(chats, monkeypatch):
    a, b, qq, tg, dc, guest = chats
    append_user_message(qq, "想两个头像方案")
    reply = save_reply(qq, "海月或松饼", {"operation_result": "仅受理，未核实"}, [])
    append_user_message(guest, "访客秘密")
    assert not selection(guest)["options"]
    options = {r["id"]: r["anchor"] for r in selection(a)["options"]}
    assert options == {qq: reply["id"], tg: None, dc: None}
    assert not exchange(a, "telegram")
    selection(a, reply["id"])
    append_user_message(qq, "后来又换成猫咪")
    assert selection(a)["snapshot"] == reply["id"]
    ctx = ask(a, "第二个")
    assert all(x in str(ctx.history) for x in ["松饼", "仅受理"])
    assert "猫咪" not in str(ctx.history)
    assert "松饼" not in str(ask(b, "第二个").history)
    assert len(recent_history(a)) == len(recent_history(b)) == 1
    assert len(recent_history(qq)) == 3
    assert "松饼" in ctx.lookup("@qq")
    assert "访客秘密" not in ctx.lookup("@qq")
    monkeypatch.setenv("CASPER_CROSS_WINDOW_RECALL", "0")
    assert not exchange(a)
    monkeypatch.setenv("CASPER_CROSS_WINDOW_RECALL", "1")
    selection(a, "")
    assert not exchange(a)


def test_owner_chats_do_not_inherit_home_questions(chats, monkeypatch):
    from app.services import recall

    a, _, qq, tg, dc, _guest = chats
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "life")
    old = append_user_message(a, "暗号是什么！")
    monkeypatch.setattr(recall, "semantic_match", lambda q, rows: dict(rows[0], semantic_score=0.9))
    for chat, word in ((qq, "松饼"), (tg, "鸡蛋"), (dc, "芒果")):
        ctx = ask(chat, "暗号是" + word)
        assert old["content"] not in str(ctx.history)
        assert old["id"] not in str(ctx.stats["parts"])
        assert old["content"] in ctx.lookup("@home")
    monkeypatch.setattr("app.bots.configured_bots", lambda: {"discord": "99999"})
    assert not exchange(a, "telegram") and not exchange(a, "discord")


def test_explicit_source_takes_priority_over_other_windows(chats, monkeypatch):
    a, b, _, tg, dc, _guest = chats
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "time,life")
    old = append_user_message(b, "早餐暗号是栗子，明天要去看牙")
    for source, code in ((tg, "鸡蛋"), (dc, "芒果")):
        msg = append_user_message(source, "早餐暗号是" + code)
        selection(a, msg["id"])
        ctx = ask(a, "早餐暗号是什么？")
        assert code in str(ctx.history)
        assert "栗子" not in str(ctx.history)
        assert "栗子" not in ctx.lookup("早餐暗号")
        assert old["id"] not in str(ctx.stats["parts"])
        assert not ctx.stats["cross_window_chars_sent"]
    selection(a, "")
    assert "栗子" in str(ask(a, "早餐暗号").history)


def test_split_experience_and_cooldown(chats, monkeypatch):
    from app.services import recall

    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "life")
    a, b, *_ = chats
    start = append_user_message(a, "昨天早上吃了个烤红薯")
    follow = append_user_message(a, "烫到舌头了")
    append_user_message(a, "现在已经好了")

    def similar(query, rows):
        for row in rows:
            if row["id"] == start["id"]:
                return dict(row, semantic_score=0.76)

    monkeypatch.setattr(recall, "semantic_match", similar)
    ctx = ask(b, "早饭吃了个烤地瓜")
    assert "烫到舌头了" in str(ctx.history) and "现在已经好了" in str(ctx.history)
    assert str(ctx.history).count("昨天早上吃了个烤红薯") == 1
    assert any(follow["id"] in p["sources"] for p in ctx.stats["parts"])
    save_reply(b, "慢慢吃", {"context_stats": ctx.stats}, [])
    assert "烫到舌头了" not in str(ask(b, "早饭还是烤地瓜").history)
    update_conversation_record(a, cross_recall=False)
    assert "烤红薯" not in str(ask(b, "早饭又是烤地瓜").history)


def test_symmetric_explicit_owner_read_and_revocation(chats):
    a, b, qq, tg, dc, _guest = chats
    for chat in (qq, tg, dc):
        append_user_message(chat, "主号测试")
    for chat in (qq, tg, dc):
        assert {r["id"] for r in selection(chat)["options"]} == {qq, tg, dc} - {chat}
    ctx = ask(a, "随便聊聊")
    assert "主号测试" in ctx.lookup("@telegram")
    with database() as db:
        db.execute("UPDATE bot_links SET owner_session=NULL")
    assert "主号测试" not in ctx.lookup("@telegram")
    update_conversation_record(b, cross_recall=False)
    msg = append_user_message(b, "不许共享")
    with pytest.raises(ValueError):
        selection(a, msg["id"])


def test_owner_task_feed_follows_bindings_without_copying_messages(chats):
    import json
    from app import people
    from app.services import contacts

    _, _, qq, tg, dc, guest = chats
    reply = save_reply(qq, "编译成功，测试未通过", {}, [])["id"]
    with database() as db:
        for peer, chat, state, details in [
            ("10001", qq, "sent", {"delegation": True, "reply_id": reply}),
            ("10004", guest, "generating", {"phase": "git"}),
        ]:
            db.execute("INSERT INTO qq_receipts(account,peer,event_id,state) VALUES('11111',?,'a',?)",
                       (peer, state))
            db.execute("INSERT INTO qq_events(account,peer,event_id,chat,arrived,details) VALUES('11111',?,'a',?,unixepoch(),?)",
                       (peer, chat, json.dumps(details)))
        db.execute("INSERT INTO bot_deliveries(session,remote,state,phase) VALUES(2,'1','running','review')")
        db.execute("INSERT INTO bot_deliveries(session,remote,state,payload) VALUES(3,'2','queued',?)",
                   (json.dumps({"event": {"text": "/委派 测试"}}),))
        for sid in [1, 2, 3]:
            text = contacts.task_result(db, sid, None)
            assert "Telegram" in text and "正在核对" in text and "Discord" in text and "排队" in text
            assert "推送" not in text and "编译成功" not in text
        db.execute("DELETE FROM bot_deliveries")
        status = contacts.task_result(db, 2, None)
        assert "QQ" in status and "回复已发出" in status and "编译成功" not in status
    assert people.tasks()[0]["result"] == "编译成功，测试未通过"
    assert not recent_history(tg) and not recent_history(dc)
    with database() as db:
        db.execute("UPDATE channel_sessions SET enabled=0 WHERE id=1")
        assert "QQ" not in contacts.task_result(db, 2, None)
        db.execute("INSERT INTO bot_deliveries(session,remote,state,metrics) VALUES(3,'3','sent',?)",
                   (json.dumps({"delegation": True, "reply_id": reply}),))
    assert "result" not in people.tasks()[0]  # A foreign message id cannot disclose another chat.
    with database() as db:
        db.execute("UPDATE bot_links SET owner_session=NULL")
    assert not people.tasks()
