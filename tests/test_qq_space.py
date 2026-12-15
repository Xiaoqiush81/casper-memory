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
