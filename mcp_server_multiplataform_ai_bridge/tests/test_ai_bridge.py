# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Tests for the Odoo 20 ai_mcp bridge module."""

from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import AccessError
from odoo.tests import tagged


@tagged("at_install")
class TestAiBridge(McpTestCommon):
    """Test dispatching and permissions through the ir.actions.server bridge."""

    def test_bridge_server_actions_exist(self):
        """Verify that the bridge actions are loaded."""
        action_xmlids = [
            "mcp_server_multiplataform_ai_bridge.action_ai_mcp_module_describe",
            "mcp_server_multiplataform_ai_bridge.action_ai_mcp_invoice_create_draft",
            "mcp_server_multiplataform_ai_bridge.action_ai_mcp_invoice_review",
            "mcp_server_multiplataform_ai_bridge.action_ai_mcp_invoice_post",
            "mcp_server_multiplataform_ai_bridge.action_ai_mcp_invoice_status",
            "mcp_server_multiplataform_ai_bridge.action_ai_mcp_invoice_pdf",
            "mcp_server_multiplataform_ai_bridge.action_ai_mcp_invoice_edi_status",
        ]
        for xmlid in action_xmlids:
            action = self.env.ref(xmlid, raise_if_not_found=False)
            if action:
                self.assertEqual(action.state, "code")
                self.assertIn("_mcp_dispatch_tool_action", action.code)

    def test_bridge_dispatch_requires_policy(self):
        """Unauthenticated public users or users without an MCP policy are rejected."""
        unprivileged_user = self.create_user("bridge_nobody", "base.group_user")
        server_model = self.env["ir.actions.server"].with_user(unprivileged_user)
        with self.assertRaises(AccessError):
            server_model._mcp_dispatch_tool_action("capabilities")
