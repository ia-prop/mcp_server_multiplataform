# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP permissions: model x operation lines, their uniqueness and ``allows()``."""

from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo import Command


@tagged("at_install")
class TestMcpPermission(McpTestCommon):
    def setUp(self):
        super().setUp()
        self.key = self.generate_key(self.user_a)
        self.policy = (
            self.env["mcp.key.policy"]
            .sudo()
            .create(
                {
                    "apikey_id": self.apikey_of(self.user_a).id,
                    "scope_ids": [Command.set(self.scope_read.ids)],
                }
            )
        )
        self.partner = self.env.ref("base.model_res_partner")
        self.company = self.env.ref("base.model_res_company")
        self.export = self.env["mcp.action"].create(
            {"name": "export_partner", "model_id": self.partner.id, "method": "export_mcp"}
        )
        self.other_action = self.env["mcp.action"].create(
            {"name": "archive_company", "model_id": self.company.id, "method": "action_archive"}
        )

    def create_line(self, operation, model=None, action=None, policy=None, **values):
        return self.env["mcp.permission"].create(
            {
                "model_id": (model or self.partner).id,
                "operation": operation,
                "action_id": action.id if action else False,
                "policy_id": policy.id if policy else False,
                **values,
            }
        )

    def test_line_is_unique_per_model_operation_action_and_policy(self):
        self.create_line("read")
        with self.assertRaises(ValidationError):
            self.create_line("read")
        # the same operation for one key is another line
        own = self.create_line("read", policy=self.policy)
        with self.assertRaises(ValidationError):
            self.create_line("read", policy=self.policy)
        # two different actions on the same model are distinct lines
        self.create_line("action", action=self.export)
        self.create_line("action", action=self.other_action, model=self.company)
        with self.assertRaises(ValidationError):
            self.create_line("action", action=self.export)
        with self.assertRaises(ValidationError):
            self.create_line("action", action=self.export, policy=self.policy)
            self.create_line("action", action=self.export, policy=self.policy)
        self.assertEqual(len(own), 1)

    def test_model_is_stored_from_ir_model(self):
        line = self.create_line("read", model=self.company)
        self.assertEqual(line.model, "res.company")
        self.assertEqual(line.model_id.model, "res.company")
        self.assertTrue(line.active)

    def test_action_line_matches_the_model_of_its_action(self):
        with self.assertRaises(ValidationError):
            self.create_line("action", action=self.other_action)
        with self.assertRaises(ValidationError):
            self.create_line("write", action=self.export)

    def test_allows(self):
        permissions = self.env["mcp.permission"]
        read = self.create_line("read")
        lines = read | self.create_line("action", action=self.export, policy=self.policy)
        self.assertTrue(lines.allows("res.partner", "read"))
        self.assertFalse(lines.allows("res.partner", "write"))
        self.assertFalse(lines.allows("res.company", "read"))
        # the action name is irrelevant for the CRUD operations
        self.assertTrue(lines.allows("res.partner", "read", "export_partner"))
        # and the key is the action name for the "action" operation
        self.assertTrue(lines.allows("res.partner", "action", "export_partner"))
        self.assertFalse(lines.allows("res.partner", "action", "archive_company"))
        self.assertFalse(lines.allows("res.partner", "action"))
        # nothing is allowed without a line, or through an archived line
        self.assertFalse(permissions.browse().allows("res.partner", "read"))
        read.active = False
        self.assertFalse(lines.allows("res.partner", "read"))

    def test_action_line_without_action_allows_every_action(self):
        wildcard = self.create_line("action")
        self.assertTrue(wildcard.allows("res.partner", "action", "export_partner"))
        self.assertTrue(wildcard.allows("res.partner", "action", "anything_else"))
        self.assertFalse(wildcard.allows("res.company", "action", "export_partner"))
