"""Prompts of the MCP server: how to work on an Odoo module with the tools."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError
from mcp_types import INTERNAL_ERROR

from .formatting import render_description
from .odoo_client import OdooMcpClient, OdooMcpError

PROMPT_NAME = "odoo_module_guide"

GUIDE = """\
How to work on the module "{module}" with the tools of this server:
1. Start with the read-only tools: odoo_search_read and odoo_read to look at the records, \
odoo_count to size them, odoo_capability_find for a related module.
2. Change records only when the user asked for it: odoo_create and odoo_write, and \
odoo_call_action for the business actions listed above.
3. Actions flagged "confirmation=required" stop with status "confirmation_required" and a \
question: show the question to the user, and call odoo_call_action again with \
"confirmed": true only once the user agreed. Never confirm on your own.
4. Actions flagged "destructive=true" and odoo_unlink cannot be undone through this server: \
say so when you ask.
5. A tool error starting with "[403 scope_required]" or "[403 permission_denied]" means the \
API key is not allowed to do that: tell the user, do not try to work around it."""


def module_guide(client: OdooMcpClient, module: str) -> list[dict[str, str]]:
    """Return the messages of the guide for ``module``: its description, then the rules."""
    try:
        result = client.call("module_describe", module=module)
    except OdooMcpError as exc:
        raise MCPError(code=INTERNAL_ERROR, message=str(exc)) from exc
    description = result.get("description") if isinstance(result, dict) else None
    source = result.get("source") if isinstance(result, dict) else None
    registered = result.get("registered_actions") if isinstance(result, dict) else None
    errors = result.get("errors") if isinstance(result, dict) else None
    header = f"Description of the Odoo module {module} (source: {source or 'unknown'}):"
    if registered:
        header += f"\nActions registered for odoo_call_action: {', '.join(map(str, registered))}."
    if errors:
        header += "\nWARNING: the description has errors: " + "; ".join(map(str, errors))
    return [
        {"role": "user", "content": f"{header}\n\n{render_description(description or {})}"},
        {"role": "user", "content": GUIDE.format(module=module)},
    ]


def register_prompts(server: MCPServer, client: OdooMcpClient) -> None:
    """Add the module guide prompt to ``server``."""

    @server.prompt(
        name=PROMPT_NAME,
        description=(
            "Load the description of an installed Odoo module and the rules to work on it "
            "with the tools of this server (read first, confirm flagged actions)."
        ),
    )
    def odoo_module_guide(module: str) -> list[dict[str, str]]:
        return module_guide(client, module)
