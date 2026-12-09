"""HTTP client for the audited JSON endpoint of the ``mcp_server_multiplataform`` Odoo module.

The module answers every request with an envelope (``docs/odoo-core.md``, *The endpoint*)::

    {"ok": true,  "result": ..., "request_id": "..."}
    {"ok": false, "error": {"code": "...", "message": "...", "details": {...}},
     "request_id": "..."}

``OdooMcpClient.call`` returns the ``result`` of a success envelope and raises
``OdooMcpError`` for every failure: the error of the envelope, a refusal of Odoo's own
authentication (401/403: the request never reached the module), an answer that is not an
envelope (``protocol_error``) or a transport failure (``network_error``).
"""

from __future__ import annotations

from types import TracebackType
from typing import Any

import httpx

from .config import Settings

CONFIRMATION_CODE = "confirmation_required"
UNAUTHORIZED_CODE = "unauthorized"
PROTOCOL_ERROR_CODE = "protocol_error"
NETWORK_ERROR_CODE = "network_error"
PAYLOAD_TOO_LARGE_CODE = "payload_too_large"
HEALTH_ERROR_CODE = "health_error"

#: Statuses with which Odoo itself refuses a request (its bearer authentication, an IP
#: filter); such a request never reaches the MCP controller, so it has no envelope.
_ODOO_REFUSAL_STATUSES = frozenset({401, 403})
#: Ids listed verbatim in a confirmation prompt; the rest are counted.
_PROMPT_ID_LIMIT = 10


class OdooMcpError(Exception):
    """A failed call: the error of the envelope when Odoo sent one, else a client-side code."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int | None = None,
        details: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details
        self.request_id = request_id

    def __str__(self) -> str:
        label = f"{self.status} {self.code}" if self.status is not None else self.code
        text = f"[{label}] {self.message}"
        if self.request_id is not None:
            text += f" (request {self.request_id})"
        return text

    @property
    def confirmation_required(self) -> bool:
        """True when Odoo stopped the call before anything ran, waiting for a confirmation."""
        return self.code == CONFIRMATION_CODE


class OdooMcpClient:
    """Synchronous client of ``POST /mcp_multiplat/call`` and ``GET /mcp_multiplat/health``.

    The bearer key is sent to ``call`` only: ``health`` is a public endpoint, and its
    request goes out without an ``Authorization`` header.
    """

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self._http = httpx.Client(
            transport=transport,
            timeout=settings.timeout,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )

    def __enter__(self) -> OdooMcpClient:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client; the client cannot send requests afterwards."""
        self._http.close()

    def health(self) -> dict[str, Any]:
        """Return the public health answer of the module (``GET /mcp_multiplat/health``).

        The request carries no ``Authorization`` header.
        """
        response = self._request("GET", self.settings.health_url)
        if response.status_code != 200:
            raise OdooMcpError(
                HEALTH_ERROR_CODE,
                f"Odoo answered the health check with HTTP {response.status_code}.",
                status=response.status_code,
            )
        body = self._json(response)
        if not isinstance(body, dict):
            raise OdooMcpError(
                HEALTH_ERROR_CODE,
                "Odoo answered the health check with a body that is not a JSON object.",
                status=response.status_code,
            )
        return body

    def call(self, operation: str, /, **params: Any) -> Any:
        """Run ``operation`` with ``params`` and return the ``result`` of the envelope.

        Raises ``OdooMcpError`` for every failure (see the module docstring). A 409 whose
        code is ``confirmation_required`` means nothing ran: ask the user, then repeat the
        call with ``confirmed=True``.
        """
        if "operation" in params:
            raise TypeError("call() got a parameter named 'operation'; pass it positionally")
        response = self._request(
            "POST",
            self.settings.call_url,
            headers={"Authorization": f"Bearer {self.settings.api_key}"},
            json={"operation": operation, **params},
        )
        return self._unwrap(response)

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise OdooMcpError(NETWORK_ERROR_CODE, f"Odoo could not be reached: {exc}") from exc

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        """Return the decoded JSON body, or None when the body is not JSON."""
        try:
            return response.json()
        except ValueError:
            return None

    def _unwrap(self, response: httpx.Response) -> Any:
        """Turn the answer of ``call`` into its result, or raise the matching error."""
        status = response.status_code
        body = self._json(response)

        if isinstance(body, dict) and "ok" in body:
            return self._unwrap_envelope(body, status)

        # Not an envelope: Odoo itself refused the request, or a proxy answered.
        if status in _ODOO_REFUSAL_STATUSES:
            raise OdooMcpError(
                UNAUTHORIZED_CODE,
                "Odoo refused the request before it reached the MCP endpoint; check the API key.",
                status=status,
            )
        if status == 413:
            raise OdooMcpError(
                PAYLOAD_TOO_LARGE_CODE,
                "Odoo refused the request body as too large.",
                status=status,
            )
        if body is None:
            reason = f"the body is not JSON (content type {response.headers.get('content-type')!r})"
        else:
            reason = "the JSON body has no 'ok' key"
        raise self._protocol_error(status, reason)

    @classmethod
    def _unwrap_envelope(cls, body: dict[str, Any], status: int) -> Any:
        ok = body["ok"]
        if ok is True and 200 <= status < 300:
            return body.get("result")
        if ok is not False:
            raise cls._protocol_error(status, "'ok' is not a boolean")
        error = body.get("error")
        if not isinstance(error, dict):
            raise cls._protocol_error(status, "'error' is not an object")
        code = error.get("code")
        if not isinstance(code, str) or not code:
            raise cls._protocol_error(status, "'error' has no code")
        message = error.get("message")
        if not isinstance(message, str) or not message:
            message = f"Odoo answered with {code}."
        details = error.get("details")
        request_id = body.get("request_id")
        raise OdooMcpError(
            code,
            message,
            status,
            details if isinstance(details, dict) else None,
            request_id if isinstance(request_id, str) and request_id else None,
        )

    @staticmethod
    def _protocol_error(status: int, reason: str) -> OdooMcpError:
        return OdooMcpError(
            PROTOCOL_ERROR_CODE,
            f"Odoo answered HTTP {status} without a valid JSON envelope: {reason}.",
            status=status,
        )


def confirmation_prompt(error: OdooMcpError) -> str | None:
    """Return the question to ask the user when ``error`` waits for a confirmation, else None.

    The question is built from the ``details`` of the error: the action, its description,
    the model, the ids and the ``destructive`` flag.
    """
    if not error.confirmation_required:
        return None
    details = error.details or {}
    action = details.get("action")
    text = f"Odoo requires your confirmation before running '{action or 'this action'}'"
    description = details.get("description")
    if isinstance(description, str) and description.strip():
        text += f" ({description.strip().splitlines()[0].strip()})"
    model = details.get("model")
    if isinstance(model, str) and model:
        text += f" on {model}"
    ids = details.get("ids")
    if isinstance(ids, list) and ids:
        listed = ", ".join(str(item) for item in ids[:_PROMPT_ID_LIMIT])
        if len(ids) > _PROMPT_ID_LIMIT:
            listed += f", ... ({len(ids)} records)"
        text += f" for records {listed}"
    text += "."
    if details.get("destructive") is True:
        text += " WARNING: the action is flagged as destructive."
    return text + " Proceed?"
