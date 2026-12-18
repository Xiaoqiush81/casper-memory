"""Short-lived stdio connections shared by the model picker and interactive chat."""
import asyncio
import json
import queue
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager

from .codex_runner import CodexResult
from .turn_metrics import current, stamp


class _Connection:
    def __init__(self, process, timeout):
        self.process = process
        self.tool = None
        self.deadline = time.monotonic() + timeout
        self.events = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    self.events.put(json.loads(line))
                except json.JSONDecodeError:
                    continue
        finally:
            self.events.put(None)

    def send(self, payload):
        self.process.stdin.write(json.dumps(payload) + "\n")
        self.process.stdin.flush()

    def receive(self):
        try:
            event = self.events.get(timeout=max(0, self.deadline - time.monotonic()))
        except queue.Empty as exc:
            raise TimeoutError("Codex 响应超时") from exc
        if event is None:
            raise RuntimeError("Codex 连接提前结束")
        if "method" in event and "id" in event:
            if self.tool and event["method"] == "item/tool/call":
                self.send({"id": event["id"], "result": self.tool(event["params"])})
            else:
                self.send({"id": event["id"], "error": {"code": -32601, "message": "Interactive requests unavailable"}})
        return event

    def request(self, key, method, params):
        self.send({"id": key, "method": method, "params": params})
        while True:
            message = self.receive()
            if message.get("id") == key and "method" not in message:
                if "error" in message:
                    raise RuntimeError(f"Codex {method} 失败：{message['error']['message']}")
                return message["result"]


@contextmanager
def app_server(timeout, *, search=False, cwd=None, executable="codex", tools=False):
    resolved = shutil.which(executable) or executable
    command = [resolved, "app-server", "--listen", "stdio://"]
    if search:
        command += ["-c", 'web_search="live"']
    process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True, encoding="utf8", bufsize=1)
    try:
        rpc = _Connection(process, timeout)
        rpc.request(1, "initialize", {"clientInfo": {"name": "casper-memory", "version": "0.1.0"},
                                      "capabilities": {"experimentalApi": tools}})
        rpc.send({"method": "initialized"})
        yield rpc
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def stream_codex(prompt, runner, settings, mode, emit, *, images=()):
    from ..plugins.actions import lookups

    github = getattr(runner, "github", None) if mode == "workspace-write" else None
    tools = {tool.name: tool for tool in lookups.get() or ()}
    if github:
        tools["github"] = github
    with app_server(runner.timeout, search=mode != "disabled", cwd=runner.workdir,
                    executable=runner.executable, tools=bool(tools)) as rpc:
        params = {
            "ephemeral": True, "model": settings.model or None, "cwd": str(runner.workdir),
            "approvalPolicy": "never", "sandbox": "workspace-write" if mode == "workspace-write" else "read-only",
        }
        if mode == "workspace-write" and runner.write_dirs:
            params["config"] = {"sandbox_workspace_write.writable_roots": list(map(str, runner.write_dirs))}
        if tools:
            params["dynamicTools"] = [tool.spec() for tool in tools.values()]
        thread = rpc.request(2, "thread/start", params)["thread"]["id"]
        if tools:
            def handle(call):
                tool = tools.get(call.get("tool"))
                if not tool:
                    return {"success": False, "contentItems": []}
                return tool.handle(call, thread)
            rpc.tool = handle
        stamp("ready")
        inputs = [{"type":"text","text":prompt}, *({"type":"localImage","path":path} for path in images)]
        rpc.request(3, "turn/start", {"threadId": thread, "input": inputs,
                                      "effort": settings.reasoning_effort or None, "summary": "auto"})
        answer, usage = "", {}
        summaries = {}
        visible = None
        while True:
            event = rpc.receive()
            method, data = event.get("method"), event.get("params", {})
            if data.get("threadId") != thread:
                continue
            item = data.get("item", {})
            if (method == "item/completed" and github and item.get("type") in ("commandExecution", "fileChange")
                    and (trace := current.get()) and trace.notify):
                phase = "changed" if item["type"] == "fileChange" else "command"
                asyncio.run_coroutine_threadsafe(trace.progress(phase), trace.loop)
            if method == "item/started" and item.get("type") == "agentMessage":
                visible = item["id"] if item.get("phase") != "commentary" else None
            elif method == "item/agentMessage/delta" and visible and data.get("itemId") == visible:
                emit(data["delta"])
            elif method == "item/completed" and item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                answer = item["text"]
            elif method == "item/reasoning/summaryTextDelta":
                # Only the provider's display summary. Never collect raw reasoning events.
                key = (data.get("itemId"), data.get("summaryIndex"))
                summaries[key] = summaries.get(key, "") + data["delta"]
            elif method == "item/completed" and item.get("type") == "reasoning":
                # Some servers deliver the finished summary without streaming deltas.
                for index, text in enumerate(item.get("summary") or []):
                    if isinstance(text, str) and text.strip():
                        summaries[item.get("id"), index] = text
            elif method == "thread/tokenUsage/updated":
                totals = data["tokenUsage"]["total"]
                usage = {"input_tokens": totals["inputTokens"], "output_tokens": totals["outputTokens"],
                         "cached_input_tokens": totals["cachedInputTokens"]}
            elif method == "turn/completed":
                turn = data["turn"]
                if turn["status"] != "completed" or not answer:
                    reason = (turn.get("error") or {}).get("message", "没有收到完整回答")
                    raise RuntimeError(f"Codex 对话失败：{reason}")
                stamp("completed")
                return CodexResult(answer, thread, usage, "\n\n".join(summaries.values()).strip()[:8000])
