from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class CodexResult:
    content: str
    thread_id: str | None = None
    usage: dict[str, int] | None = None
    reasoning_summary: str = ''


class CodexRunner:
    """Thin subprocess adapter shared by Codex chat and worker roles."""

    def __init__(
        self,
        *,
        executable: str = "codex",
        workdir: str | Path,
        timeout: float = 900,
        write_dirs: tuple[Path, ...] = (),
    ) -> None:
        self.executable = executable
        self.workdir = Path(workdir).resolve()
        self.timeout = timeout
        self.write_dirs = write_dirs
        self.github = None

    def run(
        self,
        prompt: str,
        *,
        sandbox: str,
        model: str = "",
        reasoning_effort: str = "",
        search: Literal["auto", "required"] | None = None,
        isolated: bool = False,
        collaboration: bool = False,
        extra_dirs: tuple[Path, ...] = (),
        images: list[bytes] | None = None,
        output_schema: dict | None = None,
    ) -> CodexResult:
        executable = shutil.which(self.executable)
        if executable is None:
            raise RuntimeError("未找到 Codex CLI")
        if not self.workdir.is_dir():
            raise RuntimeError(f"Codex 工作目录不存在：{self.workdir}")
        if sandbox not in {"read-only", "workspace-write"}:
            raise ValueError(f"不支持的 Codex sandbox：{sandbox}")

        if self.github and sandbox == "workspace-write" and not isolated:
            from types import SimpleNamespace
            from .codex_server import stream_codex

            settings = SimpleNamespace(model=model, reasoning_effort=reasoning_effort)
            return stream_codex(prompt, self, settings, sandbox, lambda _: None)

        with tempfile.TemporaryDirectory(prefix="casper-codex-") as temp_dir:
            output_path = Path(temp_dir) / "answer.txt"
            command = [
                executable,
                *(["--search"] if search else []),
                "exec",
                "--json",
                "--sandbox",
                sandbox,
                "--skip-git-repo-check",
                "--output-last-message",
                str(output_path),
            ]
            if output_schema is not None:
                schema_file = output_path.with_name("response.json")
                schema_file.write_text(json.dumps(output_schema), encoding="utf-8")
                command.extend(["--output-schema", str(schema_file)])
            if sandbox == "workspace-write" and not isolated:
                for path in self.write_dirs:
                    command.extend(["--add-dir", str(path)])
            if extra_dirs:
                if not collaboration or not isolated or sandbox != "workspace-write":
                    raise ValueError("附加目录仅用于协作任务")
                for path in extra_dirs:
                    command.extend(["--add-dir", str(path.resolve(strict=True))])
            env = None
            if isolated:
                if (not collaboration and sandbox != "read-only") or search:
                    raise ValueError("Guest runs must be chat only")
                if not collaboration:
                    command.extend(["--disable", "shell_tool"])
                elif os.name == "nt":
                    # Match the local Windows sandbox implementation while retaining workspace-write.
                    command.extend(["-c", 'windows.sandbox="elevated"'])
                command.extend(
                    [
                        "--ignore-user-config",
                        "-c",
                        "project_doc_max_bytes=0",
                        "-c",
                        "memories.use_memories=false",
                        "-c",
                        'web_search="disabled"',
                    ]
                )
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if k.upper()
                    in {
                        "PATH",
                        "PATHEXT",
                        "SYSTEMROOT",
                        "WINDIR",
                        "COMSPEC",
                        "USERPROFILE",
                        "HOME",
                        "APPDATA",
                        "LOCALAPPDATA",
                        "CODEX_HOME",
                        "TEMP",
                        "TMP",
                        "SYSTEMDRIVE",
                        "PROGRAMFILES",
                        "PROGRAMFILES(X86)",
                    }
                }
            if search or isolated:
                command.append("--ephemeral")
            if model:
                command.extend(["--model", model])
            if reasoning_effort:
                command.extend(
                    [
                        "--config",
                        f'model_reasoning_effort="{reasoning_effort}"',
                    ]
                )
            if images:
                from .attachments import image_name

                for n, content in enumerate(images):
                    file = Path(temp_dir) / (str(n) + image_name(content))
                    file.write_bytes(content)
                    command.extend(["--image", str(file)])
            command.append("-")
            try:
                from . import turn_metrics

                trace = turn_metrics.current.get()
                cwd = (
                    temp_dir
                    if (isolated and not collaboration) or search == "required"
                    else self.workdir
                )
                if trace and trace.notify and trace.data.get("phase") == "running":
                    result = _observed(command, prompt, cwd, env, self.timeout, trace)
                else:
                    result = subprocess.run(
                        command,
                        input=prompt,
                        cwd=cwd,
                        env=env,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=self.timeout,
                        check=False,
                    )
            except subprocess.TimeoutExpired as error:
                raise TimeoutError("Codex 执行超时") from error

            events = _events(result.stdout)
            if result.returncode != 0:
                detail = _error(events) or result.stderr.strip() or "未知错误"
                raise RuntimeError(f"Codex 执行失败：{detail}")
            if search == "required" and not any(
                event.get("type") == "item.completed"
                and event.get("item", {}).get("type") == "web_search"
                for event in events
            ):
                raise RuntimeError("未收到 Codex 联网检索完成记录，无法核实网页来源")
            if not output_path.is_file():
                raise RuntimeError("Codex 没有生成结果")
            content = output_path.read_text(encoding="utf-8").strip()
            if not content:
                raise RuntimeError("Codex 返回了空结果")
            usage = next(
                (e.get("usage") for e in reversed(events) if e.get("type") == "turn.completed"),
                None,
            )
            return CodexResult(content, _thread_id(events), usage)


def _events(output: str) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for line in output.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events


def _thread_id(events: list[dict[str, object]]) -> str | None:
    for event in events:
        if event.get("type") == "thread.started":
            value = event.get("thread_id") or event.get("threadId")
            if isinstance(value, str) and value:
                return value
    return None


def _error(events: list[dict[str, object]]) -> str | None:
    for event in reversed(events):
        if event.get("type") not in {"error", "turn.failed"}:
            continue
        value = event.get("message") or event.get("error")
        if isinstance(value, str):
            return value
        if isinstance(value, dict) and isinstance(value.get("message"), str):
            return value["message"]
    return None


def _observed(command, prompt, cwd, env, timeout, trace):
    """Drain CLI events while the normal subprocess timeout remains in force."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    def drain(stream):
        kept = []
        for line in stream:
            for event in _events(line):
                if event.get("type") != "item.completed":
                    kept.append(line)
                    continue
                item = event.get("item") or {}
                if item.get("type") == "web_search":
                    kept.append(line)
                    continue
                phase = {"command_execution": "command", "file_change": "changed"}.get(
                    item.get("type")
                )
                if not phase or item.get("status") != "completed":
                    continue
                asyncio.run_coroutine_threadsafe(trace.progress(phase), trace.loop)
        return "".join(kept)

    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as errors:
        source.write(prompt.encode("utf-8"))
        source.seek(0)
        with (
            subprocess.Popen(
                command,
                stdin=source,
                stdout=subprocess.PIPE,
                stderr=errors,
                cwd=cwd,
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process,
            ThreadPoolExecutor(1) as pool,
        ):
            output = pool.submit(drain, process.stdout)
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            errors.seek(0)
            return subprocess.CompletedProcess(
                command,
                process.returncode,
                output.result(),
                errors.read().decode("utf-8", "replace"),
            )
