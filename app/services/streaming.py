"""Preview only public text. The completed turn remains authoritative."""
import asyncio
import json
import logging
from contextvars import ContextVar

from .reply_style import BREAK, CAPTION
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

_status = ContextVar("chat_status", default=None)


def recording_started():
    if notify := _status.get():
        notify()


_output = ContextVar("chat_output", default=None)


_running = set()


def _completed(task):
    _running.discard(task)
    if not task.cancelled() and (error := task.exception()):
        logging.getLogger(__name__).error("Turn task failed", exc_info=error)


def run_in_background(coro):
    task = asyncio.create_task(coro)
    _running.add(task)
    task.add_done_callback(_completed)
    return task


async def drain_turns():
    while _running:
        await asyncio.gather(*tuple(_running), return_exceptions=True)


def stream_reply(reply, *args):
    async def events():
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def preview(text):
            subscription = queue
            if subscription is not None:
                loop.call_soon_threadsafe(subscription.put_nowait, {"delta": text})

        async def produce():
            _output.set(preview)
            _status.set(lambda: queue.put_nowait({"status": "recording"}) if queue is not None else None)
            try:
                result = await reply(*args)
                return {"result": result}
            except HTTPException as error:
                return {"error": error.detail}
            finally:
                if queue is not None:
                    loop.call_soon(queue.put_nowait, None)

        task = run_in_background(produce())
        try:
            yield b"\n"
            while (event := await queue.get()) is not None:
                yield json.dumps(event, ensure_ascii=False) + "\n"
            yield json.dumps(await asyncio.shield(task), ensure_ascii=False) + "\n"
        finally:
            # The connection owns only the preview subscription.
            queue = None

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


def preview_sink():
    emit = _output.get()
    if not emit:
        return None
    pending = ""
    first = True
    hidden = False
    markers = ("FILE:", "MEMORY_CANDIDATE:", BREAK, CAPTION,"STICKER:")

    def receive(chunk):
        nonlocal pending, first, hidden
        if hidden:
            return
        pending += chunk
        if first:
            start = pending.lstrip()
            controls = ("FILE:", "STICKER:", BREAK, CAPTION, "SEARCH_HISTORY:", "MEMORY_CANDIDATE:", "{", "```")
            if start.startswith(controls):
                hidden = True
                return
            if any(key.startswith(start) for key in controls):
                return
            first = False
        # Hold only an ambiguous line prefix, including markers split across packets.
        lines = pending.split("\n")
        pending = ""
        visible = [lines[0]]
        for i, line in enumerate(lines[1:], 1):
            start = line.lstrip()
            if start.startswith(("FILE:", "STICKER:","MEMORY_CANDIDATE:", CAPTION)):
                hidden = True
                break
            if i == len(lines) - 1 and any(m.startswith(start.rstrip()) for m in markers):
                pending = "\n" + line
                break
            visible.extend(("\n", "" if start.strip() == BREAK else line))
        if text := "".join(visible):
            emit(text)

    return receive


async def read_completion(response, emit):
    """Convert either OpenAI event format into the existing provider response."""
    parts, usage = [], {}
    finished = False
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        event = json.loads(data)
        kind = event.get("type")
        if "error" in event or kind in ("response.failed", "response.incomplete", "error"):
            raise RuntimeError("模型未完成回复")
        if kind == "response.completed":
            return event["response"]
        if kind == "response.output_text.delta":
            emit(event["delta"])
        if event.get("usage"):
            usage = event["usage"]
        if event.get("choices"):
            choice = event["choices"][0]
            finished |= choice.get("finish_reason") is not None
            text = (choice.get("delta") or {}).get("content")
            if text:
                parts.append(text)
                emit(text)
    if not finished or not parts:
        raise RuntimeError("模型回复流提前结束")
    return {"choices": [{"message": {"content": "".join(parts)}}], "usage": usage}
