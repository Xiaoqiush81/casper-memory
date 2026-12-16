"""Owner-selected GitHub repositories become ordinary collaboration checkouts."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import contacts, git_delivery


def catalog():
    rows = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--paginate",
         "user/repos?affiliation=owner,collaborator,organization_member&per_page=100",
         "--jq", ".[] | [.full_name,.private,.permissions.push,.archived] | @tsv"],
        capture_output=True, check=True, timeout=45, env=git_delivery.github_env(),
    ).stdout.decode()
    local = {}
    for name in contacts.workspaces():
        try:
            url = git_delivery.remote(name)
        except (ValueError, OSError, subprocess.SubprocessError):
            continue
        local[url.removeprefix("https://github.com/").removesuffix(".git").lower()] = name
    result = []
    for line in rows.splitlines():
        if not line.strip():
            continue
        full, private, push, archived = line.split("\t")
        workspace = local.get(full.lower(), full.replace("/", "@"))
        result.append(dict(full_name=full, workspace=workspace, private=private == "true",
                           push=push == "true" and archived != "true", archived=archived == "true"))
    return sorted(result, key=lambda repo: repo["full_name"].lower())


def prepare(name):
    root = contacts.workspace_root()
    if not root:
        raise ValueError("请在本机配置协作副本目录。")
    if "@" not in name or name not in {r["workspace"] for r in catalog()}:
        raise ValueError("当前 GitHub 账号的仓库列表有变化，请重新选择。")
    url = git_delivery.remote(name)
    target = root / name
    if target.resolve() != target or target.parent != root or not contacts.separate_checkout(target):
        raise ValueError("请选择独立于小家和主工作区的协作目录。")
    if name in contacts.workspaces():
        return
    if target.exists():
        raise ValueError("同名路径已存在，未覆盖。")
    clone(target, url)


def clone(target, url):
    # The staging parent has no .git, so a partial clone never appears in the panel.
    with TemporaryDirectory(dir=target.parent) as folder:
        path = Path(folder) / "repo"
        git_delivery.github_git(folder, "clone", "--no-recurse-submodules", url, "repo", timeout=90)
        try:
            git_delivery.snapshot(path)
        except subprocess.CalledProcessError as exc:
            raise ValueError("仓库没有可用的默认版本，请先检查默认分支和首个提交。") from exc
        path.rename(target)
