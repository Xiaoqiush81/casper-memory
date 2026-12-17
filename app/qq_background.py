"""Optional local SnowLuma management for one explicitly selected QQ account."""
import base64
import ctypes as ct
import json
import os
import threading
from ctypes import wintypes as win
from pathlib import Path

import httpx

from .services.provider_profiles import _unprotect


def file_users(path):
    """Ask Windows which processes have the file open. No database access."""
    class Process(ct.Structure):
        _fields_ = [("pid", win.DWORD), ("start", win.FILETIME), ("app", win.WCHAR * 256),
                    ("service", win.WCHAR * 64), ("type", win.DWORD), ("status", win.DWORD),
                    ("session", win.DWORD), ("restartable", win.BOOL)]

    rm = ct.WinDLL("rstrtmgr")
    handle = win.DWORD()
    if rm.RmStartSession(ct.byref(handle), 0, ct.create_unicode_buffer(33)):
        return set()
    try:
        files = (win.LPCWSTR * 1)(str(path))
        if rm.RmRegisterResources(handle, 1, files, 0, None, 0, None):
            return set()
        rows = (Process * 16)()
        count, needed, reason = win.UINT(len(rows)), win.UINT(), win.DWORD()
        if rm.RmGetList(handle, ct.byref(needed), ct.byref(count), rows, ct.byref(reason)):
            return set()
        return {rows[i].pid for i in range(count.value)}
    finally:
        rm.RmEndSession(handle)


_lock = threading.Lock()


def configured(account):
    return bool(os.name == "nt" and account and account.isdecimal()
                and account == os.getenv("CASPER_QQ_AUTO_ACCOUNT")
                and os.getenv("CASPER_QQ_CLIENT_DIR") and os.getenv("CASPER_QQ_DATA_ROOT")
                and os.getenv("CASPER_QQ_ADMIN_FILE"))


def select_process(rows, account, owners):
    matches = [r for r in rows if r.get("pid") in owners]
    if len(matches) != 1:
        return None
    row = matches[0]
    for identity in (row.get("uin"), (row.get("account") or {}).get("uin")):
        if identity and str(identity) not in ("0", account):
            return None
    return row


def attach(account):
    if not configured(account):
        return ""
    if not _lock.acquire(blocking=False):
        return "正在连接小号…"
    try:
        folder = Path(os.environ["CASPER_QQ_CLIENT_DIR"])
        config = json.loads((folder / "config/runtime.json").read_text("utf-8-sig"))
        if config["hookAutoLoad"] is not False or config["webuiPort"] != 5099:
            return "请检查 SnowLuma 的自动接入开关和管理端口。"
        path = Path(os.environ["CASPER_QQ_DATA_ROOT"]) / account / "nt_qq/nt_db/nt_msg.db"
        owners = file_users(path) if path.is_file() else set()
        if not owners:
            return "正在等 QQ 登录小号。如果手机收到登录确认，请点允许。"
        # Windows ConvertFrom-SecureString stores a DPAPI blob as hexadecimal UTF-16LE.
        blob = bytes.fromhex(Path(os.environ["CASPER_QQ_ADMIN_FILE"]).read_text("utf-8-sig"))
        password = _unprotect("dpapi:" + base64.b64encode(blob).decode(), encoding="utf-16le")
        with httpx.Client(base_url="http://127.0.0.1:5099", trust_env=False, timeout=8) as client:
            login = client.post("/api/login", json={"password": password}).json()
            if not login.get("token"):
                return "SnowLuma 管理登录失败，请核对本机设置。"
            client.headers["Authorization"] = "Bearer " + login["token"]
            try:
                rows = client.get("/api/processes").raise_for_status().json()["list"]
                row = select_process(rows, account, owners)
                if not row or row["pid"] not in file_users(path):
                    return "还没认出绑定的小号，暂未接入。"
                if row.get("injected") or row.get("connected") or row.get("status") != "available":
                    return "正在等小号的收发服务就绪。"
                response = client.post(f"/api/processes/{row['pid']}/load", json={})
                if response.raise_for_status().json().get("success"):
                    return "已请求接入，正在核对小号。"
                return "SnowLuma 未能接入小号，请稍后重试。"
            finally:
                client.post("/api/logout", json={})
    except (OSError, KeyError, TypeError, ValueError, httpx.HTTPError):
        return "暂时连不上 SnowLuma，请检查后台和登录设置。"
    finally:
        _lock.release()
