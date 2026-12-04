# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP action registry: names, methods, defaults."""

from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged


@tagged("at_install")
class TestMcpAction(McpTestCommon):
    def setUp(self):
        super().setUp()
        self.partner = self.env.ref("base.model_res_partner")

    def create_action(self, **values):
        return self.env["mcp.action"].create(
            {
                "name": "export_partner",
                "model_id": self.partner.id,
                "method": "export_mcp",
                **values,
            }
        )

    def test_action_defaults(self):
        action = self.create_action()
        self.assertEqual(action.model, "res.partner")
        self.assertEqual(action.scope_id, self.scope_write, "actions write by default")
        self.assertEqual(action.source, "manual")
        self.assertTrue(action.active)
        self.assertFalse(action.confirmation_required)
        self.assertFalse(action.destructive)
        self.assertFalse(action.idempotent)

    def test_registry_fields_have_distinct_labels(self):
        # Odoo logs "Two fields (model, model_id) have the same label" on the related fields
        for model_name in ("mcp.action", "mcp.permission"):
            with self.subTest(model=model_name):
                labels = [field.string for field in self.env[model_name]._fields.values()]
                duplicates = {label for label in labels if labels.count(label) > 1}
                self.assertEqual(duplicates, set())

    def test_action_name_must_be_a_lowercase_identifier(self):
        for name in ("Export", "export-all", "1export", "export all", "_export", ""):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                self.create_action(name=name)
        self.assertEqual(self.create_action(name="export_all_1").name, "export_all_1")

    def test_action_name_is_unique(self):
        self.create_action()
        with self.assertRaises(ValidationError):
            self.create_action()

    def test_action_method_must_be_a_public_identifier(self):
        for method in ("Export", "do export", "_private", "1st", ""):
            with self.subTest(method=method), self.assertRaises(ValidationError):
                self.create_action(method=method)
        renamed = self.create_action(name="other", method="action_archive")
        self.assertEqual(renamed.method, "action_archive")
