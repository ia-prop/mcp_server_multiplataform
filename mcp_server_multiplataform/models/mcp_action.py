# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP action registry: the named methods an MCP key may call on a model."""

from odoo.addons.mcp_server_multiplataform.models.mcp_scope import check_identifier

from odoo import api, fields, models


class McpAction(models.Model):
    _name = "mcp.action"
    _description = "MCP Action"
    _order = "model, name"
    _inherit = ["mcp.constraint.mixin"]

    name = fields.Char(required=True, index=True)
    description = fields.Text(translate=True)
    model_id = fields.Many2one("ir.model", required=True, ondelete="cascade", index=True)
    model = fields.Char(
        related="model_id.model",
        store=True,
        readonly=True,
        index=True,
        string="Model (technical name)",
    )
    method = fields.Char(
        required=True,
        help="Public method of the model called by the action, for instance ``action_archive``.",
    )
    scope_id = fields.Many2one(
        "mcp.scope",
        required=True,
        default=lambda self: self.env.ref("mcp_server_multiplataform.mcp_scope_write"),
        help="Scope an MCP key needs to call this action.",
    )
    confirmation_required = fields.Boolean(
        help="The client must ask the user to confirm before the action runs."
    )
    destructive = fields.Boolean(help="The action deletes or voids data.")
    idempotent = fields.Boolean(help="Calling the action twice with the same input is safe.")
    source = fields.Selection(
        [("manual", "Manual"), ("module", "Module description"), ("discovered", "Discovered")],
        required=True,
        default="manual",
    )
    active = fields.Boolean(default=True)

    @api.constrains("name", "method")
    def _check_identifiers(self):
        for action in self:
            check_identifier(action.name, "action name")
            check_identifier(action.method, "action method")

    @api.model
    def _check_create_values(self, values):
        if "name" in values:
            check_identifier(values["name"], "action name")
        if "method" in values:
            check_identifier(values["method"], "action method")

    def _unique_domains(self):
        return [("The action name must be unique.", [("name", "=", self.name)])]
