"""Manual interactions and scoped autonomous posts. Never retry an uncertain write."""

import json
import time
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from . import qq, qq_account
from .db import database
from .qq_delivery import message_id, result, verify_account
from .qq_media import encoded_image
from .qq_space import PAGE, comment_key, key, post_info, read, resolve, rows, target
from .services import contacts

router = APIRouter(prefix="/api/channels/qq/space")


class Interaction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    action: Literal["like", "unlike", "comment"]
    sid: int = Field(ge=0)
    page: int = Field(ge=0, le=1000000)
    post: str = Field(pattern="^[0-9a-f]{64}$")
    content: str = Field(default="", max_length=1000)
    reply: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    offset: int = Field(default=0, ge=0, le=1000000)


async def verified_link(client, account, params, mid):
    """A missing local echo never undoes the write or causes a retry."""
    try:
        message = result(await client.post("/get_msg", json={"message_id": int(mid)}, timeout=2))
        return (isinstance(message, dict) and message.get("message_type") == "private"
                and str(message.get("user_id")) == account
                and str(message.get("target_id")) == str(params["user_id"])
                and str(message.get("message_id")) == str(mid)
                and message.get("message") == params["message"])
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return False


async def submit(request_id, sid, peer, action, params, *, authorize=None, trace=None):
    start = time.monotonic()
    trace = dict(trace or {})
    account = qq.owner().account
    receipt = (account, str(request_id))
    async with qq_account.changing, qq_account.connection() as client:
        try:
            await verify_account(client, account)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409, "无法确认小号，未发送") from exc
        if target(sid, write=True) != peer:
            raise HTTPException(409, "目标已变化，请刷新")
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorize and not authorize(db):
                raise HTTPException(409, "发布授权或可见范围已变化，未发送")
            if not db.execute(
                """INSERT OR IGNORE INTO qq_space_actions
                    (account,request_id,action,state,summary,details) VALUES (?,?,?,'unknown',?,?)""",
                (*receipt, action, (params.get("content") or params.get("reason") or "")[:240]
                 if receipt[1].startswith("auto:") else "", json.dumps(trace, ensure_ascii=False)),
            ).rowcount:
                raise HTTPException(409, "这次操作已经提交，请在 QQ 核对，勿重复发送")
        try:
            data = result(await client.post("/" + action, json=params))
            if action == "send_private_msg":
                trace["recipient"] = "QQ 主号私聊"
                trace["peer"] = str(params["user_id"])
                mid = message_id(data)
                trace["message_id"] = str(mid)
                if trace.get("verb") == "发链接":
                    trace["verified"] = await verified_link(client, account, params, mid)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            state = "unknown"
        else:
            state = "accepted"
        trace["elapsed"] = round((time.monotonic() - start) * 1000)
        with database() as db:
            db.execute(
                "UPDATE qq_space_actions SET state=?,details=? WHERE account=? AND request_id=?",
                (state, json.dumps(trace, ensure_ascii=False), *receipt),
            )
        return {"state": state, **{k: trace[k] for k in ("message_id", "verified") if k in trace}}


def eligible_readers(db, binding, *, exclude=False):
    readers = {0: (binding.peer, "小猪")}
    for friend in db.execute(
        """SELECT s.*,p.options FROM channel_sessions s JOIN channel_policy p ON s.id=p.session
           WHERE s.account=? AND s.scene='friend' AND s.enabled AND s.peer<>?""",
        (binding.account, binding.peer),
    ):
        if exclude or contacts.policy(friend).space_reader:
            readers[friend["id"]] = (friend["peer"], friend["alias"])
    return readers


def visibility(scope, readers, account):
    rights = {"public": 1, "friends": 4, "include": 16, "exclude": 128}
    if scope not in rights or bool(readers) != (scope in ("include", "exclude")):
        raise HTTPException(409, "可见范围与名单不匹配，未发送")
    params = {"ugc_right": rights[scope]}
    if readers:
        if any(not peer or peer == account or not peer.isdecimal() for peer in readers):
            raise HTTPException(409, "说说缺少有效读者，未发送")
        params["target_uins"] = [int(peer) for peer in dict.fromkeys(readers)]
    return params


async def publish_post(request_id, account, content, readers, *, scope="include", images=(), authorize=None):
    params = {"content": content, **visibility(scope, readers, account)}
    if images:
        params["images"] = images
    return await submit(request_id, 0, account, "send_qzone_msg", params, authorize=authorize)


@router.post("/publish")
async def publish(
    request_id: Annotated[UUID, Form()],
    audience: Annotated[Literal["owner"], Form()],
    content: str = Form(min_length=1, max_length=2000),
    image: UploadFile | None = None,
):
    if not content.strip():
        raise HTTPException(400, "请填写正文")
    images = []
    if image:
        limit = 5 * 1024 * 1024
        body = await image.read(limit + 1)
        if len(body) > limit:
            raise HTTPException(400, "图片不能超过 5 MB")
        try:
            images.append(encoded_image(body))
        except ValueError as exc:
            raise HTTPException(400, "图片格式无效") from exc
    binding = qq.owner()
    return await publish_post(request_id, binding.account, content.strip(), (binding.peer,),
                              images=images, authorize=lambda db: qq.owner() == binding)


def ordinary_params(action, peer, post, *, content="", comment=None, images=None):
    params = {"tid": post["tid"], "target_uin": int(peer)}
    if action in ("like", "unlike"):
        params["abstime"] = int(post["time"])
        return action + "_qzone", params
    params["content"] = content
    if comment is not None:
        if not comment.get("comment_id") or not comment.get("uin"):
            raise HTTPException(409, "QQ 没返回可回复的评论编号。")
        params.update(comment_id=comment["comment_id"], comment_uin=comment["uin"])
    if images:
        params["images"] = images
    return "comment_qzone", params


@router.post("/interact")
async def interact(item: Interaction):
    if (item.action == "comment") != bool(item.content) or (
        item.reply and item.action != "comment"
    ):
        raise HTTPException(400, "请核对评论内容和操作")
    peer = target(item.sid, write=True)
    post = await resolve(item.sid, item.post, item.page)
    parent = None
    if item.action == "comment" and item.reply:
        data = await read("msg_detail", item.sid, tid=post["tid"], pos=item.offset, num=PAGE)
        parent = next((m for m in rows(data, "comments") if comment_key(m) == item.reply), None)
        if key(data, item.sid) != item.post or not parent:
            raise HTTPException(409, "评论已变化，请重新打开详情")
    action, params = ordinary_params(item.action, peer, post, content=item.content, comment=parent)
    return await submit(
        item.request_id, item.sid, peer, action, params,
        trace={"posts": [post_info(peer, post)]},
    )
