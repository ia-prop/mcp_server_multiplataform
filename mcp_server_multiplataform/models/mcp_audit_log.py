# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP audit log: one entry per operation, written with sudo by the executor."""

from odoo import api, fields, models


class McpAuditLog(models.Model):
    _name = "mcp.audit.log"
    _description = "MCP Audit Log"
    _order = "id desc"

    request_id = fields.Char(
        index=True, help="Identifier of the MCP request, shared by its entries."
    )
    user_id = fields.Many2one("res.users", ondelete="set null", index=True)
    apikey_id = fields.Many2one("res.users.apikeys", ondelete="set null", index=True)
    scope_codes = fields.Char(help="Comma-separated scopes granted to the key.")
    operation = fields.Char(index=True)
    model = fields.Char(index=True)
    res_id = fields.Integer(string="Record ID")
    action_name = fields.Char()
    payload = fields.Json(help="Input of the operation, as received.")
    result_summary = fields.Text()
    success = fields.Boolean(default=True)
    error_code = fields.Char()
    error_message = fields.Text()
    duration_ms = fields.Integer(string="Duration (ms)")
    create_date = fields.Datetime(index=True)

    @api.model
    def _log(self, **values):
        """Create one entry whatever the rights of the current user (the caller may be a plain user)."""
        return self.sudo().create(values)

    @api.model
    def _log_rejected(self, request_id, error):
        """Audit a request rejected before the executor: its user is known, its policy is not.

        The entry carries no API key, scope, operation or payload: only who was rejected,
        with which error.
        """
        return self._log(
            request_id=request_id,
            user_id=self.env.uid,
            success=False,
            error_code=error.code,
            error_message=error.message,
        )
