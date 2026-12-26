# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Tests for per-key ``all_models``, blocked-model guards, and universal sensitive-field filtering."""

import uuid

from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.addons.mcp_server_multiplataform.models.mcp_executor import (
    McpExecutor,
    _is_blocked_model,
)
from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import KEY_NAME, McpTestCommon
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo import Command

PARTNER = "res.partner"


@tagged("post_install", "-at_install")
class TestMcpAllModels(McpTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Partner manager lets this plain MCP user create/write/unlink res.partner even when
        # ``contacts`` or ``sale`` restricts res.partner creation beyond ``base.group_user``.
        cls.partner_user = cls.create_user(
            "mcp_partner_user",
            "mcp_server_multiplataform.group_mcp_user",
            "base.group_partner_manager",
        )

    def setUp(self):
        super().setUp()
        # Isolate from any pre-existing global permission lines in an existing dev database.
        self.env["mcp.permission"].sudo().search([("policy_id", "=", False)]).unlink()
        self.partner_model = self.env.ref("base.model_res_partner")
        self.partner = self.env[PARTNER].create({"name": "AllModels Partner"})
        self.executor = self.env["mcp.executor"]

    def make_policy(self, user, scopes, *, all_models=False, permissions=(), name=None):
        """Create an API key + MCP policy for ``user`` with the given scopes, flag and lines."""
        key_name = name or f"{KEY_NAME}-{uuid.uuid4().hex[:8]}"
        self.generate_key(user, name=key_name)
        apikey = self.apikey_of(user, name=key_name)
        policy = (
            self.env["mcp.key.policy"]
            .sudo()
            .create(
                {
                    "apikey_id": apikey.id,
                    "scope_ids": [Command.set([s.id for s in scopes])],
                    "all_models": all_models,
                }
            )
        )
        for spec in permissions:
            model_name, operation = spec[0], spec[1]
            action = spec[2] if len(spec) > 2 else False
            model_rec = self.env["ir.model"].sudo().search([("model", "=", model_name)], limit=1)
            self.env["mcp.permission"].sudo().create(
                {
                    "model_id": model_rec.id,
                    "operation": operation,
                    "action_id": action.id if action else False,
                    "policy_id": policy.id,
                }
            )
        return policy

    def dispatch(self, policy, payload):
        return self.executor.dispatch(policy, payload, request_id=uuid.uuid4().hex)

    def assertFails(self, policy, payload, code, status):  # noqa: N802
        try:
            self.dispatch(policy, payload)
        except McpError as error:
            self.assertEqual((error.code, error.status), (code, status), error.message)
            return error
        raise AssertionError(f"Expected {code} ({status}) for {payload}, but call succeeded")

    # S1 & S7 — Policy flag, admin-only activation, approval non-reusability, view visibility

    def test_all_models_defaults_to_false_even_for_admin(self):
        self.generate_key(self.mcp_admin, name="admin-default-key")
        apikey = self.apikey_of(self.mcp_admin, name="admin-default-key")
        policy = (
            self.env["mcp.key.policy"]
            .with_user(self.mcp_admin)
            .create({"apikey_id": apikey.id, "scope_ids": [Command.set(self.scope_read.ids)]})
        )
        self.assertFalse(policy.all_models)

        wizard = (
            self.env["mcp.key.wizard"]
            .with_user(self.mcp_admin)
            .create({"name": "Admin wizard key"})
        )
        wizard.action_create()
        self.assertFalse(wizard.policy_id.all_models)

    def test_only_admin_can_activate_all_models_on_create_and_write(self):
        self.generate_key(self.user_a, name="user-flag-key")
        apikey = self.apikey_of(self.user_a, name="user-flag-key")
        policies = self.env["mcp.key.policy"].with_user(self.user_a)

        with self.assertRaises(AccessError), self.env.cr.savepoint():
            policies.create(
                {
                    "apikey_id": apikey.id,
                    "scope_ids": [Command.link(self.scope_read.id)],
                    "all_models": True,
                }
            )

        own = policies.create(
            {"apikey_id": apikey.id, "scope_ids": [Command.link(self.scope_read.id)]}
        )
        self.assertFalse(own.all_models)

        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"all_models": True})
        self.assertFalse(own.all_models)

        # MCP Administrator can activate it.
        own.with_user(self.mcp_admin).write({"all_models": True})
        self.assertTrue(own.all_models)

        # User may still touch unrelated fields and may revoke all_models, never re-enable it.
        own.write({"scope_ids": [Command.unlink(self.scope_read.id)]})
        self.assertTrue(own.all_models)
        own.write({"all_models": False})
        self.assertFalse(own.all_models)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"all_models": True})

        # MCP Administrator can also create a policy with all_models=True directly.
        self.generate_key(self.user_b, name="admin-created-all-models")
        admin_created = (
            self.env["mcp.key.policy"]
            .with_user(self.mcp_admin)
            .create(
                {
                    "apikey_id": self.apikey_of(self.user_b, name="admin-created-all-models").id,
                    "scope_ids": [Command.link(self.scope_read.id)],
                    "all_models": True,
                }
            )
        )
        self.assertTrue(admin_created.all_models)

    def test_all_models_approval_is_not_reusable_on_rebind_or_reactivate(self):
        self.generate_key(self.user_a, name="approved-key")
        self.generate_key(self.user_a, name="other-key")
        approved_key = self.apikey_of(self.user_a, name="approved-key")
        other_key = self.apikey_of(self.user_a, name="other-key")
        policy = (
            self.env["mcp.key.policy"]
            .with_user(self.mcp_admin)
            .create(
                {
                    "apikey_id": approved_key.id,
                    "scope_ids": [Command.set(self.scope_read.ids)],
                    "all_models": True,
                }
            )
        )
        own = policy.with_user(self.user_a)

        # Moving an approved all_models policy to another key must be refused.
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"apikey_id": other_key.id})
        self.assertEqual(policy.apikey_id, approved_key)

        # Reactivating an archived policy must also lose all_models approval.
        policy.with_user(self.mcp_admin).write({"active": False})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            own.write({"active": True})
        self.assertFalse(policy.active)

    def test_all_models_field_visible_only_to_admin_in_form_view(self):
        expected_help = (
            "Todos los modelos que el usuario ya puede ver en Odoo, según los scopes. "
            "Excluye credenciales y configuración."
        )
        self.assertEqual(self.env["mcp.key.policy"]._fields["all_models"].help, expected_help)

        user_view = (
            self.env["mcp.key.policy"].with_user(self.user_a).get_views([(False, "form")])
        )
        self.assertNotIn('name="all_models"', user_view["views"]["form"]["arch"])

        admin_view = (
            self.env["mcp.key.policy"].with_user(self.mcp_admin).get_views([(False, "form")])
        )
        self.assertIn("all_models", admin_view["models"]["mcp.key.policy"]["fields"])
        self.assertIn('name="all_models"', admin_view["views"]["form"]["arch"])
        self.assertIn(expected_help, admin_view["views"]["form"]["arch"])

    # S2 — Permission gating (off vs on, scopes, unlink/action, Odoo ACLs)

    def test_all_models_off_denies_model_without_permission_line(self):
        policy = self.make_policy(
            self.user_a, [self.scope_read, self.scope_write], all_models=False
        )
        for payload in (
            {"operation": "search_read", "model": PARTNER, "fields": ["name"]},
            {"operation": "read", "model": PARTNER, "ids": [self.partner.id], "fields": ["name"]},
            {"operation": "count", "model": PARTNER},
            {"operation": "create", "model": PARTNER, "values": {"name": "Blocked"}},
            {
                "operation": "write",
                "model": PARTNER,
                "ids": [self.partner.id],
                "values": {"name": "Blocked"},
            },
        ):
            with self.subTest(operation=payload["operation"]):
                self.assertFails(policy, payload, "permission_denied", 403)

    def test_all_models_on_with_read_scope_reads_partner_and_blocks_create(self):
        policy = self.make_policy(self.user_a, [self.scope_read], all_models=True)
        res = self.dispatch(
            policy,
            {
                "operation": "search_read",
                "model": PARTNER,
                "domain": [("id", "=", self.partner.id)],
                "fields": ["name"],
            },
        )
        self.assertEqual([r["name"] for r in res["records"]], ["AllModels Partner"])

        read_res = self.dispatch(
            policy,
            {"operation": "read", "model": PARTNER, "ids": [self.partner.id], "fields": ["name"]},
        )
        self.assertEqual(read_res["records"][0]["name"], "AllModels Partner")

        count_res = self.dispatch(
            policy,
            {"operation": "count", "model": PARTNER, "domain": [("id", "=", self.partner.id)]},
        )
        self.assertEqual(count_res["count"], 1)

        self.assertFails(
            policy,
            {"operation": "create", "model": PARTNER, "values": {"name": "No write scope"}},
            "scope_required",
            403,
        )
        self.assertFails(
            policy,
            {
                "operation": "write",
                "model": PARTNER,
                "ids": [self.partner.id],
                "values": {"name": "No write scope"},
            },
            "scope_required",
            403,
        )

    def test_all_models_on_with_read_and_write_creates_and_writes_but_denies_unlink_and_action(
        self,
    ):
        action = (
            self.env["mcp.action"]
            .sudo()
            .create(
                {
                    "name": "all_models_archive_partner",
                    "model_id": self.partner_model.id,
                    "method": "action_archive",
                    "scope_id": self.scope_write.id,
                }
            )
        )
        policy = self.make_policy(
            self.partner_user, [self.scope_read, self.scope_write], all_models=True
        )

        created = self.dispatch(
            policy,
            {
                "operation": "create",
                "model": PARTNER,
                "values": {"name": "Created via all_models"},
                "fields": ["name"],
            },
        )
        new_id = created["id"]
        self.assertEqual(created["record"]["name"], "Created via all_models")

        updated = self.dispatch(
            policy,
            {
                "operation": "write",
                "model": PARTNER,
                "ids": [new_id],
                "values": {"name": "Updated via all_models"},
            },
        )
        self.assertEqual(updated["updated"], [new_id])
        self.assertEqual(self.env[PARTNER].browse(new_id).name, "Updated via all_models")

        # unlink and call_action still require an explicit permission line.
        self.assertFails(
            policy,
            {"operation": "unlink", "model": PARTNER, "ids": [new_id]},
            "permission_denied",
            403,
        )
        self.assertTrue(self.env[PARTNER].browse(new_id).exists())

        self.assertFails(
            policy,
            {"operation": "call_action", "action": action.name, "ids": [new_id]},
            "permission_denied",
            403,
        )

    def test_all_models_still_enforces_odoo_acl_as_access_error(self):
        policy = self.make_policy(
            self.user_a, [self.scope_read, self.scope_write], all_models=True
        )
        # res.country is not blocked, but base.group_user has read-only ACL on it.
        self.assertFalse(_is_blocked_model(self.env["res.country"]))
        self.assertFails(
            policy,
            {"operation": "create", "model": "res.country", "values": {"name": "Nowhere"}},
            "access_error",
            403,
        )
        country = self.env["res.country"].search([], limit=1)
        self.assertFails(
            policy,
            {
                "operation": "write",
                "model": "res.country",
                "ids": [country.id],
                "values": {"name": "Forbidden Rename"},
            },
            "access_error",
            403,
        )

        # Also verify read access_error on a non-blocked model where user_a lacks read ACL.
        unreadable_model = None
        for model_name in self.env:
            model = self.env[model_name]
            if _is_blocked_model(model):
                continue
            if not model.with_user(self.user_a).has_access("read"):
                unreadable_model = model_name
                break
        if unreadable_model:
            self.assertFails(
                policy,
                {"operation": "count", "model": unreadable_model},
                "access_error",
                403,
            )

    # S3 — Blocked models

    def test_all_models_blocks_sensitive_system_and_config_models(self):
        policy = self.make_policy(
            self.user_a, [self.scope_read, self.scope_write], all_models=True
        )
        for model_name in (
            "ir.config_parameter",
            "res.users",
            "res.users.apikeys",
            "res.groups",
            "mcp.key.policy",
            "res.config.settings",
        ):
            with self.subTest(model=model_name):
                self.assertFails(
                    policy,
                    {"operation": "count", "model": model_name},
                    "permission_denied",
                    403,
                )
                self.assertFails(
                    policy,
                    {"operation": "search_read", "model": model_name},
                    "permission_denied",
                    403,
                )

    def test_is_blocked_model_covers_prefixes_suffix_transient_and_abstract(self):
        for name in (
            "ir.config_parameter",
            "mcp.key.policy",
            "base.module.update",
            "auth.totp.device",
            "auth_oauth.provider",
            "res.users",
            "res.users.apikeys",
            "res.groups",
            "res.config.settings",
            "payment.provider",
            "fetchmail.server",
            "iap.account",
            "certificate.key",
            "yapo.config",
            "custom.integration.config",
            "",
            None,
        ):
            with self.subTest(model=name):
                self.assertTrue(_is_blocked_model(name))

        # Real Odoo transient & abstract models (both prefixed and non-prefixed).
        self.assertTrue(_is_blocked_model(self.env["mcp.key.wizard"]))
        self.assertTrue(_is_blocked_model(self.env["mcp.executor"]))
        if "change.password.wizard" in self.env:
            self.assertTrue(_is_blocked_model(self.env["change.password.wizard"]))
        if "image.mixin" in self.env:
            self.assertTrue(_is_blocked_model(self.env["image.mixin"]))

        self.assertFalse(_is_blocked_model(self.env[PARTNER]))
        self.assertFalse(_is_blocked_model(PARTNER))

    # S4 — Universal sensitive-field filtering (both normal permission-line keys and all_models)

    def test_sensitive_fields_never_returned_when_fields_omitted(self):
        # 1) Real model with a sensitive field (mcp.key.wizard.key) via explicit permission line.
        wizard = self.env["mcp.key.wizard"].with_user(self.user_a).create({"name": "Wiz test"})
        wizard.action_create()
        self.assertTrue(wizard.key)
        self.assertTrue(McpExecutor._sensitive("key"))
        wizard_policy = self.make_policy(
            self.user_a,
            [self.scope_read],
            all_models=False,
            permissions=[("mcp.key.wizard", "read")],
        )
        sr = self.dispatch(
            wizard_policy,
            {
                "operation": "search_read",
                "model": "mcp.key.wizard",
                "domain": [("id", "=", wizard.id)],
            },
        )
        self.assertEqual(len(sr["records"]), 1)
        self.assertIn("name", sr["records"][0])
        self.assertNotIn("key", sr["records"][0])
        self.assertFalse(any(McpExecutor._sensitive(k) for k in sr["records"][0]))

        rd = self.dispatch(
            wizard_policy,
            {"operation": "read", "model": "mcp.key.wizard", "ids": [wizard.id]},
        )
        self.assertEqual(len(rd["records"]), 1)
        self.assertNotIn("key", rd["records"][0])
        self.assertFalse(any(McpExecutor._sensitive(k) for k in rd["records"][0]))

        # Requesting the sensitive field explicitly fails with invalid_request.
        self.assertFails(
            wizard_policy,
            {"operation": "read", "model": "mcp.key.wizard", "ids": [wizard.id], "fields": ["key"]},
            "invalid_request",
            400,
        )

        # 2) res.country under both all_models=False and all_models=True never leaks sensitive keys.
        country = self.env["res.country"].search([], limit=1)
        explicit_policy = self.make_policy(
            self.user_a,
            [self.scope_read],
            all_models=False,
            permissions=[("res.country", "read")],
        )
        all_models_policy = self.make_policy(self.user_a, [self.scope_read], all_models=True)
        for label, policy in (("explicit", explicit_policy), ("all_models", all_models_policy)):
            with self.subTest(mode=label):
                sr_c = self.dispatch(
                    policy,
                    {
                        "operation": "search_read",
                        "model": "res.country",
                        "domain": [("id", "=", country.id)],
                    },
                )
                self.assertEqual(len(sr_c["records"]), 1)
                self.assertIn("name", sr_c["records"][0])
                self.assertFalse(any(McpExecutor._sensitive(k) for k in sr_c["records"][0]))

                rd_c = self.dispatch(
                    policy,
                    {"operation": "read", "model": "res.country", "ids": [country.id]},
                )
                self.assertEqual(len(rd_c["records"]), 1)
                self.assertIn("name", rd_c["records"][0])
                self.assertFalse(any(McpExecutor._sensitive(k) for k in rd_c["records"][0]))

        # 3) _safe_fields on res.partner excludes all sensitive fields (e.g. signup_token when installed).
        partner_fields = self.executor._safe_fields(
            self.env[PARTNER].with_user(self.user_a), None, default_all=True
        )
        self.assertIn("name", partner_fields)
        self.assertFalse(any(McpExecutor._sensitive(k) for k in partner_fields))
        if "signup_token" in self.env[PARTNER]._fields:
            self.assertNotIn("signup_token", partner_fields)

    def test_sensitive_fields_rejected_in_fields_domain_order_and_values_for_all_keys(self):
        explicit_policy = self.make_policy(
            self.user_a,
            [self.scope_read, self.scope_write],
            all_models=False,
            permissions=[(PARTNER, "read"), (PARTNER, "create"), (PARTNER, "write")],
        )
        all_models_policy = self.make_policy(
            self.user_a, [self.scope_read, self.scope_write], all_models=True
        )
        child = self.env[PARTNER].create({"name": "Sub", "parent_id": self.partner.id})

        for label, policy in (("explicit", explicit_policy), ("all_models", all_models_policy)):
            with self.subTest(mode=label):
                # fields in search_read, read, create
                for payload in (
                    {"operation": "search_read", "model": PARTNER, "fields": ["api_key"]},
                    {
                        "operation": "read",
                        "model": PARTNER,
                        "ids": [self.partner.id],
                        "fields": ["password"],
                    },
                    {
                        "operation": "create",
                        "model": PARTNER,
                        "values": {"name": "Should Not Persist"},
                        "fields": ["name", "secret_token"],
                    },
                ):
                    self.assertFails(policy, payload, "invalid_request", 400)

                # domain in search_read and count (direct, dotted, any, not any)
                sensitive_domains = (
                    [("api_key", "=", "x")],
                    [("yapo_publication_id.config_id.api_key", "=", "x")],
                    [("child_ids", "any", [("secret_token", "=", "x")])],
                    [("child_ids", "not any", [("yapo_publication_id.config_id.api_key", "=", "x")])],
                )
                for domain in sensitive_domains:
                    for op in ("search_read", "count"):
                        self.assertFails(
                            policy,
                            {"operation": op, "model": PARTNER, "domain": domain},
                            "invalid_request",
                            400,
                        )

                # order in search_read (direct and dotted)
                for order in (
                    "api_key desc",
                    "name asc, yapo_publication_id.config_id.api_key desc",
                ):
                    self.assertFails(
                        policy,
                        {"operation": "search_read", "model": PARTNER, "order": order},
                        "invalid_request",
                        400,
                    )

                # values in create and write (top-level and nested x2many)
                sensitive_values = (
                    {"name": "Bad", "api_key": "x"},
                    {
                        "name": "Bad nested create",
                        "child_ids": [(0, 0, {"name": "Sub", "api_key": "x"})],
                    },
                    {
                        "child_ids": [(1, child.id, {"secret_key": "x"})],
                    },
                    {
                        "name": "Deep nested",
                        "child_ids": [
                            (
                                0,
                                0,
                                {
                                    "name": "L1",
                                    "child_ids": [(0, 0, {"name": "L2", "password": "x"})],
                                },
                            )
                        ],
                    },
                )
                for values in sensitive_values:
                    self.assertFails(
                        policy,
                        {"operation": "create", "model": PARTNER, "values": values},
                        "invalid_request",
                        400,
                    )
                    self.assertFails(
                        policy,
                        {
                            "operation": "write",
                            "model": PARTNER,
                            "ids": [self.partner.id],
                            "values": values,
                        },
                        "invalid_request",
                        400,
                    )

    # S5 — Blocked-model traversal in domain/order and x2many values when all_models=True

    def test_all_models_blocks_domain_and_order_traversing_blocked_models(self):
        policy = self.make_policy(self.user_a, [self.scope_read], all_models=True)

        blocked_domains = (
            [("user_ids.login", "=", "admin")],
            [("user_id.login", "=", "admin")],
            [("child_ids.user_id.login", "=", "admin")],
            [("user_ids", "any", [("login", "=", "admin")])],
            [("user_ids", "not any", [("active", "=", False)])],
            [("child_ids", "any", [("user_ids", "any", [("login", "=", "admin")])])],
        )
        for domain in blocked_domains:
            for op in ("search_read", "count"):
                with self.subTest(op=op, domain=domain):
                    self.assertFails(
                        policy,
                        {"operation": op, "model": PARTNER, "domain": domain},
                        "permission_denied",
                        403,
                    )

        for order in ("user_id.login desc", "name asc, create_uid.login asc"):
            with self.subTest(order=order):
                self.assertFails(
                    policy,
                    {"operation": "search_read", "model": PARTNER, "order": order},
                    "permission_denied",
                    403,
                )

        # Non-traversing FK filter on user_id (with plain order on partner) still works.
        ok_count = self.dispatch(
            policy,
            {"operation": "count", "model": PARTNER, "domain": [("user_id", "=", False)]},
        )
        self.assertGreaterEqual(ok_count["count"], 1)
        ok_sr = self.dispatch(
            policy,
            {
                "operation": "search_read",
                "model": PARTNER,
                "domain": [("user_id", "=", False)],
                "fields": ["name"],
                "order": "name asc",
                "limit": 5,
            },
        )
        self.assertIsInstance(ok_sr["records"], list)

    def test_all_models_blocks_x2many_values_targeting_blocked_models(self):
        policy = self.make_policy(
            self.partner_user, [self.scope_read, self.scope_write], all_models=True
        )
        blocked_payloads = (
            {"name": "Escalation", "user_ids": [(0, 0, {"name": "Evil", "login": "evil"})]},
            {
                "name": "Nested escalation",
                "child_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "Sub",
                            "user_ids": [(0, 0, {"name": "Evil2", "login": "evil2"})],
                        },
                    )
                ],
            },
        )
        for values in blocked_payloads:
            with self.subTest(values=values):
                self.assertFails(
                    policy,
                    {"operation": "create", "model": PARTNER, "values": values},
                    "permission_denied",
                    403,
                )
                self.assertFails(
                    policy,
                    {
                        "operation": "write",
                        "model": PARTNER,
                        "ids": [self.partner.id],
                        "values": values,
                    },
                    "permission_denied",
                    403,
                )

        # Non-blocked x2many (child_ids) and direct many2one FK (user_id) still work.
        created = self.dispatch(
            policy,
            {
                "operation": "create",
                "model": PARTNER,
                "values": {
                    "name": "Valid Parent",
                    "user_id": self.user_a.id,
                    "child_ids": [(0, 0, {"name": "Valid Child"})],
                },
                "fields": ["name", "user_id"],
            },
        )
        self.assertEqual(created["record"]["name"], "Valid Parent")

    # S6 — capabilities exposes all_models

    def test_capabilities_reports_all_models_flag(self):
        policy_off = self.make_policy(self.user_a, [self.scope_read], all_models=False)
        policy_on = self.make_policy(self.user_a, [self.scope_read], all_models=True)
        self.assertIs(self.dispatch(policy_off, {"operation": "capabilities"})["all_models"], False)
        self.assertIs(self.dispatch(policy_on, {"operation": "capabilities"})["all_models"], True)

    # Regression — Existing permission lines still work identically

    def test_existing_permission_lines_continue_working_with_and_without_all_models(self):
        action = (
            self.env["mcp.action"]
            .sudo()
            .create(
                {
                    "name": "explicit_archive_partner",
                    "model_id": self.partner_model.id,
                    "method": "action_archive",
                    "scope_id": self.scope_write.id,
                }
            )
        )
        # all_models=False with explicit lines works for all operations.
        explicit_policy = self.make_policy(
            self.partner_user,
            [self.scope_read, self.scope_write],
            all_models=False,
            permissions=[
                (PARTNER, "read"),
                (PARTNER, "create"),
                (PARTNER, "write"),
                (PARTNER, "unlink"),
                (PARTNER, "action", action),
            ],
        )
        created = self.dispatch(
            explicit_policy,
            {
                "operation": "create",
                "model": PARTNER,
                "values": {"name": "Explicit Partner"},
                "fields": ["name"],
            },
        )
        pid = created["id"]
        self.dispatch(
            explicit_policy,
            {"operation": "write", "model": PARTNER, "ids": [pid], "values": {"name": "Edited"}},
        )
        self.dispatch(
            explicit_policy,
            {"operation": "call_action", "action": action.name, "ids": [pid]},
        )
        self.assertFalse(self.env[PARTNER].with_context(active_test=False).browse(pid).active)
        self.dispatch(
            explicit_policy,
            {"operation": "unlink", "model": PARTNER, "ids": [pid]},
        )
        self.assertFalse(self.env[PARTNER].with_context(active_test=False).browse(pid).exists())

        # all_models=True + explicit unlink line allows unlink on res.partner.
        hybrid_policy = self.make_policy(
            self.partner_user,
            [self.scope_read, self.scope_write],
            all_models=True,
            permissions=[(PARTNER, "unlink")],
        )
        extra = self.env[PARTNER].create({"name": "To Unlink"})
        res = self.dispatch(
            hybrid_policy,
            {"operation": "unlink", "model": PARTNER, "ids": [extra.id]},
        )
        self.assertEqual(res["deleted"], [extra.id])
        self.assertFalse(extra.exists())

    def test_all_models_blocks_implicit_name_search_and_x2many_domain_on_blocked_models(self):
        policy = self.make_policy(self.partner_user, [self.scope_read], all_models=True)
        for domain in (
            [("user_ids", "ilike", "admin")],
            [("user_id", "=ilike", "admin%")],
            [("user_ids", "=", "admin")],
            [("user_id", "=", "admin")],
            [("user_id", "in", ["admin"])],
            [("user_ids", "!=", False)],
            [("user_ids", "in", [self.user_a.id])],
            [("user_id", "child_of", [self.user_a.id])],
        ):
            with self.subTest(domain=domain):
                with self.assertRaises(McpError) as ctx:
                    self.dispatch(
                        policy,
                        {
                            "operation": "search_read",
                            "model": PARTNER,
                            "domain": domain,
                            "fields": ["name"],
                        },
                    )
                self.assertEqual(ctx.exception.code, "permission_denied")
                self.assertEqual(ctx.exception.status, 403)

        # Ordering directly by a relational field targeting a blocked model joins that comodel.
        with self.assertRaises(McpError) as ctx:
            self.dispatch(
                policy,
                {
                    "operation": "search_read",
                    "model": PARTNER,
                    "order": "user_id asc",
                    "fields": ["name"],
                },
            )
        self.assertEqual(ctx.exception.code, "permission_denied")

        # Plain many2one FK ID / False equality still works (no comodel traversal).
        ok_id = self.dispatch(
            policy,
            {
                "operation": "count",
                "model": PARTNER,
                "domain": [("user_id", "=", self.user_a.id)],
            },
        )
        self.assertIsInstance(ok_id["count"], int)
        ok_in = self.dispatch(
            policy,
            {
                "operation": "count",
                "model": PARTNER,
                "domain": [("user_id", "in", [self.user_a.id])],
            },
        )
        self.assertIsInstance(ok_in["count"], int)

