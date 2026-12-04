# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP permissions: model x operation lines, global or attached to one key policy."""

from odoo.exceptions import ValidationError

from odoo import api, fields, models

OPERATIONS = [
    ("read", "Read"),
    ("create", "Create"),
    ("write", "Write"),
    ("unlink", "Unlink"),
    ("action", "Action"),
]
CRUD_OPERATIONS = ("read", "create", "write", "unlink")


class McpPermission(models.Model):
    _name = "mcp.permission"
    _description = "MCP Permission"
    _order = "model, operation, id"
    _inherit = ["mcp.constraint.mixin"]

    model_id = fields.Many2one("ir.model", required=True, ondelete="cascade", index=True)
    model = fields.Char(
        related="model_id.model",
        store=True,
        readonly=True,
        index=True,
        string="Model (technical name)",
    )
    operation = fields.Selection(OPERATIONS, required=True)
    action_id = fields.Many2one(
        "mcp.action",
        ondelete="cascade",
        help="Action allowed by an ``action`` line; empty means every action of the model.",
    )
    policy_id = fields.Many2one(
        "mcp.key.policy",
        ondelete="cascade",
        index=True,
        help="Key policy the line is attached to; empty means every MCP key.",
    )
    description = fields.Char(translate=True)
    active = fields.Boolean(default=True)

    @api.constrains("model_id", "operation", "action_id")
    def _check_action(self):
        for line in self:
            if not line.action_id:
                continue
            if line.operation != "action":
                raise ValidationError(
                    f'An action can only be set on an "action" line (operation: {line.operation}).'
                )
            if line.action_id.model_id != line.model_id:
                raise ValidationError(
                    f"The action {line.action_id.name!r} belongs to {line.action_id.model},"
                    f" not to {line.model_id.model}."
                )

    def _unique_domains(self):
        return [
            (
                "A permission line already exists for this model, operation, action and policy.",
                [
                    ("model_id", "=", self.model_id.id),
                    ("operation", "=", self.operation),
                    ("action_id", "=", self.action_id.id),
                    ("policy_id", "=", self.policy_id.id),
                ],
            )
        ]

    def allows(self, model, operation, action_name=None):
        """Return whether one active line of ``self`` grants ``operation`` on ``model``.

        For the ``action`` operation the line must carry no action (every action allowed) or
        the action named ``action_name``. The action name is ignored for the CRUD operations.
        """
        for line in self:
            if not line.active or line.model != model or line.operation != operation:
                continue
            if operation != "action" or not line.action_id or line.action_id.name == action_name:
                return True
        return False
