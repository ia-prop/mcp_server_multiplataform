# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Security layer: groups, access rights, record rules and the backend views."""

from odoo.addons.mcp_server_multiplataform.models.mcp_security import ACCESS_RULES, RECORD_RULES
from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo import Command

MODULE = "mcp_server_multiplataform"


@tagged("at_install")
class TestMcpSecurity(McpTestCommon):
    def setUp(self):
        super().setUp()
        self.partner = self.env.ref("base.model_res_partner")
        self.key_a = self.generate_key(self.user_a)
        self.policy_a = self.create_policy(self.user_a)
        self.key_b = self.generate_key(self.user_b)
        self.policy_b = self.create_policy(self.user_b)
        self.plain_user = self.create_user("plain_user", "base.group_user")

    def create_policy(self, user):
        return (
            self.env["mcp.key.policy"]
            .sudo()
            .create(
                {
                    "apikey_id": self.apikey_of(user).id,
                    "scope_ids": [Command.set(self.scope_read.ids)],
                }
            )
        )

    def test_groups_imply_the_odoo_groups(self):
        self.assertTrue(self.user_a.has_group("base.group_user"))
        self.assertFalse(self.user_a.has_group("base.group_erp_manager"))
        self.assertTrue(self.mcp_admin.has_group(f"{MODULE}.group_mcp_user"))
        self.assertTrue(self.mcp_admin.has_group("base.group_erp_manager"))
        self.assertFalse(self.mcp_admin.has_group("base.group_system"))
        self.assertFalse(self.plain_user.has_group(f"{MODULE}.group_mcp_user"))

    def test_user_reads_only_their_own_policies(self):
        policies = self.env["mcp.key.policy"].with_user(self.user_a)
        self.assertEqual(policies.search([]), self.policy_a)
        self.assertFalse(policies.search([("id", "=", self.policy_b.id)]))
        other = self.policy_b.with_user(self.user_a)
        other.invalidate_recordset()
        with self.assertRaises(AccessError):
            other.mapped("name")

    def test_admin_reads_every_policy(self):
        visible = self.env["mcp.key.policy"].with_user(self.mcp_admin).search([])
        self.assertEqual(visible, self.policy_a | self.policy_b)
        for policy in visible:
            policy.read(["name", "user_id", "scope_ids", "permission_ids", "active"])

    def test_user_creates_a_policy_for_their_own_key_only(self):
        self.generate_key(self.user_a, name="second key")
        policies = self.env["mcp.key.policy"].with_user(self.user_a)
        own = policies.create({"apikey_id": self.apikey_of(self.user_a, "second key").id})
        self.assertEqual(own.user_id, self.user_a)
        self.assertIn(own, policies.search([]))
        with self.assertRaises(AccessError):
            policies.create({"apikey_id": self.apikey_of(self.user_b).id})

    def test_only_an_administrator_grants_elevated_scopes(self):
        self.generate_key(self.user_a, name="second key")
        apikey = self.apikey_of(self.user_a, "second key")
        policies = self.env["mcp.key.policy"].with_user(self.user_a)
        for scope in (self.scope_write, self.scope_billing, self.scope_admin):
            with self.subTest(scope=scope.code), self.assertRaises(AccessError):
                with self.env.cr.savepoint():
                    policies.create(
                        {"apikey_id": apikey.id, "scope_ids": [Command.link(scope.id)]}
                    )
        own = policies.create(
            {"apikey_id": apikey.id, "scope_ids": [Command.link(self.scope_read.id)]}
        )
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"scope_ids": [Command.link(self.scope_write.id)]})
        own.with_user(self.mcp_admin).write({"scope_ids": [Command.link(self.scope_write.id)]})
        self.assertEqual(own.scope_ids, self.scope_read | self.scope_write)
        # the user keeps an approved scope and may give it up, never take it back
        own.write({"scope_ids": [Command.unlink(self.scope_read.id)]})
        own.write({"scope_ids": [Command.clear()]})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"scope_ids": [Command.link(self.scope_write.id)]})

    def test_an_approval_is_not_reusable(self):
        self.generate_key(self.user_a, name="second key")
        apikey = self.apikey_of(self.user_a, "second key")
        policy = self.env["mcp.key.policy"].create(
            {
                "apikey_id": self.apikey_of(self.user_a, "second key").id,
                "scope_ids": [Command.set(self.scope_billing.ids)],
            }
        )
        self.generate_key(self.user_a, name="third key")
        own = policy.with_user(self.user_a)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"apikey_id": self.apikey_of(self.user_a, "third key").id})
        self.assertEqual(policy.apikey_id, apikey)
        policy.with_user(self.mcp_admin).active = False
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"active": True})

    def test_user_without_the_mcp_group_has_no_access(self):
        self.assertTrue(self.plain_user._is_internal())
        with self.assertRaises(AccessError):
            self.env["mcp.key.policy"].with_user(self.plain_user).search([])
        with self.assertRaises(AccessError):
            self.env["mcp.key.wizard"].with_user(self.plain_user).create({"name": "Nope"})

    def test_user_sees_global_and_own_permission_lines_only(self):
        permissions = self.env["mcp.permission"]
        common = {"model_id": self.partner.id}
        global_line = permissions.create({**common, "operation": "read"})
        own_line = permissions.create(
            {**common, "operation": "write", "policy_id": self.policy_a.id}
        )
        permissions.create({**common, "operation": "create", "policy_id": self.policy_b.id})
        own_permissions = permissions.with_user(self.user_a)
        self.assertEqual(own_permissions.search([]), global_line | own_line)
        self.assertEqual(self.policy_a.with_user(self.user_a).permission_ids, own_line)
        # permission lines are managed by administrators only
        with self.assertRaises(AccessError):
            own_permissions.create({**common, "operation": "unlink"})

    def test_admin_manages_permissions_actions_and_scopes(self):
        line = (
            self.env["mcp.permission"]
            .with_user(self.mcp_admin)
            .create(
                {"model_id": self.partner.id, "operation": "unlink", "policy_id": self.policy_b.id}
            )
        )
        self.assertEqual(line.model, "res.partner")
        action = (
            self.env["mcp.action"]
            .with_user(self.mcp_admin)
            .create({"name": "admin_action", "model_id": self.partner.id, "method": "run"})
        )
        action.confirmation_required = True
        self.env["mcp.scope"].with_user(self.mcp_admin).create({"name": "Custom", "code": "custom"})
        with self.assertRaises(AccessError):
            action.with_user(self.user_a).write({"confirmation_required": False})
        with self.assertRaises(AccessError):
            self.env["mcp.scope"].with_user(self.user_a).create({"name": "Nope", "code": "nope"})

    def test_views_work_for_users_and_administrators(self):
        permissions = self.env["mcp.permission"]
        permissions.create({"model_id": self.partner.id, "operation": "read"})
        permissions.create(
            {"model_id": self.partner.id, "operation": "write", "policy_id": self.policy_a.id}
        )
        self.env["mcp.action"].create(
            {"name": "export_partner", "model_id": self.partner.id, "method": "export_mcp"}
        )
        # an entry pointing to a key the administrator cannot read must still be readable
        self.env["mcp.audit.log"]._log(
            operation="read",
            user_id=self.user_a.id,
            apikey_id=self.apikey_of(self.user_a).id,
            model="res.partner",
        )
        for user in (self.user_a, self.mcp_admin):
            self.assert_views_work("mcp.key.policy", user)
            self.assert_views_work("mcp.permission", user)
            self.assert_views_work("mcp.action", user)
        self.assert_views_work("mcp.audit.log", self.mcp_admin)
        self.assert_views_work("mcp.key.wizard", self.user_a, ("form",))

    def assert_views_work(self, model, user, view_types=("list", "form", "search")):
        """Every field of the model's views can be loaded and read by ``user``."""
        records = self.env[model].with_user(user)
        # get_views() answers {"models": {...}, "views": {...}}: the fields of the model are
        # described under "models".
        result = records.get_views([(False, view_type) for view_type in view_types])
        field_names = sorted(result["models"][model]["fields"])
        records.search([])[:5].read(field_names)

    def test_admin_menus_are_restricted(self):
        # Odoo 19 renamed the ``groups_id`` field of ir.ui.menu to ``group_ids``.
        groups_field = "group_ids" if "group_ids" in self.env["ir.ui.menu"]._fields else "groups_id"
        for xmlid in ("menu_mcp_permissions", "menu_mcp_actions", "menu_mcp_audit"):
            menu = self.env.ref(f"{MODULE}.{xmlid}")
            self.assertIn(self.group_mcp_admin, menu[groups_field])
        self.assertFalse(self.env.ref(f"{MODULE}.menu_mcp_key_policies")[groups_field])

    def test_security_records_exist_on_every_version(self):
        # Odoo 20 replaced ir.model.access and ir.rule with ir.access, where a record rule is the
        # domain of the access of its model and group; res.groups._mcp_load_security loads every
        # entry with the security model of the running version.
        on_access = "ir.access" in self.env
        for entry in ACCESS_RULES:
            xmlid = entry["xmlid"]
            access = self.env.ref(f"{MODULE}.{xmlid}")
            self.assertEqual(access._name, "ir.access" if on_access else "ir.model.access", xmlid)
            self.assertEqual(
                access.model_id.model, self.env.ref(f"{MODULE}.{entry['model']}").model
            )
            self.assertEqual(access.group_id, self.group_of(entry), xmlid)
            if on_access:
                granted = (access.for_read, access.for_write, access.for_create, access.for_unlink)
            else:
                granted = (
                    access.perm_read,
                    access.perm_write,
                    access.perm_create,
                    access.perm_unlink,
                )
            self.assertEqual(
                granted, (entry["read"], entry["write"], entry["create"], entry["unlink"]), xmlid
            )
        for entry in RECORD_RULES:
            xmlid = entry["xmlid"]
            rule = self.env.ref(f"{MODULE}.{xmlid}")
            self.assertEqual(rule._name, "ir.access" if on_access else "ir.rule", xmlid)
            self.assertEqual(rule.model_id.model, self.env.ref(f"{MODULE}.{entry['model']}").model)
            self.assertEqual(
                rule.group_id if on_access else rule.groups, self.group_of(entry), xmlid
            )
            self.assertEqual(
                rule.domain if on_access else rule.domain_force, entry["domain"], xmlid
            )
            if on_access:
                # one row per model and group: the rule is the access of its group
                access = next(
                    candidate
                    for candidate in ACCESS_RULES
                    if (candidate["model"], candidate["group"]) == (entry["model"], entry["group"])
                )
                self.assertEqual(rule, self.env.ref(f"{MODULE}.{access['xmlid']}"), xmlid)

    def group_of(self, entry):
        """The ``res.groups`` record of a security entry (none for a global rule)."""
        return (
            self.env.ref(f"{MODULE}.{entry['group']}") if entry["group"] else self.env["res.groups"]
        )
