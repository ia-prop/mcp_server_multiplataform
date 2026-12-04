# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP key policies: the scopes and permissions granted to one Odoo API key."""

from odoo.addons.base.models.res_users import INDEX_SIZE, KEY_CRYPT_CONTEXT
from odoo.exceptions import ValidationError
from odoo.tools import SQL

from odoo import api, fields, models


class McpKeyPolicy(models.Model):
    _name = "mcp.key.policy"
    _description = "MCP Key Policy"
    _order = "id desc"
    _inherit = ["mcp.constraint.mixin"]

    apikey_id = fields.Many2one(
        "res.users.apikeys",
        required=True,
        ondelete="cascade",
        index=True,
        help="Odoo API key the policy is attached to.",
    )
    name = fields.Char(related="apikey_id.name", store=True, readonly=True)
    user_id = fields.Many2one(related="apikey_id.user_id", store=True, readonly=True, index=True)
    scope_ids = fields.Many2many("mcp.scope", help="Scopes the key may enter.")
    permission_ids = fields.One2many(
        "mcp.permission", "policy_id", help="Key-specific permissions."
    )
    active = fields.Boolean(default=True)

    @api.model
    def _check_create_values(self, values):
        if not values.get("apikey_id"):
            raise ValidationError("An MCP key policy must be linked to an existing API key.")

    def _unique_domains(self):
        return [
            ("The API key already has an MCP policy.", [("apikey_id", "=", self.apikey_id.id)]),
        ]

    def has_scope(self, code):
        """Return whether the policy grants the scope ``code``; nothing without a policy."""
        if not self or not code:
            return False
        self.ensure_one()
        return bool(self.scope_ids.filtered(lambda scope: scope.code == code))

    def effective_permissions(self):
        """Return the permission lines applying to this key: global lines plus its own."""
        if not self:
            return self.env["mcp.permission"].browse()
        self.ensure_one()
        return self.env["mcp.permission"].search(
            ["|", ("policy_id", "=", False), ("policy_id", "=", self.id)]
        )

    @api.model
    def find_for_token(self, token, uid=None):
        """Return the active policy of the MCP key whose raw token is ``token``.

        The candidates are selected on the index prefix of the key, then the full hash is
        verified with the crypt context of Odoo base. An unknown, expired or archived key,
        a key of another user than ``uid``, or a call without ``uid`` returns no record.
        """
        if not token or uid is None:
            return self.browse()
        self.env["res.users.apikeys"].flush_model()
        self.env.cr.execute(
            SQL(
                """
                SELECT a.id, a.user_id, a.key
                FROM res_users_apikeys a
                INNER JOIN res_users u ON u.id = a.user_id
                WHERE a.index = %s
                  AND u.active
                  AND (a.expiration_date IS NULL OR a.expiration_date >= now() AT TIME ZONE 'utc')
                """,
                token[:INDEX_SIZE],
            )
        )
        for key_id, key_user_id, hashed in self.env.cr.fetchall():
            if key_user_id == uid and KEY_CRYPT_CONTEXT.verify(token, hashed):
                policy = self.sudo().search([("apikey_id", "=", key_id)], limit=1)
                return self.browse(policy.ids)
        return self.browse()


class ResUsersApikeys(models.Model):
    _inherit = "res.users.apikeys"
    _description = "Users API Keys"

    def unlink(self):
        # Base stores its keys in a custom table filled by raw SQL; remove the MCP policies
        # of the keys here instead of relying on a database cascade.
        self.env["mcp.key.policy"].sudo().search([("apikey_id", "in", self.ids)]).unlink()
        return super().unlink()
