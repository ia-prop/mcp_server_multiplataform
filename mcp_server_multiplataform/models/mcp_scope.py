# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP scopes: the coarse-grained areas an MCP key may enter (read, write, billing, admin)."""

import re

from odoo.exceptions import ValidationError

from odoo import api, fields, models

CODE_PATTERN = r"^[a-z][a-z0-9_]*$"


def check_identifier(value, label):
    """Raise ``ValidationError`` unless ``value`` is a lowercase identifier such as ``snake_case_1``."""
    if not value or not re.match(CODE_PATTERN, value):
        raise ValidationError(
            f"The {label} must start with a letter and use lowercase letters, digits and"
            f" underscores only (got {value!r})."
        )
    return value


class McpScope(models.Model):
    _name = "mcp.scope"
    _description = "MCP Scope"
    _order = "sequence, id"
    _inherit = ["mcp.constraint.mixin"]

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    description = fields.Text(translate=True)
    sequence = fields.Integer(default=10)

    @api.constrains("code")
    def _check_code(self):
        for scope in self:
            check_identifier(scope.code, "scope code")

    @api.model
    def _check_create_values(self, values):
        if "code" in values:
            check_identifier(values["code"], "scope code")

    def _unique_domains(self):
        return [("The scope code must be unique.", [("code", "=", self.code)])]
