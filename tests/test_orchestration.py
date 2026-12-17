from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from app.config import Settings
from app.services import orchestration
from app.services.codex_runner import CodexResult
from app.services.codex_worker import WorkerReport, configured_worker_mode
from app.services.providers import ProviderReply


def _settings() -> Settings:
    return Settings(
        data_dir=Path("data"),
        personality_path=Path("personality.json"),
        provider="openai-responses",
        model="supervisor",
        api_base="https://example.test/v1",
        api_key="secret",
        app_token="",
    )


class WorkerStub:
    def __init__(self) -> None:
        self.calls = []

    def run(self, task: str, sandbox: str) -> WorkerReport:
        self.calls.append((task, sandbox))
        return WorkerReport("修改完成；3 tests passed", "worker-thread")


def test_first_call_usage_is_reported_even_if_final_call_fails(monkeypatch):
    observed = []
    calls = 0
    async def fake_generate(settings, history, context):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("final call failed")
        return ProviderReply('{"action":"delegate","task":"inspect"}',
                             "openai-responses", "supervisor", 100, 20, 50)
    monkeypatch.setattr(orchestration, "generate_reply", fake_generate)
    with pytest.raises(RuntimeError, match="final call failed"):
        asyncio.run(orchestration.generate_supervised_reply(
            _settings(), [], "context", worker_mode="read-only", worker=WorkerStub(),
            on_reply=observed.append,
        ))
    assert len(observed) == 1
    assert observed[0].input_tokens == 100


def test_supervisor_replies_without_worker(monkeypatch) -> None:
    async def fake_generate(settings, history, context):
        return ProviderReply(
            '{"action":"reply","reply":"只是聊天，不派工咪"}',
            "openai-responses",
            "supervisor",
        )

    monkeypatch.setattr(orchestration, "generate_reply", fake_generate)
    worker = WorkerStub()
    result = asyncio.run(
        orchestration.generate_supervised_reply(
            _settings(),
            [{"role": "user", "content": "咪"}],
            "context",
            worker_mode="read-only",
            worker=worker,
        )
    )

    assert result.reply.content == "只是聊天，不派工咪"
    assert result.worker_used is False
    assert worker.calls == []


def test_supervisor_delegates_once_then_reviews(monkeypatch) -> None:
    replies = iter(
        [
            ProviderReply(
                '{"action":"delegate","task":"检查项目并运行测试"}',
                "openai-responses",
                "supervisor",
            ),
            ProviderReply("爸爸验收完成惹", "openai-responses", "supervisor"),
        ]
    )
    captured = []

    async def fake_generate(settings, history, context):
        captured.append((history, context))
        return next(replies)

    monkeypatch.setattr(orchestration, "generate_reply", fake_generate)
    worker = WorkerStub()
    result = asyncio.run(
        orchestration.generate_supervised_reply(
            _settings(),
            [{"role": "user", "content": "检查代码"}],
            "context",
            worker_mode="read-only",
            worker=worker,
        )
    )

    assert result.reply.content == "爸爸验收完成惹"
    assert result.worker_used is True
    assert result.worker_thread_id == "worker-thread"
    assert worker.calls == [("检查项目并运行测试", "read-only")]
    assert "3 tests passed" in captured[1][0][-1]["content"]
    # Decision and review turns share the exact same system prompt prefix for prompt caching.
    assert captured[0][1] == captured[1][1]


def test_worker_report_is_capped_for_api_review_budget(monkeypatch) -> None:
    monkeypatch.delenv("CASPER_WORKER_REPORT_CHARS", raising=False)
    truncated = orchestration._bounded_report("x" * 10_000)
    assert len(truncated) < 4100
    assert "[worker report truncated by runtime]" in truncated
    monkeypatch.setenv("CASPER_WORKER_REPORT_CHARS", "500")
    assert len(orchestration._bounded_report("x" * 2000)) < 600


def test_piglink_cannot_delegate_to_codex(monkeypatch) -> None:
    monkeypatch.setenv("CASPER_CODEX_MODE", "workspace-write")
    assert configured_worker_mode("home") == "workspace-write"
    assert configured_worker_mode("piglink") == "disabled"


def test_worker_failure_is_returned_to_supervisor(monkeypatch) -> None:
    replies = iter(
        [
            ProviderReply(
                '{"action":"delegate","task":"运行检查"}',
                "openai-responses",
                "supervisor",
            ),
            ProviderReply("工人失败惹，没有假装完成", "openai-responses", "supervisor"),
        ]
    )
    captured = []

    async def fake_generate(settings, history, context):
        captured.append(history)
        return next(replies)

    class FailingWorker:
        def run(self, task, sandbox):
            raise RuntimeError("quota exhausted")

    monkeypatch.setattr(orchestration, "generate_reply", fake_generate)
    result = asyncio.run(
        orchestration.generate_supervised_reply(
            _settings(),
            [{"role": "user", "content": "检查"}],
            "context",
            worker_mode="read-only",
            worker=FailingWorker(),
        )
    )

    assert result.reply.content == "工人失败惹，没有假装完成"
    assert result.worker_used is True
    assert result.worker_thread_id is None
    assert "WORKER FAILURE" in captured[1][-1]["content"]


def test_codex_worker_keeps_worker_prompt_outside_shared_runner(tmp_path) -> None:
    from app.services.codex_worker import CodexWorker

    class RunnerStub:
        def __init__(self):
            self.call = None

        def run(self, prompt, *, sandbox, model=""):
            self.call = (prompt, sandbox, model)
            return CodexResult("完成", "thread-1")

    worker = CodexWorker(workdir=tmp_path)
    runner = RunnerStub()
    worker.runner = runner

    report = worker.run("检查架构", "read-only")

    assert report == WorkerReport("完成", "thread-1")
    assert runner.call[1:] == ("read-only", "")
    assert "Complete this bounded worker task" in runner.call[0]


def test_search_requires_web_evidence_and_runs_read_only(monkeypatch, tmp_path):
    import subprocess

    from app.services.codex_worker import CodexWorker

    def execute(command, **kwargs):
        assert command[1:3] == ["--search", "exec"]
        assert command[command.index("--sandbox") + 1] == "read-only"
        assert "IANA" in kwargs["input"] and "private context" not in kwargs["input"]
        Path(command[command.index("--output-last-message") + 1]).write_text("unverified")
        return subprocess.CompletedProcess(command, 0, stdout='{"type":"turn.completed"}')

    async def generate(settings, history, context):
        if not history:
            return ProviderReply('{"action":"search","task":"IANA"}', "mock", "mock")
        assert "WORKER FAILURE" in history[-1]["content"]
        assert "unverified" not in history[-1]["content"]
        return ProviderReply("未核实", "mock", "mock")

    monkeypatch.setattr(subprocess, "run", execute)
    monkeypatch.setattr(orchestration, "generate_reply", generate)
    result = asyncio.run(orchestration.generate_supervised_reply(
        _settings(), [], "private context", worker_mode="workspace-write",
        worker=CodexWorker(executable="python", workdir=tmp_path),
    ))
    assert result.reply.content == "未核实"


@pytest.mark.parametrize("explicit", [False, True])
def test_local_codex_only_delegates_on_request(monkeypatch, explicit):
    from app.services.codex_runner import CodexRunner

    calls = []
    worker = WorkerStub()

    def run(self, prompt, **options):
        calls.append(options)
        if explicit and len(calls) == 1:
            return CodexResult('{"action":"delegate","task":"inspect"}')
        return CodexResult("完成")

    monkeypatch.setattr(CodexRunner, "run", run)
    message = "/委派 检查项目" if explicit else "检查项目"
    result = asyncio.run(orchestration.generate_supervised_reply(
        replace(_settings(), provider="codex-cli"),
        [{"role": "user", "content": "[本轮参考资料] /委派\n" + message}], "context",
        worker_mode="read-only", worker=worker, explicit=explicit,
    ))
    assert result.reply.content == "完成"
    assert result.worker_used == explicit
    assert len(worker.calls) == int(explicit)
    assert len(calls) == (2 if explicit else 1)
    assert calls[0]["search"] == (None if explicit else "auto")
    assert calls[0]["sandbox"] == "read-only"


def test_qq_owner_extra_folders_do_not_escape_into_other_channels(monkeypatch, tmp_path):
    import os
    from app.services.codex_worker import owner_write_dirs

    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    paths = [str(desktop), ".", str(tmp_path / "missing"), str(desktop)]
    monkeypatch.setenv("CASPER_QQ_CODEX_WRITE_DIRS", os.pathsep.join(paths))
    assert owner_write_dirs("qq", "workspace-write") == (desktop.resolve(),)
    for mode in ("disabled", "read-only"):
        assert not owner_write_dirs("qq", mode)
    for channel in ("home", "telegram", "discord", "piglink", "group"):
        assert not owner_write_dirs(channel, "workspace-write")


def test_menu_only_changes_provider_tail(monkeypatch):
    sent = []
    async def capture(settings, history, context):
        sent.append((context, history))
        return ProviderReply("ok", "demo", "demo")

    monkeypatch.setattr(orchestration, "generate_reply", capture)
    raw = [{"role": "assistant", "content": "previous"}, {"role": "user", "content": "request"}]
    for menu in ("read", "write"):
        asyncio.run(orchestration.generate_supervised_reply(
            _settings(), raw, "stable", worker_mode="disabled", worker=WorkerStub(), menu=menu))
    assert [ctx for ctx, _ in sent] == ["stable", "stable"]
    assert all(h[:-1] == raw[:-1] for _, h in sent)
    assert [h[-1]["content"] for _, h in sent] == ["readrequest", "writerequest"]
    assert raw[-1]["content"] == "request"
