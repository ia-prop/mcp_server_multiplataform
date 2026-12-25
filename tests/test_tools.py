"""Tests for the MCP tools over the Odoo endpoint (``httpx.MockTransport``)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from odoo_mcp_multiplat.config import Settings
from odoo_mcp_multiplat.formatting import summarize_result
from odoo_mcp_multiplat.odoo_client import OdooMcpClient, OdooMcpError
from odoo_mcp_multiplat.tools import TOOL_NAMES, OdooTools

KEY = "sk-live-0123456789abcdef"
SETTINGS = Settings(odoo_url="https://odoo.example.com", api_key=KEY, timeout=5.0)

Handler = Callable[[httpx.Request], httpx.Response]

CONFIRMATION_DETAILS: dict[str, Any] = {
    "action": "archive_partner",
    "description": "Archive the selected partners",
    "model": "res.partner",
    "ids": [7],
    "destructive": True,
    "confirmation_required": True,
}

RESULTS: dict[str, Any] = {
    "capabilities": {
        "user": {"id": 3},
        "scopes": ["read"],
        "permissions": [],
        "actions": [],
        "limits": {},
    },
    "modules_list": {
        "modules": [{"name": "account", "shortdesc": "Invoicing", "state": "installed"}]
    },
    "module_describe": {
        "module": "account",
        "source": "curated",
        "description": {"module": "account", "summary": "Invoicing."},
        "errors": [],
        "registered_actions": [],
    },
    "capability_find": {
        "matches": [{"module": "account", "score": 6, "summary": "s", "matched": []}]
    },
    "search_read": {"records": [{"id": 7, "name": "A"}], "total": 1, "limit": 25, "offset": 0},
    "read": {"records": [{"id": 7, "name": "A"}], "missing": []},
    "count": {"count": 3},
    "create": {"id": 12},
    "write": {"updated": [7]},
    "unlink": {"deleted": [7]},
    "call_action": {"result": None, "ids": [7]},
    "description_draft": {"module": "account", "draft": {"summary": "d"}, "hint": "review"},
    "register_actions_from_description": {
        "created": ["a_b"],
        "updated": [],
        "skipped": [],
        "invalid": [],
    },
    "invoice_create_draft": {"id": 15, "name": "INV/2026/0001", "amount_total": 200.0},
    "invoice_review": {"invoice_id": 15, "can_post": True, "blocking_issues": [], "warnings": []},
    "invoice_post": {"id": 15, "name": "INV/2026/0001", "state": "posted", "amount_total": 200.0},
    "invoice_status": {
        "id": 15,
        "state": "posted",
        "payment_state": "not_paid",
        "amount_total": 200.0,
    },
    "invoice_pdf": {
        "invoice_id": 15,
        "filename": "INV.pdf",
        "content_base64": "JVBERi0=",
        "file_size": 8,
    },
    "invoice_send": {"invoice_id": 15, "sent": True, "message_id": 42},
    "invoice_register_payment": {"invoice_id": 15, "payment_state": "paid"},
    "invoice_reverse": {"credit_note_id": 16, "reversed_move_id": 15},
    "invoice_edi_supported": [{"adapter": "es_verifactu", "installed": True}],
    "invoice_edi_status": {"invoice_id": 15, "applicable": False, "state": "not_applicable"},
    "invoice_edi_send": {"invoice_id": 15, "state": "sent"},
    "invoice_edi_cancel": {"invoice_id": 15, "state": "cancelled"},
    "invoice_edi_download": {"invoice_id": 15, "filename": "doc.xml", "format": "xml"},
}

# (tool, parameters, endpoint operation)
TOOL_CALLS = [
    ("odoo_capabilities", {}, "capabilities"),
    ("odoo_modules_list", {"query": "acc"}, "modules_list"),
    ("odoo_module_describe", {"module": "account"}, "module_describe"),
    ("odoo_capability_find", {"query": "post invoice", "limit": 3}, "capability_find"),
    (
        "odoo_search_read",
        {
            "model": "res.partner",
            "domain": [["name", "ilike", "a"]],
            "fields": ["id", "name"],
            "limit": 5,
            "offset": 10,
            "order": "name",
        },
        "search_read",
    ),
    ("odoo_read", {"model": "res.partner", "ids": [7], "fields": ["name"]}, "read"),
    ("odoo_count", {"model": "res.partner", "domain": []}, "count"),
    (
        "odoo_create",
        {"model": "res.partner", "values": {"name": "A"}, "fields": ["name"]},
        "create",
    ),
    ("odoo_write", {"model": "res.partner", "ids": [7], "values": {"name": "B"}}, "write"),
    ("odoo_unlink", {"model": "res.partner", "ids": [7]}, "unlink"),
    (
        "odoo_call_action",
        {"action": "archive_partner", "ids": [7], "kwargs": {"x": 1}, "confirmed": True},
        "call_action",
    ),
    ("odoo_description_draft", {"module": "account"}, "description_draft"),
    (
        "odoo_register_actions",
        {"module": "account", "overwrite": True},
        "register_actions_from_description",
    ),
    (
        "odoo_invoice_create_draft",
        {
            "partner_id": 5,
            "move_type": "out_invoice",
            "lines": [{"name": "Line 1", "price_unit": 100.0}],
        },
        "invoice_create_draft",
    ),
    ("odoo_invoice_review", {"invoice_id": 15}, "invoice_review"),
    ("odoo_invoice_post", {"invoice_id": 15, "dry_run": True}, "invoice_post"),
    ("odoo_invoice_status", {"invoice_id": 15}, "invoice_status"),
    ("odoo_invoice_pdf", {"invoice_id": 15}, "invoice_pdf"),
    ("odoo_invoice_send", {"invoice_id": 15, "email_to": "client@example.com"}, "invoice_send"),
    (
        "odoo_invoice_register_payment",
        {"invoice_id": 15, "amount": 200.0},
        "invoice_register_payment",
    ),
    ("odoo_invoice_reverse", {"invoice_id": 15, "reason": "damaged goods"}, "invoice_reverse"),
    ("odoo_invoice_edi_supported", {}, "invoice_edi_supported"),
    ("odoo_invoice_edi_status", {"invoice_id": 15}, "invoice_edi_status"),
    ("odoo_invoice_edi_send", {"invoice_id": 15, "adapter": "es_verifactu"}, "invoice_edi_send"),
    ("odoo_invoice_edi_cancel", {"invoice_id": 15, "reason": "01"}, "invoice_edi_cancel"),
    ("odoo_invoice_edi_download", {"invoice_id": 15, "file_format": "xml"}, "invoice_edi_download"),
]


def ok_envelope(result: Any, request_id: str = "abc123") -> dict[str, Any]:
    return {"ok": True, "result": result, "request_id": request_id}


def error_envelope(code: str, message: str, status: int, details: Any = None) -> httpx.Response:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return httpx.Response(status, json={"ok": False, "error": error, "request_id": "abc123"})


def make_tools(handler: Handler) -> OdooTools:
    client = OdooMcpClient(SETTINGS, transport=httpx.MockTransport(handler))
    return OdooTools(client)


def test_the_registry_holds_one_tool_per_endpoint_operation() -> None:
    assert list(TOOL_NAMES) == [call[0] for call in TOOL_CALLS]


@pytest.mark.parametrize(("tool", "params", "operation"), TOOL_CALLS)
def test_every_tool_posts_its_operation_and_params_and_returns_result_plus_summary(
    tool: str, params: dict[str, Any], operation: str
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ok_envelope(RESULTS[operation]))

    tools = make_tools(handler)
    result = getattr(tools, tool)(**params)

    (request,) = seen
    assert json.loads(request.content) == {"operation": operation, **params}
    status = {"status": "done"} if operation == "call_action" else {}
    base_result = (
        RESULTS[operation]
        if isinstance(RESULTS[operation], dict)
        else {"result": RESULTS[operation]}
    )
    assert result == {
        **status,
        **base_result,
        "summary": summarize_result(operation, RESULTS[operation]),
    }


def test_optional_parameters_left_empty_are_not_sent() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ok_envelope(RESULTS["call_action"]))

    make_tools(handler).odoo_call_action(action="post")
    make_tools(handler).odoo_search_read(model="res.partner")

    payloads = [json.loads(request.content) for request in seen]
    assert payloads == [
        {"operation": "call_action", "action": "post"},
        {"operation": "search_read", "model": "res.partner"},
    ]


def test_a_result_that_is_not_an_object_is_wrapped() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=ok_envelope([1, 2]))

    result = make_tools(handler).odoo_read(model="res.partner", ids=[1, 2])

    assert result == {"result": [1, 2], "summary": summarize_result("read", [1, 2])}


def test_the_summary_of_the_package_wins_over_a_field_of_the_result() -> None:
    # The executor returns no top-level "summary" today; a later operation could.
    result_of_endpoint = {"summary": "a field of the endpoint", "n": 1}

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=ok_envelope(result_of_endpoint))

    result = make_tools(handler).odoo_read(model="res.partner", ids=[1])

    assert result == {
        "summary": summarize_result("read", result_of_endpoint),
        "n": 1,
    }


# --- result shapes of the endpoint -----------------------------------------------


def test_write_and_unlink_return_the_ids_as_the_endpoint_does() -> None:
    """The executor answers ``{"updated": [ids]}`` and ``{"deleted": [ids]}``: lists of ids."""
    results = {"write": {"updated": [7, 9]}, "unlink": {"deleted": [5]}}

    def handler(request: httpx.Request) -> httpx.Response:
        operation = json.loads(request.content)["operation"]
        return httpx.Response(200, json=ok_envelope(results[operation]))

    tools = make_tools(handler)

    written = tools.odoo_write(model="res.partner", ids=[7, 9], values={"name": "B"})
    deleted = tools.odoo_unlink(model="res.partner", ids=[5])

    assert written == {"updated": [7, 9], "summary": "Updated records: 7, 9."}
    assert deleted == {"deleted": [5], "summary": "Deleted records: 5."}
    # The descriptions are what the model reads: they promise ids, not a number.
    assert "returns the ids of the updated records" in (OdooTools.odoo_write.__doc__ or "")
    assert "returns the ids of the deleted records" in (OdooTools.odoo_unlink.__doc__ or "")
    assert "number of" not in (OdooTools.odoo_write.__doc__ or "")
    assert "number of" not in (OdooTools.odoo_unlink.__doc__ or "")


# --- confirmation flow ------------------------------------------------------------


def test_call_action_returns_the_question_when_odoo_requires_a_confirmation() -> None:
    message = "The action 'archive_partner' requires the confirmation of the user."

    def handler(_request: httpx.Request) -> httpx.Response:
        return error_envelope("confirmation_required", message, 409, CONFIRMATION_DETAILS)

    result = make_tools(handler).odoo_call_action(action="archive_partner", ids=[7])

    assert result["status"] == "confirmation_required"
    assert result["details"] == CONFIRMATION_DETAILS
    assert result["request_id"] == "abc123"
    assert "archive_partner" in result["question"]
    assert result["question"].endswith("?")
    assert "destructive" in result["question"]
    assert "summary" in result


def test_the_confirmed_call_is_done() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if json.loads(request.content).get("confirmed") is not True:
            return error_envelope("confirmation_required", "confirm", 409, CONFIRMATION_DETAILS)
        return httpx.Response(200, json=ok_envelope({"result": None, "ids": [7]}, "3f2c"))

    tools = make_tools(handler)

    first = tools.odoo_call_action(action="archive_partner", ids=[7])
    second = tools.odoo_call_action(action="archive_partner", ids=[7], confirmed=True)

    assert first["status"] == "confirmation_required"
    assert second == {
        "status": "done",
        "result": None,
        "ids": [7],
        "summary": summarize_result("call_action", {"result": None, "ids": [7]}),
    }
    assert json.loads(seen[1].content)["confirmed"] is True


def test_confirmed_is_sent_only_when_true() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ok_envelope(RESULTS["call_action"]))

    tools = make_tools(handler)

    tools.odoo_call_action(action="post")
    tools.odoo_call_action(action="post", confirmed=False)
    tools.odoo_call_action(action="post", confirmed=True)

    assert [json.loads(request.content) for request in seen] == [
        {"operation": "call_action", "action": "post"},
        {"operation": "call_action", "action": "post"},
        {"operation": "call_action", "action": "post", "confirmed": True},
    ]


# --- errors -----------------------------------------------------------------------


def test_another_odoo_error_becomes_a_tool_error_without_the_key() -> None:
    message = "No permission line grants read on res.partner."

    def handler(_request: httpx.Request) -> httpx.Response:
        return error_envelope("permission_denied", message, 403)

    with pytest.raises(ToolError) as excinfo:
        make_tools(handler).odoo_read(model="res.partner", ids=[1])

    text = str(excinfo.value)
    assert "permission_denied" in text
    assert message in text
    assert "abc123" in text
    assert KEY not in text
    assert isinstance(excinfo.value.__cause__, OdooMcpError)


def test_an_unauthorized_odoo_answer_becomes_a_tool_error_without_the_key() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="<html>Unauthorized</html>")

    with pytest.raises(ToolError) as excinfo:
        make_tools(handler).odoo_capabilities()

    assert "unauthorized" in str(excinfo.value)
    assert KEY not in str(excinfo.value)
