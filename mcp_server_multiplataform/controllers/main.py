# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""JSON endpoints of the module: the authenticated call route and a public health check."""

import json
import logging
import re
import uuid

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import BEARER_ROUTE_KWARGS, ODOO_MAJOR
from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.http import request

from odoo import http

_logger = logging.getLogger(__name__)

BEARER_PATTERN = re.compile(r"^bearer\s+(.+)$", re.IGNORECASE)


class McpController(http.Controller):
    """HTTP entry point of the module: one JSON operation per request."""

    @http.route("/mcp_multiplat/health", type="http", auth="public", csrf=False, methods=["GET"])
    def health(self, **_kwargs):
        """Public liveness probe; it exposes no database data."""
        return self._json_response(
            {"status": "ok", "module": "mcp_server_multiplataform", "odoo_major": ODOO_MAJOR}
        )

    @http.route(
        "/mcp_multiplat/call",
        type="http",
        auth="bearer",
        csrf=False,
        methods=["POST"],
        **BEARER_ROUTE_KWARGS,
    )
    def call(self, **_kwargs):
        """Run one MCP operation for the bearer API key and answer with the JSON envelope."""
        request_id = uuid.uuid4().hex
        try:
            payload = request.httprequest.get_json(force=True, silent=True)
            if not isinstance(payload, dict):
                raise McpError("invalid_request", "The request body must be a JSON object.", 400)
            policy = (
                request.env["mcp.key.policy"]
                .sudo()
                .find_for_token(self._bearer_token(), request.uid)
            )
            if not policy:
                raise McpError("no_policy", "This API key has no MCP policy", 403)
            result = request.env["mcp.executor"].dispatch(policy, payload, request_id=request_id)
            return self._json_response({"ok": True, "result": result, "request_id": request_id})
        except McpError as error:
            # Errors raised before the executor (no policy, bad body) share the request id.
            error.request_id = error.request_id or request_id
            return self._error_response(error)
        except Exception as error:  # noqa: BLE001 - the client gets a 500 envelope, never a traceback
            _logger.exception("MCP request %s failed with an unexpected error", request_id)
            unexpected = McpError("unexpected_error", str(error), 500)
            unexpected.request_id = request_id
            return self._error_response(unexpected)

    @staticmethod
    def _bearer_token():
        """Return the token of the ``Authorization: Bearer ...`` header, if any."""
        header = request.httprequest.headers.get("Authorization", "")
        match = BEARER_PATTERN.match(header)
        return match.group(1).strip() if match else None

    @staticmethod
    def _json_response(body, status=200):
        return request.make_response(
            json.dumps(body), status=status, headers=[("Content-Type", "application/json")]
        )

    @classmethod
    def _error_response(cls, error):
        """Build the failure envelope of ``error``; its request id is the audited one."""
        envelope = {"code": error.code, "message": error.message}
        if error.details is not None:
            envelope["details"] = error.details
        return cls._json_response(
            {"ok": False, "error": envelope, "request_id": error.request_id},
            status=error.status,
        )
