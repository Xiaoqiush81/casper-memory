"""Owner-only explicit memory management tools (list, save/update with triggers, soft-delete)."""
import json
import re
from typing import Literal

from pydantic import Field, model_validator

from ..db import database
from ..services.memory import (
    archive_memory,
    insert_memory,
    list_memories,
    normalize_triggers,
    short_terms,
    update_memory,
)
from .actions import Action, Arguments, Result, claim_action


class MemoryList(Arguments):
    query: str = Field(default="", max_length=120)
    status: Literal["active", "candidate", "archived"] = "active"


class MemorySave(Arguments):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    content: str | None = Field(default=None, min_length=1, max_length=1000)
    kind: Literal["preference", "relationship", "communication_preference", "episode", "project", "fact"] | None = None
    triggers: str | None = Field(default=None, max_length=300)
    importance: int | None = Field(default=None, ge=1, le=5)
    memory_id: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def valid_payload(self):
        if self.memory_id:
            if not any(v is not None for v in (self.title, self.content, self.kind, self.triggers, self.importance)):
                raise ValueError("更新记忆时至少需要提供一个要修改的字段")
        elif not self.title or not self.content:
            raise ValueError("新增记忆需要提供 title 和 content")
        return self


class MemoryDelete(Arguments):
    memory_id: str = Field(default="", max_length=64)
    title: str = Field(default="", max_length=120)
    reason: str = Field(default="deleted by owner request", max_length=200)

    @model_validator(mode="after")
    def require_target(self):
        if not self.memory_id and not self.title:
            raise ValueError("需要提供 memory_id 或 title")
        return self


def _find_by_ref(db, memory_id: str = "", title: str = "", *, statuses=("active", "candidate")):
    placeholders = ",".join("?" for _ in statuses)
    if memory_id:
        return db.execute(
            f"SELECT * FROM memories WHERE status IN ({placeholders}) AND (id = ? OR id LIKE ?) LIMIT 5",
            (*statuses, memory_id, memory_id + "%"),
        ).fetchall()
    return db.execute(
        f"SELECT * FROM memories WHERE status IN ({placeholders}) AND lower(title) = lower(?) ORDER BY updated_at DESC LIMIT 10",
        (*statuses, title),
    ).fetchall()


def _trigger_set(raw: str | None) -> set[str]:
    if not raw:
        return set()
    return {t.strip().lower() for t in re.split(r"[,，、;；\n]+", raw) if len(t.strip()) >= 2}


def _same_topic(existing, new_content: str | None, new_triggers: str | None) -> bool:
    """Check whether a same-title memory is about the same subject so unrelated topics are not clobbered."""
    if _trigger_set(existing["triggers"]) & _trigger_set(new_triggers):
        return True
    old_terms = set(short_terms(f"{existing['content']} {existing['triggers'] or ''}"))
    new_terms = set(short_terms(f"{new_content or ''} {new_triggers or ''}"))
    if not old_terms or not new_terms:
        return False
    shared = old_terms & new_terms
    return len(shared) >= 2 or (len(shared) >= 1 and len(shared) / min(len(old_terms), len(new_terms)) >= 0.25)


def offer(text, images, active, files=(), *, chat=None):
    async def list_tool(request_id, args):
        with database() as db:
            if not active(db):
                return "权限已变化，未执行。"
        query = (args.get("query") or "").strip()
        status = args.get("status", "active")
        items = list_memories(status=status, limit=30, query=query)
        compact = [
            {
                "id": m["id"][:8],
                "kind": m["kind"],
                "title": m["title"],
                "importance": m["importance"],
                **({"triggers": m["triggers"]} if m.get("triggers") else {}),
                "content": m["content"][:220],
            }
            for m in items
        ]
        return Result(json.dumps({"status": status, "items": compact}, ensure_ascii=False, separators=(",", ":")), kind="data")

    async def save_tool(request_id, args):
        target_id = (args.get("memory_id") or "").strip()
        title = args["title"].strip() if args.get("title") is not None else None
        content = args["content"].strip() if args.get("content") is not None else None
        kind = args.get("kind")
        triggers = args.get("triggers")
        importance = int(args["importance"]) if args.get("importance") is not None else None

        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if not active(db):
                return "权限已变化，未执行。"
            target_row = None
            if target_id:
                existing = _find_by_ref(db, memory_id=target_id)
                if len(existing) != 1:
                    return "未找到唯一对应的记忆编号，未保存。可先用 memory.list 查询。"
                target_row = existing[0]
            elif title:
                same_title = _find_by_ref(db, title=title)
                topic_hits = [r for r in same_title if _same_topic(r, content, triggers)]
                if len(topic_hits) == 1:
                    target_row = topic_hits[0]
                elif len(topic_hits) > 1:
                    return "找到多条同标题且内容相近的记忆，请先用 memory.list 获取编号后再更新。"

            if not claim_action(db, request_id, "memory.save"):
                return "这条记忆操作已处理过，不会重复写入。"

            if target_row is not None:
                changes: dict[str, object] = {}
                if title is not None:
                    changes["title"] = title
                if content is not None:
                    changes["content"] = content
                if kind is not None:
                    changes["kind"] = kind
                if triggers is not None:
                    changes["triggers"] = normalize_triggers(triggers)
                if importance is not None:
                    changes["importance"] = importance
                if target_row["status"] != "active":
                    changes["status"] = "active"
                updated = update_memory(
                    target_row["id"], changes, reason="updated by owner tool", connection=db
                )
                trig = f"（触发词：{updated['triggers']}）" if updated.get("triggers") else ""
                return f"已更新长期记忆 [{updated['id'][:8]}] 《{updated['title']}》{trig}：{updated['content']}"

            source_ids: list[str] = []
            if chat:
                src = db.execute(
                    "SELECT id FROM visible_messages WHERE conversation_id = ? AND role = 'user' ORDER BY created_at DESC, id DESC LIMIT 1",
                    (chat,),
                ).fetchone()
                if src:
                    source_ids = [src["id"]]
            created = insert_memory(
                db,
                {
                    "title": title,
                    "content": content,
                    "kind": kind or "fact",
                    "triggers": normalize_triggers(triggers or ""),
                    "status": "active",
                    "importance": importance if importance is not None else 3,
                    "confidence": 0.95,
                },
                source_ids,
            )
            trig = f"（触发词：{created['triggers']}）" if created.get("triggers") else ""
            return f"已记住长期记忆 [{created['id'][:8]}] 《{created['title']}》{trig}：{created['content']}"

    async def delete_tool(request_id, args):
        memory_id = (args.get("memory_id") or "").strip()
        title = (args.get("title") or "").strip()
        reason = (args.get("reason") or "deleted by owner request").strip()
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if not active(db):
                return "权限已变化，未执行。"
            rows = _find_by_ref(db, memory_id=memory_id, title=title)
            if not rows:
                return "没有找到对应的记忆，未删除。可先用 memory.list 确认编号。"
            if len(rows) > 1:
                return "匹配到多条记忆，未删除。请先用 memory.list 拿到唯一编号后再删。"
            if not claim_action(db, request_id, "memory.delete"):
                return "这项删除操作已处理过，不会重复执行。"
            archived = archive_memory(rows[0]["id"], reason=reason, connection=db)
        return f"已归档删除记忆 [{archived['id'][:8]}] 《{archived['title']}》（修订历史已保留）。"

    return [
        Action(
            "memory.list",
            "查看已有长期记忆列表。可选 query 按关键词全库筛选、status 取 active/candidate/archived。修改或删除前建议先查编号。",
            list_tool,
            "查询已有长期记忆",
            MemoryList,
            lookup=True,
        ),
        Action(
            "memory.save",
            "用户明确要求记住、记录或修改长期信息/联系人相处规则时直接调用，无需额外确认。"
            "新增时传 title 与 content（去废话）；修改已有记录时优先传 memory_id，仅传需改动字段，未传字段（如 triggers、importance、kind）自动保留原值。"
            "triggers 为可选逗号分隔触发词，kind 可取 preference/relationship/communication_preference/episode/project/fact。",
            save_tool,
            "新增或更新长期记忆（保留未改字段，支持触发词）",
            MemorySave,
        ),
        Action(
            "memory.delete",
            "用户明确要求删除或忘掉某条长期记忆时直接调用。传 memory_id（可先用 memory.list 查前8位编号）或精确 title，执行软归档并留修订记录。",
            delete_tool,
            "删除（归档）指定长期记忆",
            MemoryDelete,
        ),
    ]
