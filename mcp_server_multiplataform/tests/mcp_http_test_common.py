# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Shared HTTP setup: an MCP user with an API key, policy and permission helpers, a JSON caller."""

import json

from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import KEY_NAME, McpTestCommon
from odoo.tests import HttpCase, tagged

from odoo import Command

CALL_URL = "/mcp_multiplat/call"
HEALTH_URL = "/mcp_multiplat/health"
JSON_HEADERS = {"Content-Type": "application/json"}


@tagged("at_install")
class McpHttpTestCommon(HttpCase, McpTestCommon):
    """The T5a users plus ``user_http`` (MCP user and contact manager) with his API key."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user_http = cls.create_user(
            "mcp_http_user",
            "mcp_server_multiplataform.group_mcp_user",
            "base.group_partner_manager",
        )
        cls.partners = cls.env["res.partner"].create(
            [{"name": f"MCP HTTP partner {index}"} for index in range(8)]
        )

    def setUp(self):
        super().setUp()
        # ``generate_key`` is an instance helper of T5a; the raw key is rolled back per test.
        self.key_http = self.generate_key(self.user_http)

    def permission_line(self, model, operation, action_name=None, policy=None):
        """Create one permission line (global unless ``policy`` is given) and return it."""
        action = (
            self.env["mcp.action"].sudo().search([("name", "=", action_name)])
            if action_name
            else self.env["mcp.action"]
        )
        return (
            self.env["mcp.permission"]
            .sudo()
            .create(
                {
                    "model_id": self.env["ir.model"].sudo().search([("model", "=", model)]).id,
                    "operation": operation,
                    "action_id": action.id,
                    "policy_id": policy.id if policy else False,
                }
            )
        )

    def mcp_key_policy(self, user, scopes, permissions=(), name=KEY_NAME):
        """Attach or update a policy with ``scopes`` to the key ``name`` of ``user`` and return it.

        ``permissions`` lists ``(model, operation)`` or ``(model, "action", action_name)``
        lines created for that policy only.
        """
        apikey = self.apikey_of(user, name)
        policy = self.env["mcp.key.policy"].sudo().search([("apikey_id", "=", apikey.id)], limit=1)
        scope_cmd = [Command.set([sid for scope in scopes for sid in scope.ids])]
        if policy:
            policy.write({"scope_ids": scope_cmd})
        else:
            policy = (
                self.env["mcp.key.policy"]
                .sudo()
                .create(
                    {
                        "apikey_id": apikey.id,
                        "scope_ids": scope_cmd,
                    }
                )
            )
        for permission in permissions:
            self.permission_line(*permission, policy=policy)
        return policy

    def call(self, payload, key=None):
        """POST ``payload`` as JSON with the bearer ``key``; return ``(status, decoded body)``."""
        token = self.key_http if key is None else key
        headers = {**JSON_HEADERS, "Authorization": f"Bearer {token}"}
        response = self.url_open(CALL_URL, data=json.dumps(payload), headers=headers)
        self.env.invalidate_all()
        return response.status_code, self._body(response)

    def get(self, url):
        """GET ``url`` and return ``(status, decoded body)``."""
        response = self.url_open(url)
        return response.status_code, self._body(response)

    @staticmethod
    def _body(response):
        try:
            return response.json()
        except ValueError:
            return {"raw": response.text[:200]}
