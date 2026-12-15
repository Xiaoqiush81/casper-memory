import asyncio

import httpx
import pytest
from fastapi import HTTPException, Response

from app import qq, qq_account
from app import qq_space as space


@pytest.fixture
def protocol(monkeypatch):
    calls = []
    data = {
        "get_login_info": {"user_id": 10001},
        "get_qzone_profile": {"name": "模拟空间", "description": "说明"},
        "get_qzone_msg_list": {
            "total": 2,
            "msglist": [
                {
                    "tid": "opaque",
                    "time": 1,
                    "content": "模拟",
                    "comment_num": 1,
                    "images": ["private-link"],
                    "is_private": True,
                }
            ],
        },
        "get_qzone_msg_detail": {
            "tid": "opaque",
            "content": "全文",
            "comment_num": 1,
            "comments": [
                {
                    "name": "甲",
                    "uin": 10004,
                    "content": "评论",
                    "time": 2,
                    "replies": [{"name": "乙", "uin": 10005, "content": "回复", "time": 3}],
                }
            ],
        },
    }

    def request(req):
        action = req.url.path[1:]
        calls.append(action)
        if action.startswith("get_qzone_"):
            assert b'"target_uin":10001' in req.content
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data[action]})

    monkeypatch.setattr(qq, "owner", lambda: qq.Binding("10001", "10002", "chat"))
    monkeypatch.setattr(qq, "connection", type("Listener", (), {"active": True})())
    monkeypatch.setattr(qq, "status", {"matched": True, "connected": True})
    monkeypatch.setattr(
        qq_account,
        "connection",
        lambda: httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(request)),
    )
    return data, calls


def test_own_space_read_only_and_scoped(protocol):
    data, calls = protocol
    response = Response()
    feed = asyncio.run(space.posts(response, 0))
    assert response.headers["cache-control"] == "no-store"
    assert feed["next"] == 1 and feed["items"][0]["images"] == 1
    assert "private-link" not in str(feed) and "opaque" not in str(feed)
    key = feed["items"][0]["key"]
    detail = asyncio.run(space.detail(response, key, 0, 0))
    assert detail["comments"][0]["replies"][0]["content"] == "回复"
    assert "uin" not in str(detail) and detail["next"] is None
    assert calls[::2] == ["get_login_info"] * 4
    data["get_qzone_msg_detail"]["tid"] = "wrong"
    with pytest.raises(HTTPException):
        asyncio.run(space.detail(response, key, 0, 0))
    data["get_qzone_msg_list"]["msglist"] = []
    with pytest.raises(HTTPException):
        asyncio.run(space.detail(response, key, 0, 0))
    assert calls[-1] == "get_qzone_msg_list"
    assert asyncio.run(space.posts(response, 10))["next"] is None


def test_space_rejects_account_switch_and_invalid_feed(protocol):
    data, calls = protocol
    data["get_login_info"]["user_id"] = 10002
    with pytest.raises(HTTPException):
        asyncio.run(space.posts(Response(), 0))
    assert calls == ["get_login_info"]
    data["get_login_info"]["user_id"] = 10001
    data["get_qzone_msg_list"]["msglist"] = None
    with pytest.raises(HTTPException):
        asyncio.run(space.posts(Response(), 0))
    qq.status["connected"] = False
    with pytest.raises(HTTPException):
        asyncio.run(space.posts(Response(), 0))


def test_directory_filters_owner_duplicates_and_existing_contacts(protocol, tmp_path, monkeypatch):
    from app.db import initialize
    from app.services import contacts

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "p.json"))
    initialize()
    contacts.upsert("10001", contacts.NewContact(scene="friend", peer="10003", alias="已有"))
    data, calls = protocol
    data["get_friend_list"] = [
        {"user_id": i, "remark": "备注", "nickname": "昵称", "extra": "secret"}
        for i in [10001, 10002, 10003, 10004, 10004]
    ]
    data["get_group_list"] = [{"group_id": 10003, "group_name": "模拟群"}]
    for scene, expected in (
        ("friend", {"peer": "10004", "alias": "备注"}),
        ("group", {"peer": "10003", "alias": "模拟群"}),
    ):
        response = Response()
        assert asyncio.run(qq_account.directory(scene, response)) == [expected]
        assert response.headers["cache-control"] == "no-store"
    assert calls == ["get_login_info", "get_friend_list", "get_login_info", "get_group_list"]


@pytest.fixture
def scoped(tmp_path, monkeypatch, protocol):
    from app.db import initialize
    from app.services import contacts

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "p.json"))
    initialize()
    data, _ = protocol
    sent = []

    def request(req):
        import json

        action = req.url.path[1:]
        payload = json.loads(req.content)
        if action not in data:
            sent.append((action, payload))
            if action == "unlike_qzone":
                raise httpx.ReadTimeout("unknown")
        value = data.get(action, {"tid": "opaque", "time": 1})
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": value})

    monkeypatch.setattr(
        qq_account,
        "connection",
        lambda: httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(request)),
    )
    sid = contacts.upsert("10001", contacts.NewContact(scene="friend", peer="10003", alias="模拟"))
    return sid, sent, data


def test_space_private_post_readback_and_no_replay(scoped):
    from uuid import uuid4

    from app import qq_space_actions as actions

    _, sent, data = scoped
    rid = uuid4()
    assert asyncio.run(actions.publish(rid, "test", None)) == {"state": "confirmed"}
    with pytest.raises(HTTPException):
        asyncio.run(actions.publish(rid, "test", None))
    assert sent == [("send_qzone_msg", {"ugc_right": 64, "content": "test"})]
    data["get_qzone_msg_list"]["msglist"][0]["is_private"] = False
    assert asyncio.run(actions.publish(uuid4(), "test", None)) == {"state": "accepted"}


def test_space_friend_scope_and_uncertain_write(scoped):
    from uuid import uuid4

    from app import qq_space_actions as actions
    from app.services import contacts

    sid, sent, data = scoped
    with pytest.raises(HTTPException):
        asyncio.run(space.posts(Response(), 0, sid))

    def access(level):
        contacts.upsert("10001", contacts.Policy(alias="模拟", space=level), sid)

    access("read")
    post = asyncio.run(space.posts(Response(), 0, sid))["items"][0]
    item = actions.Interaction(sid=sid, request_id=uuid4(), action="like", post=post["key"], page=0)
    with pytest.raises(HTTPException):
        asyncio.run(actions.interact(item))
    assert not sent
    access("interact")
    assert asyncio.run(actions.interact(item)) == {"state": "accepted"}
    assert sent[0] == ("like_qzone", {"target_uin": 10003, "abstime": 1, "tid": "opaque"})
    item.action = "unlike"
    item.request_id = uuid4()
    assert asyncio.run(actions.interact(item)) == {"state": "unknown"}
    with pytest.raises(HTTPException):
        asyncio.run(actions.interact(item))
    assert len(sent) == 2
    parent = data["get_qzone_msg_detail"]["comments"][0]
    parent.update(comment_id="0", uin=10006)
    item.action = "comment"
    item.content = "回复"
    item.request_id = uuid4()
    item.reply = space.comment_key(parent)
    asyncio.run(actions.interact(item))
    assert sent[-1][1]["comment_id"] == "0" and sent[-1][1]["comment_uin"] == 10006
    parent["content"] = "已经编辑"
    item.request_id = uuid4()
    with pytest.raises(HTTPException):
        asyncio.run(actions.interact(item))
    assert len(sent) == 3
    access("off")
    with pytest.raises(HTTPException):
        asyncio.run(space.detail(Response(), post["key"], 0, 0, sid))


@pytest.mark.parametrize(
    "case",
    ["off", "private", "owner", "friend", "skip", "unknown", "revoked", "invalid", "switched"],
)
def test_autonomous_space(scoped, monkeypatch, case):
    from types import SimpleNamespace

    from pydantic import ValidationError

    from app import channel_routes
    from app import qq_space_activity as activity
    from app.db import database
    from app.services import contacts

    _sid, sent, data = scoped
    from app.services.conversation_history import create_conversation

    binding = qq.Binding("10001", "10002", create_conversation("QQ test")["id"])
    monkeypatch.setattr(qq, "owner", lambda: binding)
    assert qq.bind_owner()
    friend = contacts.upsert(
        "10001",
        contacts.NewContact(
            scene="friend", peer="10004", alias="模拟", enabled=True, space_reader=True
        ),
    )

    def configure(enabled):
        channel_routes.owner_activity(
            contacts.Policy(alias="主号", auto_space=enabled, start=0, end=24)
        )

    configure(case != "off")
    calls = []

    async def generate(settings, history, system):
        calls.append(history)
        assert "10004" not in str(history) and "模拟" in str(history)
        if case == "revoked":
            configure(False)
        if case == "switched":
            data["get_login_info"]["user_id"] = 10007
        readers = {
            "private": [],
            "friend": [friend, 0, friend],
            "unknown": [9999],
            "invalid": ["0"],
        }.get(case, [0])
        import json

        content = "SKIP" if case == "skip" else json.dumps({"readers": readers, "content": "测试"})
        return SimpleNamespace(
            content=content,
            provider="demo",
            model="demo",
            input_tokens=5,
            output_tokens=6,
            cached_input_tokens=0,
        )

    monkeypatch.setattr(
        activity, "active_chat_settings", lambda: SimpleNamespace(provider="codex-cli")
    )
    monkeypatch.setattr(activity, "generate_reply", generate)
    monkeypatch.setattr(activity, "record_usage", lambda *args, **kwargs: None)
    if case in ("revoked", "switched", "invalid"):
        with pytest.raises(ValidationError if case == "invalid" else HTTPException):
            asyncio.run(activity.consider(binding))
    else:
        asyncio.run(activity.consider(binding))
    asyncio.run(activity.consider(binding))
    assert len(calls) == int(case != "off")
    if case == "private":
        assert sent == [("send_qzone_msg", {"content": "测试", "ugc_right": 64})]
    elif case in ("owner", "friend"):
        assert sent == [
            (
                "send_qzone_msg",
                {
                    "content": "测试",
                    "ugc_right": 16,
                    "target_uins": [10002] if case == "owner" else [10004, 10002],
                },
            )
        ]
        with database() as db:
            assert activity.today(db, binding.account) == "accepted"
    else:
        assert not sent
