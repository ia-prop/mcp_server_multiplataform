# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP scopes: the four shipped records and the constraints of their code."""

from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged

SCOPE_DATA = {
    "mcp_scope_read": ("read", "Read"),
    "mcp_scope_write": ("write", "Write"),
    "mcp_scope_billing": ("billing", "Billing"),
    "mcp_scope_admin": ("admin", "Administration"),
}


@tagged("at_install")
class TestMcpScope(McpTestCommon):
    def test_scope_data_exists(self):
        for xmlid, (code, name) in SCOPE_DATA.items():
            with self.subTest(xmlid=xmlid):
                scope = self.env.ref(f"mcp_server_multiplataform.{xmlid}")
                self.assertEqual((scope.code, scope.name), (code, name))
        codes = self.env["mcp.scope"].search([]).mapped("code")
        self.assertEqual(len(codes), len(set(codes)), "scope codes must be unique")

    def test_code_must_start_with_a_letter_and_use_lowercase(self):
        for code in ("Read", "read-only", "1read", "read write", ""):
            with self.subTest(code=code), self.assertRaises(ValidationError):
                self.env["mcp.scope"].create({"name": "Invalid", "code": code})
        scope = self.env["mcp.scope"].create({"name": "Snake case", "code": "snake_case_1"})
        self.assertEqual(scope.code, "snake_case_1")

    def test_code_is_unique(self):
        with self.assertRaises(ValidationError):
            self.env["mcp.scope"].create({"name": "Duplicate", "code": "read"})

    def test_sequence_defaults_to_ten(self):
        self.assertEqual(self.env["mcp.scope"].create({"name": "S", "code": "s"}).sequence, 10)
