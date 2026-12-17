"""Exercise local Git and the same repository actions used by both Codex entry points."""

import json
import subprocess
from types import SimpleNamespace

from app.services import git_delivery as git, github_tools as gh

REPO = "team/demo"
NAME = "team@demo"


def call(action, **fields):
    return gh.Request(repo=REPO, action=action, **fields)


def test_push_then_pr_uses_real_branch_and_stops_on_failure(tmp_path, monkeypatch):
    path = tmp_path / NAME
    path.mkdir()
    remote = tmp_path / "remote"
    git.git(tmp_path, "init", "--bare", "remote")
    git.git(path, "init", "-b", "main")
    git.git(path, "config", "user.name", "Test")
    git.git(path, "config", "user.email", "test@example.invalid")
    git.git(path, "commit", "--allow-empty", "-m", "initial")
    (path / "fix.txt").write_text("checked", encoding="utf8")
    tool = gh.GitHub(lambda: True, heads={NAME: (path, git.snapshot(path))})
    pushed, posted = [], []
    original = git.push

    def push(folder, url, sha, branch):
        assert url == "https://github.com/team/demo.git"
        pushed.append(branch)
        original(folder, str(remote), sha, branch)

    def api(endpoint, method, **data):
        assert endpoint == "repos/team/demo/pulls" and method == "POST"
        assert data["base"] == "main" and data["head"] == "fix"
        assert git.git(remote, "show", "fix:fix.txt") == b"checked"
        posted.append(data)
        return {"html_url":"https://github.com/team/demo/pull/42"}

    monkeypatch.setattr(git, "push", push)
    monkeypatch.setattr(gh, "api", api)
    op = call("push_branch", head="fix", title="fix", files=["fix.txt"])
    pr = call("pr_create", title="fix", body="verified", base="main", head="fix")
    assert "不符" in tool.batch([op.model_copy(update={"files":["wrong.txt"]}), pr])
    assert not posted and not pushed
    assert "pull/42" in tool.batch([op, pr])
    assert len(posted) == 1 and pushed == ["fix"]


def test_scoped_tool_checks_each_action_and_does_not_expand_on_fork(monkeypatch):
    live = True
    tool = gh.GitHub(lambda: live, heads={NAME: (None, "")})
    sent = []

    def api(endpoint, method="GET", **data):
        nonlocal live
        sent.append((endpoint, method, data))
        live = False
        return {"html_url":"https://github.com/team/demo/issues/2"}

    monkeypatch.setattr(gh, "api", api)
    issue = call("issue_create", title="problem", body="details")
    assert "没有执行" in tool.batch([issue, issue])
    assert "没有执行" in tool.batch([issue, issue.model_copy(update={"repo":"another/demo"})])
    assert not tool.invoke(call("clone"))[0]
    assert not tool.invoke(issue.model_copy(update={"repo":"team/.."}))[0]
    assert not sent
    result = tool.batch([issue, call("comment", number=2, body="comment")])
    assert "issues/2" in result and "授权已变化" in result
    assert sent == [("repos/team/demo/issues", "POST", {"title":"problem","body":"details"})]


def test_native_tool_only_answers_its_thread_once(monkeypatch):
    tool = gh.GitHub(lambda: True)
    sent = []

    def run(args, **kwargs):
        sent.append((args, json.loads(kwargs["input"])))
        return SimpleNamespace(stdout=b'{"html_url":"https://github.com/team/demo/issues/1"}', returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    fields = call("issue_create", title="example", body="--input @local-file").model_dump()
    event = dict(tool="github", arguments=fields, threadId="owner")
    assert not tool.handle(event, "other")["success"]
    assert not tool.handle(dict(event, tool="shell"), "owner")["success"]
    for _ in range(2):
        assert tool.handle(event, "owner")["success"]
    assert len(sent) == 1 and sent[0][1]["body"] == fields["body"]
    assert fields["body"] not in sent[0][0]


def test_no_retry_or_leak_for_unknown_write(monkeypatch):
    tool = gh.GitHub(lambda: True)
    sent = []

    def run(args, **kwargs):
        sent.append(args)
        return SimpleNamespace(returncode=1, stderr=b"private stderr")

    monkeypatch.setattr(subprocess, "run", run)
    ok, text = tool.invoke(call("comment", number=1, body="hello"))
    assert not ok and len(sent) == 1 and "private" not in text


def test_read_review_merge_and_close(monkeypatch):
    tool = gh.GitHub(lambda: True)
    sha = "1"*40
    sent = []

    def api(endpoint, method="GET", **fields):
        sent.append((endpoint, method, fields))
        if endpoint.endswith("/pulls/7"):
            return {"head":{"sha":sha, "label":"fix"}, "base":{"ref":"main"}}
        if endpoint.endswith("check-runs"):
            return {"check_runs":[{"name":"CI","conclusion":"success"}]}
        if endpoint.endswith("/files"):
            return [{"filename":"main","patch":"+fix"}]
        if endpoint.endswith("/merge"):
            return {"merged":True}
        return {"html_url":"https://github.com/team/demo/issues/7"}

    monkeypatch.setattr(gh, "api", api)
    assert "fix" in tool.invoke(call("pr_view", number=7))[1]
    assert "+fix" in tool.invoke(call("pr_diff", number=7))[1]
    assert "success" in tool.invoke(call("checks", number=7))[1]
    assert tool.invoke(call("review", number=7, body="needs a test"))[0]
    assert sent[-1][2]["event"] == "COMMENT"
    assert not tool.invoke(call("merge", number=7))[0]
    assert tool.invoke(call("merge", number=7, sha=sha))[0]
    assert sent[-1][1:] == ("PUT", {"sha":sha})
    assert tool.invoke(call("issue_close", number=7))[0]
    assert sent[-1][1:] == ("PATCH", {"state":"closed"})


def test_first_commit_and_push_to_empty_repository(tmp_path):
    path = tmp_path / NAME
    path.mkdir()
    remote = tmp_path / "remote"
    git.git(tmp_path, "init", "--bare", "remote")
    git.git(path, "init", "-b", "main")
    git.git(path, "config", "user.name", "Test")
    git.git(path, "config", "user.email", "test@example.invalid")
    assert git.snapshot(path) is None
    heads = {NAME: (path, None)}
    op = git.Operation(project=NAME, action="push", title="first", branch="", files=["a.txt"])
    (path / "a.txt").write_bytes(b"initial")
    def publish():
        return git.publish([op], {NAME: "publish"}, heads, lambda: True, remote_url=str(remote))
    assert "已推送" in publish()
    assert git.git(remote, "show", "main:a.txt") == b"initial"
    assert b"initial" in git.checkouts.changes(path)[0]
    assert "版本已变化" in publish()


def test_ssh_target_and_safe_failure(tmp_path, monkeypatch):
    path = tmp_path / "newproject"
    path.mkdir()
    git.git(path, "init", "-b", "main")
    monkeypatch.setenv("CASPER_PROJECT_TARGETS", str(tmp_path))
    ssh = "git@github.com:team/demo.git"
    git.git(path, "remote", "add", "origin", ssh)
    assert git.remote(path.name) == ssh
    assert git.repo_from_url("ssh://git@github.com/team/demo.git") == REPO
    assert gh.GitHub(lambda: True, heads={path.name: (path, None)}).targets == {REPO: path.name}
    git.git(path, "remote", "set-url", "origin", "git@github.com.invalid:team/demo.git")
    assert gh.GitHub(lambda: True, heads={path.name: (path, None)}).unmapped == [path.name]
    error = subprocess.CalledProcessError(1, "git", stderr=b"private data: non-fast-forward")
    assert "远端" in git.failure(error) and "private" not in git.failure(error)


def test_bad_checkout_does_not_block_healthy_project(tmp_path, monkeypatch):
    def snapshot(path):
        if path.name == "bad":
            raise subprocess.CalledProcessError(1, "git", stderr=b"private error")
        assert path.name == "ready"
        return "base"

    monkeypatch.setattr(git, "snapshot", snapshot)
    paths = [tmp_path / name for name in ("bad", "ready", "no-git")]
    heads, guide = git.prepare(paths, {"bad": "publish", "ready": "commit"})
    assert heads == {"ready": (paths[1], "base")}
    assert "bad" in guide and "private" not in guide and "ready" in guide
