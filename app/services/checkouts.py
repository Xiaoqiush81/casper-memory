"""One writer per collaboration checkout. Only explicit local pairs allow patch transfer."""

import asyncio
import hashlib
import os
import subprocess
from pathlib import Path

_locks = {}


def lock(path):
    return _locks.setdefault(Path(path).resolve(), asyncio.Lock())


def destination(name):
    base = os.getenv("CASPER_PROJECT_TARGETS")
    if base:
        root = Path(base).resolve()
        target = (root / name).resolve()
        if target.parent == root and (target / ".git").is_dir():
            return target


def git(path, *args, data=None, env=None, timeout=30):
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        input=data,
        env=env,
        capture_output=True,
        timeout=timeout,
        check=True,
    )
    return result.stdout


def baseline(path):
    ref = "refs/casper/base"
    try:
        return git(path, "rev-parse", "--verify", ref).strip()
    except subprocess.CalledProcessError:
        return git(path, "rev-parse", "HEAD").strip()


def changes(path):
    body = git(path, "diff", "--no-ext-diff", "--no-textconv", "--binary", baseline(path).decode(), "--")
    if len(body) > 8 * 1024 * 1024:
        raise ValueError("改动超过 8 MB，请在电脑上检查")
    return body, hashlib.sha256(body).hexdigest()


def compatible(path, target):
    return bool(target and path != target and baseline(path) == git(target, "rev-parse", "HEAD").strip())


def transfer(path, target, expected):
    patch, digest = changes(path)
    if not patch or expected != digest:
        raise ValueError("改动已变化，请重新预览")
    if not compatible(path, target):
        raise ValueError("两份项目的基准版本不同")
    if git(target, "status", "--porcelain"):
        raise ValueError("目标有未提交的内容，请先处理")
    git(target, "apply", "--check", "-", data=patch)
    git(target, "apply", "-", data=patch)
