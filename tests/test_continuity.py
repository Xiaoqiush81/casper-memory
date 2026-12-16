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
    a, b, qq, _tg, _dc, guest = chats
    append_user_message(qq, "想两个头像方案")
    reply = save_reply(qq, "海月或松饼", {"operation_result": "仅受理，未核实"}, [])
    append_user_message(guest, "访客秘密")
    assert not selection(guest)["options"]
    assert [r["id"] for r in selection(a)["options"]] == [qq]
    selection(a, reply["id"])
    append_user_message(qq, "后来又换成猫咪")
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
