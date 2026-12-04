# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Shared setup for the Odoo test suite: three users and an API key helper."""

from datetime import datetime, timedelta

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import API_KEY_SCOPE_FOR_MCP
from odoo.tests import TransactionCase, tagged

from odoo import Command

KEY_NAME = "mcp test key"
EXPIRATION_DAYS = 30


@tagged("at_install")
class McpTestCommon(TransactionCase):
    """One plain MCP user, a second one and an MCP administrator, created once per class."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.scope_read = cls.env.ref("mcp_server_multiplataform.mcp_scope_read")
        cls.scope_write = cls.env.ref("mcp_server_multiplataform.mcp_scope_write")
        cls.scope_billing = cls.env.ref("mcp_server_multiplataform.mcp_scope_billing")
        cls.scope_admin = cls.env.ref("mcp_server_multiplataform.mcp_scope_admin")
        cls.group_mcp_user = cls.env.ref("mcp_server_multiplataform.group_mcp_user")
        cls.group_mcp_admin = cls.env.ref("mcp_server_multiplataform.group_mcp_admin")
        cls.user_a = cls.create_user("mcp_user_a", "mcp_server_multiplataform.group_mcp_user")
        cls.user_b = cls.create_user("mcp_user_b", "mcp_server_multiplataform.group_mcp_user")
        cls.mcp_admin = cls.create_user("mcp_admin", "mcp_server_multiplataform.group_mcp_admin")

    @classmethod
    def create_user(cls, login, *group_xmlids):
        """Create an internal user belonging to ``group_xmlids``."""
        # Odoo 19 renamed the ``groups_id`` field of res.users to ``group_ids``.
        groups_field = "group_ids" if "group_ids" in cls.env["res.users"]._fields else "groups_id"
        groups = [cls.env.ref(xmlid) for xmlid in group_xmlids]
        return (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": login,
                    "login": login,
                    "email": f"{login}@example.com",
                    groups_field: [Command.link(group.id) for group in groups],
                }
            )
        )

    @staticmethod
    def expiration(days=EXPIRATION_DAYS):
        return datetime.now() + timedelta(days=days)

    def generate_key(self, user, name=KEY_NAME, expiration=None):
        """Generate an Odoo API key for ``user`` without sudo, as the standard wizard does."""
        return (
            self.env["res.users.apikeys"]
            .with_user(user)
            ._generate(API_KEY_SCOPE_FOR_MCP, name, expiration or self.expiration())
        )

    def apikey_of(self, user, name=KEY_NAME):
        """Return the ``res.users.apikeys`` record of ``user`` described by ``name``."""
        return (
            self.env["res.users.apikeys"]
            .sudo()
            .search([("user_id", "=", user.id), ("name", "=", name)])
        )
