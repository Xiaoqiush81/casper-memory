"""Keep animated originals. Only send a bounded contact sheet to vision models."""

import io

from .attachments import attachment_path, get_attachment, save_attachment


def frames(raw):
    if not raw.startswith((b"GIF87a", b"GIF89a", b"RIFF")):
        return raw
    from PIL import Image

    with Image.open(io.BytesIO(raw), formats=("GIF", "WEBP")) as source:
        if source.width * source.height > 4_000_000:
            raise ValueError("动画画面太大")
        samples = []
        for i in range(16):
            try:
                source.seek(i)
            except EOFError:
                break
            if source.width * source.height > 4_000_000:
                raise ValueError("动画画面太大")
            if i in (0, 1, 5, 15):
                im = source.convert("RGBA")
                im.thumbnail((384, 384))
                samples.append(im)
        if len(samples) == 1 and source.format == "WEBP":
            return raw
        w, h = samples[0].size
        sheet = Image.new("RGB", (w * min(len(samples), 2), h * ((len(samples) + 1) // 2)), "white")
        for i, im in enumerate(samples):
            sheet.paste(im, ((i % 2) * w, (i // 2) * h), im)
        buf = io.BytesIO()
        sheet.save(buf, "PNG")
        return buf.getvalue()


def vision_asset(asset, media_type=None):
    if (media_type or get_attachment(asset)["media_type"]) not in {"image/gif", "image/webp"}:
        return asset
    raw = attachment_path(asset).read_bytes()
    preview = frames(raw)
    if preview is raw:
        return asset
    return save_attachment(io.BytesIO(preview), "动画采样.png")["id"]
