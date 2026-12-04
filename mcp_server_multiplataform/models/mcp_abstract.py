# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Abstract mixin shared by the configuration models: readable errors before any database constraint."""

from odoo.exceptions import ValidationError

from odoo import api, models


class McpConstraintMixin(models.AbstractModel):
    _name = "mcp.constraint.mixin"
    _description = "MCP: validation of configuration records"

    @api.model
    def _check_create_values(self, values):
        """Validate one ``create()`` payload before the INSERT; raise ``ValidationError``."""

    def _unique_domains(self):
        """Return ``[(message, domain)]``: each domain must match no other record than ``self``."""
        self.ensure_one()
        return []

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            self._check_create_values(values)
        records = super().create(vals_list)
        records._check_unique()
        return records

    def write(self, values):
        res = super().write(values)
        self._check_unique()
        return res

    def _check_unique(self):
        for record in self:
            for message, domain in record._unique_domains():
                others = self.with_context(active_test=False).search(domain) - record
                if others:
                    raise ValidationError(message)
