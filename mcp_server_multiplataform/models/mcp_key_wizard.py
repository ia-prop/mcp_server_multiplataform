# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP key wizard: creates the Odoo API key and its policy in one step."""

from datetime import datetime, timedelta

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import (
    API_KEY_SCOPE_FOR_MCP,
    max_api_key_duration_days,
)
from odoo.exceptions import UserError

from odoo import Command, api, fields, models

MAX_EXPIRATION_DAYS = 30


class McpKeyWizard(models.TransientModel):
    _name = "mcp.key.wizard"
    _description = "MCP Key Wizard"

    name = fields.Char(required=True, help="Description of the key, shown in the policy list.")
    expiration_date = fields.Datetime(
        default=lambda self: self._default_expiration_date(),
        help="At most 30 days ahead for the default value, within the duration your groups allow.",
    )
    scope_ids = fields.Many2many(
        "mcp.scope",
        default=lambda self: self.env.ref("mcp_server_multiplataform.mcp_scope_read"),
        help="Scopes the key may enter.",
    )
    key = fields.Char(readonly=True, help="Raw key, shown once; keep it in your MCP client.")
    policy_id = fields.Many2one("mcp.key.policy", readonly=True)

    @api.depends_context("uid")
    def _default_expiration_date(self):
        """Bounded by the longest duration the groups of the user allow, never over 30 days."""
        days = min(MAX_EXPIRATION_DAYS, max_api_key_duration_days(self.env.user))
        return datetime.now() + timedelta(days=days) - timedelta(minutes=5)

    def action_create(self):
        """Generate the Odoo API key of the current user and its MCP policy, then show the key."""
        self.ensure_one()
        # Only MCP users can hold a key: the access check on the wizard rejects portal and
        # plain internal users before anything is created.
        self.check_access("write")
        if self.key:
            return self._action_show()
        if not self.scope_ids:
            raise UserError("Select at least one scope for the MCP key.")
        key = self.env["res.users.apikeys"]._generate(
            API_KEY_SCOPE_FOR_MCP, self.name, self.expiration_date
        )
        # The key is identified by its token: another key of the user may carry the same name.
        key_id = self.env["mcp.key.policy"]._apikey_id_for_token(key, self.env.uid)
        if not key_id:
            raise UserError("The generated API key could not be identified.")
        apikey = self.env["res.users.apikeys"].browse(key_id)
        policy = self.env["mcp.key.policy"].create(
            {"apikey_id": apikey.id, "scope_ids": [Command.set(self.scope_ids.ids)]}
        )
        self.write({"key": key, "policy_id": policy.id})
        return self._action_show()

    def _action_show(self):
        return {
            "type": "ir.actions.act_window",
            "name": "MCP Key",
            "res_model": "mcp.key.wizard",
            "res_id": self.id,
            "target": "new",
            "view_mode": "form",
        }
