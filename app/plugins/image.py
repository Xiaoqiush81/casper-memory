"""Generate a picture for the current chat without changing any account."""

import asyncio

from pydantic import Field

from ..db import database
from ..services.portraits import ImageUnavailable, generate_image
from .actions import Action, Arguments, Result


class Drawing(Arguments):
    prompt: str = Field(min_length=1, max_length=1500)


def offer(text, images, active, files=(), *, chat=None):
    if not chat:
        return

    async def draw(request_id, args):
        with database() as db:
            if not active(db):
                return "授权已变化，未生成图片。"
        try:
            asset = await asyncio.to_thread(generate_image, args["prompt"])
        except ImageUnavailable as error:
            return str(error)
        images.append(asset)
        return Result.with_attachment(
            "图片已经生成，随本轮回复附上。", asset, "chat.image"
        )

    return Action(
        "image.generate",
        "仅生成一张新图。参数 prompt 写具体画面和风格，不包含聊天记录、个人资料或文件路径。不能编辑原图。",
        draw,
        "画一张新图发在当前聊天。QQ 头像请直接用资料工具，无需重复生图",
        parameters=Drawing,
    )
