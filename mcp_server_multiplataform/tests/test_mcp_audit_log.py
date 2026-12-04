# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP audit log: written with sudo by the executor, read by administrators only."""

from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import AccessError
from odoo.tests import tagged


@tagged("at_install")
class TestMcpAuditLog(McpTestCommon):
    def log(self, **values):
        defaults = {
            "request_id": "req-1",
            "user_id": self.user_a.id,
            "operation": "read",
            "model": "res.partner",
            "res_id": 42,
            "duration_ms": 12,
        }
        return self.env["mcp.audit.log"]._log(**{**defaults, **values})

    def test_log_creates_one_record(self):
        entry = self.log(
            apikey_id=self.apikey_of(self.user_a).id,
            scope_codes="read,write",
            action_name="export_partner",
            payload={"ids": [1, 2]},
            result_summary="2 records",
        )
        self.assertEqual(entry, self.env["mcp.audit.log"].sudo().search([]))
        self.assertEqual(entry.request_id, "req-1")
        self.assertEqual(entry.user_id, self.user_a)
        self.assertEqual(entry.apikey_id, self.apikey_of(self.user_a))
        self.assertEqual(entry.scope_codes, "read,write")
        self.assertEqual(entry.operation, "read")
        self.assertEqual(entry.model, "res.partner")
        self.assertEqual(entry.res_id, 42)
        self.assertEqual(entry.action_name, "export_partner")
        self.assertEqual(entry.payload, {"ids": [1, 2]})
        self.assertEqual(entry.result_summary, "2 records")
        self.assertTrue(entry.success)
        self.assertEqual(entry.duration_ms, 12)
        self.assertTrue(entry.create_date, "create_date is filled to sort the log")

    def test_log_defaults_to_success(self):
        entry = self.log(success=False, error_code="denied", error_message="Not allowed")
        self.assertFalse(entry.success)
        self.assertEqual(entry.error_code, "denied")
        self.assertEqual(entry.error_message, "Not allowed")

    def test_log_is_written_even_for_a_user_without_access(self):
        # the executor logs with the caller's environment; _log must not depend on its rights
        entry = self.env["mcp.audit.log"].with_user(self.user_a)._log(operation="unlink")
        self.assertEqual(entry.sudo().operation, "unlink")
        with self.assertRaises(AccessError):
            self.env["mcp.audit.log"].with_user(self.user_a).search([])

    def test_only_administrators_read_the_log_and_nobody_edits_it(self):
        entry = self.log()
        visible = self.env["mcp.audit.log"].with_user(self.mcp_admin).search([])
        self.assertEqual(visible, entry)
        self.assertEqual(visible.mapped("operation"), ["read"])
        admin_log = self.env["mcp.audit.log"].with_user(self.mcp_admin)
        with self.assertRaises(AccessError):
            admin_log.create({"operation": "read"})
        with self.assertRaises(AccessError):
            entry.with_user(self.mcp_admin).write({"operation": "write"})
        with self.assertRaises(AccessError):
            entry.with_user(self.mcp_admin).unlink()
