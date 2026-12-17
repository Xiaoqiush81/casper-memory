"""Audio for a single model turn. Keep recordings out of subsequent history."""
import asyncio
import base64
from io import BytesIO
import wave

import httpx

from .attachments import attachment_path, MAX_UPLOAD_BYTES


def encode(note):
    path = attachment_path(note["id"])
    if note["media_type"] == "audio/mpeg":
        return {"format": "mp3", "data": base64.b64encode(path.read_bytes()).decode("ascii")}

    # Safari records MP4, Telegram and Discord use Opus. Decode only local bytes.
    import av
    fmt = {"audio/mp4": "mov", "audio/ogg": "ogg", "audio/webm": "webm", "audio/wav": "wav"}
    output = BytesIO()
    with av.open(BytesIO(path.read_bytes()), format=fmt[note["media_type"]]) as source, wave.open(output, "wb") as dest:
        dest.setparams((1, 2, 24000, 0, "NONE", ""))
        converter = av.AudioResampler(format="s16", layout="mono", rate=24000)
        def write(frame):
            for pcm in converter.resample(frame):
                dest.writeframesraw(bytes(pcm.planes[0])[:pcm.samples * 2])
                if output.tell() > MAX_UPLOAD_BYTES:
                    raise ValueError("录音转换后过长")
        for frame in source.decode(audio=0):
            write(frame)
        write(None)
        if not dest.getnframes():
            raise ValueError("录音为空")
    return {"format": "wav", "data": base64.b64encode(output.getvalue()).decode("ascii")}


async def transcript(notes):
    from ..plugins.voice import transcribe

    parts = []
    for note in notes:
        try:
            body = await asyncio.to_thread(attachment_path(note["id"]).read_bytes)
            text = await transcribe(body, note["name"])
        except ValueError as error:
            text = f"未听到内容，{error}"
        parts.append("[语音转写] " + text)
    return "\n".join(parts)


async def submit_audio(recordings, messages, submit):
    """Only fall back before delivery or on explicit input rejection, never on a timeout."""
    try:
        for i, notes in recordings:
            for note in notes:
                encoded = await asyncio.to_thread(encode, note)
                messages[i]["content"].append({"type": "input_audio", "input_audio": encoded})
    except (ImportError, ValueError, KeyError, IndexError, OSError):
        pass
    else:
        try:
            return await submit()
        except httpx.HTTPStatusError as error:
            if error.response.status_code not in (400, 415, 422):
                raise
    for i, notes in recordings:
        parts = messages[i]["content"]
        parts[:] = [part for part in parts if part["type"] != "input_audio"]
        parts[0]["text"] += "\n" + await transcript(notes)
    return await submit()
