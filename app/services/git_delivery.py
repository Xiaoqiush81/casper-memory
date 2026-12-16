"""Publish only declared changes from a locked collaboration checkout."""
import json
import os
import re
import subprocess

from . import checkouts
from .checkouts import git

BRANCH = "casper/collab"
GUIDE = """
本轮明确要求 Git 交付。你只改代码、验证，提交和推送由小家核对后执行。
验证通过时，在答复末尾另起一行 GIT: 后写单行 JSON，键为实际改动的项目名，值含简短提交说明和本次全部文件的相对路径。
示例 GIT: {"el":{"title":"修复类型检查","files":["src/a.el"]}}
不要列凭据、构建产物、无关文件。失败或没改动就省略此行。不要声称已提交或推送。
"""


def request(text):
    parts = text.split(maxsplit=2)
    if len(parts) == 3 and parts[0] == "/委派":
        return {"提交": "commit", "推送": "push"}.get(parts[1])


def remote(name):
    target = checkouts.destination(name)
    if target:
        url = git(target, "remote", "get-url", "--push", "origin").decode().strip()
        if re.fullmatch(r"https://github[.]com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", url):
            return url
    raise ValueError("原项目没有可用的 GitHub 地址")


def snapshot(path):
    if git(path, "status", "--porcelain"):
        raise ValueError(f"{path.name} 有未提交的改动，先检查副本，避免混入本次交付。")
    return git(path, "rev-parse", "HEAD").decode().strip()


def push(path, url, sha):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    if proxy := os.getenv("CASPER_GIT_PROXY"):
        env["HTTPS_PROXY"] = proxy
    git(path, "push", "--no-follow-tags", url, f"{sha}:refs/heads/{BRANCH}", env=env)


def publish(raw, mode, allowed, heads, valid):
    """Preflight the full manifest, then report each irreversible step separately."""
    plan = []
    try:
        entries = json.loads(raw)
        if not isinstance(entries, dict) or not entries or not entries.keys() <= heads.keys():
            raise ValueError
        for name in heads.keys() - entries.keys():
            path, head = heads[name]
            if snapshot(path) != head:
                raise ValueError
        for name, entry in entries.items():
            path, head = heads[name]
            title, files = entry["title"], entry["files"]
            if not isinstance(title, str) or not title.strip() or len(title) > 180 or "\x00" in title:
                raise ValueError
            if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
                raise ValueError
            if allowed.get(name) not in (mode, "push"):
                return f"{name} 未开放这项 Git 权限，本次没有提交。"
            if git(path, "rev-parse", "HEAD").decode().strip() != head:
                raise ValueError
            status = git(path, "status", "--porcelain=v1", "--no-renames", "-z", "-uall")
            changed = {item[3:].decode() for item in status.split(b"\0") if item}
            if changed != set(files) or any(f.split("/")[-1].lower().startswith(".env") for f in files):
                return f"{name} 的实际改动与交付清单不符或包含环境文件，没有提交。"
            plan.append((path, head, title, files, remote(name) if mode == "push" else None))
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        return "交付清单、版本或远端核对失败，没有提交。请检查副本。"

    reports = []
    for path, head, title, files, url in plan:
        if not valid():
            reports.append("授权已变化，停止后续操作。")
            break
        try:
            if git(path, "branch", "--show-current").decode().strip() != BRANCH:
                git(path, "switch", "-c", BRANCH)
            git(path, "update-ref", "refs/casper/base", checkouts.baseline(path).decode())
            git(path, "--literal-pathspecs", "add", "--", *files)
            git(path, "--literal-pathspecs", "commit", "--only", "-m", title, "--", *files)
            sha = git(path, "rev-parse", "HEAD").decode().strip()
        except (OSError, subprocess.SubprocessError):
            reports.append(f"{path.name} 提交未确认，后续停止，请检查副本。")
            break
        reports.append(f"{path.name} 已提交 {sha[:10]}")
        if url:
            if not valid():
                reports.append("授权已变化，停止推送。")
                break
            try:
                push(path, url, sha)
                reports[-1] += f"，已推送到 {BRANCH}"
            except (OSError, subprocess.SubprocessError):
                reports.append(f"{path.name} 推送未确认，保留本地提交。请核对远端，后续停止。")
                break
    return "\n".join(reports)
