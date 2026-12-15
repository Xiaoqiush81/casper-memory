"""Owner-approved QQ profile presets and explicit outgoing uploads."""

import asyncio
import os
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, Form, HTTPException, UploadFile

from . import qq
from .db import database
from .qq_media import encoded_image
from .services.attachments import MAX_UPLOAD_BYTES, attachment_path, save_attachment
from .services.contacts import policy, settings

router = APIRouter(prefix="/api/channels/qq")
changing = asyncio.Lock()


def connection():
    token = os.getenv("CASPER_QQ_HTTP_TOKEN")
    if not token or not qq.enabled():
        raise HTTPException(409, "QQ 尚未连接")
    return httpx.AsyncClient(
        base_url="http://127.0.0.1:3000",
        trust_env=False,
        timeout=30,
        headers={"Authorization": "Bearer " + token},
    )


@router.post("/contacts/{sid}/upload")
async def upload(sid: int, file: UploadFile):
    owner = qq.owner()
    with database() as db:
        row = db.execute(
            "SELECT * FROM channel_sessions WHERE id=? AND account=? AND enabled", (sid, owner.account)
        ).fetchone()
        if not row:
            raise HTTPException(404, "该联系人不可用")
        rules = policy(settings(db, owner.account, row["scene"], row["peer"]))
    try:
        item = await asyncio.to_thread(save_attachment, file.file, Path(file.filename or "").name)
        image = item["media_type"].startswith("image/")
        if row["chat"] != owner.chat and not (rules.media if image else rules.files):
            raise HTTPException(403, "请先开启该类型的附件权限")
        group = row["scene"] == "group"
        target = {"group_id" if group else "user_id": int(row["peer"])}
        scope = "group" if group else "private"
        path = attachment_path(item["id"]).resolve()
        if image:
            endpoint = "/send_" + scope + "_msg"
            target["message"] = [{"type": "image", "data": {"file": encoded_image(path.read_bytes())}}]
        else:
            endpoint = "/upload_" + scope + "_file"
            target.update(file=path.as_uri(), name=Path(file.filename).name)
        async with connection() as client:
            await qq.verify_account(client, owner.account)
            qq.result(await client.post(endpoint, json=target))
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(409, "附件无效或发送结果未知，请核对后再试") from exc
    return {"ok": True}


@router.get("/looks")
def looks():
    account = qq.owner().account
    with database() as db:
        rows = db.execute(
            "SELECT * FROM qq_looks WHERE account=? ORDER BY id DESC", (account,)
        ).fetchall()
        last = db.execute(
            """SELECT previous_name,happened,result FROM qq_changes WHERE account=?
                           ORDER BY id DESC LIMIT 1""",
            (account,),
        ).fetchone()
    return {
        "items": [{k: v for k, v in dict(r).items() if k != "account"} for r in rows],
        "last": dict(last) if last else None,
    }


@router.post("/looks")
async def save_look(
    nickname: str = Form("", max_length=24),
    signature: str = Form("", max_length=100),
    avatar: UploadFile | None = None,
    automatic: bool = Form(False),
):
    key = ""
    if avatar and avatar.filename:
        try:
            body = await avatar.read(MAX_UPLOAD_BYTES + 1)
            encoded_image(body)
            await avatar.seek(0)
            from .qq_media import image_name

            key = (await asyncio.to_thread(save_attachment, avatar.file, image_name(body)))["id"]
        except ValueError as exc:
            raise HTTPException(400, "请上传小于 16 MB 的 PNG、JPEG 或 WebP") from exc
    if not (key or nickname.strip() or signature.strip()):
        raise HTTPException(400, "请填写昵称、签名或选择头像")
    with database() as db:
        db.execute(
            """INSERT INTO qq_looks(account,nickname,signature,avatar,enabled)
            VALUES (?,?,?,?,?)""",
            (qq.owner().account, nickname.strip(), signature.strip(), key, automatic),
        )
    return {"ok": True}


@router.delete("/looks/{lid}")
def remove_look(lid: int):
    with database() as db:
        db.execute("DELETE FROM qq_looks WHERE id=? AND account=?", (lid, qq.owner().account))
    return {"ok": True}


async def apply(client, lid=None):
    account = qq.owner().account
    async with changing:
        with database() as db:
            row = db.execute(
                """SELECT * FROM qq_looks WHERE account=? AND
                ((? IS NULL AND enabled=1) OR id=?) ORDER BY used IS NOT NULL,used,id LIMIT 1""",
                (account, lid, lid),
            ).fetchone()
            if not row:
                return False
            last = db.execute(
                "SELECT * FROM qq_changes WHERE account=? ORDER BY id DESC LIMIT 1", (account,)
            ).fetchone()
            if last and lid is None and (last["look"] == row["id"] or last["result"] == "unknown"):
                return False
            if last and time.time() - last["happened"] < (60 if lid else 86400):
                return False
        login = await qq.verify_account(client, account)
        with database() as db:
            if not db.execute("SELECT 1 FROM qq_looks WHERE id=?", (row["id"],)).fetchone():
                return False
            change = db.execute(
                """INSERT INTO qq_changes(account,look,previous_name,happened)
                VALUES (?,?,?,?)""",
                (account, row["id"], login.get("nickname", ""), time.time()),
            ).lastrowid
        actions = []
        if row["nickname"]:
            actions.append(("/set_qq_profile", {"nickname": row["nickname"]}))
        if row["signature"]:
            actions.append(("/set_self_longnick", {"longNick": row["signature"]}))
        if row["avatar"]:
            actions.append(
                ("/set_qq_avatar", {"file": encoded_image(attachment_path(row["avatar"]).read_bytes())})
            )
        for path, params in actions:
            await qq.verify_account(client, account)
            qq.result(await client.post(path, json=params))
        check = await qq.verify_account(client, account)
        outcome = (
            "confirmed" if row["nickname"] and check.get("nickname") == row["nickname"] else "accepted"
        )
        with database() as db:
            db.execute("UPDATE qq_changes SET result=? WHERE id=?", (outcome, change))
            db.execute("UPDATE qq_looks SET used=? WHERE id=?", (time.time(), row["id"]))
        return True


@router.post("/looks/{lid}/apply")
async def apply_look(lid: int):
    try:
        async with connection() as client:
            if not await apply(client, lid):
                raise HTTPException(409, "请检查方案，手动切换至少间隔一分钟")
    except (ValueError, OSError, KeyError, httpx.HTTPError) as exc:
        raise HTTPException(409, "未能确认修改结果，请在 QQ 核对") from exc
    return {"ok": True}
