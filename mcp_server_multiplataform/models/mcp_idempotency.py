# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP Idempotency Record: stores operation results by idempotency key and user."""

import json
import logging

from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.tools import SQL
from psycopg2 import errors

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

    def init(self):
        """Enforce one record per key, user and operation.

        A plain unique index works on every supported version: Odoo 19 ignores
        ``_sql_constraints`` and Odoo 18 has no ``models.Constraint``. The duplicates left by
        concurrent requests before the index existed are removed first (the last one is kept).
        """
        self.env.cr.execute(
            """
            DELETE FROM mcp_idempotency_record old
            USING mcp_idempotency_record new
            WHERE old.key = new.key
              AND old.user_id = new.user_id
              AND old.operation = new.operation
              AND old.id < new.id
            """
        )
        self.env.cr.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS mcp_idempotency_record_key_user_operation_uidx
            ON mcp_idempotency_record (key, user_id, operation)
            """
        )

    @api.private
    @api.model
    def reserve(self, key, user_id, operation):
        """Claim ``key`` before running the operation, in its transaction.

        A concurrent request with the same key waits here for the first one. When that one
        succeeds this raises ``idempotency_conflict`` (409) and nothing runs twice: the client
        repeats the call and gets the stored result. When it fails, this one goes on.
        """
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute(
                    SQL(
                        """
                        INSERT INTO mcp_idempotency_record
                            (key, user_id, operation, create_uid, write_uid, create_date, write_date)
                        VALUES (%(key)s, %(user)s, %(operation)s, %(user)s, %(user)s,
                                now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC')
                        """,
                        key=str(key),
                        user=user_id,
                        operation=operation,
                    ),
                    log_exceptions=False,
                )
        except (errors.UniqueViolation, errors.SerializationFailure) as exc:
            raise McpError(
                "idempotency_conflict",
                "Another request with this idempotency key has just run. Repeat the call with "
                "the same key to get its result.",
                409,
            ) from exc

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
