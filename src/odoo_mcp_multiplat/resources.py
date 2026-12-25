"""Resources of the MCP server: the capabilities, the module list and one description per module.

Each resource answers the JSON of the matching endpoint operation (``docs/odoo-core.md``).
A failure of the endpoint surfaces as a resource error carrying the message of the client
error (never the API key).
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError

from .odoo_client import OdooMcpClient, OdooMcpError

CAPABILITIES_URI = "odoo://capabilities"
MODULES_URI = "odoo://modules"
MODULE_URI_TEMPLATE = "odoo://module/{name}"
INVOICE_URI_TEMPLATE = "odoo://invoice/{id}"
INVOICE_PDF_URI_TEMPLATE = "odoo://invoice/{id}/pdf"
INVOICE_EDI_URI_TEMPLATE = "odoo://invoice/{id}/edi"


def read_json(client: OdooMcpClient, operation: str, **params: Any) -> str:
    """Run ``operation`` and return its result as indented JSON, or raise a resource error."""
    try:
        result = client.call(operation, **params)
    except OdooMcpError as exc:
        error_type = ResourceNotFoundError if exc.code == "not_found" else ResourceError
        raise error_type(str(exc)) from exc
    return json.dumps(result, indent=2, ensure_ascii=False)


def register_resources(server: MCPServer, client: OdooMcpClient) -> None:
    """Add the three Odoo resources to ``server``."""

    @server.resource(
        CAPABILITIES_URI,
        name="capabilities",
        description="What the API key may do in Odoo: user, scopes, permission lines, actions and limits (JSON).",
        mime_type="application/json",
    )
    def capabilities() -> str:
        return read_json(client, "capabilities")

    @server.resource(
        MODULES_URI,
        name="modules",
        description="The installed Odoo modules with their state and description source (JSON).",
        mime_type="application/json",
    )
    def modules() -> str:
        return read_json(client, "modules_list")

    @server.resource(
        MODULE_URI_TEMPLATE,
        name="module",
        title="Module description",
        description="The description of one installed Odoo module and its registered actions (JSON).",
        mime_type="application/json",
    )
    def module(name: str) -> str:
        return read_json(client, "module_describe", module=name)

    @server.resource(
        INVOICE_URI_TEMPLATE,
        name="invoice",
        title="Invoice status",
        description="The full status and details of an invoice (JSON).",
        mime_type="application/json",
    )
    def invoice(id: str) -> str:
        try:
            invoice_id = int(id)
        except ValueError as exc:
            raise ResourceError(f"Invalid invoice ID '{id}': must be an integer.") from exc
        return read_json(client, "invoice_status", invoice_id=invoice_id)

    @server.resource(
        INVOICE_PDF_URI_TEMPLATE,
        name="invoice_pdf",
        title="Invoice PDF document",
        description="The official PDF document of an invoice as base64 (JSON).",
        mime_type="application/json",
    )
    def invoice_pdf(id: str) -> str:
        try:
            invoice_id = int(id)
        except ValueError as exc:
            raise ResourceError(f"Invalid invoice ID '{id}': must be an integer.") from exc
        return read_json(client, "invoice_pdf", invoice_id=invoice_id)

    @server.resource(
        INVOICE_EDI_URI_TEMPLATE,
        name="invoice_edi",
        title="Invoice electronic invoicing status",
        description="The electronic invoicing (EDI / tax authority) status and details of an invoice (JSON).",
        mime_type="application/json",
    )
    def invoice_edi(id: str) -> str:
        try:
            invoice_id = int(id)
        except ValueError as exc:
            raise ResourceError(f"Invalid invoice ID '{id}': must be an integer.") from exc
        return read_json(client, "invoice_edi_status", invoice_id=invoice_id)
