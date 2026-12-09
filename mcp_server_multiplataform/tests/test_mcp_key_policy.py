# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP key policies: link to the Odoo API key, token lookup and effective permissions."""

from datetime import datetime, timedelta

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import API_KEY_SCOPE_FOR_MCP
from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import KEY_NAME, McpTestCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo import Command


@tagged("at_install")
class TestMcpKeyPolicy(McpTestCommon):
    def setUp(self):
        super().setUp()
        self.key_a = self.generate_key(self.user_a)
        self.policy_a = self.create_policy(self.user_a, self.scope_read, self.scope_write)
        self.key_b = self.generate_key(self.user_b)
        self.policy_b = self.create_policy(self.user_b, self.scope_read)

    def create_policy(self, user, *scopes, name=KEY_NAME):
        return (
            self.env["mcp.key.policy"]
            .sudo()
            .create(
                {
                    "apikey_id": self.apikey_of(user, name).id,
                    # A list, never a generator: on a new record the ORM of Odoo 20 reads the ids
                    # of a SET command twice, so a generator would already be spent and link
                    # no scope (``orm/fields_relational.py`` of 20.0-20261203).
                    "scope_ids": [
                        Command.set([scope_id for scope in scopes for scope_id in scope.ids])
                    ],
                }
            )
        )

    def test_policy_of_a_generated_key(self):
        self.assertEqual(self.policy_a.name, KEY_NAME)
        self.assertEqual(self.policy_a.user_id, self.user_a)
        self.assertEqual(self.policy_a.apikey_id.user_id, self.user_a)
        self.assertEqual(self.policy_a.scope_ids, self.scope_read | self.scope_write)
        self.assertTrue(self.policy_a.active)

    def test_find_for_token_returns_the_policy_of_the_key(self):
        policies = self.env["mcp.key.policy"]
        self.assertEqual(policies.find_for_token(self.key_a, self.user_a.id), self.policy_a)
        self.assertEqual(policies.find_for_token(self.key_b, self.user_b.id), self.policy_b)

    def test_find_for_token_is_not_callable_by_rpc(self):
        self.assertIs(self.env["mcp.key.policy"].find_for_token._api_private, True)

    def test_find_for_token_rejects_a_wrong_token(self):
        policies = self.env["mcp.key.policy"]
        self.assertFalse(policies.find_for_token("not-a-key", self.user_a.id))
        # a valid token of another user does not match
        self.assertFalse(policies.find_for_token(self.key_b, self.user_a.id))
        # a token without its user is never accepted
        self.assertFalse(policies.find_for_token(self.key_a))

    def test_find_for_token_ignores_an_expired_key(self):
        yesterday = datetime.now() - timedelta(days=1)
        key = (
            self.env["res.users.apikeys"]
            .with_user(self.user_a)
            .sudo()
            ._generate(API_KEY_SCOPE_FOR_MCP, "expired", yesterday)
        )
        self.create_policy(self.user_a, self.scope_read, name="expired")
        self.assertFalse(self.env["mcp.key.policy"].find_for_token(key, self.user_a.id))

    def test_find_for_token_ignores_an_archived_policy(self):
        self.policy_a.active = False
        policies = self.env["mcp.key.policy"]
        self.assertFalse(policies.find_for_token(self.key_a, self.user_a.id))
        # the archived policy is excluded explicitly, whatever the active_test context
        self.assertFalse(
            policies.with_context(active_test=False).find_for_token(self.key_a, self.user_a.id)
        )

    def test_has_scope(self):
        self.assertTrue(self.policy_a.has_scope("read"))
        self.assertTrue(self.policy_a.has_scope("write"))
        self.assertFalse(self.policy_a.has_scope("billing"))
        self.assertFalse(self.policy_a.has_scope(None))
        # no policy: nothing is allowed
        self.assertFalse(self.env["mcp.key.policy"].browse().has_scope("read"))

    def test_effective_permissions_merge_global_and_own_lines(self):
        permissions = self.env["mcp.permission"]
        partner_model = self.env.ref("base.model_res_partner")
        common = {"model_id": partner_model.id}
        global_line = permissions.create({**common, "operation": "read"})
        own_line = permissions.create(
            {**common, "operation": "write", "policy_id": self.policy_a.id}
        )
        permissions.create({**common, "operation": "create", "policy_id": self.policy_b.id})

        effective = self.policy_a.effective_permissions()
        self.assertIn(global_line, effective)
        self.assertIn(own_line, effective)
        self.assertEqual(effective, global_line | own_line)
        self.assertTrue(effective.allows("res.partner", "read"))
        self.assertTrue(effective.allows("res.partner", "write"))
        self.assertFalse(effective.allows("res.partner", "create"))

    def test_a_key_has_at_most_one_policy(self):
        with self.assertRaises(ValidationError):
            self.create_policy(self.user_a, self.scope_read, name="duplicate")
        self.assertTrue(self.policy_a.active)

    def test_unlinking_the_key_removes_its_policy(self):
        self.apikey_of(self.user_a).sudo().unlink()
        self.assertFalse(self.policy_a.exists())
