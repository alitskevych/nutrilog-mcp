"""nutrilog-mcp — the custom MCP server, run as its own process.

Started independently of the agent, on purpose:

    uv run python -m server            # terminal 1
    uv run python -m agent  ...        # terminal 2

Under stdio a client spawns the server as a child process, so "started
independently" is not demonstrable there. Both connections in this project are
therefore Streamable HTTP, and this module is what makes that claim literal —
the process is already listening before the agent exists.
"""

from __future__ import annotations

import argparse
import os

import uvicorn
from mcp.server.mcpserver import MCPServer

from server.tools import energy_model, planner, resolve_food, supplements

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8931

SERVER_INSTRUCTIONS = """\
Tools for turning a hand-written food and supplement journal into a checked daily \
record. Resolve food lines first; the energy model needs resolved intake, the \
supplement check needs the food contribution for total-scope limits, and the planner \
needs both. Upper intake levels here are population reference values, so violations \
are warnings carrying their own exclusion clause, never a block. This server never \
reads the vault: profile, pantry and supplement notes arrive as typed arguments.\
"""


def build_server() -> MCPServer:
    """Register all four tools on a fresh server instance.

    Kept separate from `main()` so tests and `--list-tools` can introspect the exact
    tool set the running process would expose, without binding a port.
    """
    srv = MCPServer(
        name="nutrilog-mcp",
        title="Nutrilog MCP",
        version="0.1.0",
        instructions=SERVER_INSTRUCTIONS,
    )
    resolve_food.register(srv)
    energy_model.register(srv)
    supplements.register(srv)
    planner.register(srv)
    return srv


def main() -> None:
    parser = argparse.ArgumentParser(prog="server", description=__doc__)
    parser.add_argument("--host", default=os.getenv("NUTRILOG_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.getenv("NUTRILOG_PORT", DEFAULT_PORT)))
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="print the tool set with input/output schema presence and exit, without binding a port",
    )
    args = parser.parse_args()

    srv = build_server()

    if args.list_tools:
        import asyncio
        import json

        async def dump() -> None:
            for tool in await srv.list_tools():
                d = tool.model_dump(by_alias=True, exclude_none=True)
                print(json.dumps(d, indent=2, ensure_ascii=False))

        asyncio.run(dump())
        return

    # Mounted at /mcp — the URL the agent reads from NUTRILOG_MCP_URL.
    #
    # stateless_http=True is a protocol decision, not a performance one. Revision
    # 2026-07-28 removed the initialize handshake, per-connection sessions and
    # Mcp-Session-Id in favour of self-contained requests with per-request capability
    # negotiation. Our four tools are pure functions of their arguments plus fixed
    # datasets, so there is no server-side conversation to keep — running stateless is
    # what the current revision describes.
    #
    # The Obsidian plugin is the other end of this comparison: it still mints session
    # ids via StreamableHTTPServerTransport({sessionIdGenerator}), i.e. it implements
    # the older sessioned epoch. Naming that difference out loud is the point — the two
    # connections in this project sit on opposite sides of a protocol revision, and the
    # client negotiates down for one of them.
    app = srv.streamable_http_app(stateless_http=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
