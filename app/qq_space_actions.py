"""Manual interactions and scoped autonomous posts. Never retry an uncertain write."""

from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from . import qq, qq_account
from .db import database
from .qq_media import encoded_image
from .qq_space import PAGE, comment_key, key, read, resolve, rows, target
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


async def submit(request_id, sid, peer, action, params, *, authorize=None):
    account = qq.owner().account
    receipt = (account, str(request_id))
    async with qq_account.changing, qq_account.connection() as client:
        try:
            await qq.verify_account(client, account)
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
                    (account,request_id,action,state) VALUES (?,?,?,'unknown')""",
                (*receipt, action),
            ).rowcount:
                raise HTTPException(409, "这次操作已经提交，请在 QQ 核对，勿重复发送")
        try:
            result = qq.result(await client.post("/" + action, json=params))
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return {"state": "unknown"}
        state = "accepted"
        if (
            params.get("ugc_right") == 64
            and action == "send_qzone_msg"
            and isinstance(result, dict)
            and result.get("tid")
        ):
            try:
                page = await read("msg_list", pos=0, num=PAGE)
                if any(
                    m.get("tid") == result["tid"] and m.get("is_private") is True
                    for m in rows(page, "msglist")
                ):
                    state = "confirmed"
            except HTTPException:
                pass
        with database() as db:
            db.execute(
                "UPDATE qq_space_actions SET state=? WHERE account=? AND request_id=?",
                (state, *receipt),
            )
        return {"state": state}


def eligible_readers(db, binding):
    readers = {0: (binding.peer, "小猪")}
    for friend in db.execute(
        """SELECT s.*,p.options FROM channel_sessions s JOIN channel_policy p ON s.id=p.session
           WHERE s.account=? AND s.scene='friend' AND s.enabled AND s.peer<>?""",
        (binding.account, binding.peer),
    ):
        if contacts.policy(friend).space_reader:
            readers[friend["id"]] = (friend["peer"], friend["alias"])
    return readers


async def publish_post(request_id, account, content, readers=(), *, images=(), authorize=None):
    # Never let the bridge choose its public default.
    params = {"content": content, "ugc_right": 64}
    if readers:
        params.update(ugc_right=16, target_uins=[int(peer) for peer in dict.fromkeys(readers)])
    if images:
        params["images"] = images
    return await submit(request_id, 0, account, "send_qzone_msg", params, authorize=authorize)


@router.post("/publish")
async def publish(
    request_id: Annotated[UUID, Form()],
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
    return await publish_post(request_id, target(0), content.strip(), images=images)


@router.post("/interact")
async def interact(item: Interaction):
    return await interaction(item)


async def interaction(item, *, authorize=None):
    if (item.action == "comment") != bool(item.content) or (
        item.reply and item.action != "comment"
    ):
        raise HTTPException(400, "请核对评论内容和操作")
    peer = target(item.sid, write=True)
    post = await resolve(item.sid, item.post, item.page)
    params = {"tid": post["tid"], "target_uin": int(peer)}
    if item.action == "comment":
        params["content"] = item.content
        if item.reply:
            data = await read("msg_detail", item.sid, tid=post["tid"], pos=item.offset, num=PAGE)
            parent = next((m for m in rows(data, "comments") if comment_key(m) == item.reply), None)
            if key(data, item.sid) != item.post or not parent:
                raise HTTPException(409, "评论已变化，请重新打开详情")
            params.update(comment_id=parent["comment_id"], comment_uin=parent["uin"])
    else:
        params["abstime"] = post["time"]
    return await submit(
        item.request_id, item.sid, peer, item.action + "_qzone", params, authorize=authorize
    )
