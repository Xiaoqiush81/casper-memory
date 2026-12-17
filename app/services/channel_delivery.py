"""Confirm the delivered prefix in order. Adapters own wire formats and retries."""

from .conversation_history import confirm_text
from .reply_style import bubbles


def parts(message, limit):
    # A non-BMP character uses two UTF-16 units on the wire.
    for bubble in bubbles(message):
        if limit is None or len(bubble) * 2 <= limit:
            yield bubble
            continue
        start = units = 0
        for i, char in enumerate(bubble):
            size = 1 + (ord(char) > 65535)
            if units and units + size > limit:
                yield bubble[start:i]
                start = i
                units = 0
            units += size
        if bubble[start:]:
            yield bubble[start:]


async def deliver_reply(turn, trace, send, files, upload, *, limit=None, remember=None):
    message = turn.message
    if files:
        trace.data.update(files=len(files), files_confirmed=0)
    only_sticker = getattr(turn, "sticker", None) and message["content"] == "[表情]"
    end = 0
    for i, part in enumerate(() if only_sticker else parts(message, limit)):
        # Offsets refer to the original text, before adapter-specific formatting.
        start = message["content"].index(part, end)
        end = start + len(part)
        ack = await send(part)
        if ack is None:  # QQ authorization was revoked before the write.
            return False
        trace.stamp("first_ack")
        trace.data.setdefault("acks", []).append(str(ack))
        trace.data.setdefault("spans", []).append([start, len(part)])
        if remember:
            remember(i, end, part)
        elif message.get("id"):
            confirm_text(message["id"], end)
    for item in files:
        ack = await upload(item)
        # A successful OneBot file upload may have no message ID.
        if ack:
            trace.data.setdefault("file_acks", []).append(str(ack))
        trace.data["files_confirmed"] += 1
        trace.stamp("first_ack")
    return True
