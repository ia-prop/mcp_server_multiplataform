# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Extension of ``ir.actions.server`` to bridge MCP Multiplataform actions into Odoo 20 ``ai_mcp``."""

from odoo.exceptions import AccessError

from odoo import api, models


class IrActionsServer(models.Model):
    _inherit = "ir.actions.server"

    @api.model
    def _mcp_dispatch_tool_action(self, operation: str, **params):
        """Safely dispatch an MCP operation triggered through Odoo 20's ``ai_mcp`` server action.

        Even though ``ai_mcp`` executes server actions with ``sudo()``, this method verifies
        that the authenticated caller (``self.env.user``) has the required MCP policy and
        permissions for ``operation``.
        """
        user = self.env.user
        if not user or user._is_public():
            raise AccessError("MCP tool execution requires an authenticated internal user.")

        # Find user's active policy
        policy = (
            self.env["mcp.key.policy"]
            .sudo()
            .search([("user_id", "=", user.id), ("active", "=", True)], limit=1)
        )
        if not policy and not self.env.is_system():
            raise AccessError(f"User '{user.login}' has no active MCP policy.")

        executor = self.env["mcp.executor"]
        if policy:
            return executor.dispatch(policy, {"operation": operation, **params})

        # If user is system administrator without specific key policy, use admin policy
        admin_policy = (
            self.env["mcp.key.policy"]
            .sudo()
            .search([("scope_ids.code", "=", "admin"), ("active", "=", True)], limit=1)
        )
        if admin_policy:
            return executor.dispatch(admin_policy, {"operation": operation, **params})
        raise AccessError("No valid MCP policy found to execute tool.")
