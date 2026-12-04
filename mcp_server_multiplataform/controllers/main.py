# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""JSON endpoints of the module: the authenticated call route and a public health check."""

import json
import logging
import re
import uuid

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import BEARER_ROUTE_KWARGS
from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.http import request

from odoo import http

_logger = logging.getLogger(__name__)

BEARER_PATTERN = re.compile(r"^bearer\s+(.+)$", re.IGNORECASE)
MAX_BODY_BYTES = 1024 * 1024  # 1 MiB


class McpController(http.Controller):
    """HTTP entry point of the module: one JSON operation per request."""

    @http.route("/mcp_multiplat/health", type="http", auth="public", csrf=False, methods=["GET"])
    def health(self, **_kwargs):
        """Public liveness probe; it exposes no database data and no version."""
        return self._json_response({"status": "ok", "module": "mcp_server_multiplataform"})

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
            self._check_body_size()
            payload = request.httprequest.get_json(force=True, silent=True)
            if not isinstance(payload, dict):
                raise McpError("invalid_request", "The request body must be a JSON object.", 400)
            policy = (
                request.env["mcp.key.policy"]
                .sudo()
                .find_for_token(self._bearer_token(), request.env.uid)
            )
            if not policy:
                raise McpError("no_policy", "This API key has no MCP policy", 403)
            result = request.env["mcp.executor"].dispatch(policy, payload, request_id=request_id)
            return self._json_response({"ok": True, "result": result, "request_id": request_id})
        except McpError as error:
            if error.request_id is None:
                # Rejected before the executor (no policy, bad body): audited here, with the
                # user of the key only. The executor audited every other error itself.
                error.request_id = request_id
                self._audit_rejected(request_id, error)
            return self._error_response(error)
        except Exception as error:  # noqa: BLE001 - the client gets a 500 envelope, never a traceback
            _logger.exception("MCP request %s failed with an unexpected error", request_id)
            unexpected = McpError(
                "unexpected_error", f"{type(error).__name__}: {error}", 500, internal=True
            )
            unexpected.request_id = request_id
            self._audit_rejected(request_id, unexpected)
            return self._error_response(unexpected)

    @staticmethod
    def _check_body_size():
        """Raise ``payload_too_large`` (413) when the body holds more than ``MAX_BODY_BYTES``.

        The size is the announced ``Content-Length``, or the body itself when it is not
        announced (the body read here is cached for the JSON decoding).
        """
        httprequest = request.httprequest
        length = httprequest.content_length
        if length is None:
            length = len(httprequest.get_data(cache=True))
        if length > MAX_BODY_BYTES:
            raise McpError(
                "payload_too_large", f"The request body exceeds {MAX_BODY_BYTES} bytes.", 413
            )

    @staticmethod
    def _audit_rejected(request_id, error):
        """Audit a request rejected before the executor; a failing audit is logged, never answered."""
        try:
            with request.env.cr.savepoint():
                request.env["mcp.audit.log"]._log_rejected(request_id, error)
        except Exception:  # noqa: BLE001 - the answer to the client must not depend on the audit
            _logger.exception("MCP request %s could not be audited", request_id)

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
        envelope = {"code": error.code, "message": error.client_message}
        if error.details is not None:
            envelope["details"] = error.details
        return cls._json_response(
            {"ok": False, "error": envelope, "request_id": error.request_id},
            status=error.status,
        )
