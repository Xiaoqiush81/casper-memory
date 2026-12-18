"""Owner-only explicit memory management tools (list, save/update with triggers, soft-delete)."""
import json
from typing import Literal

from pydantic import Field, model_validator

from ..db import database
from ..services.memory import (
    archive_memory,
    create_memory,
    list_memories,
    normalize_triggers,
    update_memory,
)
from .actions import Action, Arguments, Result, claim_action


class MemoryList(Arguments):
    query: str = Field(default="", max_length=120)
    status: Literal["active", "candidate", "archived"] = "active"


class MemorySave(Arguments):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=1000)
    kind: Literal["preference", "relationship", "communication_preference", "episode", "project", "fact"] = "fact"
    triggers: str = Field(default="", max_length=300)
    importance: int = Field(default=3, ge=1, le=5)
    memory_id: str = Field(default="", max_length=64)


class MemoryDelete(Arguments):
    memory_id: str = Field(default="", max_length=64)
    title: str = Field(default="", max_length=120)
    reason: str = Field(default="deleted by owner request", max_length=200)

    @model_validator(mode="after")
    def require_target(self):
        if not self.memory_id and not self.title:
            raise ValueError("需要提供 memory_id 或 title")
        return self


def _find_unique(db, memory_id: str = "", title: str = "", *, statuses=("active", "candidate")):
    placeholders = ",".join("?" for _ in statuses)
    if memory_id:
        rows = db.execute(
            f"SELECT * FROM memories WHERE status IN ({placeholders}) AND (id = ? OR id LIKE ?) LIMIT 3",
            (*statuses, memory_id, memory_id + "%"),
        ).fetchall()
    else:
        rows = db.execute(
            f"SELECT * FROM memories WHERE status IN ({placeholders}) AND lower(title) = lower(?) LIMIT 3",
            (*statuses, title),
        ).fetchall()
    return rows


def offer(text, images, active, files=(), *, chat=None):
    async def list_tool(request_id, args):
        with database() as db:
            if not active(db):
                return "权限已变化，未执行。"
        query = (args.get("query") or "").strip().lower()
        status = args.get("status", "active")
        items = list_memories(status=status, limit=100)
        if query:
            items = [
                m for m in items
                if query in f"{m['title']} {m['content']} {m.get('triggers', '')}".lower()
            ]
        compact = [
            {
                "id": m["id"][:8],
                "kind": m["kind"],
                "title": m["title"],
                **({"triggers": m["triggers"]} if m.get("triggers") else {}),
                "content": m["content"][:220],
            }
            for m in items[:30]
        ]
        return Result(json.dumps({"status": status, "items": compact}, ensure_ascii=False, separators=(",", ":")), kind="data")

    async def save_tool(request_id, args):
        title = args["title"].strip()
        content = args["content"].strip()
        kind = args.get("kind", "fact")
        triggers = normalize_triggers(args.get("triggers", ""))
        importance = int(args.get("importance", 3))
        target_id = (args.get("memory_id") or "").strip()

        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if not active(db):
                return "权限已变化，未执行。"
            existing = _find_unique(db, memory_id=target_id, title="" if target_id else title)
            if target_id and len(existing) != 1:
                return "未找到唯一对应的记忆编号，未保存。可先用 memory.list 查询。"
            if not claim_action(db, request_id, "memory.save"):
                return "这条记忆操作已处理过，不会重复写入。"
            update_id = existing[0]["id"] if len(existing) == 1 else None

        if update_id:
            updated = update_memory(
                update_id,
                {"title": title, "content": content, "kind": kind, "triggers": triggers, "importance": importance, "status": "active"},
                reason="updated by owner tool",
            )
            trig = f"（触发词：{updated['triggers']}）" if updated.get("triggers") else ""
            return f"已更新长期记忆 [{updated['id'][:8]}] 《{updated['title']}》{trig}：{updated['content']}"

        created = create_memory(
            {
                "title": title,
                "content": content,
                "kind": kind,
                "triggers": triggers,
                "status": "active",
                "importance": importance,
                "confidence": 0.95,
            }
        )
        trig = f"（触发词：{created['triggers']}）" if created.get("triggers") else ""
        return f"已记住长期记忆 [{created['id'][:8]}] 《{created['title']}》{trig}：{created['content']}"

    async def delete_tool(request_id, args):
        memory_id = (args.get("memory_id") or "").strip()
        title = (args.get("title") or "").strip()
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if not active(db):
                return "权限已变化，未执行。"
            rows = _find_unique(db, memory_id=memory_id, title=title)
            if not rows:
                return "没有找到对应的记忆，未删除。可先用 memory.list 确认编号。"
            if len(rows) > 1:
                return "匹配到多条记忆，未删除。请先用 memory.list 拿到唯一编号后再删。"
            if not claim_action(db, request_id, "memory.delete"):
                return "这项删除操作已处理过，不会重复执行。"
            target = dict(rows[0])

        archived = archive_memory(target["id"])
        return f"已归档删除记忆 [{archived['id'][:8]}] 《{archived['title']}》（修订历史已保留）。"

    return [
        Action(
            "memory.list",
            "查看已有长期记忆列表。可选 query 按关键词筛选、status 取 active/candidate/archived。修改或删除前建议先查编号。",
            list_tool,
            "查询已有长期记忆",
            MemoryList,
            lookup=True,
        ),
        Action(
            "memory.save",
            "仅在用户明确要求记住、记录、更新某条长期信息或人物/联系人相处规则时调用。"
            "title 写简短标题，content 写客观简洁内容（去废话），triggers 填逗号分隔的触发别名/关键词（如 Spidy, Peter, Peter Parker），"
            "kind 可取 preference/relationship/communication_preference/episode/project/fact；更新旧条可传 memory_id。",
            save_tool,
            "新增或更新长期记忆（支持人物触发词）",
            MemorySave,
        ),
        Action(
            "memory.delete",
            "仅在用户明确要求删除或忘掉某条长期记忆时调用。传 memory_id（可先用 memory.list 查前8位编号）或精确 title，执行软归档并留修订记录。",
            delete_tool,
            "删除（归档）指定长期记忆",
            MemoryDelete,
        ),
    ]
