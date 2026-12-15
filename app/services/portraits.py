"""Small local avatar designs, rendered once on demand."""

import io

from PIL import Image, ImageDraw

from .attachments import save_attachment

PALETTES = {
    "海月": ("#10194f", "#5189bb", "#fef6cd", "#153669"),
    "晴湾": ("#439bce", "#cefffd", "#ffffed", "#008eaa"),
    "夕照": ("#615995", "#ffbf96", "#ffe6ab", "#564778"),
}


def portrait(name):
    sky, horizon, light, sea = PALETTES[name]
    canvas = Image.new("RGB", (768, 768))
    grad = Image.linear_gradient("L").resize(canvas.size)
    canvas.paste(Image.new("RGB", canvas.size, horizon))
    canvas.paste(
        Image.new("RGB", canvas.size, sky), mask=grad.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    )
    d = ImageDraw.Draw(canvas)
    d.ellipse((240, 148, 528, 436), fill=light)
    for x, y in ((160, 239), (570, 164), (608, 311), (352, 92)):
        d.polygon(
            [
                (x, y - 18),
                (x + 4, y - 4),
                (x + 15, y),
                (x + 4, y + 4),
                (x, y + 18),
                (x - 4, y + 4),
                (x - 15, y),
                (x - 4, y - 4),
            ],
            fill=light,
        )
    d.rectangle((0, 409, 768, 768), fill=sea)
    for i, width in enumerate((125, 86, 102, 60, 77, 48, 28, 14)):
        x = 384 + (i % 3 - 1) * 17
        y = 422 + i * 24
        d.rounded_rectangle((x - width, y, x + width, y + 10), radius=5, fill=light)
    for x, y, w in ((85, 470, 76), (680, 541, 90), (183, 561, 65), (480, 662, 47), (535, 486, 21)):
        d.rounded_rectangle((x - w, y, x + w, y + 6), radius=3, fill=horizon)
    buf = io.BytesIO()
    canvas.resize((384, 384), Image.Resampling.LANCZOS).save(buf, "PNG")
    buf.seek(0)
    return save_attachment(buf, name + ".png")["id"]
