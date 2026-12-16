"""Per-turn counters. Never collect prompt, generated text or exception messages."""

import asyncio
from contextvars import ContextVar
from time import monotonic

current = ContextVar("turn_metrics", default=None)


class Metrics:
    def __init__(self, queued_ms):
        self.loop = asyncio.get_running_loop()
        self.start = monotonic()
        self.data = {"ms": {"queue": queued_ms}, "calls": []}

    notify = None

    async def progress(self, phase):
        if self.notify:
            await self.notify(phase)

    def should_report(self, phase):
        # Skip chatter for quick tasks and repeated tool completions.
        if phase in ("command", "changed", "review"):
            if monotonic() - self.start + self.data["ms"]["queue"] / 1000 < 15:
                return False
            previous = self.data.get("phase")
            if phase == "command":
                return previous == "running"
            if phase == "changed":
                return previous in ("running", "command")
        return True

    def stamp(self, label):
        self.data["ms"].setdefault(label, round((monotonic() - self.start) * 1000))

    def usage(self, kind, usage):
        self.data["calls"].append(
            {
                "kind": kind,
                **{k: usage.get(k) for k in ("input_tokens", "cached_input_tokens", "output_tokens")},
            }
        )


def stamp(label):
    if trace := current.get():
        trace.stamp(label)


PROGRESS = {
    "waiting": "收到，正在等前一个任务结束。",
    "running": "开始处理这项委派了，做完告诉你结果。",
    "command": "第一条命令跑完了，还在继续处理。",
    "changed": "已经写入了改动，最终结果等验证完再说。",
    "review": "执行结束了，正在核对结果。",
    "git": "正在核对改动和 Git 权限，稍后发交付结果。",
    "failed": "这次委派中断了，结果还没确认。请先核对再重试。",
}
