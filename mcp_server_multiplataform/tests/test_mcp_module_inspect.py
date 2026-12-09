# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Automatic module description from the registry: models, fields, states, buttons, reports, groups."""

from types import SimpleNamespace

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo import release


# The module is still "to install" during at_install tests and ``ir.model.modules`` only lists
# installed modules, so the own module is inspected once everything is installed.
@tagged("post_install", "-at_install")
class TestMcpModuleInspect(TransactionCase):
    def module(self, name):
        return self.env["ir.module.module"].search([("name", "=", name)])

    def test_inspect_describes_the_own_module(self):
        result = self.module("mcp_server_multiplataform").mcp_inspect()

        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["module"], "mcp_server_multiplataform")
        self.assertEqual(result["summary"], "MCP Server Multiplataform")
        self.assertEqual(result["min_odoo_version"], f"{release.version_info[0]}.0")
        self.assertEqual(result["tags"], ["mcp_server_multiplataform"])
        objects = {obj["model"]: obj for obj in result["business_objects"]}
        wizard = objects["mcp.key.wizard"]
        self.assertEqual(wizard["purpose"], "MCP Key Wizard")
        self.assertIn("name", wizard["identifiers"])
        self.assertLessEqual(len(wizard["key_fields"]), 12)
        self.assertIn("expiration_date", {field["name"] for field in wizard["key_fields"]})
        self.assertTrue(
            all("type" in field and "purpose" in field for field in wizard["key_fields"])
        )
        actions = {(action["model"], action["name"]): action for action in result["actions"]}
        button = actions[("mcp.key.wizard", "action_create")]
        self.assertEqual(button["method"], "action_create")
        self.assertEqual(button["title"], "Generate Key")
        self.assertFalse(button["confirmation_required"])
        # buttons of views owned by other modules (base extends ir.module.module too)
        # are not attributed to this module
        self.assertFalse([a for a in result["actions"] if a["model"] == "ir.module.module"])
        permissions = {group["name"]: group["xml_id"] for group in result["permissions"]}
        self.assertEqual(
            permissions,
            {
                "MCP User": "mcp_server_multiplataform.group_mcp_user",
                "MCP Administrator": "mcp_server_multiplataform.group_mcp_admin",
            },
        )
        for key in ("reports", "workflows", "integrations", "examples", "depends"):
            self.assertEqual(result[key], [], key)
        self.assertTrue(result["description"])

    def test_inspect_describes_base_states_and_buttons(self):
        result = self.module("base").mcp_inspect()

        objects = {obj["model"]: obj for obj in result["business_objects"]}
        module = objects["ir.module.module"]
        states = {state["name"]: state["label"] for state in module["states"]}
        self.assertIn("installed", states)
        self.assertIn("uninstalled", states)
        self.assertTrue(states["installed"])
        names = {field["name"] for field in module["key_fields"]}
        self.assertLessEqual(len(names), 12)
        self.assertNotIn("key", names)  # a field of our module, not of base
        actions = {(action["model"], action["name"]): action for action in result["actions"]}
        self.assertIn(("ir.module.module", "button_immediate_install"), actions)
        # present on the module form of Odoo 18, 19 and 20
        self.assertIn(("ir.module.module", "button_immediate_upgrade"), actions)
        # 18 only: its title holds a destructive verb, so the AI must confirm before calling it
        uninstall_cancel = actions.get(("ir.module.module", "button_uninstall_cancel"))
        if uninstall_cancel is not None:
            self.assertTrue(uninstall_cancel["confirmation_required"])
        for action in result["actions"]:
            self.assertTrue(action["description"])

    def test_inspect_requires_an_installed_module(self):
        module = self.env["ir.module.module"].create(
            {"name": "zz_fake_uninstalled", "state": "uninstalled"}
        )
        self.assertEqual(module.state, "uninstalled")

        with self.assertRaises(UserError):
            module.mcp_inspect()
        # automatic discovery is model-level and does not check the state
        result = self.env["ir.module.module"]._mcp_auto_description("zz_fake_uninstalled")
        self.assertEqual(result["module"], "zz_fake_uninstalled")
        self.assertEqual(result["business_objects"], [])

    def test_malformed_form_view_is_skipped(self):
        # a malformed arch is rejected by the parser and only logged, never raised
        # (the database repairs an arch written through the ORM, so use a stand-in view)
        broken = SimpleNamespace(arch_db="<form><button", name="broken wizard form", id=0)
        self.assertIsNone(self.env["ir.module.module"]._mcp_view_root(broken))

        result = self.module("mcp_server_multiplataform").mcp_inspect()

        actions = {(action["model"], action["name"]): action for action in result["actions"]}
        self.assertIn(("mcp.key.wizard", "action_create"), actions)
        # deduplicated by (model, name) across the two wizard forms
        self.assertEqual(sum(a["name"] == "action_create" for a in result["actions"]), 1)
        self.assertEqual(
            len(result["business_objects"]), len({o["model"] for o in result["business_objects"]})
        )
