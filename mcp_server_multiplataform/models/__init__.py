# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
# Odoo builds the model classes in import order: ``mcp_abstract`` defines the mixin the
# configuration models inherit from and sorts first. ``mcp_compat`` and ``mcp_exceptions``
# hold no model but are imported by the executor and the controller. ``ir_module_module``
# extends ``ir.module.module`` with the automatic description and imports ``mcp_module_description``.
# ``mcp_security`` loads the access rights and record rules of the module with the security
# model of the running version. ``res_groups`` files the MCP groups under their application on
# every supported version.
from . import (
    ir_module_module,
    mcp_abstract,
    mcp_action,
    mcp_audit_log,
    mcp_compat,
    mcp_edi_service,
    mcp_exceptions,
    mcp_executor,
    mcp_idempotency,
    mcp_invoice_service,
    mcp_key_policy,
    mcp_key_wizard,
    mcp_module_description,
    mcp_permission,
    mcp_scope,
    mcp_security,
    res_groups,
)

__all__ = [
    "ir_module_module",
    "mcp_abstract",
    "mcp_action",
    "mcp_audit_log",
    "mcp_compat",
    "mcp_edi_service",
    "mcp_exceptions",
    "mcp_executor",
    "mcp_idempotency",
    "mcp_invoice_service",
    "mcp_key_policy",
    "mcp_key_wizard",
    "mcp_module_description",
    "mcp_permission",
    "mcp_scope",
    "mcp_security",
    "res_groups",
]
