"""Cheap, deterministic suggestions. No model calls, sends or memory writes."""

import re

_DIRECT = re.compile(r"^(?:casper\b|casper(?=[\u3400-\u9fff])|卡斯珀)", re.IGNORECASE)
_OPEN = re.compile(r"^(?:有没有人|谁(?:能|会|知道)|请教(?:一下|大家)|大家觉得|有人知道|有人能)")
_SELF = re.compile(
    r"^(?:我(?:更?喜欢|偏好|习惯|平时|最爱|常用|叫|的名字是|希望你叫我)|请叫我|以后叫我)"
)
_UNCERTAIN = re.compile(
    r"[?？“”「」『』\"<>]|如果|听说|他说|她说|转述|不是|开玩笑|密码|令牌|密钥|验证码|https?://|\d{7}"
)


def group_interest(body, mentioned, *, addressed_elsewhere=False):
    if mentioned:
        return "直接提及"
    if addressed_elsewhere:
        return ""
    if _DIRECT.match(body):
        return "点名"
    if _OPEN.match(body) and len(body) >= 6:
        return "向大家提问"
    return ""


def suggestion(speaker, body):
    """Offer short first-person statements verbatim, never infer a trait."""
    if speaker not in {"好友", "群成员"}:
        return ""
    if speaker == "群成员":
        body = body.partition("） · ")[2]
    text = body.strip()
    if not (3 <= len(text) <= 120) or "\n" in text or _UNCERTAIN.search(text):
        return ""
    return text if _SELF.match(text) else ""
