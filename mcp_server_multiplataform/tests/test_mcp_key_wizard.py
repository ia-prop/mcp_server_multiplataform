# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP key wizard: creates the Odoo API key and its policy in one step."""

from datetime import datetime
from unittest.mock import patch

from odoo.addons.base.models import res_users as base_res_users
from odoo.addons.mcp_server_multiplataform.models.mcp_compat import API_KEY_SCOPE_FOR_MCP
from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo import Command

# The raw key of Odoo base: ``API_KEY_SIZE`` random bytes in hexadecimal. Odoo 20.1 (also the
# 20.0 nightly 20.0-20261203) appends ``API_KEY_SUFFIX`` to the token, see
# ``odoo/tools/api_key.py`` of that version; 18 and 19 have no suffix.
KEY_LENGTH = base_res_users.API_KEY_SIZE * 2 + len(getattr(base_res_users, "API_KEY_SUFFIX", ""))


@tagged("at_install")
class TestMcpKeyWizard(McpTestCommon):
    def setUp(self):
        super().setUp()
        self.wizards = self.env["mcp.key.wizard"].with_user(self.user_a)
        self.apikeys = self.env["res.users.apikeys"].sudo()

    def key_count(self):
        return self.apikeys.search_count([("user_id", "=", self.user_a.id)])

    def test_wizard_defaults_to_the_read_scope_and_a_bounded_expiration(self):
        wizard = self.wizards.create({"name": "My MCP key"})
        self.assertEqual(wizard.scope_ids, self.scope_read)
        self.assertGreater(wizard.expiration_date, datetime.now())
        self.assertLessEqual(wizard.expiration_date, self.expiration(30))

    def test_wizard_creates_the_key_and_its_policy(self):
        before = self.key_count()
        scopes = self.scope_read
        wizard = self.wizards.create({"name": "My MCP key", "scope_ids": [Command.set(scopes.ids)]})

        action = wizard.action_create()

        self.assertEqual(self.key_count(), before + 1)
        self.assertEqual(len(wizard.key), KEY_LENGTH)
        policy = wizard.policy_id
        self.assertEqual(policy.user_id, self.user_a)
        self.assertEqual(policy.name, "My MCP key")
        self.assertEqual(policy.scope_ids, scopes)
        self.assertTrue(policy.active)
        policies = self.env["mcp.key.policy"]
        self.assertEqual(policies.find_for_token(wizard.key, self.user_a.id), policy)
        # the key is a valid Odoo bearer credential of its user (checked by base, see L12)
        credentials_scope = API_KEY_SCOPE_FOR_MCP or "rpc"
        uid = self.apikeys._check_credentials(scope=credentials_scope, key=wizard.key)
        self.assertEqual(uid, self.user_a.id)
        # the wizard is reopened to show the key
        self.assertEqual(
            (action["res_model"], action["res_id"], action["target"]),
            ("mcp.key.wizard", wizard.id, "new"),
        )

    def test_wizard_grants_elevated_scopes_to_administrators_only(self):
        values = {"name": "Elevated", "scope_ids": [Command.set(self.scope_billing.ids)]}
        with self.assertRaises(AccessError):
            self.wizards.create(values).action_create()
        wizard = self.env["mcp.key.wizard"].with_user(self.mcp_admin).create(values)
        wizard.action_create()
        self.assertEqual(wizard.policy_id.scope_ids, self.scope_billing)

    def test_wizard_shows_the_same_key_when_called_again(self):
        wizard = self.wizards.create({"name": "My MCP key"})
        wizard.action_create()
        key, policy = wizard.key, wizard.policy_id
        self.assertEqual(self.key_count(), 1)
        wizard.action_create()
        self.assertEqual((wizard.key, wizard.policy_id), (key, policy))
        self.assertEqual(self.key_count(), 1)

    def test_raw_key_is_readable_by_its_creator_only(self):
        wizard = self.wizards.create({"name": "My MCP key"})
        wizard.action_create()
        self.assertEqual(len(wizard.key), KEY_LENGTH)
        # another MCP user and an MCP administrator both list nothing and read nothing
        for other_user in (self.user_b, self.mcp_admin):
            with self.subTest(user=other_user.login):
                others = self.env["mcp.key.wizard"].with_user(other_user)
                self.assertFalse(others.search_read([], ["key", "name"]))
                self.assertFalse(others.search_count([]))
                with self.assertRaises(AccessError):
                    others.browse(wizard.id).read(["key", "name"])
        # the creator opens the wizard again to copy the key
        self.assertEqual(self.wizards.browse(wizard.id).key, wizard.key)

    def test_wizard_binds_the_policy_to_the_key_matching_its_token(self):
        # Two keys with the same name, as a concurrent request would leave: the policy must
        # follow the key whose hash verifies the token, not the newest key with that name.
        apikeys = self.env["res.users.apikeys"]
        generate = type(apikeys)._generate

        def generate_twice(keys, scope, name, expiration_date):
            key = generate(keys, scope, name, expiration_date)
            generate(keys, scope, name, expiration_date)
            return key

        with patch.object(type(apikeys), "_generate", generate_twice):
            wizard = self.wizards.create({"name": "My MCP key"})
            wizard.action_create()

        keys = self.apikeys.search([("user_id", "=", self.user_a.id)]).sorted("id")
        self.assertEqual(len(keys), 2)
        self.assertEqual(wizard.policy_id.apikey_id, keys[0], "the key of the shown token")
        policies = self.env["mcp.key.policy"]
        self.assertEqual(policies.find_for_token(wizard.key, self.user_a.id), wizard.policy_id)

    def test_wizard_requires_at_least_one_scope(self):
        wizard = self.wizards.create({"name": "No scope", "scope_ids": [Command.clear()]})
        with self.assertRaises(UserError):
            wizard.action_create()
        self.assertEqual(self.key_count(), 0)
        self.assertFalse(wizard.key)

    def test_wizard_rejects_users_who_cannot_hold_an_api_key(self):
        portal = self.create_user("mcp_portal", "base.group_portal")
        wizard = self.env["mcp.key.wizard"].create(
            {"name": "Portal", "expiration_date": self.expiration()}
        )
        with self.assertRaises(AccessError):
            wizard.with_user(portal).action_create()
        self.assertEqual(self.apikeys.search_count([("user_id", "=", portal.id)]), 0)
