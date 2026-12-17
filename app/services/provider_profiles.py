from __future__ import annotations

import base64
import ctypes
import time
import uuid
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..config import ROOT, Settings, get_settings
from ..db import database


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(
        len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))
    ), buffer


def _protect(value: str) -> str:
    source, source_buffer = _blob(value.encode("utf-8"))
    target = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    if not crypt32.CryptProtectData(
        ctypes.byref(source), "Casper Memory", None, None, None, 1, ctypes.byref(target)
    ):
        raise ctypes.WinError()
    try:
        encrypted = ctypes.string_at(target.pbData, target.cbData)
        return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(target.pbData)
        del source_buffer


def _unprotect(value: str, *, encoding="utf-8") -> str:
    if not value.startswith("dpapi:"):
        return value
    source, source_buffer = _blob(base64.b64decode(value[6:]))
    target = _DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(target.pbData, target.cbData).decode(encoding)
    finally:
        ctypes.windll.kernel32.LocalFree(target.pbData)
        del source_buffer


def _secret_name(profile_id: str) -> str:
    return "CASPER_PROVIDER_KEY_" + profile_id.replace("-", "").upper()


def _read_env(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _write_env_value(name: str, value: str | None) -> None:
    path = ROOT / ".env"
    lines = _read_env(path)
    prefix = f"{name}="
    replacement = f"{name}={value}" if value is not None else None
    output: list[str] = []
    found = False
    for line in lines:
        if line.startswith(prefix):
            if not found and replacement is not None:
                output.append(replacement)
            found = True
        else:
            output.append(line)
    if not found and replacement is not None:
        output.append(replacement)
    temporary = path.with_suffix(".env.tmp")
    temporary.write_text("\n".join(output) + "\n", encoding="utf-8")
    temporary.replace(path)


def _read_env_value(name: str) -> str:
    prefix = f"{name}="
    for line in _read_env(ROOT / ".env"):
        if line.startswith(prefix):
            return line[len(prefix) :].strip().strip('"').strip("'")
    return ""


def _validate_api_base(value: str) -> str:
    normalized = value.strip().rstrip("/")
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("API 地址必须是完整的 http(s) URL")
    return normalized


def list_profiles() -> list[dict[str, Any]]:
    with database() as connection:
        rows = connection.execute(
            "SELECT * FROM provider_profiles ORDER BY is_active DESC, updated_at DESC"
        ).fetchall()
    return [
        {**dict(row), "has_api_key": bool(_read_env_value(_secret_name(row["id"])))}
        for row in rows
    ]


def create_profile(payload: dict[str, Any]) -> dict[str, Any]:
    profile_id = str(uuid.uuid4())
    now = time.time()
    api_key = payload.pop("api_key")
    activate = payload.pop("activate", True)
    payload.setdefault("native_audio", False)
    payload.setdefault("input_price", None)
    payload.setdefault("cached_input_price", None)
    payload.setdefault("output_price", None)
    payload.setdefault("currency", "USD")
    profile = {
        "id": profile_id,
        **payload,
        "api_base": _validate_api_base(payload["api_base"]),
        "is_active": int(activate),
        "created_at": now,
        "updated_at": now,
    }
    _write_env_value(_secret_name(profile_id), _protect(api_key))
    try:
        with database() as connection:
            if activate:
                connection.execute("UPDATE provider_profiles SET is_active = 0")
            connection.execute(
                """
                INSERT INTO provider_profiles(
                    id, name, provider, model, api_base, reasoning_effort, native_audio,
                    input_price, cached_input_price, output_price, currency,
                    is_active, created_at, updated_at
                ) VALUES (
                    :id, :name, :provider, :model, :api_base, :reasoning_effort, :native_audio,
                    :input_price, :cached_input_price, :output_price, :currency,
                    :is_active, :created_at, :updated_at
                )
                """,
                profile,
            )
    except Exception:
        _write_env_value(_secret_name(profile_id), None)
        raise
    return {**profile, "has_api_key": True}


def _origin(url: str):
    parts = urlparse(url)
    return parts.scheme, parts.hostname, parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)


def update_profile(profile_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    api_key = changes.pop("api_key", None)
    if "api_base" in changes:
        changes["api_base"] = _validate_api_base(changes["api_base"])
    with database() as connection:
        current = connection.execute(
            "SELECT * FROM provider_profiles WHERE id = ?", (profile_id,)
        ).fetchone()
        if not current:
            raise KeyError(profile_id)
        if ("api_base" in changes and not (api_key or "").strip()
                and _origin(changes["api_base"]) != _origin(current["api_base"])):
            raise ValueError("接口地址已换站，请填写新站点的 API Key，原档案未修改")
        if changes:
            assignments = ", ".join(f"{key} = ?" for key in changes)
            connection.execute(
                f"UPDATE provider_profiles SET {assignments}, updated_at = ? WHERE id = ?",
                [*changes.values(), time.time(), profile_id],
            )
        if api_key is not None:
            _write_env_value(_secret_name(profile_id), _protect(api_key))
    return next(item for item in list_profiles() if item["id"] == profile_id)


def activate_profile(profile_id: str) -> dict[str, Any]:
    with database() as connection:
        exists = connection.execute(
            "SELECT 1 FROM provider_profiles WHERE id = ?", (profile_id,)
        ).fetchone()
        if not exists:
            raise KeyError(profile_id)
        connection.execute("UPDATE provider_profiles SET is_active = 0")
        connection.execute(
            "UPDATE provider_profiles SET is_active = 1, updated_at = ? WHERE id = ?",
            (time.time(), profile_id),
        )
    return next(item for item in list_profiles() if item["id"] == profile_id)


def delete_profile(profile_id: str) -> None:
    with database() as connection:
        result = connection.execute(
            "DELETE FROM provider_profiles WHERE id = ?", (profile_id,)
        )
        if result.rowcount == 0:
            raise KeyError(profile_id)
    _write_env_value(_secret_name(profile_id), None)


def runtime_settings(profile_id: str | None = None) -> Settings:
    base = get_settings()
    with database() as connection:
        if profile_id:
            row = connection.execute(
                "SELECT * FROM provider_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT * FROM provider_profiles WHERE is_active = 1"
            ).fetchone()
    if not row:
        if profile_id:
            raise KeyError(profile_id)
        return base
    encrypted = _read_env_value(_secret_name(row["id"]))
    return replace(
        base,
        provider=row["provider"],
        native_audio=bool(row["native_audio"]),
        model=row["model"],
        api_base=row["api_base"],
        api_key=_unprotect(encrypted) if encrypted else "",
        reasoning_effort=row["reasoning_effort"],
        input_price=row["input_price"],
        cached_input_price=row["cached_input_price"],
        output_price=row["output_price"],
        currency=row["currency"],
    )
