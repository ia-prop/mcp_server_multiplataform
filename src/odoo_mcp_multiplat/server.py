"""The MCP server: one ``MCPServer`` with the tools, resources and prompts over one Odoo client."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import __version__
from .config import Settings
from .odoo_client import OdooMcpClient
from .prompts import register_prompts
from .resources import register_resources
from .tools import register_tools

SERVER_NAME = "odoo-mcp-multiplat"

INSTRUCTIONS = """\
This server operates one Odoo database through its audited MCP endpoint. Every call runs \
with the rights of the Odoo user behind the API key and is audited.

Tools (all return a structured result plus a "summary" written for you):
- Discover: odoo_capabilities (what the key may do: scopes, permissions, actions, limits), \
odoo_modules_list, odoo_capability_find ("which module?"), odoo_module_describe.
- Read: odoo_search_read, odoo_read, odoo_count.
- Write: odoo_create, odoo_write, odoo_unlink (destructive), odoo_call_action.
- Administrate: odoo_description_draft, odoo_register_actions.
Resources: odoo://capabilities, odoo://modules, odoo://module/{name}.
Prompt: odoo_module_guide(module).

Scopes: the API key holds scopes (read, write, billing, admin) and permission lines per \
model and operation. A tool error "[403 scope_required]" or "[403 permission_denied]" is a \
limit of the key: tell the user, do not work around it. Start with odoo_capabilities and \
odoo_module_describe to learn what is possible.

Confirmation flow: odoo_call_action answers {"status": "confirmation_required", \
"question": ...} when the action needs the user's confirmation; nothing has run. Show the \
question, and call the tool again with "confirmed": true only after the user agreed. \
"status": "done" means the action ran. Never confirm on your own.
"""


def build_server(
    settings: Settings, client: OdooMcpClient | None = None
) -> MCPServer[dict[str, Any]]:
    """Build the MCP server over ``client``, or over a client created from ``settings``.

    The server registers the tools, resources and prompt of the package and closes its
    client when it stops (the lifespan hook of the SDK).
    """
    odoo_client = OdooMcpClient(settings) if client is None else client

    @asynccontextmanager
    async def lifespan(
        _server: MCPServer[dict[str, Any]],
    ) -> AsyncGenerator[dict[str, Any], None]:
        try:
            yield {}
        finally:
            odoo_client.close()

    server: MCPServer[dict[str, Any]] = MCPServer(
        name=SERVER_NAME,
        version=__version__,
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
    )
    register_tools(server, odoo_client)
    register_resources(server, odoo_client)
    register_prompts(server, odoo_client)
    return server
