"""Small local avatar designs, rendered once on demand."""

import io

from PIL import Image, ImageDraw

from .attachments import save_attachment

PALETTES = {
    "海月": ("#10194f", "#5189bb", "#fef6cd", "#153669"),
    "晴湾": ("#439bce", "#cefffd", "#ffffed", "#008eaa"),
    "夕照": ("#615995", "#ffbf96", "#ffe6ab", "#564778"),
}


def _night_watch(d, light, accent):
    # Large silhouette and sparse details remain legible inside a round QQ crop.
    ink = "#22244d"
    for x, y, r in ((121, 318, 19), (593, 140, 30), (650, 353, 15), (240, 121, 11), (110, 469, 10)):
        d.polygon(
            [
                (x, y - r),
                (x + 5, y - 5),
                (x + r, y),
                (x + 5, y + 5),
                (x, y + r),
                (x - 5, y + 5),
                (x - r, y),
                (x - 5, y - 5),
            ],
            fill=light,
        )
    d.ellipse((182, 616, 586, 663), fill=accent)
    for side in (-1, 1):
        x = 384 + side * 145
        d.ellipse((x - 66, 172, x + 66, 321), fill="#ffbcc7", outline=ink, width=13)
        d.ellipse((x - 39, 201, x + 39, 289), fill="#f181a3")
    d.rounded_rectangle((156, 194, 612, 603), radius=216, fill=ink)
    d.rectangle((156, 396, 612, 548), fill=ink)
    for x in (232, 384, 536):
        d.ellipse((x - 76, 444, x + 76, 614), fill=ink)
    d.rounded_rectangle((170, 208, 598, 576), radius=204, fill="#f4fcff")
    d.rectangle((170, 399, 598, 541), fill="#f4fcff")
    for x in (232, 384, 536):
        d.ellipse((x - 62, 459, x + 62, 599), fill="#f4fcff")
    d.arc((262, 212, 394, 315), 150, 357, fill="#a4cbe9", width=13)
    d.arc((331, 234, 419, 308), 300, 520, fill="#a4cbe9", width=13)
    for x in (285, 483):
        d.ellipse((x - 22, 345, x + 22, 407), fill=ink)
        d.ellipse((x - 10, 353, x + 4, 368), fill="white")
        cheek = 384 + (x - 384) * 1.38
        d.ellipse((cheek - 26, 414, cheek + 26, 439), fill="#ffb8c6")
    d.rounded_rectangle((321, 393, 447, 469), radius=38, fill="#ffb2c2", outline=ink, width=10)
    for x in (363, 405):
        d.ellipse((x - 8, 418, x + 8, 444), fill=ink)
    d.arc((372, 464, 442, 502), 10, 145, fill=ink, width=9)


def portrait(name, mascot=False):
    sky, horizon, light, sea = PALETTES[name]
    canvas = Image.new("RGB", (768, 768))
    grad = Image.linear_gradient("L").resize(canvas.size)
    canvas.paste(Image.new("RGB", canvas.size, horizon))
    canvas.paste(
        Image.new("RGB", canvas.size, sky), mask=grad.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    )
    d = ImageDraw.Draw(canvas)
    if mascot:
        _night_watch(d, light, sea)
        name = "夜巡猪幽灵·" + name
    else:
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
        for x, y, w in (
            (85, 470, 76),
            (680, 541, 90),
            (183, 561, 65),
            (480, 662, 47),
            (535, 486, 21),
        ):
            d.rounded_rectangle((x - w, y, x + w, y + 6), radius=3, fill=horizon)
    buf = io.BytesIO()
    canvas.resize((384, 384), Image.Resampling.LANCZOS).save(buf, "PNG")
    buf.seek(0)
    return save_attachment(buf, name + ".png")["id"]
