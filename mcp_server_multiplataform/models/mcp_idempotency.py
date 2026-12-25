# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP Idempotency Record: stores operation results by idempotency key and user."""

import json
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class McpIdempotencyRecord(models.Model):
    _name = "mcp.idempotency.record"
    _description = "MCP Idempotency Record"
    _order = "id desc"

    key = fields.Char(required=True, index=True)
    user_id = fields.Many2one("res.users", required=True, ondelete="cascade", index=True)
    operation = fields.Char(required=True)
    res_id = fields.Integer(string="Record ID")
    model = fields.Char()
    result_json = fields.Text()

    _sql_constraints = [
        (
            "key_user_operation_unique",
            "unique(key, user_id, operation)",
            "The idempotency key must be unique per user and operation.",
        )
    ]

    @api.model
    def get_result(self, key, user_id, operation):
        """Return the deserialized result dict for (key, user_id, operation) or None."""
        if not key or not user_id or not operation:
            return None
        record = self.sudo().search(
            [
                ("key", "=", str(key)),
                ("user_id", "=", user_id),
                ("operation", "=", operation),
            ],
            limit=1,
        )
        if record and record.result_json:
            try:
                return json.loads(record.result_json)
            except (ValueError, TypeError) as exc:
                _logger.warning("Failed to deserialize idempotency result for key %s: %s", key, exc)
                return None
        return None

    @api.model
    def store_result(self, key, user_id, operation, result, model=None, res_id=None):
        """Store result serialized as JSON using sudo()."""
        if not key or not user_id or not operation:
            return None
        result_json = json.dumps(result, default=str)
        existing = self.sudo().search(
            [
                ("key", "=", str(key)),
                ("user_id", "=", user_id),
                ("operation", "=", operation),
            ],
            limit=1,
        )
        vals = {
            "result_json": result_json,
            "model": model,
            "res_id": res_id,
        }
        if existing:
            existing.write(vals)
            return existing
        return self.sudo().create(
            {
                "key": str(key),
                "user_id": user_id,
                "operation": operation,
                **vals,
            }
        )
