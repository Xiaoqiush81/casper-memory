"""Per-turn counters. Never collect prompt, generated text or exception messages."""

from contextvars import ContextVar
from time import monotonic

current = ContextVar("turn_metrics", default=None)


class Metrics:
    def __init__(self, queued_ms):
        self.start = monotonic()
        self.data = {"ms": {"queue": queued_ms}, "calls": []}

    notify = None

    async def progress(self, phase):
        if self.notify:
            await self.notify(phase)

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
