"""GitHub is optional. Selecting a repository never grants anyone a new role."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import people
from app.services import contacts, github_repos, git_delivery


@pytest.fixture
def copies(tmp_path, monkeypatch):
    root = tmp_path / "copies"
    root.mkdir()
    monkeypatch.setenv("CASPER_QQ_WORKSPACES", str(root))
    monkeypatch.setenv("CASPER_CODEX_WORKDIR", str(tmp_path / "owner"))
    monkeypatch.delenv("CASPER_PROJECT_TARGETS", raising=False)
    return root


def test_select_by_owner_reuse_existing_and_label_rights(copies, monkeypatch):
    (copies / "el" / ".git").mkdir(parents=True)
    monkeypatch.setattr(git_delivery, "remote", lambda name: "https://github.com/One/el.git")

    def gh(args, **kwargs):
        assert args[:2] == ["gh", "api"] and "--paginate" in args
        assert any("collaborator" in item and "organization_member" in item for item in args)
        return SimpleNamespace(stdout=(
            b"two/el\ttrue\tfalse\tfalse\nOne/el\ttrue\ttrue\tfalse\n"
            b"org/project\tfalse\ttrue\ttrue\n"
        ))

    monkeypatch.setattr(subprocess, "run", gh)
    rows = people.repositories()
    assert [r["workspace"] for r in rows] == ["el", "org@project", "two@el"]
    assert [r["push"] for r in rows] == [True, False, False]
    assert rows[1]["archived"] and rows[2]["private"]
    assert list(contacts.workspaces()) == ["el"]


def test_import_once_no_partial_project_or_overwrite(copies, monkeypatch):
    name = "owner@" + "x" * 100
    monkeypatch.setattr(github_repos, "catalog", lambda: [{"workspace": name}])
    calls = []

    def clone(folder, *args, **kwargs):
        calls.append(args)
        path = Path(folder) / "repo"
        (path / ".git").mkdir(parents=True)
        assert not contacts.workspaces()
        if len(calls) == 1:
            obj = path / ".git" / "object"
            obj.write_bytes(b"partial")
            obj.chmod(0o444)
            raise subprocess.CalledProcessError(1, "git", stderr=b"private error")

    monkeypatch.setattr(git_delivery, "github_git", clone)
    monkeypatch.setattr(git_delivery, "snapshot", lambda path: "abc")
    for bad in ["../repo", "other@repo", "owner@.."]:
        with pytest.raises(HTTPException) as exc:
            people.prepare_repository(bad)
        assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        people.prepare_repository(name)
    assert exc.value.status_code == 502 and "private error" not in exc.value.detail
    assert not list(copies.iterdir())
    for _ in range(2):
        assert people.prepare_repository(name) == {"workspace": name}
    assert len(calls) == 2 and git_delivery.remote(name) in calls[0]
    assert git_delivery.remote(name) == "https://github.com/owner/" + "x"*100 + ".git"
    assert contacts.workspaces() == {name: copies / name}
    assert contacts.Collaboration(trusted=True, workspace=name).git_rights == {name:"publish"}


def test_no_cli_keeps_local_projects(copies, monkeypatch):
    (copies / "local" / ".git").mkdir(parents=True)

    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(HTTPException) as exc:
        people.repositories()
    assert exc.value.status_code == 502
    assert list(contacts.workspaces()) == ["local"]
