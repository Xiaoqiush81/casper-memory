"""Device opt-in and encrypted Web Push. Preview text requires a per-device opt-in."""
import base64
import json
import logging
from typing import Literal
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import APIRouter, HTTPException
from py_vapid import Vapid
from pydantic import BaseModel
from pywebpush import WebPushException, webpush
from requests import RequestException

from .config import get_settings
from .db import database
from .plugins import enabled_plugins, proactive

router = APIRouter(prefix="/api/push")
SUBJECT = "https://casper-home.kew-casper.workers.dev"


class Device(BaseModel):
    endpoint: str


class Keys(BaseModel):
    p256dh: str
    auth: str


class PushStyle(Device):
    style: Literal["private", "casper", "preview"]


@router.put("/style")
def change_style(payload: PushStyle):
    with database() as db:
        if not db.execute("UPDATE push_subscriptions SET style=? WHERE endpoint=?",
                          (payload.style, payload.endpoint)).rowcount:
            raise HTTPException(404, "请重新开启通知")
    return {"style": payload.style}


class Subscription(Device):
    keys: Keys


def signing_key():
    return Vapid.from_file(str(get_settings().data_dir / "webpush.pem"))


@router.get("/key")
def public_key():
    raw = signing_key().public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return {"key": base64.urlsafe_b64encode(raw).decode().rstrip("=")}


@router.put("/subscription")
def subscribe(device: Subscription):
    url = urlsplit(device.endpoint)
    hosts = {"web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com"}
    if url.scheme != "https" or url.netloc not in hosts or not url.path.strip("/"):
        raise HTTPException(400, "暂不支持这个浏览器的推送服务")
    with database() as db:
        db.execute("""INSERT INTO push_subscriptions(endpoint,p256dh,auth) VALUES (?,?,?)
                      ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh,auth=excluded.auth,
                      style=CASE WHEN p256dh=excluded.p256dh AND auth=excluded.auth THEN style ELSE 'private' END""",
                   (device.endpoint, device.keys.p256dh, device.keys.auth))
        style = db.execute("SELECT style FROM push_subscriptions WHERE endpoint=?", (device.endpoint,)).fetchone()[0]
    return {"ok": True, "style": style}


@router.delete("/subscription")
def unsubscribe(device: Device):
    with database() as db:
        db.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (device.endpoint,))
    return {"ok": True}


def notification(chat, message, style, caption):
    if not chat or not message:
        return {"chat": chat}
    payload = {"chat": chat, "id": message["id"]}
    if style == "casper" and caption:
        payload["body"] = caption
    elif style == "preview":
        text = " ".join(message["content"].split())
        if not any(word in text for word in ("MEMORY_CANDIDATE:", "SEARCH_HISTORY:", "PUSH_TEXT:", "://")):
            payload["body"] = text[:64] + ("…" if len(text) > 64 else "")
    return payload


def deliver(chat: str | None, endpoint: str | None = None, *, message=None, caption="") -> int:
    with database() as db:
        devices = db.execute("SELECT * FROM push_subscriptions WHERE ? IS NULL OR endpoint=?",
                             (endpoint, endpoint)).fetchall()
    sent = 0
    for row in devices:
        target = dict(row)
        address = target.pop("endpoint")
        payload = notification(chat, message, target.pop("style"), caption)
        try:
            webpush(subscription_info={"endpoint": address, "keys": target},
                    data=json.dumps(payload, ensure_ascii=False), vapid_private_key=signing_key(),
                    vapid_claims={"sub": SUBJECT}, ttl=3600, timeout=10)
            sent += 1
        except WebPushException as error:
            code = getattr(error.response, "status_code", None)
            if code in (404, 410):
                unsubscribe(Device(endpoint=address))
            logging.getLogger(__name__).warning("Web Push rejected (%s)", code)
        except (RequestException, ValueError, OSError) as error:
            logging.getLogger(__name__).warning("Web Push unavailable (%s)", type(error).__name__)
    return sent


@router.post("/test")
def test_notification(device: Device):
    if not deliver(None, device.endpoint):
        raise HTTPException(502, "推送未被接收，请检查网络或重新开启通知")
    return {"ok": True}


class CheckInSettings(BaseModel):
    chat: str | None


@router.get("/proactive")
def check_in_settings():
    selected = proactive.target()
    return {"chat": selected[0] if selected else None, "available": "life" in enabled_plugins()}


@router.put("/proactive")
def configure_check_in(payload: CheckInSettings):
    try:
        proactive.configure(payload.chat)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return check_in_settings()
