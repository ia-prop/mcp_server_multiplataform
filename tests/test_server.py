"""Tests for the MCP server: registration of tools, resources and prompts (in-memory client)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import TextContent, TextResourceContents, ToolAnnotations

from odoo_mcp_multiplat import __version__
from odoo_mcp_multiplat.config import Settings
from odoo_mcp_multiplat.odoo_client import OdooMcpClient
from odoo_mcp_multiplat.server import build_server
from odoo_mcp_multiplat.tools import TOOL_NAMES

pytestmark = pytest.mark.anyio

KEY = "sk-live-0123456789abcdef"
SETTINGS = Settings(odoo_url="https://odoo.example.com", api_key=KEY, timeout=5.0)

Handler = Callable[[httpx.Request], httpx.Response]

MODULES = [{"name": "account", "shortdesc": "Invoicing", "state": "installed"}]

DESCRIPTION: dict[str, Any] = {
    "schema_version": 1,
    "module": "account",
    "summary": "Invoicing and accounting.",
    "description": "account.move holds the invoices.",
    "actions": [
        {
            "name": "post",
            "title": "Post",
            "description": "Validate the document.",
            "method": "action_post",
            "confirmation_required": True,
            "idempotent": False,
            "destructive": False,
        }
    ],
}

READ_ONLY_TOOLS = (
    "odoo_capabilities",
    "odoo_modules_list",
    "odoo_module_describe",
    "odoo_capability_find",
    "odoo_search_read",
    "odoo_read",
    "odoo_count",
    "odoo_description_draft",
)
WRITING_TOOLS = ("odoo_create", "odoo_write", "odoo_call_action", "odoo_register_actions")


def ok_envelope(result: Any) -> dict[str, Any]:
    return {"ok": True, "result": result, "request_id": "abc123"}


def answer(request: httpx.Request) -> httpx.Response:
    """Answer like the Odoo module: a description for ``account``, errors otherwise."""
    payload = json.loads(request.content)
    if payload["operation"] == "module_describe" and payload.get("module") == "account":
        result: dict[str, Any] = {
            "module": "account",
            "source": "curated",
            "description": DESCRIPTION,
            "errors": [],
            "registered_actions": ["account_post"],
        }
    elif payload["operation"] == "modules_list":
        result = {"modules": MODULES}
    elif payload["operation"] == "capabilities":
        result = {"user": {"id": 3, "login": "alice", "name": "Alice"}, "scopes": ["read"]}
    else:
        error = {"code": "not_found", "message": "Unknown module or model."}
        return httpx.Response(404, json={"ok": False, "error": error, "request_id": "abc123"})
    return httpx.Response(200, json=ok_envelope(result))


def annotations_of(tools: dict[str, Any], name: str) -> ToolAnnotations:
    """Return the annotations of a listed tool (asserted present)."""
    tool = tools[name]
    assert tool.annotations is not None, name
    return tool.annotations


def text_of(content: Any) -> str:
    """Return the text of a text content block (anything else is rendered with ``str``)."""
    return content.text if isinstance(content, TextContent | TextResourceContents) else str(content)


def build(handler: Handler = answer) -> tuple[MCPServer, OdooMcpClient]:
    """Build a server around a client over ``handler``; return both."""
    client = OdooMcpClient(SETTINGS, transport=httpx.MockTransport(handler))
    return build_server(SETTINGS, client), client


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --- identity ---------------------------------------------------------------------


def test_the_server_declares_its_name_version_and_instructions() -> None:
    server, _client = build()

    assert server.name == "odoo-mcp-multiplat"
    assert server.version == __version__
    assert server.instructions is not None
    for fragment in ("odoo_capabilities", "odoo_call_action", "scope", "confirm"):
        assert fragment in server.instructions


# --- tools ------------------------------------------------------------------------


async def test_every_tool_is_listed_with_its_annotations_and_a_schema() -> None:
    server, _client = build()

    async with Client(server) as mcp:
        tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}

    assert list(tools) == list(TOOL_NAMES)
    for name, tool in tools.items():
        assert tool.description, name
        assert "scope" in tool.description.lower(), name
        assert tool.output_schema is not None, name
        assert tool.output_schema["type"] == "object", name
        assert tool.annotations is not None, name
        # actions or invoice_send/edi_send/edi_cancel reach outside Odoo
        assert tool.annotations.open_world_hint is (
            name
            in (
                "odoo_call_action",
                "odoo_invoice_send",
                "odoo_invoice_edi_send",
                "odoo_invoice_edi_cancel",
            )
        ), name
    for name in READ_ONLY_TOOLS:
        assert annotations_of(tools, name).read_only_hint is True, name
        assert annotations_of(tools, name).idempotent_hint is True, name
    assert annotations_of(tools, "odoo_unlink").destructive_hint is True
    assert annotations_of(tools, "odoo_create").destructive_hint is False
    for name in WRITING_TOOLS:
        assert annotations_of(tools, name).idempotent_hint is False, name
        assert annotations_of(tools, name).read_only_hint is False, name
    assert tools["odoo_read"].input_schema["required"] == ["model", "ids"]
    assert tools["odoo_call_action"].input_schema["properties"]["confirmed"] == {
        "anyOf": [{"type": "boolean"}, {"type": "null"}],
        "default": None,
        "title": "Confirmed",
    }


async def test_a_tool_call_returns_the_structured_result_and_the_summary() -> None:
    server, _client = build()

    async with Client(server) as mcp:
        result = await mcp.call_tool("odoo_modules_list", {})

    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["modules"] == MODULES
    assert "account" in result.structured_content["summary"]
    assert "account" in text_of(result.content[0])


async def test_a_tool_error_is_an_error_result_with_the_message_and_without_the_key() -> None:
    server, _client = build()

    async with Client(server) as mcp:
        result = await mcp.call_tool("odoo_module_describe", {"module": "nope"})

    assert result.is_error is True
    text = text_of(result.content[0])
    assert "not_found" in text
    assert "Unknown module or model." in text
    assert KEY not in text


async def test_a_confirmation_stops_the_tool_with_a_question() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        error = {
            "code": "confirmation_required",
            "message": "confirm",
            "details": {"action": "post", "model": "account.move", "ids": [1]},
        }
        return httpx.Response(409, json={"ok": False, "error": error, "request_id": "abc123"})

    server, _client = build(handler)

    async with Client(server) as mcp:
        result = await mcp.call_tool("odoo_call_action", {"action": "post", "ids": [1]})

    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["status"] == "confirmation_required"
    assert result.structured_content["question"].endswith("?")


# --- resources --------------------------------------------------------------------


async def test_resources_are_listed_and_read() -> None:
    server, _client = build()

    async with Client(server) as mcp:
        resources = {
            str(resource.uri): resource for resource in (await mcp.list_resources()).resources
        }
        templates = {
            str(template.uri_template): template
            for template in (await mcp.list_resource_templates()).resource_templates
        }
        modules = (await mcp.read_resource("odoo://modules")).contents[0]
        module = (await mcp.read_resource("odoo://module/account")).contents[0]

    assert set(resources) == {"odoo://capabilities", "odoo://modules"}
    assert all(resource.description for resource in resources.values())
    assert set(templates) == {
        "odoo://module/{name}",
        "odoo://invoice/{id}",
        "odoo://invoice/{id}/pdf",
        "odoo://invoice/{id}/edi",
    }
    assert all(template.description for template in templates.values())
    assert json.loads(text_of(modules)) == {"modules": MODULES}
    assert modules.mime_type == "application/json"
    assert json.loads(text_of(module))["description"] == DESCRIPTION


async def test_a_resource_error_reaches_the_client_with_its_message() -> None:
    server, _client = build()

    async with Client(server) as mcp:
        with pytest.raises(Exception, match="not_found") as excinfo:  # noqa: B017 - SDK error type
            await mcp.read_resource("odoo://module/nope")

    assert KEY not in str(excinfo.value)


# --- prompts ----------------------------------------------------------------------


async def test_the_prompt_embeds_the_description_and_the_working_rules() -> None:
    server, _client = build()

    async with Client(server) as mcp:
        prompts = {prompt.name: prompt for prompt in (await mcp.list_prompts()).prompts}
        result = await mcp.get_prompt("odoo_module_guide", {"module": "account"})
        inv_result = await mcp.get_prompt("odoo_invoice_issue_guide")

    assert "odoo_module_guide" in prompts
    assert "odoo_invoice_issue_guide" in prompts
    assert len(inv_result.messages) == 1
    assert "odoo_invoice_post" in text_of(inv_result.messages[0].content)
    assert len(result.messages) >= 2
    text = "\n".join(text_of(message.content) for message in result.messages)
    assert DESCRIPTION["summary"] in text
    assert "action_post" in text  # the registered action, as the description lists it
    for tool in (TOOL_NAMES[4], TOOL_NAMES[5], "odoo_call_action"):
        assert tool in text
    assert "confirm" in text.lower()


# --- lifecycle --------------------------------------------------------------------


async def test_the_server_closes_the_client_when_it_stops() -> None:
    server, client = build()

    async with Client(server):
        pass

    with pytest.raises(RuntimeError):
        client.call("capabilities")
