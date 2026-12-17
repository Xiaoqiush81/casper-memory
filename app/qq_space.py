"""Scoped Qzone reads. No feed cache or chat side effects."""

import re
from hashlib import sha256

from fastapi import APIRouter, HTTPException, Query, Response

from . import qq, qq_account
from .db import database
from .services.contacts import policy

router = APIRouter(prefix="/api/channels/qq/space")
PAGE = 10


def target(sid, *, write=False):
    account = qq.owner().account
    if sid == 0:
        return account
    with database() as db:
        row = db.execute(
            """SELECT s.*,p.options FROM channel_sessions s JOIN channel_policy p ON p.session=s.id
               WHERE s.id=? AND s.account=? AND s.scene='friend'""",
            (sid, account),
        ).fetchone()
    access = policy(row).space if row else "off"
    if access == "off" or (write and access != "interact"):
        raise HTTPException(403, "这位好友未开放该空间权限")
    return row["peer"]


async def read(action, sid=0, **params):
    peer = target(sid)
    data = await qq_account.read_account("get_qzone_" + action, {"target_uin": int(peer), **params})
    if target(sid) != peer:
        raise HTTPException(409, "空间授权已变化")
    if not isinstance(data, dict):
        raise HTTPException(502, "空间数据不完整，请稍后刷新")
    return data


def plain(text):
    return re.sub(r"\[em\]e\d+\[/em\]", "[表情]", text or "", flags=re.I)


def post_info(peer, item):
    info = {"author": (item.get("nickname") or "")[:60],
            "title": plain(item.get("content"))[:80],
            "images": item.get("image_count", len(item.get("images") or [])), "time": item.get("time")}
    tid = item.get("tid") or ""
    if str(peer).isdecimal() and re.fullmatch(r"[a-fA-F0-9]{24}", str(tid)):
        info["url"] = f"https://user.qzone.qq.com/{peer}/mood/{tid}"
    return info


def key(item, sid=0):
    tid = item.get("tid")
    if not isinstance(tid, str) or not tid:
        raise HTTPException(502, "说说缺少标识，请刷新")
    return sha256(f"{qq.owner().account}:{sid}:{tid}".encode()).hexdigest()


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
async def posts(response: Response, pos: int = Query(0, ge=0, le=1000000), sid: int = 0):
    response.headers["Cache-Control"] = "no-store"
    data = await read("msg_list", sid, pos=pos, num=PAGE)
    items = rows(data, "msglist")
    profile = await read("profile", sid) if pos == 0 else {}
    return {
        "name": text(profile, "name"),
        "description": text(profile, "description"),
        "next": next_page(data, "total", pos, items),
        "items": [
            {
                "key": key(item, sid),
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


async def resolve(sid, post, page):
    data = await read("msg_list", sid, pos=page, num=PAGE)
    item = next((m for m in rows(data, "msglist") if key(m, sid) == post), None)
    if not item:
        raise HTTPException(409, "这页说说已变化，请刷新列表")
    return item


def comment_key(item):
    comment_id = item.get("comment_id")
    if not isinstance(comment_id, str) or not comment_id or not item.get("uin"):
        return None
    return sha256(f"{comment_id}:{item['uin']}:{text(item, 'content')}".encode()).hexdigest()


@router.get("/detail")
async def detail(
    response: Response,
    post: str = Query(pattern="^[0-9a-f]{64}$"),
    page: int = Query(ge=0, le=1000000),
    pos: int = Query(0, ge=0, le=1000000),
    sid: int = 0,
):
    response.headers["Cache-Control"] = "no-store"
    item = await resolve(sid, post, page)
    data = await read("msg_detail", sid, tid=item["tid"], pos=pos, num=PAGE)
    if key(data, sid) != post:
        raise HTTPException(409, "无法核对这条说说，请刷新列表")
    items = rows(data, "comments")
    return {
        "content": text(data, "content"),
        "next": next_page(data, "comment_num", pos, items),
        "comments": [
            {
                **comment(m),
                "key": comment_key(m),
                "replies": [comment(r) for r in rows(m, "replies")],
            }
            for m in items
        ],
    }


@router.get("/proposal")
def proposal(response: Response):
    response.headers["Cache-Control"] = "no-store"
    owner = qq.owner()
    with database() as db:
        draft = db.execute(
            """SELECT revision,body,created FROM space_proposals p
            JOIN channel_sessions s ON p.session=s.id WHERE s.account=? AND s.chat=?
            AND p.created>=unixepoch()-7*86400""",
            (owner.account, owner.chat),
        ).fetchone()
        return dict(draft) if draft else None


@router.delete("/proposal/{revision}")
def discard(revision: str):
    owner = qq.owner()
    with database() as db:
        if not db.execute(
            """DELETE FROM space_proposals WHERE revision=? AND session IN
            (SELECT id FROM channel_sessions WHERE account=? AND chat=?)""",
            (revision, owner.account, owner.chat),
        ).rowcount:
            raise HTTPException(409, "这条草稿已变化，请刷新")
    return {"ok": True}
