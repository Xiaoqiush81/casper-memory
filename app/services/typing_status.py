"""Ephemeral delivery feedback. Indicators never delay or fail a reply."""
import asyncio
from contextvars import ContextVar

_current = ContextVar("typing_status", default=None)


class Indicator:
    def __init__(self, send, interval):
        self.send = send
        self.interval = interval
        self.changed = asyncio.Event()
        self.recording = False
        self.token = _current.set(self)
        self.task = asyncio.create_task(self._run())

    async def _run(self):
        try:
            # Skip near-instant replies and cancelled turns.
            await asyncio.sleep(0.25)
            while True:
                self.changed.clear()
                async with asyncio.timeout(3):
                    await self.send(self.recording)
                try:
                    await asyncio.wait_for(self.changed.wait(), self.interval)
                except TimeoutError:
                    continue
        except Exception:
            # Presence is best effort. Do not retry an unavailable endpoint.
            return

    def stop(self):
        _current.reset(self.token)
        self.task.cancel()


def recording():
    indicator = _current.get()
    if indicator:
        indicator.recording = True
        indicator.changed.set()
    else:
        from .streaming import recording_started
        recording_started()
