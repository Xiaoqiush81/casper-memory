"""Preview only public text. The completed turn remains authoritative."""
import asyncio
import json
from contextvars import ContextVar

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

_output = ContextVar("chat_output", default=None)


def stream_reply(reply, *args):
    async def events():
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        async def produce():
            _output.set(lambda text: loop.call_soon_threadsafe(queue.put_nowait, {"delta": text}))
            try:
                result = await reply(*args)
                return {"result": result}
            except HTTPException as error:
                return {"error": error.detail}
            finally:
                loop.call_soon(queue.put_nowait, None)

        task = asyncio.create_task(produce())
        yield b"\n"
        while (event := await queue.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"
        yield json.dumps(await task, ensure_ascii=False) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


def preview_sink():
    emit = _output.get()
    if not emit:
        return None
    pending = ""
    first = True
    hidden = False
    marker = "\nMEMORY_CANDIDATE:"

    def receive(chunk):
        nonlocal pending, first, hidden
        if hidden:
            return
        pending += chunk
        if first:
            start = pending.lstrip()
            controls = ("SEARCH_HISTORY:", "MEMORY_CANDIDATE:", "{", "```")
            if start.startswith(controls):
                hidden = True
                return
            if any(key.startswith(start) for key in controls):
                return
            first = False
        text, separator, _ = pending.partition(marker)
        hidden = bool(separator)
        tail = text[text.rfind("\n"):] if "\n" in text else ""
        pending = tail if marker.startswith(tail) else ""
        if visible := text.removesuffix(pending):
            emit(visible)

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
