# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""JSON endpoints of the module: the authenticated call route and a public health check."""

import json
import logging
import re
import uuid
from urllib.parse import urlsplit

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import BEARER_ROUTE_KWARGS
from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.addons.mcp_server_multiplataform.models.mcp_executor import OPERATION_SCOPES
from odoo.addons.mcp_server_multiplataform.models.mcp_tool_schemas import get_tool_schemas
from odoo.http import request

from odoo import http

_logger = logging.getLogger(__name__)

BEARER_PATTERN = re.compile(r"^bearer\s+(.+)$", re.IGNORECASE)
MAX_BODY_BYTES = 1024 * 1024  # 1 MiB

SERVER_VERSION = "19.0.1.0.0"
PROTOCOL_VERSIONS = ("2025-03-26", "2025-06-18")  # oldest first
RPC_INVALID_REQUEST = -32600
RPC_METHOD_NOT_FOUND = -32601
RPC_INVALID_PARAMS = -32602
RPC_INTERNAL_ERROR = -32603
RPC_SERVER_ERROR = -32000


class McpController(http.Controller):
    """HTTP entry point of the module: one JSON operation per request."""

    @http.route(
        "/mcp",
        type="http",
        auth="bearer",
        csrf=False,
        methods=["POST", "GET"],
        **BEARER_ROUTE_KWARGS,
    )
    def mcp_protocol(self, **_kwargs):
        """MCP entry point (Streamable HTTP): one JSON-RPC 2.0 message per request."""
        if not self._origin_allowed():
            return self._json_response({"error": "Forbidden Origin"}, status=403)
        if request.httprequest.method == "GET":
            # No server-to-client stream is offered.
            return request.make_response(
                "Method Not Allowed", status=405, headers=[("Allow", "POST")]
            )
        request_id = uuid.uuid4().hex
        rpc_id = None
        try:
            self._check_body_size()
            payload = request.httprequest.get_json(force=True, silent=True)
            if not isinstance(payload, dict):
                return self._rpc_error(None, RPC_INVALID_REQUEST, "Invalid JSON-RPC request", 400)
            rpc_id = payload.get("id")
            if rpc_id is None:
                # A notification: nothing to answer.
                return request.make_response("", status=202)
            params = payload.get("params")
            params = {} if params is None else params
            if not isinstance(params, dict):
                return self._rpc_error(rpc_id, RPC_INVALID_PARAMS, "params must be an object")
            method = payload.get("method")
            if method == "initialize":
                return self._rpc_result(rpc_id, self._mcp_initialize(params))
            if method == "ping":
                return self._rpc_result(rpc_id, {})
            if method == "tools/list":
                return self._rpc_result(rpc_id, self._mcp_tools_list())
            if method == "tools/call":
                arguments = params.get("arguments")
                arguments = {} if arguments is None else arguments
                if not isinstance(arguments, dict):
                    return self._rpc_error(
                        rpc_id, RPC_INVALID_PARAMS, "arguments must be an object"
                    )
                return self._rpc_result(
                    rpc_id, self._mcp_tools_call(params.get("name"), arguments, request_id)
                )
            return self._rpc_error(rpc_id, RPC_METHOD_NOT_FOUND, "Method not found")
        except McpError as error:
            # Rejected before the executor: body too large or key without policy.
            error.request_id = request_id
            self._audit_rejected(request_id, error)
            return self._rpc_error(rpc_id, RPC_SERVER_ERROR, error.client_message, error.status)
        except Exception:  # noqa: BLE001 - the client gets a JSON-RPC error, never a traceback
            _logger.exception("MCP request %s failed with an unexpected error", request_id)
            return self._rpc_error(
                rpc_id, RPC_INTERNAL_ERROR, f"Internal error (request_id: {request_id})", 500
            )

    @staticmethod
    def _origin_allowed():
        """Return whether the ``Origin`` header is absent or names the host of the request.

        Only browsers send it; checking it blocks DNS rebinding. The port is not compared
        because a reverse proxy may drop it from the ``Host`` header.
        """
        origin = request.httprequest.headers.get("Origin")
        if origin is None:
            return True
        try:
            origin_host = urlsplit(origin).hostname
            request_host = urlsplit(f"//{request.httprequest.host}").hostname
        except ValueError:
            return False
        return bool(origin_host) and origin_host == request_host

    def _key_policy(self):
        """Return the policy of the bearer key or raise ``no_policy`` (403)."""
        policy = (
            request.env["mcp.key.policy"]
            .sudo()
            .find_for_token(self._bearer_token(), request.env.uid)
        )
        if not policy:
            raise McpError("no_policy", "This API key has no MCP policy", 403)
        return policy

    @staticmethod
    def _mcp_initialize(params):
        """Answer the requested protocol version when supported, else the latest one."""
        requested = params.get("protocolVersion")
        return {
            "protocolVersion": (
                requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1]
            ),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mcp_server_multiplataform", "version": SERVER_VERSION},
        }

    def _mcp_tools_list(self):
        """List the tools whose scope is granted to the key."""
        scope_codes = self._key_policy().scope_ids.mapped("code")
        schemas = get_tool_schemas()
        return {
            "tools": [
                {"name": operation, **schemas[operation]}
                for operation, scope_code in OPERATION_SCOPES.items()
                if scope_code is None or scope_code in scope_codes
            ]
        }

    def _mcp_tools_call(self, name, arguments, request_id):
        """Run one tool; a failure is a result with ``isError`` so the model can read it."""
        policy = self._key_policy()
        try:
            if "operation" in arguments:
                raise McpError("invalid_request", "arguments cannot contain 'operation'.", 400)
            result = request.env["mcp.executor"].dispatch(
                policy, {**arguments, "operation": name}, request_id=request_id
            )
            return self._tool_result(result)
        except McpError as error:
            if error.request_id is None:
                # The executor audited every error it raised itself.
                error.request_id = request_id
                self._audit_rejected(request_id, error)
            return self._tool_error(error)
        except Exception as exc:  # noqa: BLE001 - reported to the client without its text
            _logger.exception("MCP request %s failed with an unexpected error", request_id)
            error = McpError(
                "unexpected_error", f"{type(exc).__name__}: {exc}", 500, internal=True
            )
            error.request_id = request_id
            self._audit_rejected(request_id, error)
            return self._tool_error(error)

    @staticmethod
    def _tool_result(value, is_error=False):
        return {
            "content": [{"type": "text", "text": json.dumps(value, default=str)}],
            "isError": is_error,
        }

    @classmethod
    def _tool_error(cls, error):
        """Build the tool result of ``error``: its text carries the code and the details."""
        return cls._tool_result(
            {
                "code": error.code,
                "message": error.client_message,
                "details": error.details,
                "request_id": error.request_id,
            },
            is_error=True,
        )

    @classmethod
    def _rpc_result(cls, rpc_id, result):
        return cls._json_response({"jsonrpc": "2.0", "id": rpc_id, "result": result})

    @classmethod
    def _rpc_error(cls, rpc_id, code, message, status=200):
        return cls._json_response(
            {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}},
            status=status,
        )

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
            json.dumps(body, default=str),
            status=status,
            headers=[("Content-Type", "application/json")],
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
