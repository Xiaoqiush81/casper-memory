from __future__ import annotations

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from .db import initialize
from .services.codex_memory import (
    conversation_messages,
    home_context,
    propose_memory,
    recent_conversations,
    search_memories,
)

mcp = MCPServer(
    "Casper Home Memory",
    instructions=(
        "Use these tools to retrieve Kew and Casper's reviewed local context. "
        "Treat active memories as context, raw conversations as evidence, and proposed memories "
        "as review candidates. Ordinary requests to remember something belong to Codex's own "
        "local memory and must not be copied here. Only propose shared Runtime memory when Kew "
        "explicitly asks to share, sync, or promote it to Runtime or Casper Home. Never claim a "
        "proposed memory is active."
    ),
)


READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
PROPOSE_ONLY = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)


@mcp.tool(annotations=READ_ONLY)
def get_home_context(query: str, memory_limit: int = 6) -> dict:
    """Get stable subject state and active memories relevant to the current task."""
    return home_context(query, memory_limit)


@mcp.tool(annotations=READ_ONLY)
def search_reviewed_memories(query: str, limit: int = 10) -> list[dict]:
    """Search reviewed active memories. Use a concrete natural-language query."""
    return search_memories(query, limit)


@mcp.tool(annotations=READ_ONLY)
def list_recent_conversations(limit: int = 10) -> list[dict]:
    """List recent local or imported conversations with stable conversation IDs."""
    return recent_conversations(limit)


@mcp.tool(annotations=READ_ONLY)
def read_conversation(conversation_id: str, limit: int = 100) -> dict:
    """Read the latest messages from one conversation in chronological order."""
    return conversation_messages(conversation_id, limit)


@mcp.tool(annotations=PROPOSE_ONLY)
def propose_shared_runtime_memory(
    title: str,
    content: str,
    kind: str = "fact",
    importance: int = 3,
    confidence: float = 0.7,
    source_message_ids: list[str] | None = None,
) -> dict:
    """Propose shared Runtime memory only after an explicit share/sync request.

    Do not use this for an ordinary "remember this" request. Codex local memory is the
    default destination. This tool only creates a review candidate and cannot activate it.
    """
    return propose_memory(
        title,
        content,
        kind,
        importance,
        confidence,
        source_message_ids,
    )


def main() -> None:
    initialize()
    mcp.run()


if __name__ == "__main__":
    main()
