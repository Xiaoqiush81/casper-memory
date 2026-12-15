"""Read-only Qzone for the locally bound account. No feed cache or chat side effects."""

from hashlib import sha256

import httpx
from fastapi import APIRouter, HTTPException, Query, Response

from . import qq, qq_account

router = APIRouter(prefix="/api/channels/qq/space")
PAGE = 10


async def read(action, **params):
    account = qq.owner().account
    try:
        async with qq_account.connection() as client:
            await qq.verify_account(client, account)
            result = qq.result(
                await client.post(
                    "/get_qzone_" + action, json={"target_uin": int(account), **params}, timeout=12
                )
            )
            if not qq.connection.active or not qq.status["connected"]:
                raise HTTPException(409, "QQ 连接已断开")
            if not isinstance(result, dict):
                raise TypeError
            return result
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, "空间暂时不可用，请核对小号连接和访问权限") from exc


def key(item):
    tid = item.get("tid")
    if not isinstance(tid, str) or not tid:
        raise HTTPException(502, "说说缺少标识，请刷新")
    return sha256(tid.encode()).hexdigest()


def text(item, field):
    value = item.get(field)
    return value if isinstance(value, str) else ""


def count(item, field):
    value = item.get(field)
    return value if type(value) is int and value >= 0 else 0


def rows(data, field):
    items = data.get(field)
    if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
        raise HTTPException(502, "空间数据不完整，请稍后刷新")
    return items


def next_page(data, field, pos, items):
    end = pos + len(items)
    return end if items and end < count(data, field) else None


@router.get("")
async def posts(response: Response, pos: int = Query(0, ge=0, le=1000000)):
    response.headers["Cache-Control"] = "no-store"
    data = await read("msg_list", pos=pos, num=PAGE)
    items = rows(data, "msglist")
    profile = await read("profile") if pos == 0 else {}
    return {
        "name": text(profile, "name"),
        "description": text(profile, "description"),
        "next": next_page(data, "total", pos, items),
        "items": [
            {
                "key": key(item),
                "content": text(item, "content"),
                "time": count(item, "time"),
                "comments": count(item, "comment_num"),
                "images": len(item["images"]) if isinstance(item.get("images"), list) else 0,
                "private": item.get("is_private") is True,
            }
            for item in items
        ],
    }


def comment(item):
    return {
        "name": text(item, "name"),
        "content": text(item, "content"),
        "time": count(item, "time"),
    }


@router.get("/detail")
async def detail(
    response: Response,
    post: str = Query(pattern="^[0-9a-f]{64}$"),
    page: int = Query(ge=0, le=1000000),
    pos: int = Query(0, ge=0, le=1000000),
):
    response.headers["Cache-Control"] = "no-store"
    # Recheck membership in the account's own page. Never accept an arbitrary tid or author.
    data = await read("msg_list", pos=page, num=PAGE)
    item = next((m for m in rows(data, "msglist") if key(m) == post), None)
    if not item:
        raise HTTPException(409, "这页说说已变化，请刷新列表")
    data = await read("msg_detail", tid=item["tid"], pos=pos, num=PAGE)
    if key(data) != post:
        raise HTTPException(409, "无法核对这条说说，请刷新列表")
    items = rows(data, "comments")
    return {
        "content": text(data, "content"),
        "next": next_page(data, "comment_num", pos, items),
        "comments": [
            {**comment(m), "replies": [comment(r) for r in rows(m, "replies")]} for m in items
        ],
    }
