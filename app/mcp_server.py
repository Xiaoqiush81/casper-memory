from __future__ import annotations

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from .db import initialize
from .services import codex_memory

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


for reader in (codex_memory.get_home_context, codex_memory.search_reviewed_memories,
               codex_memory.list_recent_conversations, codex_memory.read_conversation):
    mcp.add_tool(reader, annotations=READ_ONLY)
mcp.add_tool(codex_memory.propose_shared_runtime_memory, annotations=PROPOSE_ONLY)


def main() -> None:
    initialize()
    mcp.run()


if __name__ == "__main__":
    main()
