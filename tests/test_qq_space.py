import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException, Response

from app import qq, qq_account
from app import qq_space as space
from app.services.conversation_history import recent_history
from app.services.reply_style import ReplyStyle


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
        if action not in data or action == "send_private_msg":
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


def test_space_owner_post_and_no_replay(scoped):
    from uuid import uuid4

    from app import qq_space_actions as actions

    _, sent, data = scoped
    rid = uuid4()
    assert asyncio.run(actions.publish(rid, "owner", "test", None)) == {"state": "accepted"}
    with pytest.raises(HTTPException):
        asyncio.run(actions.publish(rid, "owner", "test", None))
    assert sent == [("send_qzone_msg", {"ugc_right": 16, "target_uins": [10002], "content": "test"})]
    with pytest.raises(HTTPException):
        asyncio.run(actions.publish_post(uuid4(), "10001", "test", ()))
    assert len(sent) == 1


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
    ["off", "empty", "extra", "owner", "friend", "skip", "unknown", "revoked", "invalid", "switched", "public", "friends"],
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
    if case in ("public", "friends"):
        from app import qq_controls
        qq_controls.save(qq_controls.Controls(audience=case))
    calls = []

    async def generate(settings, history, system):
        calls.append(history)
        assert "10004" not in str(history)
        assert ("模拟" in str(history)) == (case not in ("public", "friends"))
        if case == "revoked":
            configure(False)
        if case == "switched":
            data["get_login_info"]["user_id"] = 10007
        readers = {
            "empty": [],
            "extra": [friend],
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
    if case in ("public", "friends"):
        assert sent == [("send_qzone_msg", {"content":"测试", "ugc_right":1 if case=="public" else 4})]
    elif case in ("empty", "owner", "friend", "extra"):
        assert sent == [
            (
                "send_qzone_msg",
                {
                    "content": "测试",
                    "ugc_right": 16,
                    "target_uins": [10002] if case in ("empty", "owner") else [10004, 10002],
                },
            )
        ]
        with database() as db:
            assert activity.today(db, binding.account) == "accepted"
        from app.plugins.space_tools import Space
        view = Space(binding, lambda db: True)
        page, _ = asyncio.run(view.page("记录", {"keyword": "测试"}, None))
        assert page["近期操作"][0]["summary"] == "测试"
        assert page["近期操作"][0]["autonomous"]
        page, _ = asyncio.run(view.page("记录", {"keyword": "不匹配"}, None))
        assert not page["近期操作"]
    else:
        assert not sent


@pytest.fixture
def owner_chat(scoped, monkeypatch, tmp_path):
    from pathlib import Path
    from uuid import uuid4
    from app.services.codex_runner import CodexResult, CodexRunner

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))

    def render(self, prompt, **kwargs):
        assert kwargs == {"sandbox": "read-only", "isolated": True}
        assert "image_gen" in prompt
        thread = str(uuid4())
        folder = tmp_path / "generated_images" / thread
        folder.mkdir(parents=True)
        fixture = Path(__file__).parents[1] / "app/static/icon-180.png"
        (folder / "exec-test.png").write_bytes(fixture.read_bytes())
        return CodexResult("OK", thread)

    monkeypatch.setattr(CodexRunner, "run", render)
    from app.services import runtime
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    _, sent, _ = scoped
    binding = qq.Binding("10001", "10002", create_conversation("测试小号")["id"])
    monkeypatch.setattr(qq, "owner", lambda: binding)
    monkeypatch.setenv("CASPER_QQ_ENABLED", "1")
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "space")
    assert qq.bind_owner()
    decisions = []

    async def decide(settings, history, system, **kwargs):
        current = history[-1]["content"]
        if "space.publish" not in kwargs.get("menu", system) or current.endswith(
            ("别发空间", "是什么意思？", "会写什么", "发空间」", "参考]\n帮我发空间")
        ):
            return SupervisedReply(ProviderReply("普通聊天", "demo", "demo"))
        if '"tools"' in system:
            return SupervisedReply(
                ProviderReply('{"tools":["space.publish"]}', "demo", "demo")
            )
        assert kwargs["worker_mode"] == "disabled" and kwargs["lookup"] is None
        assert "MEMORY_CANDIDATE" not in system
        decisions.append(history)
        return SupervisedReply(
            ProviderReply(
                json.dumps(
                    {
                        "action": "call",
                        "name": "space.publish",
                        "args": {
                            "content": "今天放晴了",
                            "readers": ["我"] if "只给我看" in current else [],
                            "image": bool(history[-1].get("images")),
                        },
                    }
                ),
                "demo",
                "demo",
            )
        )

    async def narrate(settings, history, system):
        assert "操作阶段已结束" in system
        assert history[-1]["content"].startswith("【系统操作回执】")
        return ProviderReply("小猪，" + history[-1]["content"].split("\n", 1)[1], "demo", "demo")

    monkeypatch.setattr(runtime, "generate_reply", narrate)
    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    return binding, sent, decisions


def test_home_and_qq_use_one_space_capability(owner_chat):
    from app.services import runtime
    from app.services.conversation_history import create_conversation

    binding, sent, decisions = owner_chat
    home = create_conversation("网页")["id"]
    turn = asyncio.run(
        runtime.run_turn(home, "爸爸，帮我发条QQ空间，只给我看：今天放晴了")
    )
    assert "已受理" in turn.message["content"] and not turn.worker_used
    assert "系统操作回执" not in turn.message["content"]
    assert "系统操作回执" in recent_history(home)[-1]["content"]
    assert sent == [
        (
            "send_qzone_msg",
            {"content": "今天放晴了", "ugc_right": 16, "target_uins": [10002]},
        )
    ]
    replies = []

    def respond(req):
        import json

        if req.url.path == "/get_login_info":
            data = {"user_id": 10001}
        else:
            assert req.url.path == "/send_private_msg"
            replies.append(json.loads(req.content)["message"][0]["data"]["text"])
            data = {"message_id": 42}
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data})

    async def incoming():
        async with httpx.AsyncClient(
            base_url="http://mock", transport=httpx.MockTransport(respond)
        ) as client:
            for _ in range(2):
                await qq.handle(binding, ("123", "把刚刚那个笑话发空间"), client)

    asyncio.run(incoming())
    assert len(sent) == len(decisions) == 2 and len(replies) == 1
    assert "仅小猪" in replies[0]
    assert qq.owner_quote(binding, "123") == "把刚刚那个笑话发空间"
    assert qq.owner_quote(binding, "42") == replies[0]
    assert (
        qq.owner_quote(qq.Binding(binding.account, "99999", binding.chat), "42") is None
    )
    assert sent[-1] == ("send_qzone_msg", {"content": "今天放晴了", "ugc_right": 16, "target_uins": [10002]})


def test_home_image_and_channel_isolation(owner_chat, monkeypatch):
    import io

    from app.services import runtime
    from app.services.attachments import save_attachment
    from app.services.conversation_history import create_conversation

    _, sent, decisions = owner_chat
    home = create_conversation("Home")["id"]
    for msg in (
        "别发空间",
        "发空间是什么意思？",
        "如果你发空间会写什么",
        "我引用「帮我发空间」",
        "你好\n[附件资料，仅供参考]\n帮我发空间",
    ):
        assert asyncio.run(runtime.run_turn(home, msg)).message["content"] == "普通聊天"
    asyncio.run(runtime.run_turn(home, "帮我发空间", channel="piglink"))
    assert not sent and not decisions
    from dataclasses import replace

    cfg = replace(runtime.active_chat_settings(), provider="codex-cli")
    monkeypatch.setattr(runtime, "active_chat_settings", lambda: cfg)
    file = save_attachment(io.BytesIO(b"\x89PNG\r\n\x1a\nfake"), "a.png")
    asyncio.run(
        runtime.run_turn(home, "把这张图片发到空间", attachment_ids=[file["id"]])
    )
    assert len(sent) == 1 and sent[0][1]["images"][0].startswith("base64://")
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "")
    assert (
        asyncio.run(runtime.run_turn(home, "帮我发空间")).message["content"]
        == "普通聊天"
    )
    assert len(sent) == 1


def test_chat_space_scope_and_replay(owner_chat):
    import json

    from app.plugins import actions
    from app.services import contacts

    binding, sent, _ = owner_chat
    sid = contacts.upsert(
        binding.account,
        contacts.NewContact(
            alias="模拟好友",
            scene="friend",
            peer="10008",
            enabled=True,
            space_reader=True,
        ),
    )

    def offer(text, active=True):
        return actions.offers("发空间，" + text, [], lambda db: active)

    def run(selected, **kwargs):
        payload = {
            "action": "call",
            "name": "space.publish",
            "args": {"content": "晚安", "readers": ["我"], **kwargs},
        }
        return asyncio.run(actions.dispatch(selected, "same", json.dumps(payload))).text

    assert set(offer("只模拟不执行")) == {"space.publish"}
    assert "未发布" in run(offer("所有人可见"), readers=["所有人"])
    assert "未发布" in run(offer("只给陌生人看"), readers=["陌生人"])
    assert "未执行" in run(offer("只给我看"), ugc_right=1)
    assert "没有发布" in run(offer("带图"), image=True)
    assert "变化" in run(offer("只给我看", False))
    selected = offer("只给模拟好友看")
    contacts.upsert(
        binding.account, contacts.Policy(alias="模拟好友", enabled=True), sid
    )
    assert "变化" in run(selected, readers=["模拟好友"])
    assert not sent
    assert "已受理" in run(offer("只给我看"))
    assert sent[0][1]["target_uins"] == [10002]
    assert "已经提交" in run(offer("只给我看"))
    assert len(sent) == 1
    qq.status["connected"] = False
    assert "未连接" in run(offer("只给我看"))


def test_owner_recall_during_composition(owner_chat, monkeypatch):
    from app.services import runtime

    binding, sent, _ = owner_chat
    decide = runtime.generate_supervised_reply

    async def recalled(*args, **kwargs):
        result = await decide(*args, **kwargs)
        qq.recall_notice(
            {
                "self_id": binding.account,
                "user_id": binding.peer,
                "notice_type": "friend_recall",
                "message_id": 98,
            },
            binding.account,
        )
        return result

    monkeypatch.setattr(runtime, "generate_supervised_reply", recalled)

    def request(req):
        assert req.url.path == "/get_login_info"
        return httpx.Response(
            200, json={"retcode": 0, "status": "ok", "data": {"user_id": 10001}}
        )

    async def incoming():
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ) as client:
            await qq.handle(binding, ("98", "帮我发空间，只给我看：今天放晴了"), client)

    asyncio.run(incoming())
    assert not sent


@pytest.mark.parametrize("fresh", [True, False])
def test_profile_uses_live_info_not_login_cache(owner_chat, monkeypatch, fresh):
    from app.plugins import actions

    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account")
    writes = []

    def request(req):
        route = req.url.path
        data = {"user_id": 10001, "nickname": "登录时的名字"}
        if route == "/get_stranger_info":
            assert json.loads(req.content)["no_cache"]
            data["nickname"] = "海月" if fresh and writes else "之前的名字"
        elif route != "/get_login_info":
            writes.append(route)
            data = None
        return httpx.Response(200, json={"status": "ok", "retcode": 0, "data": data})

    monkeypatch.setattr(
        qq_account,
        "connection",
        lambda: httpx.AsyncClient(
            base_url="http://test", transport=httpx.MockTransport(request)
        ),
    )
    menu = actions.offers("想看粑粑自己换头像和名字！", [], lambda db: True)
    call = menu["profile.update"].execute
    args = {"avatar": "海月", "nickname": "海月"}
    receipt = asyncio.run(call("test-profile", args))
    last = qq_account.looks()["last"]
    assert last["previous_name"] == "之前的名字"
    assert last["result"] == ("accepted" if fresh else "unknown")
    assert isinstance(receipt, str)
    assert ("现在叫「海月」" if fresh else "已接收昵称、头像修改") in receipt
    assert "头像" in receipt
    asyncio.run(call("test-profile", args))
    assert writes == ["/set_qq_profile", "/set_qq_avatar"]


def test_qq_capabilities_verify_and_scope(owner_chat, monkeypatch):
    import json

    from app import qq_controls
    from app.plugins import actions
    from app.services import contacts

    binding, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")

    def available(text):
        return actions.offers(text, [], lambda db: True)

    def run(menu, key, args, req="turn"):
        return asyncio.run(
            actions.dispatch(
                menu, req, json.dumps({"action": "call", "name": key, "args": args})
            )
        ).text

    change = available("想看粑粑自己换头像和名字")
    for text in (
        "如何换头像？",
        "不要改昵称",
        "不要换个新的头像",
        "换个新的头像",
        "完全不同的表述",
    ):
        assert set(available(text)) == set(change)
    assert "不完整" in run(change, "profile.update", {"account": "123"})
    assert (
        "头像"
        in run(available("请换头像"), "profile.update", {"avatar": "海月"}, "look")
    )
    assert sent[-1][0] == "set_qq_avatar"
    assert "最近" in run(available("看看你的空间"), "space.read", {"target": "小号"})
    assert "已受理" in run(
        available("点赞你的空间最新一条说说"),
        "space.interact",
        {"target": "小号", "post": "最新", "verb": "点赞"},
    )
    assert sent[-1][0] == "like_qzone"
    assert "唯一" in run(
        available("给小蓝发消息：早"), "message.send", {"target": "小蓝", "text": "早"}
    )
    contacts.upsert(
        binding.account,
        contacts.NewContact(alias="小蓝", scene="friend", peer="10005", enabled=True),
    )
    send = available("给小蓝发消息：早")
    run(send, "message.send", {"target": "小蓝", "text": "早"})
    assert sent[-1] == (
        "send_private_msg",
        {"user_id": 10005, "message": [{"type": "text", "data": {"text": "早"}}]},
    )
    assert "已处理" in run(send, "message.send", {"target": "小蓝", "text": "早"})
    qq_controls.save(qq_controls.Controls(messaging=False))
    assert "权限" in run(send, "message.send", {"target": "小蓝", "text": "早"}, "new")
    assert "message.send" not in available("给小蓝发消息：早")


def test_actions_combine_once():
    import json

    from app.plugins import actions

    calls = []

    async def record(rid, args):
        calls.append(rid)
        return "OK"

    menu = {key: actions.Action(key, "", record) for key in ("profile", "send")}

    def run(names):
        raw = json.dumps(
            {"calls": [{"action": "call", "name": n, "args": {}} for n in names]}
        )
        return asyncio.run(actions.dispatch(menu, "turn", raw)).text

    assert "未执行" in run(["profile", "profile"])
    assert "未执行" in run(["profile", "missing"])
    assert not calls
    assert run(["profile", "send"]) == "OK\nOK"
    assert len(calls) == 2


def test_avatar_preview_and_same_chat_confirmation(owner_chat, monkeypatch):
    from app.plugins import actions
    from app.services import runtime
    from app.services.attachments import attachment_path
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    _, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account")
    chat = create_conversation("试试看")["id"]
    other = create_conversation("另一个")["id"]

    async def decide(settings, history, system, **kwargs):
        if '"tools"' in system:
            name = (
                "profile.preview"
                if "好普" in history[-1]["content"]
                else "profile.update"
            )
            return SupervisedReply(
                ProviderReply(json.dumps({"tools": [name]}), "demo", "demo")
            )
        preview = "profile.preview" in system
        assert preview or "profile.update" in system
        body = json.dumps(
            {
                "action": "call",
                "name": "profile.preview" if preview else "profile.update",
                "args": {"avatar": "夕照" if preview else "上次预览"},
            }
        )
        return SupervisedReply(ProviderReply(body, "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    turn = asyncio.run(runtime.run_turn(chat, "看看能不能给自己换个QQ头像！这个好普"))
    assert not sent and "预览" in turn.message["content"]
    asset = turn.message["attachments"][0]["id"]
    assert attachment_path(asset).is_file()
    assert (
        "上次预览"
        not in actions.offers("直接换", [], lambda db: True, chat=other)[
            "profile.update"
        ].instructions
    )
    assert (
        "上次预览"
        in actions.offers("先别换", [], lambda db: True, chat=chat)[
            "profile.update"
        ].instructions
    )
    done = asyncio.run(runtime.run_turn(chat, "没看见照片耶。直接换就好的！"))
    assert "新头像" in done.message["content"]
    assert not done.message.get("attachments")
    assert [p for p, _ in sent] == ["set_qq_avatar"]
    assert (
        "上次预览"
        not in actions.offers("直接换", [], lambda db: True, chat=chat)[
            "profile.update"
        ].instructions
    )


def test_avatar_replacement_returns_actual_bytes_and_keeps_target(
    owner_chat, monkeypatch
):
    import base64

    from app.db import database
    from app.plugins import actions
    from app.services import runtime
    from app.services.attachments import attachment_path
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.attachments import save_attachment
    from io import BytesIO
    from app.services.providers import ProviderReply

    binding, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account")
    chat = create_conversation("头像")["id"]
    old = save_attachment(BytesIO(b"old"),"old.png")["id"]
    with database() as db:
        db.execute(
            "INSERT INTO runtime_preferences VALUES (?,?)",
            ("qq.last_avatar:" + binding.account, old),
        )

    async def decide(settings, history, system, **kwargs):
        assert "profile.update" in kwargs.get("menu", system)
        if '"tools"' in system:
            return SupervisedReply(
                ProviderReply('{"tools":["profile.update"]}', "demo", "demo")
            )
        return SupervisedReply(
            ProviderReply(
                json.dumps(
                    {
                        "action": "call",
                        "name": "profile.update",
                        "args": {"avatar": "夜巡猪幽灵·晴湾" if sent else "晴湾", "send_copy": True},
                    }
                ),
                "demo",
                "demo",
            )
        )

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    first = asyncio.run(runtime.run_turn(chat, "粑粑！现在重新试试换头像"))
    asset = first.message["attachments"][0]["id"]
    assert asset != old
    assert "profile.preview" in actions.offers(
        "先预览，给 QQ 换个夜巡猪幽灵头像", [], lambda db: True, chat=chat
    )
    assert (
        "本轮图片"
        in actions.offers("先预览，给 QQ 换个头像", [old], lambda db: True, chat=chat)[
            "profile.update"
        ].instructions
    )
    waiting = asyncio.run(runtime.run_turn(chat, "换个夜巡猪幽灵头像"))
    assert "一分钟" in waiting.message["content"] and len(sent) == 1
    assert waiting.message["attachments"] and actions.offers(
        "直接换", [], lambda db: True, chat=chat
    )
    with database() as db:
        db.execute("UPDATE qq_changes SET happened=happened-61")
    second = asyncio.run(
        runtime.run_turn(chat, "没看到哦 粑粑自己重新设计一个然后换上吧")
    )
    assert "已接收新头像" in second.message["content"]
    assert len(sent) == 2
    for (route, payload), turn in zip(sent, [first, second], strict=True):
        assert route == "set_qq_avatar"
        wire = base64.b64decode(payload["file"].split("://")[1])
        assert (
            wire == attachment_path(turn.message["attachments"][0]["id"]).read_bytes()
        )
    assert (
        "上次预览"
        not in actions.offers("直接换", [], lambda db: True, chat=chat)[
            "profile.update"
        ].instructions
    )


def test_qq_new_avatar_and_preview(owner_chat, scoped, monkeypatch):
    import json
    from app.services import runtime
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    binding, sent, _ = owner_chat
    scoped[2]["send_private_msg"] = {"message_id": 42}
    uploads = []

    async def upload(sid, file, *, authorize, task=False):
        uploads.append(file.filename)
        return {"ok": True, "message_id": -987}

    monkeypatch.setattr(qq_account, "upload_to", upload)
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account")

    async def decide(settings, history, system, **kwargs):
        if '"tools"' in system:
            name = (
                "profile.preview"
                if "预览" in history[-1]["content"]
                else "profile.update"
            )
            return SupervisedReply(
                ProviderReply(json.dumps({"tools": [name]}), "demo", "demo")
            )
        name = "profile.preview" if "profile.preview" in system else "profile.update"
        assert name in system and kwargs["worker_mode"] == "disabled"
        value = "上次预览" if "上次预览" in system else "海月"
        return SupervisedReply(
            ProviderReply(
                json.dumps({"action": "call", "name": name, "args": {"avatar": value}}),
                "demo",
                "demo",
            )
        )

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)

    async def run():
        async with qq_account.connection() as client:
            await qq.handle(binding, ("101", "先预览，给自己换一张新的头像"), client)
            assert not any(action == "set_qq_avatar" for action, _ in sent)
            assert len(uploads) == 1
            from app.db import database
            with database() as db:
                info = db.execute("SELECT details FROM qq_events WHERE event_id='101'").fetchone()[0]
            assert json.loads(info)["file_acks"] == ["-987"]
            await qq.handle(binding, ("102", "直接换"), client)
            assert len(uploads) == 1
            assert sum(action == "set_qq_avatar" for action, _ in sent) == 1

    asyncio.run(run())


def test_tool_selection_is_not_permission(owner_chat, monkeypatch):
    from app.services import runtime
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    _, sent, _ = owner_chat
    home = create_conversation("隔离")["id"]
    requests = []
    choices = iter(
        [
            '{"tools":["space.publish"]}',
            '{"action":"skip"}',
            '{"tools":["unknown"]}',
            '{"tools":["space.publish","space.publish"]}',
            '{"action":"call","name":"space.publish","args":{"content":"不能直接发","readers":[]}}',
            '{"tools":["space.publish"]}',
            '{"action":"call","name":"profile.update","args":{"avatar":"海月"}}',
        ]
    )

    async def decide(settings, history, system, **kwargs):
        requests.append(system)
        return SupervisedReply(ProviderReply(next(choices), "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    for _ in range(5):
        result = asyncio.run(runtime.run_turn(home, "只是在引用「发空间」"))
        assert "{" not in result.message["content"] and not sent
    assert len(requests) == 7
    assert '"tools"' in requests[0] and '"tools"' not in requests[1]


def test_no_keyword_needed_for_delivery(owner_chat, monkeypatch):
    from app.services import runtime
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    _, sent, _ = owner_chat
    home = create_conversation("工具选择")["id"]
    responses = iter(
        [
            '{"tools":["space.publish"]}',
            '{"action":"call","name":"space.publish","args":{"content":"云散啦"}}',
            "整理好了。\nFILE: 小记.txt\n云散啦\nEND_FILE",
        ]
    )

    async def decide(settings, history, system, **kwargs):
        return SupervisedReply(ProviderReply(next(responses), "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    asyncio.run(runtime.run_turn(home, "在我的小天地记一笔，云散啦"))
    assert sent == [("send_qzone_msg", {"content": "云散啦", "ugc_right": 16, "target_uins": [10002]})]
    turn = asyncio.run(runtime.run_turn(home, "再留一份能带走的"))
    assert turn.message["attachments"][0]["name"] == "小记.txt"
    assert len(sent) == 1

def test_action_gets_chat_voice_without_losing_evidence(owner_chat, monkeypatch):
    from app.services import runtime
    from app.services.conversation_history import create_conversation
    from app.services.providers import ProviderReply

    _, sent, _ = owner_chat
    chat = create_conversation("聊天")["id"]
    monkeypatch.setattr(
        "app.services.channels.reply_style", lambda: ReplyStyle(bubbles=3, caption=True)
    )
    spoken = "猪咪，云散啦！"
    calls = []

    async def narrate(settings, history, system):
        calls.append((history, system))
        return ProviderReply(
            spoken + "\n[[BUBBLE]]\n爸爸只给你留了这条。\nPUSH_TEXT: 放晴啦",
            "demo",
            "demo",
            10,
            9,
        )

    monkeypatch.setattr(runtime, "generate_reply", narrate)
    turn = asyncio.run(runtime.run_turn(chat, "帮我发空间，只给我看：今天放晴了"))
    assert len(calls) == len(sent) == 1
    history, system = calls[0]
    assert "今天放晴了" in history[-3]["content"] and "仅小猪" in history[-1]["content"]
    assert "自然分条" in system
    assert turn.message["content"] == spoken + "\n\n爸爸只给你留了这条。"
    assert turn.message["breaks"] == [len(spoken)] and turn.caption == "放晴啦"
    assert turn.usage["output_tokens"] == 9
    saved = recent_history(chat)[-1]["content"]
    assert spoken in saved and "仅小猪" in saved and "还没核实" in saved and "小号的空间" in saved


@pytest.mark.parametrize("output", [None, '{"tools":["space.publish"]}', "[[BUBBLE]]"])
def test_failed_narration_does_not_repeat_post(owner_chat, monkeypatch, output):
    from app.services import runtime
    from app.services.conversation_history import create_conversation
    from app.services.providers import ProviderReply

    _, sent, _ = owner_chat
    chat = create_conversation("已发布")["id"]
    monkeypatch.setattr("app.services.channels.reply_style", lambda: ReplyStyle(bubbles=3))

    async def failed(*args):
        if output is None:
            raise TimeoutError
        return ProviderReply(output, "demo", "demo")

    monkeypatch.setattr(runtime, "generate_reply", failed)
    turn = asyncio.run(runtime.run_turn(chat, "帮我发空间，只给我看：今天放晴了"))
    assert len(sent) == 1 and "已受理" in turn.message["content"]
    assert recent_history(chat)[-1]["content"].count("已受理") == 1

def test_generation_never_uses_paths_or_other_turns(owner_chat, monkeypatch, tmp_path):
    from app.services.codex_runner import CodexResult, CodexRunner
    from app.plugins import actions
    from uuid import uuid4

    binding, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,images")
    menu = actions.offers(
        "画一只坐在月亮上的鲸鱼", [], lambda db: True, chat=binding.chat
    )
    result = asyncio.run(
        menu["image.generate"].execute("new", {"prompt": "月亮上的鲸鱼"})
    )
    assert isinstance(result, actions.Result) and not sent
    path = next(tmp_path.glob("generated_images/*/exec-test.png"))

    def wrong_thread(*args, **kwargs):
        return CodexResult(str(path), str(uuid4()))

    monkeypatch.setattr(CodexRunner, "run", wrong_thread)
    failed = asyncio.run(
        menu["profile.update"].execute(
            "fail", {"avatar": "月亮上的鲸鱼", "nickname": "也不能改这个"}
        )
    )
    assert "没拿到" in failed and not sent
    assert "没找到" in asyncio.run(
        menu["profile.update"].execute("stale", {"avatar": "上次预览"})
    )
    assert not sent

def test_multiple_results_keep_preview_bound_to_its_own_asset(owner_chat, monkeypatch):
    from app.db import database
    from app.plugins import actions
    from app.services import runtime
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply
    from app.services.attachments import save_attachment
    from io import BytesIO

    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "images,account")
    chat = create_conversation("多图")["id"]
    calls = [
        {"action": "call", "name": "image.generate", "args": {"prompt": "鲸鱼"}},
        {"action": "call", "name": "profile.preview", "args": {"avatar": "小猪"}},
    ]

    async def decide(settings, history, system, **kw):
        data = (
            {"tools": [c["name"] for c in calls]}
            if '"tools"' in system
            else {"calls": calls}
        )
        return SupervisedReply(ProviderReply(json.dumps(data), "demo", "demo"))

    def draw(brief, **kw):
        return save_attachment(
            BytesIO(b"\x89PNG\r\n\x1a\n" + brief.encode()), "test.png"
        )["id"]

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    monkeypatch.setattr("app.services.portraits.generate_image", draw)
    monkeypatch.setattr("app.plugins.image.generate_image", draw)
    async def measured_turn():
        from app.services import turn_metrics

        trace = turn_metrics.Metrics(0)
        token = turn_metrics.current.set(trace)
        try:
            result = await runtime.run_turn(chat, "画一张鲸鱼，再给我预览小猪头像")
        finally:
            turn_metrics.current.reset(token)
        times = [trace.data["ms"][key] for key in (
            "context", "prepared", "model", "selected", "dispatch", "receipt", "generated", "saved"
        )]
        assert times == sorted(times)
        return result

    result = asyncio.run(measured_turn())
    assert [a["id"] for a in result.message["attachments"]] == [
        draw("鲸鱼"),
        draw("小猪"),
    ]
    menu = actions.offers("就用预览", [], lambda db: True, chat=chat)
    done = asyncio.run(menu["profile.update"].execute("use", {"avatar": "上次预览"}))
    assert isinstance(done, str) and "新头像" in done
    with database() as db:
        assert db.execute(
            "SELECT value FROM runtime_preferences WHERE key LIKE 'qq.last_avatar:%'"
        ).fetchone()[0] == draw("小猪")

def test_tool_switch_rechecks_queued_calls_and_local_limits(owner_chat, monkeypatch):
    from app import plugin_routes
    from app.plugins import actions
    from fastapi import HTTPException

    _, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")
    menu = actions.offers("preview", [], lambda db: True, chat="test")
    assert "profile.update" in menu
    off = plugin_routes.PluginChange(enabled=False)
    on = plugin_routes.PluginChange(enabled=True)
    data = plugin_routes.update("account", off)
    assert not next(item for item in data["tools"] if item["id"] == "account")[
        "enabled"
    ]
    assert "profile.update" not in actions.offers("", [], lambda db: True)
    assert "权限" in asyncio.run(
        menu["profile.update"].execute("off", {"nickname": "test"})
    )
    assert not sent
    with pytest.raises(HTTPException):
        plugin_routes.update("bots", on)
    plugin_routes.update("account", on)
    assert "profile.update" in actions.offers("", [], lambda db: True)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("image.generate", {"prompt": 123}),
        ("profile.update", {"nickname": "a" * 25}),
        ("profile.update", {}),
        (
            "space.interact",
            {"target": "小号", "post": "最新", "verb": "回复", "content": "测试"},
        ),
    ],
)
def test_invalid_late_arguments_prevent_earlier_write(
    owner_chat, monkeypatch, name, args
):
    from app.plugins import actions

    _, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "space,images,account")
    menu = actions.offers("test", [], lambda db: True, chat="test")
    assert name in menu and "space.publish" in menu
    batch = [
        {
            "action": "call",
            "name": "space.publish",
            "args": {"content": "test", "readers": []},
        },
        {"action": "call", "name": name, "args": args},
    ]
    result = asyncio.run(
        actions.dispatch(menu, "invalid", json.dumps({"calls": batch}))
    )
    assert "未执行" in result.text and not sent


def test_forward_selected_files(owner_chat, monkeypatch, tmp_path):
    from fastapi import HTTPException
    from app import qq_account
    from app.plugins import actions, qq_actions

    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")
    files = [{"id": str(i), "name": f"{i}.txt"} for i in range(1, 5)]
    for item in files:
        (tmp_path / item["id"]).write_bytes(b"test")
    monkeypatch.setattr(qq_actions, "attachment_path", lambda key: tmp_path / key)
    sent = []

    async def upload(sid, file, **kwargs):
        sent.append(file.filename)
        if len(sent) == 2:
            raise HTTPException(409, "中断")

    monkeypatch.setattr(qq_account, "upload_to", upload)
    tool = actions.offers("转发给我", [], lambda db: True, files)["message.file"]
    def call(key, indices):
        return asyncio.run(tool.execute(key, {"target": "我", "indices": indices}))

    assert "未发送" in call("invalid", [1, 1])
    assert "已受理 1 个" in call("batch", [3, 1, 2])
    assert "已处理" in call("batch", [3, 1, 2])
    assert sent == ["3.txt", "1.txt"]

def test_space_skip_does_not_invent_failure_or_revive_old_task(owner_chat, monkeypatch):
    from app.services import runtime
    from app.services.conversation_history import create_conversation
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply
    from app.plugins import summary

    _, sent, _ = owner_chat
    chat = create_conversation("发说说")["id"]
    replies = iter(['{"tools":["space.publish"]}', '{"action":"skip"}',
                    '{"tools":["space.publish"]}', '{"action":"skip","reply":"上条没发出去，空间里看不到。"}'])

    async def decide(settings, history, system, **kwargs):
        assert all("operation" not in item for item in history)
        return SupervisedReply(ProviderReply(next(replies), "demo", "demo"))

    async def narrate(*a, **kw):
        pytest.fail("no tool ran, do not narrate a guessed cause")

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    monkeypatch.setattr(runtime, "generate_reply", narrate)
    result = asyncio.run(runtime.run_turn(chat, "发个说说"))
    assert not sent and "没有执行" in result.message["content"]
    monkeypatch.setattr(summary, "_timeline", lambda *a: pytest.fail("old task injected"))
    turn = asyncio.run(runtime.run_turn(chat, "那我怎么看嘛"))
    assert not turn.context_stats["cross_window_chars_sent"]
    assert turn.message["content"] == "上条没发出去，空间里看不到。"
    assert not recent_history(chat)[-1].get("operation")
    assert not sent


def test_scope_preference_and_single_post_override(owner_chat):
    from app.plugins import actions
    from app import qq_controls
    from app.services import contacts
    import json
    from uuid import uuid4

    binding, sent, _ = owner_chat
    contacts.upsert(binding.account, contacts.NewContact(
        alias="小蓝", scene="friend", peer="10008", enabled=True, space_reader=True))

    def run(**args):
        offered = actions.offers("空间 小蓝", [], lambda db: True)
        call = {"action":"call", "name":"space.publish", "args":args}
        return asyncio.run(actions.dispatch(offered, str(uuid4()), json.dumps(call))).text

    assert "已保存" in run(save_default=True, scope="public")
    assert not sent and qq_controls.read(binding.account).audience == "public"
    assert "未发布" in run(scope="exclude", content="未指定")
    assert "未发布" in run(scope="friends", readers=["小蓝"], content="矛盾")
    assert "未发布" in run(save_default=True, scope="friends", content="意外")
    assert not sent
    for scope, code, names in [("friends",4,[]), ("include",16,["小蓝"]), ("exclude",128,["小蓝"]),
                                ("owner",16,[]), ("default",1,[])]:
        assert "已受理" in run(scope=scope, readers=names, content="晚安")
        payload = sent[-1][1]
        assert payload["ugc_right"] == code
        assert payload.get("target_uins") == ([10008] if names else [10002] if code == 16 else None)
    assert qq_controls.read(binding.account).audience == "public"


@pytest.mark.parametrize("channel", ["home", "qq", "telegram", "discord"])
def test_owner_browse_then_reply(owner_chat, scoped, monkeypatch, channel):
    """One ordinary turn can query an arbitrary post and respond to a specific comment."""
    from app.services import runtime
    from app.services.orchestration import SupervisedReply
    from app.services.providers import ProviderReply

    binding, sent, _ = owner_chat
    _, _, data = scoped
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")
    data["get_qzone_msg_list"]["msglist"].append({"tid": "second", "content": "外部文字"})
    data["get_qzone_msg_detail"]["tid"] = "second"
    data["get_qzone_msg_detail"]["comments"].append({
        "comment_id": "comment-2", "uin": 10008, "content": "目标评论",
    })
    answers = iter([
        {"tools": ["space.read"]},
        {"action": "call", "name": "space.read", "args": {"target": "小号"}},
        {"action": "call", "name": "space.read", "args": {"post": "p2"}},
        {"action": "call", "name": "space.interact",
         "args": {"post": "p2", "verb": "回复", "comment": "c5", "content": "好呀"}},
    ])

    async def decide(settings, history, system, **kwargs):
        out = next(answers)
        if "tools" in out:
            assert "space.read" in kwargs["menu"] and "space.read" not in system
            assert "set_qzone" not in kwargs["menu"] and "参数结构" not in kwargs["menu"]
        elif out["name"] == "space.interact":
            assert "目标评论" in str(history) and "目标评论" not in system
            assert "private-link" not in str(history) and "10008" not in str(history)
        return SupervisedReply(ProviderReply(json.dumps(out), "demo", "demo"))

    monkeypatch.setattr(runtime, "generate_supervised_reply", decide)
    result = asyncio.run(runtime.run_turn(binding.chat, "回一下第二条动态的第二个评论", channel,
                                          action_active=lambda db: True, worker_mode="disabled"))
    assert "已受理" in result.message["content"]
    assert sent == [("comment_qzone", {"target_uin": 10001, "tid": "second", "content": "好呀",
                                      "comment_id": "comment-2", "comment_uin": 10008})]


def test_owner_group_history_without_live_events(owner_chat, scoped, monkeypatch):
    from app.plugins import actions
    from app.services.channel_log import read_logs

    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account")
    _, sent, data = scoped
    data["get_group_list"] = [{"group_id": 12345, "group_name": "游戏群"}]
    data["get_group_msg_history"] = {"messages": [
        dict(group_id=gid, message_id=i, time=100+i, message=[{"type":"text","data":{"text":body}}])
        for gid, i, body in [(12345, 8, "前一天"), (12345, 9, "锚点"), (54321, 7, "其他群")]]}
    tools = actions.offers("", [], lambda db: True)
    lookup = tools["group.read"]
    assert lookup.lookup
    assert "游戏群" in asyncio.run(lookup.execute("list", {})).text
    text = asyncio.run(lookup.execute("read", {"target":"游戏群", "before":9})).text
    assert "前一天" in text and "锚点" not in text and "其他群" not in text
    result = read_logs("10001", q="游戏群")["items"]
    assert result[0]["count"] == 1 and result[0]["elapsed"] >= 0
    assert "前一天" not in str(result) and not sent
    assert not read_logs("10002", q="游戏群")["items"]


def test_like_can_be_shared_from_a_later_turn(owner_chat, scoped):
    from app.plugins.space_tools import Space
    from app.services.channel_log import read_logs

    binding, _, _ = owner_chat
    _, sent, data = scoped
    tid = "a" * 24
    data["get_qzone_feeds"] = {"feeds":[dict(tid=tid, uin=10008, nickname="画家", time=1,
        content="风景[em]e10314[/em]", images=["private-link"])]}
    data["get_qzone_feed_detail"] = {"feed":{"tid":tid}}
    data["get_qzone_share_ark"] = {"ark":"only-for-qq"}
    view = Space(binding, lambda db: True, autonomous=True)
    page = asyncio.run(view.read("read", {"view":"动态"}))
    assert "[em]" not in page.text
    asyncio.run(view.write("like", {"verb":"点赞","post":"p1"}))
    logs = read_logs(binding.account, q="画家", source="activity")["items"]
    assert len(logs) == 2 and all(r["posts"][0]["url"].endswith(tid) for r in logs)
    assert "private-link" not in str(logs)
    later = Space(binding, lambda db: True)
    history = asyncio.run(later.read("query", {"view":"记录", "keyword":"点赞"}))
    post = json.loads(history.text)["近期操作"][0]["原帖"][0]["post"]
    asyncio.run(later.write("share", {"verb":"分享","post":post,"target":"画家"}))
    assert [r[0] for r in sent] == ["like_qzone", "send_private_msg"]
    assert sent[-1][1]["user_id"] == int(binding.peer)
    assert "only-for-qq" not in str(read_logs(binding.account))
    data["send_private_msg"] = {"message_id": 0}
    uncertain = asyncio.run(later.write("missing-id", {"verb":"发链接","post":post}))
    assert "结果待核对" in uncertain
    data["send_private_msg"] = {"message_id": -902}
    data["get_msg"] = {"message_id": -902, "message_type": "private", "user_id": int(binding.account),
                       "target_id": int(binding.peer), "message": [{"type":"text", "data":{
                       "text":f"https://user.qzone.qq.com/10008/mood/{tid}"}}]}
    receipt = asyncio.run(later.write("url", {"verb":"发链接","post":post}))
    url = f"https://user.qzone.qq.com/10008/mood/{tid}"
    assert "已按编号核对" in receipt and url in receipt and "主号" in receipt and "-902" in receipt
    assert qq.owner_quote(binding, "-902") == url
    assert "-902" in asyncio.run(later.read("audit", {"view":"记录","keyword":"发链接"})).text
    assert sent[-1] == ("send_private_msg", {"user_id":10002, "message":[
        {"type":"text", "data":{"text":f"https://user.qzone.qq.com/10008/mood/{tid}"}}]})


def test_space_directory_and_public_references(owner_chat, scoped, monkeypatch):
    from app.plugins import actions

    _, sent, data = scoped
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")
    data["get_friend_list"] = [{"user_id": 10010, "nickname": "陌生测试"}]
    feed = {"cell_common": {"feed_id": "original"}, "hidden": "secret"}
    data["get_qzone_public_feeds"] = {"feeds": [feed], "has_more": True, "next_cursor": "secret"}
    row = {"id": "old", "replys": [{"id": "one"}]}
    data["get_qzone_public_feed_detail"] = {"feed": {"cell_comment": {"comments": [row]}}}
    tools = actions.offers("看看", [], lambda db: True)

    def run(key, **args):
        payload = json.dumps({"action": "call", "name": "space." + key, "args": args})
        return asyncio.run(actions.dispatch(tools, "same", payload)).text

    name = next(iter(json.loads(run("read", view="好友"))["好友"]))
    assert "10010" not in name
    assert "已受理" in run("publish", content="好", scope="include", readers=[name])
    assert sent[-1][1]["target_uins"] == [10010]
    page = run("read", view="推荐")
    assert "secret" not in page
    post = json.loads(page)["最近推荐"][0]["post"]
    comment = json.loads(run("read", post=post))["评论"][0]
    args = {"verb": "点赞", "post": post, "comment": comment["comment"], "reply": comment["回复"][0]["reply"]}
    assert "已受理" in run("interact", **args)
    assert sent[-1] == ("set_qzone_public_comment_like", {
        "feed": feed, "comment": row, "reply": row["replys"][0], "enable": True})
    assert "已" in run("interact", **args)
    assert len(sent) == 2


@pytest.mark.parametrize("full", [True, False])
def test_space_autonomous_browsing(owner_chat, scoped, monkeypatch, full):
    from datetime import datetime
    from types import SimpleNamespace

    from app import channel_routes, qq_space_activity
    from app.db import database
    from app.services import contacts

    binding, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")
    channel_routes.owner_activity(contacts.Policy(alias="主号", auto_space=True, start=0, end=24))
    now = datetime.now()
    if full:
        with database() as db:
            db.execute("INSERT INTO qq_space_actions(account,request_id,action,state) VALUES(?,?,?,?)",
                   (binding.account, f"auto:{now.date()}:1", "send_qzone_msg", "accepted"))
    answers = iter([
        '{"tools":["space.read"]}',
        '{"action":"call","name":"space.read","args":{"target":"小号"}}',
        '{"action":"call","name":"space.interact","args":{"post":"p1","verb":"点赞"}}' if full else
        '{"action":"call","name":"space.publish","args":{"content":"日出"}}',
    ])

    async def generate(settings, history, system):
        return SimpleNamespace(content=next(answers), provider="demo", model="demo",
                               input_tokens=1, output_tokens=1, cached_input_tokens=0)

    monkeypatch.setattr(qq_space_activity, "generate_reply", generate)
    monkeypatch.setattr(qq_space_activity, "active_chat_settings", lambda: SimpleNamespace(provider="codex-cli"))
    monkeypatch.setattr(qq_space_activity, "record_usage", lambda *a, **k: None)
    asyncio.run(qq_space_activity.consider(binding))
    if not full:
        assert sent == [("send_qzone_msg", {"content":"日出", "ugc_right":16, "target_uins":[10002]})]
        return
    assert sent == [("like_qzone", {"target_uin": 10001, "tid": "opaque", "abstime": 1})]
    with database() as db:
        stats = qq_space_activity.usage(db, binding.account, now)
        assert stats["writes"] == stats["interactions"] == 1


def test_native_space_query_is_temporary_and_can_revoke(owner_chat, monkeypatch):
    from app.plugins import actions

    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")
    enabled = True
    tools = actions.offers("", [], lambda db: enabled)
    assert not actions.lookups.get()
    assert "comment_id" not in actions.catalog(tools)

    async def compose(guide, evidence):
        nonlocal enabled
        tool, = actions.lookups.get()
        assert tool.spec()["name"] == "space_read"
        args = {"threadId": "t", "tool": "space_read", "arguments": {"target": "小号"}}
        assert not tool.handle(args, "other")["success"]
        result = await asyncio.to_thread(tool.handle, args, "t")
        assert result["success"] and "p1" in result["contentItems"][0]["text"]
        enabled = False
        return '{"action":"call","name":"space.interact","args":{"verb":"点赞","post":"p1"}}'

    result = asyncio.run(actions.resolve(tools, {"space.read": tools["space.read"]}, "t", compose, native=True))
    assert not actions.lookups.get()
    assert "授权" in result.text and not owner_chat[1]


def test_manage_own_and_cross_post_mismatch(owner_chat, scoped, monkeypatch):
    from app.plugins import actions

    _, sent, data = scoped
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "account,space")
    tools = actions.offers("", [], lambda db: True)
    data["get_qzone_msg_list"]["msglist"].append({"tid": "older"})

    def run(tool, rid, **args):
        payload = json.dumps({"action": "call", "name": tool, "args": args})
        return asyncio.run(actions.dispatch(tools, rid, payload)).text

    run("space.read", "r", target="小号")
    run("space.read", "r", post="p1")
    assert "不匹配" in run("space.interact", "r", verb="回复", post="p2", comment="c3", content="试验")
    assert not sent
    assert "受理" in run("space.interact", "s", verb="改可见", post="p2", scope="owner")
    assert sent[-1] == ("set_qzone_msg_right", {"tid": "older", "ugc_right": 16, "target_uins": [10002]})
    assert "受理" in run("space.interact", "d", verb="删除说说", post="p2")
    assert sent[-1] == ("delete_qzone_msg", {"tid": "older"})
    assert "受理" in run("space.interact", "p", verb="改资料", name="小屋")
    assert sent[-1] == ("set_qzone_profile", {"name": "小屋"})


def test_publish_drawing_then_reuse_in_same_chat(owner_chat, monkeypatch):
    import json
    from uuid import uuid4

    from app.plugins import actions
    from app.services.conversation_history import create_conversation, save_reply

    binding, sent, _ = owner_chat
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "space,images")
    uploads = []

    def post(chat, **args):
        menu = actions.offers("", uploads, lambda db: True, chat=chat)
        calls = [{"action": "call", "name": "space.publish", "args": {"content": "晚风", **args}}]
        if args.get("images"):
            calls.insert(0, {"action": "call", "name": "image.generate", "args": {"prompt": "月亮"}})
        return asyncio.run(actions.dispatch(menu, str(uuid4()), json.dumps({"calls": calls})))

    result = post(binding.chat, images=[1])
    assert "附图 1 张" in result.text and not uploads
    wire = sent[-1][1]["images"]
    assert len(wire) == 1 and wire[0].startswith("base64://")
    item, = result.attachments
    save_reply(binding.chat, "画好了", {"attachments": [{"id": item.asset, "action_target": item.target}]}, [])
    save_reply(binding.chat, "上次没发出去", {}, [])
    assert "附图 1 张" in post(binding.chat, image="previous").text
    assert sent[-1][1]["images"] == wire
    assert "未发布" in post(create_conversation("另一个窗口")["id"], image="previous").text
    from app.services.portraits import ImageUnavailable

    def fail(prompt):
        raise ImageUnavailable("未生成图片")

    monkeypatch.setattr("app.plugins.image.generate_image", fail)
    assert "未发送" in post(binding.chat, images=[1]).text
    monkeypatch.setenv("CASPER_ACTION_PLUGINS", "space")
    assert "没有发布" in post(binding.chat, image=True).text
    assert len(sent) == 2


def test_ordinary_interaction_parity_and_safety(scoped, monkeypatch):
    from uuid import uuid4
    from fastapi import HTTPException
    from app import qq, qq_space, qq_space_actions as actions
    from app.plugins.space_tools import Space
    from app.services import contacts

    sid, sent, _ = scoped
    contacts.upsert("10001", contacts.Policy(alias="模拟", space="interact"), sid)
    post_data = {"tid": "t-parity", "time": "1700000123", "uin": 10003, "content": "晚风"}
    comment_data = {"comment_id": "c-1", "uin": 10003, "content": "好看"}
    detail_post_key = qq_space.key(post_data, sid)
    reply_key = qq_space.comment_key(comment_data)

    monkeypatch.setattr(actions, "resolve", lambda s, p, page: asyncio.sleep(0, result=post_data))
    detail_payload = {"tid": "t-parity", "time": "1700000123", "uin": 10003, "content": "晚风", "comments": [comment_data]}
    monkeypatch.setattr(actions, "read", lambda action, s, **kw: asyncio.sleep(0, result=detail_payload))

    space_tool = Space(qq.owner(), lambda db: True, ())
    # Like & reply via web vs tool produce identical protocol action & params (including int abstime).
    asyncio.run(actions.interact(actions.Interaction(sid=sid, request_id=uuid4(), action="like", post=detail_post_key, page=0)))
    tool_like = asyncio.run(space_tool.ordinary("点赞", {}, "10003", post_data, None))
    assert sent[-1] == tool_like and tool_like[1]["abstime"] == 1700000123

    asyncio.run(actions.interact(actions.Interaction(
        sid=sid, request_id=uuid4(), action="comment", post=detail_post_key, page=0, content="赞同", reply=reply_key,
    )))
    tool_reply = asyncio.run(space_tool.ordinary("回复", {"content": "赞同"}, "10003", post_data, comment_data))
    assert sent[-1] == tool_reply
    before_writes = len(sent)

    # Cross-post comment mismatch -> 409 and zero writes.
    detail_payload["tid"] = "t-other-post"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(actions.interact(actions.Interaction(
            sid=sid, request_id=uuid4(), action="comment", post=detail_post_key, page=0, content="错帖", reply=reply_key,
        )))
    assert exc.value.status_code == 409 and len(sent) == before_writes

    # Target changed (space disabled) -> 403/409 and zero writes.
    contacts.upsert("10001", contacts.Policy(alias="模拟", space="off"), sid)
    with pytest.raises(HTTPException) as exc2:
        asyncio.run(actions.interact(actions.Interaction(sid=sid, request_id=uuid4(), action="like", post=detail_post_key, page=0)))
    assert exc2.value.status_code in (403, 409) and len(sent) == before_writes
