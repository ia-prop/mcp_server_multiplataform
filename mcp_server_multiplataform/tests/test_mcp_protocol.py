# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP protocol: the ``/mcp`` route (JSON-RPC 2.0 over Streamable HTTP)."""

import json
from unittest.mock import patch

from odoo.addons.mcp_server_multiplataform.models.mcp_executor import (
    CONFIRMED_OPERATIONS,
    OPERATION_SCOPES,
    PARAMETER_TYPES,
)
from odoo.addons.mcp_server_multiplataform.models.mcp_tool_schemas import TOOL_SCHEMAS
from odoo.addons.mcp_server_multiplataform.tests.mcp_http_test_common import (
    JSON_HEADERS,
    McpHttpTestCommon,
)
from odoo.tests import tagged

MCP_URL = "/mcp"
PARTNER = "res.partner"
MISSING_ID = 999_999_999


@tagged("post_install", "-at_install")
class TestMcpProtocol(McpHttpTestCommon):
    def setUp(self):
        super().setUp()
        self.mcp_key_policy(self.user_http, [self.scope_read], [(PARTNER, "read")])

    def send(self, data, key=None, headers=None):
        """POST the raw ``data`` to ``/mcp`` and return the response."""
        token = self.key_http if key is None else key
        response = self.url_open(
            MCP_URL,
            data=data,
            headers={**JSON_HEADERS, "Authorization": f"Bearer {token}", **(headers or {})},
        )
        self.env.invalidate_all()
        return response

    def rpc(self, method, params=None, **kwargs):
        """Send one JSON-RPC request and return its decoded body."""
        message = {"jsonrpc": "2.0", "id": 7, "method": method}
        if params is not None:
            message["params"] = params
        response = self.send(json.dumps(message), **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["jsonrpc"], body["id"]), ("2.0", 7))
        return body

    def tool(self, name, **arguments):
        """Call a tool and return ``(isError, decoded text)``."""
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})["result"]
        self.assertEqual([item["type"] for item in result["content"]], ["text"])
        return result["isError"], json.loads(result["content"][0]["text"])

    def tool_names(self):
        return {tool["name"] for tool in self.rpc("tools/list")["result"]["tools"]}

    def audit_entries(self, domain):
        return self.env["mcp.audit.log"].sudo().search(domain)

    # Schemas

    def test_every_operation_has_a_schema(self):
        self.assertEqual(set(TOOL_SCHEMAS), set(OPERATION_SCOPES))

    def test_schemas_only_use_known_parameters(self):
        known = {name for name, _check, _expected in PARAMETER_TYPES}
        for operation, tool in TOOL_SCHEMAS.items():
            schema = tool["inputSchema"]
            self.assertLessEqual(set(schema["required"]), set(schema["properties"]), operation)
            self.assertLessEqual(set(schema["properties"]), known, operation)

    # Transport

    def test_missing_origin_is_allowed(self):
        self.assertEqual(self.rpc("ping")["result"], {})

    def test_same_origin_is_allowed(self):
        self.assertEqual(self.rpc("ping", headers={"Origin": self.base_url()})["result"], {})

    def test_foreign_origin_is_forbidden(self):
        host = self.base_url().split("//")[1]
        for origin in ("https://evil.example", f"https://evil.example/{host}", "null", "http://["):
            response = self.send("{}", headers={"Origin": origin})
            self.assertEqual(response.status_code, 403, origin)

    def test_invalid_key_is_unauthorized(self):
        self.assertEqual(self.send("{}", key="not-a-key").status_code, 401)

    def test_get_is_not_allowed(self):
        response = self.url_open(MCP_URL, headers={"Authorization": f"Bearer {self.key_http}"})
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "POST")

    def test_too_large_body_is_rejected_and_audited(self):
        response = self.send("x" * (2 * 1024 * 1024))
        self.assertEqual(response.status_code, 413)
        self.assertIn("error", response.json())
        entries = self.audit_entries(
            [("user_id", "=", self.user_http.id), ("error_code", "=", "payload_too_large")]
        )
        self.assertEqual(len(entries), 1)

    def test_invalid_messages(self):
        for data in ("not json", "[1, 2]"):
            response = self.send(data)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["error"]["code"], -32600)
        self.assertEqual(self.rpc("ping", params=[1])["error"]["code"], -32602)
        self.assertEqual(self.rpc("unknown/method")["error"]["code"], -32601)
        params = {"name": "count", "arguments": [1]}
        self.assertEqual(self.rpc("tools/call", params)["error"]["code"], -32602)

    # Protocol

    def test_initialize_negotiates_the_version(self):
        for requested, expected in (
            ("2025-03-26", "2025-03-26"),
            ("2025-06-18", "2025-06-18"),
            ("1999-01-01", "2025-06-18"),
        ):
            result = self.rpc("initialize", {"protocolVersion": requested})["result"]
            self.assertEqual(result["protocolVersion"], expected)
            self.assertIn("tools", result["capabilities"])

    def test_notification_has_no_body(self):
        response = self.send(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual((response.status_code, response.text), (202, ""))

    def test_tools_list_is_filtered_by_scope(self):
        names = self.tool_names()
        self.assertLessEqual({"capabilities", "search_read", "invoice_status"}, names)
        self.assertFalse({"create", "invoice_post", "description_draft"} & names)
        self.mcp_key_policy(
            self.user_http,
            [self.scope_read, self.scope_write, self.scope_billing, self.scope_admin],
        )
        self.assertEqual(self.tool_names(), set(OPERATION_SCOPES))

    def test_key_without_policy_is_rejected_and_audited(self):
        key = self.generate_key(self.user_b)
        message = {"jsonrpc": "2.0", "id": 7, "method": "tools/list"}
        response = self.send(json.dumps(message), key=key)
        self.assertEqual(response.status_code, 403)
        entries = self.audit_entries(
            [("user_id", "=", self.user_b.id), ("error_code", "=", "no_policy")]
        )
        self.assertEqual(len(entries), 1)

    # Tools

    def test_search_read_with_a_datetime(self):
        partner = self.partners[0]
        is_error, result = self.tool(
            "search_read",
            model=PARTNER,
            domain=[["id", "=", partner.id]],
            fields=["name", "create_date"],
        )
        self.assertFalse(is_error, result)
        self.assertEqual(result["records"][0]["name"], partner.name)
        self.assertEqual(result["records"][0]["create_date"], str(partner.create_date))

    def test_operations_carry_the_mcp_context(self):
        contexts = []

        def search_count(records, *_args, **_kwargs):
            contexts.append(dict(records.env.context))
            return 0

        with patch.object(type(self.env[PARTNER]), "search_count", search_count):
            is_error, result = self.tool("count", model=PARTNER)
        self.assertFalse(is_error, result)
        self.assertIs(contexts[0].get("mcp_request"), True)

    def test_arguments_cannot_replace_the_operation(self):
        is_error, result = self.tool("count", model=PARTNER, operation="unlink")
        self.assertTrue(is_error)
        self.assertEqual(result["code"], "invalid_request")
        entry = self.audit_entries([("request_id", "=", result["request_id"])])
        self.assertEqual(len(entry), 1)

    def test_tool_errors_are_audited_once(self):
        for name, arguments, code in (
            ("no_such_tool", {}, "invalid_request"),
            ("create", {"model": PARTNER, "values": {"name": "x"}}, "scope_required"),
            ("count", {"model": "res.users"}, "permission_denied"),
        ):
            is_error, result = self.tool(name, **arguments)
            self.assertTrue(is_error, name)
            self.assertEqual(result["code"], code)
            entry = self.audit_entries([("request_id", "=", result["request_id"])])
            self.assertEqual(len(entry), 1, name)

    def test_sensitive_operations_require_confirmation(self):
        self.mcp_key_policy(self.user_http, [self.scope_billing])
        self.assertEqual(len(CONFIRMED_OPERATIONS), 6)
        for operation in sorted(CONFIRMED_OPERATIONS):
            for extra in ({}, {"confirmed": False}):
                is_error, result = self.tool(operation, invoice_id=MISSING_ID, **extra)
                self.assertTrue(is_error, operation)
                self.assertEqual(result["code"], "confirmation_required", operation)
                self.assertEqual(result["details"]["operation"], operation)
            # Confirmed, it goes on and fails because the invoice does not exist.
            _is_error, result = self.tool(operation, invoice_id=MISSING_ID, confirmed=True)
            self.assertIn(result["code"], ("not_found", "module_not_installed"), operation)

    def test_only_invoice_post_accepts_a_dry_run_unconfirmed(self):
        self.mcp_key_policy(self.user_http, [self.scope_billing])
        for operation in sorted(CONFIRMED_OPERATIONS):
            _is_error, result = self.tool(operation, invoice_id=MISSING_ID, dry_run=True)
            if operation == "invoice_post":
                self.assertNotEqual(result["code"], "confirmation_required")
            else:
                self.assertEqual(result["code"], "confirmation_required", operation)
