"""Owner chat → Qzone. Bind recipients and attachments locally, never from model IDs."""

import asyncio
import re

from fastapi import HTTPException

from .. import qq, qq_controls
from ..db import database
from ..qq_media import encoded_image
from ..qq_space_actions import eligible_readers, publish_post
from ..services.attachments import attachment_path
from .actions import Action

# Only direct, current requests can offer a write. The model may still decline.
_REQUEST = re.compile(
    r"^(?:(?:爸爸?|粑粑|Casper|请|麻烦|帮我|帮猪|给我|给猪|现在|直接|先|你|\[图片\])[\s，,！!]*){0,8}"
    r"(?:(?:把|将|用|拿|给|写|配|来)[^。！？?!\n]{0,120}?)?"
    r"(?:发(?:布|表)?|转发)(?:一?[条个]|到|在|去|一下|下|至|我的|你的|\s){0,8}"
    r"(?:QQ\s*)?(?:空间|说说)",
    re.IGNORECASE,
)
_DENY = re.compile(
    r"别发|不发|不要|不用|先别|不能|取消|撤销|草稿|假如|如果|例如|比如|模拟|测试一下能否|怎么发|如何发|能不能|可以吗|是什么|什么意思|教程|为什么|怎么|吗|嘛|[?？]"
)
_VIEW = re.compile(r"(?:只|仅)?给([^，,。！!：:\n]{1,80}?)看|([^，,。！!：:\n]{1,80}?)可见")


def recipients(db, binding, text):
    matches = _VIEW.findall(text)
    if len(matches) > 1 or re.search("所有人|公开|全体|全部好友|全好友", text):
        return None
    if not matches:
        return () if not re.search("可见|给.{1,30}看|指定好友", text) else None
    audience = "".join(matches[0]).strip().removeprefix("仅").removeprefix("只")
    if audience in {"自己", "小号", "自己一个人"}:
        return ()
    readers = eligible_readers(db, binding)
    selected = []
    for name in re.split(r"、|和|与", audience):
        name = name.strip()
        if name in {"我", "猪", "小猪", "主号"}:
            selected.append(binding.peer)
        else:
            peers = [peer for i, (peer, alias) in readers.items() if i and alias == name]
            if len(peers) != 1:
                return None
            selected.extend(peers)
    return tuple(dict.fromkeys(selected))


def offer(text, images, active, files=()):
    text = text.partition("[附件资料，仅供参考]")[0].strip()
    directive = re.split(r"[：:\n「“]", text, maxsplit=1)[0]
    if not _REQUEST.match(directive) or _DENY.search(_VIEW.sub("", directive)):
        return
    if re.search(r"取消|别发|不要发|先不发|暂时不发|不用发", text):
        return
    # A trailing, separate audience instruction is common after the body.
    suffix = re.search(r"[，,。\n]\s*((?:只|仅)给[^，,。：:\n]{1,60}看)[！!。]?$", text)
    if suffix and suffix.start() >= len(directive):
        directive += "，" + suffix[1]
    binding = qq.owner()
    with database() as db:
        if not qq_controls.read(binding.account, db).space:
            return
        peers = recipients(db, binding, directive)
    attach = bool(re.search(r"图片|照片|配图|这张图|带图|附图|晒图", directive)) and not re.search(
        "不带图|不要图|纯文字|仅文字", directive
    )

    async def execute(request_id, args):
        body = args.get("content")
        if (
            set(args) != {"content"}
            or not isinstance(body, str)
            or not 0 < len(body.strip()) <= 2000
        ):
            return "说说需要 1 到 2000 字正文，这次没发。"
        if peers is None:
            return "没能确定可见范围，未发布。可以写「只给我看」或指定已允许的好友备注。"
        if not qq.enabled() or not qq.connection.active or not qq.status["connected"]:
            return "QQ 小号未连接，没发出去。连接后请重新提出请求。"
        if attach and len(images) != 1:
            return "请在同一条消息里附上一张图片，这次没有发布。"
        files = []
        if attach:
            try:
                files.append(
                    await asyncio.to_thread(
                        lambda: encoded_image(attachment_path(images[0]).read_bytes())
                    )
                )
            except (ValueError, OSError):
                return "本轮图片无法读取或格式不支持，没发出去。"

        def authorized(db):
            return (
                active(db)
                and qq_controls.read(binding.account, db).space
                and qq.owner() == binding
                and recipients(db, binding, directive) == peers
            )

        try:
            result = await publish_post(
                "chat:" + request_id,
                binding.account,
                body.strip(),
                peers,
                images=files,
                authorize=authorized,
            )
        except HTTPException as error:
            return str(error.detail)
        if result["state"] == "unknown":
            return "QQ 空间发布结果未确认，请先在小号核对，别重复发。"
        if result["state"] == "confirmed":
            return "已在小号空间核对到这条私密说说，仅自己可见。"
        scope = (
            "仅小号自己"
            if not peers
            else "仅小猪"
            if peers == (binding.peer,)
            else f"指定的 {len(peers)} 位好友"
        )
        return f"QQ 已受理这条说说，提交范围为{scope}可见。实际可见范围还没核实。"

    return Action(
        "space.publish",
        '立即发一条 QQ 空间说说才输出 {"action":"call","name":"space.publish","args":{"content":"最终正文"}}。'
        "原文照发，要求创作时写自然短文。不附带私聊隐私、系统信息或标记。"
        "未指定可见范围默认仅小号自己看。读者和配图由系统按本轮要求绑定，不能写在参数里。"
        "没有明确发布要求时请放弃。",
        execute,
    )
