"""Transport capabilities. Account bindings and permissions are checked separately."""
from dataclasses import asdict, dataclass

from .reply_style import ReplyStyle, reply_style


@dataclass(frozen=True)
class Delivery:
    name: str
    max_files: int = 4
    actions: bool = False
    exports: bool = False
    handoff: bool = False
    guest_outputs: bool = False
    drafts: bool = False
    local_images: bool = False
    bubbles: bool = False
    caption: bool = False
    requires_ack: bool = False

    def style(self):
        if not self.bubbles and not self.caption:
            return ReplyStyle()
        saved = reply_style()
        return ReplyStyle(bubbles=saved.bubbles if self.bubbles else 1,
                          caption=self.caption and saved.caption)


# Transport features never grant worker access. Guest sessions bypass this owner runtime.
DELIVERY = {
    "home": Delivery("小家", actions=True, exports=True, handoff=True, drafts=True, local_images=True, bubbles=True, caption=True),
    **{kind: Delivery(name, actions=True, exports=True, handoff=True, guest_outputs=True,
                      local_images=True, bubbles=True, requires_ack=True)
       for kind, name in (("qq", "QQ"), ("telegram", "Telegram"), ("discord", "Discord"))},
    "piglink": Delivery("PigLink"),
}


HANDOFF = tuple("@" + k for k, v in DELIVERY.items() if v.handoff)


def platform(account):
    if not account:
        return "home"
    return account.partition(":")[0] if ":" in account else "qq"


def capabilities(kind):
    return asdict(DELIVERY[kind])
