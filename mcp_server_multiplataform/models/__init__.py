# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
# Odoo builds the model classes in import order: ``mcp_abstract`` defines the mixin the
# configuration models inherit from and sorts first. ``mcp_compat`` and ``mcp_exceptions``
# hold no model but are imported by the executor and the controller.
from . import (
    mcp_abstract,
    mcp_action,
    mcp_audit_log,
    mcp_compat,
    mcp_exceptions,
    mcp_executor,
    mcp_key_policy,
    mcp_key_wizard,
    mcp_permission,
    mcp_scope,
)

__all__ = [
    "mcp_abstract",
    "mcp_action",
    "mcp_audit_log",
    "mcp_compat",
    "mcp_exceptions",
    "mcp_executor",
    "mcp_key_policy",
    "mcp_key_wizard",
    "mcp_permission",
    "mcp_scope",
]
