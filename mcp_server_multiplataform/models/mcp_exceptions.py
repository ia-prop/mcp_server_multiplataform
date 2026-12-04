# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP errors: one exception type carrying the error envelope answered by the controller."""


class McpError(Exception):
    """A failed MCP operation.

    ``code`` and ``message`` go to the error envelope, ``status`` is the HTTP status of the
    response, ``details`` is an optional JSON object (for instance the confirmation asked
    to the user) and ``request_id`` is set by the executor when the failure is audited.
    """

    def __init__(self, code, message, status=400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details
        self.request_id = None
