"""Tests for the HTTP client of the Odoo endpoint ``POST /mcp_multiplat/call``."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from odoo_mcp_multiplat.config import Settings
from odoo_mcp_multiplat.odoo_client import OdooMcpClient, OdooMcpError, confirmation_prompt

KEY = "sk-live-0123456789abcdef"
SETTINGS = Settings(odoo_url="https://odoo.example.com", api_key=KEY, timeout=5.0)
CALL_URL = "https://odoo.example.com/mcp_multiplat/call"
HEALTH_URL = "https://odoo.example.com/mcp_multiplat/health"

Handler = Callable[[httpx.Request], httpx.Response]

CONFIRMATION_DETAILS: dict[str, Any] = {
    "action": "archive_partner",
    "description": "Archive the selected partners",
    "model": "res.partner",
    "ids": [7],
    "destructive": False,
    "confirmation_required": True,
}


def ok_envelope(result: Any = None, request_id: str = "abc123") -> dict[str, Any]:
    """Build the success envelope answered by the Odoo module."""
    return {"ok": True, "result": result, "request_id": request_id}


def error_envelope(
    code: str,
    message: str,
    status: int,
    details: dict[str, Any] | None = None,
    request_id: str = "abc123",
) -> httpx.Response:
    """Build the failure envelope answered by the Odoo module."""
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return httpx.Response(status, json={"ok": False, "error": error, "request_id": request_id})


def make_client(handler: Handler) -> OdooMcpClient:
    return OdooMcpClient(SETTINGS, transport=httpx.MockTransport(handler))


def echo_ok(seen: list[httpx.Request]) -> Handler:
    """Answer every request with an empty success envelope, keeping the request."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ok_envelope())

    return handler


# --- call(): the request ---------------------------------------------------------


def test_call_posts_the_operation_and_the_params_with_the_bearer_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ok_envelope({"count": 3}))

    with make_client(handler) as client:
        count = client.call("count", model="res.partner", domain=[["name", "ilike", "azure"]])

    assert count == {"count": 3}
    (request,) = seen
    assert request.method == "POST"
    assert str(request.url) == CALL_URL
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["Accept"] == "application/json"
    assert json.loads(request.content) == {
        "operation": "count",
        "model": "res.partner",
        "domain": [["name", "ilike", "azure"]],
    }


def test_client_applies_the_configured_timeout() -> None:
    seen: list[httpx.Request] = []

    with make_client(echo_ok(seen)) as client:
        client.call("capabilities")

    timeouts = seen[0].extensions["timeout"]
    assert timeouts == {"connect": 5.0, "read": 5.0, "write": 5.0, "pool": 5.0}


def test_call_refuses_a_parameter_named_operation() -> None:
    seen: list[httpx.Request] = []

    with make_client(echo_ok(seen)) as client, pytest.raises(TypeError):
        client.call("read", operation="unlink")

    assert seen == []


# --- call(): the envelope --------------------------------------------------------


def test_call_returns_the_result_of_a_success_envelope() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=ok_envelope([{"id": 7}]))

    with make_client(handler) as client:
        assert client.call("read", model="res.partner", ids=[7]) == [{"id": 7}]


def test_call_returns_none_when_the_result_is_omitted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "request_id": "abc123"})

    with make_client(handler) as client:
        assert client.call("capabilities") is None


def test_error_envelope_raises_odoo_mcp_error_with_every_field() -> None:
    details = {"model": "res.partner"}
    message = "No permission line grants read on res.partner."

    def handler(request: httpx.Request) -> httpx.Response:
        return error_envelope(
            "permission_denied", message, 403, details=details, request_id="abc123"
        )

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("read", model="res.partner", ids=[1])

    error = excinfo.value
    assert (error.code, error.message, error.status, error.details, error.request_id) == (
        "permission_denied",
        message,
        403,
        details,
        "abc123",
    )
    assert str(error) == f"[403 permission_denied] {message} (request abc123)"
    assert error.confirmation_required is False


def test_a_403_envelope_of_the_module_keeps_its_own_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return error_envelope("no_policy", "This API key has no MCP policy", 403)

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("capabilities")

    assert (excinfo.value.code, excinfo.value.status) == ("no_policy", 403)


def test_a_413_envelope_maps_to_its_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return error_envelope(
            "payload_too_large", "The request body exceeds 1048576 bytes.", 413, request_id="abc123"
        )

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("create", model="res.partner", values={"name": "x"})

    error = excinfo.value
    assert (error.code, error.status, error.request_id) == ("payload_too_large", 413, "abc123")


def test_a_413_without_envelope_is_payload_too_large() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(413, text="<html>Request Entity Too Large</html>")

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("create", model="res.partner", values={"name": "x"})

    error = excinfo.value
    assert (error.code, error.status, error.request_id) == ("payload_too_large", 413, None)


# --- confirmation_required (409) -------------------------------------------------


def test_confirmation_required_sets_the_property_and_builds_a_prompt() -> None:
    message = "The action 'archive_partner' requires the confirmation of the user."

    def handler(request: httpx.Request) -> httpx.Response:
        return error_envelope(
            "confirmation_required", message, 409, details=CONFIRMATION_DETAILS, request_id="3f2b"
        )

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("call_action", action="archive_partner", ids=[7])

    error = excinfo.value
    assert (error.code, error.status, error.details, error.request_id) == (
        "confirmation_required",
        409,
        CONFIRMATION_DETAILS,
        "3f2b",
    )
    assert error.confirmation_required is True

    prompt = confirmation_prompt(error)
    assert prompt is not None
    assert prompt.endswith("?")
    for fragment in ("archive_partner", "Archive the selected partners", "res.partner", "7"):
        assert fragment in prompt
    assert "destructive" not in prompt.lower()


def test_confirmation_prompt_warns_when_the_action_is_destructive() -> None:
    details = {**CONFIRMATION_DETAILS, "action": "unlink_partner", "destructive": True}
    details["ids"] = list(range(1, 13))
    error = OdooMcpError(
        "confirmation_required", "requires the confirmation", 409, details, "abc123"
    )

    prompt = confirmation_prompt(error)

    assert prompt is not None
    assert "unlink_partner" in prompt
    assert "destructive" in prompt.lower()
    assert "12 records" in prompt


def test_confirmation_prompt_without_details_still_asks_the_question() -> None:
    prompt = confirmation_prompt(OdooMcpError("confirmation_required", "m", 409))

    assert prompt is not None
    assert prompt.endswith("?")


def test_confirmation_prompt_is_none_for_every_other_error() -> None:
    error = OdooMcpError("permission_denied", "No permission line grants read on res.partner.", 403)

    assert error.confirmation_required is False
    assert confirmation_prompt(error) is None


# --- Odoo's own authentication (the request never reaches the module) ------------

ODOO_ERROR_PAGE = "<html><body><h1>Unauthorized</h1></body></html>"
JSON_RPC_ERROR = {"jsonrpc": "2.0", "id": None, "error": {"code": 100, "message": "denied"}}


@pytest.mark.parametrize(
    ("status", "response"),
    [
        (401, httpx.Response(401, text=ODOO_ERROR_PAGE, headers={"Content-Type": "text/html"})),
        (401, httpx.Response(401, json=JSON_RPC_ERROR)),
        (403, httpx.Response(403, text=ODOO_ERROR_PAGE, headers={"Content-Type": "text/html"})),
    ],
    ids=["401-html", "401-json-rpc", "403-html"],
)
def test_a_refusal_of_odoos_own_authentication_is_unauthorized(
    status: int, response: httpx.Response
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return response

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("capabilities")

    error = excinfo.value
    assert (error.code, error.status, error.request_id) == ("unauthorized", status, None)
    assert str(error) == f"[{status} unauthorized] {error.message}"


# --- protocol errors -------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "response"),
    [
        (200, httpx.Response(200, text="<html>a login page</html>")),
        (200, httpx.Response(200, json={"status": "ok"})),
        (500, httpx.Response(500, text="<html>server error</html>")),
        (200, httpx.Response(200, json=[1, 2, 3])),
        (200, httpx.Response(200, json={"ok": "yes", "result": 1})),
        (200, httpx.Response(200, json={"ok": False, "error": "permission_denied"})),
        (200, httpx.Response(200, json={"ok": False, "error": {"message": "no code"}})),
    ],
    ids=[
        "html",
        "json-without-ok",
        "500-html",
        "json-list",
        "ok-not-bool",
        "error-not-object",
        "error-without-code",
    ],
)
def test_an_answer_without_a_valid_envelope_is_a_protocol_error(
    status: int, response: httpx.Response
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return response

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("capabilities")

    error = excinfo.value
    assert (error.code, error.status, error.request_id) == ("protocol_error", status, None)
    assert "JSON" in error.message


# --- network ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exception", "text"),
    [(httpx.ConnectError, "connection refused"), (httpx.ReadTimeout, "timed out")],
    ids=["connect-error", "read-timeout"],
)
def test_a_transport_failure_is_a_network_error(
    exception: type[httpx.RequestError], text: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exception(text, request=request)

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.call("capabilities")

    error = excinfo.value
    assert (error.code, error.status, error.request_id) == ("network_error", None, None)
    assert text in error.message
    assert str(error) == f"[network_error] {error.message}"


# --- health() --------------------------------------------------------------------


def test_health_gets_the_health_url_and_returns_the_body() -> None:
    seen: list[httpx.Request] = []
    body = {"status": "ok", "module": "mcp_server_multiplataform"}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    with make_client(handler) as client:
        assert client.health() == body

    (request,) = seen
    assert request.method == "GET"
    assert str(request.url) == HEALTH_URL


def test_health_is_sent_without_the_bearer_key() -> None:
    """The health endpoint is public: the key travels only to ``POST /mcp_multiplat/call``."""
    seen: list[httpx.Request] = []

    with make_client(echo_ok(seen)) as client:
        client.health()

    (request,) = seen
    assert "Authorization" not in request.headers  # case-insensitive in httpx
    assert KEY not in str(request.headers)
    assert request.headers["Accept"] == "application/json"
    assert request.headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("status", [401, 404, 500, 503])
def test_health_with_a_non_200_status_is_a_health_error(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="nope")

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.health()

    assert (excinfo.value.code, excinfo.value.status) == ("health_error", status)


def test_health_with_a_non_json_body_is_a_health_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>a proxy page</html>")

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.health()

    assert (excinfo.value.code, excinfo.value.status) == ("health_error", 200)


def test_a_transport_failure_of_health_is_a_network_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with make_client(handler) as client, pytest.raises(OdooMcpError) as excinfo:
        client.health()

    assert excinfo.value.code == "network_error"


# --- lifecycle -------------------------------------------------------------------


def test_the_context_manager_closes_the_client() -> None:
    with make_client(echo_ok([])) as client:
        assert client.call("capabilities") is None

    with pytest.raises(
        RuntimeError
    ):  # httpx: "Cannot send a request, as the client has been closed."
        client.call("capabilities")


def test_close_is_idempotent() -> None:
    client = make_client(echo_ok([]))

    client.close()
    client.close()
