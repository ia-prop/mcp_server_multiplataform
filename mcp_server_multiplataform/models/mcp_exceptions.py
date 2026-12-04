# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP errors: one exception type carrying the error envelope answered by the controller."""

GENERIC_SERVER_ERROR = "Unexpected server error; see the audit log with request id %s."
GENERIC_INVALID_PARAMETERS = "Invalid request parameters"


class McpError(Exception):
    """A failed MCP operation.

    ``code`` and ``message`` go to the error envelope, ``status`` is the HTTP status of the
    response, ``details`` is an optional JSON object (for instance the confirmation asked
    to the user) and ``request_id`` is set by the executor when the failure is audited.

    With ``internal`` the ``message`` describes a failure of the server or of the input as
    seen from the inside (exception text, database error): it is logged and kept in the
    ``error_message`` of the audit entry, while the client only gets ``client_message``.
    """

    def __init__(self, code, message, status=400, details=None, internal=False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details
        self.internal = internal
        self.request_id = None

    @property
    def client_message(self):
        """Text answered to the client: the message, or a generic one for an internal failure."""
        if not self.internal:
            return self.message
        if self.status >= 500:
            return GENERIC_SERVER_ERROR % (self.request_id or "unknown")
        return GENERIC_INVALID_PARAMETERS
