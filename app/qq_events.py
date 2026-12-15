"""QQ wire keys stay compatible with persisted receipts, including old queues."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Origin:
    sender: str
    remote_id: str

    @classmethod
    def from_event(cls, key):
        parts = key.split(":")
        if len(parts) == 4 and parts[0] == "group" and parts[2].isdecimal():
            return cls(parts[2], parts[3])
        return cls("", key)


def group_key(peer, sender, mid):
    return f"group:{peer}:{sender}:{mid}"
