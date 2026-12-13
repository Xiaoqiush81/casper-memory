"""HTTP endpoints for importing, proposing and reviewing memories."""
import zipfile

from fastapi import APIRouter, File, HTTPException, UploadFile
from ijson.common import JSONError
from starlette.concurrency import run_in_threadpool

from .models import MemoryCreate, MemoryUpdate
from .services import memory
from .services.import_chatgpt import import_export
from .services.memory_extraction import extract_candidates

router = APIRouter(prefix="/api")


@router.post("/import/chatgpt")
async def import_chatgpt(file: UploadFile = File(...)) -> dict[str, object]:
    filename = file.filename or "conversations.json"
    if not filename.lower().endswith((".json", ".zip")):
        raise HTTPException(status_code=400, detail="仅支持 ChatGPT JSON 或 ZIP 导出包")
    try:
        result = await run_in_threadpool(import_export, file.file, filename)
    except (ValueError, JSONError, zipfile.BadZipFile, UnicodeDecodeError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"导入文件读取失败：{error}") from error
    return {"ok": True, **result}


@router.get("/memories")
def list_memories(
    status: str | None = None, limit: int = 100
) -> list[dict[str, object]]:
    return memory.list_memories(status, limit)


@router.post("/conversations/{conversation_id}/extract")
async def extract_memories(conversation_id: str, before: str | None = None) -> dict:
    try:
        return await extract_candidates(conversation_id, before)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/memories/{memory_id}/related")
def related_memories(memory_id: str):
    return memory.related_memories(memory_id)


@router.post("/memories")
def create_memory(payload: MemoryCreate) -> dict[str, object]:
    return memory.create_memory(payload.model_dump())


@router.patch("/memories/{memory_id}")
def update_memory(memory_id: str, payload: MemoryUpdate) -> dict[str, object]:
    changes = payload.model_dump(exclude_none=True, exclude={"reason", "replace_id"})
    try:
        return memory.update_memory(memory_id, changes, payload.reason, replace_id=payload.replace_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="memory not found") from error


@router.delete("/memories/{memory_id}")
def archive_memory(memory_id: str) -> dict[str, object]:
    try:
        return memory.archive_memory(memory_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="memory not found") from error
