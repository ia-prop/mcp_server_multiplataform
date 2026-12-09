# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Runtime helpers that hide the differences between Odoo 18, 19 and 20."""

from odoo import release

# Odoo 20 requires a scope on every API key and compares it exactly when a bearer token is
# checked (``_check_apikey_credentials``: ``scope = %(scope)s``). Odoo 18 and 19 accept a
# global key (no scope) and match it for any requested scope (``scope IS NULL OR scope = %s``).
# MCP keys therefore carry ``mcp_multiplat`` on 20 and no scope on 18 and 19.
ODOO_MAJOR = release.version_info[0]
API_KEY_SCOPE_FOR_MCP = "mcp_multiplat" if ODOO_MAJOR >= 20 else None
# Routing arguments of the ``auth="bearer"`` routes: Odoo 20 requires ``bearer_scope``
# and accepts only keys carrying that scope; 18 and 19 accept the global MCP key as base
# itself does, and reject the argument on a route.
BEARER_ROUTE_KWARGS = {"bearer_scope": API_KEY_SCOPE_FOR_MCP} if ODOO_MAJOR >= 20 else {}


def max_api_key_duration_days(user):
    """Return the maximum lifetime of an API key of ``user`` in days (rule of Odoo base).

    The longest duration allowed by the groups of the user, at least one day. Odoo 19 renamed
    ``groups_id`` to ``all_group_ids`` on ``res.users``.
    """
    groups_field = "all_group_ids" if "all_group_ids" in user._fields else "groups_id"
    return max(user[groups_field].mapped("api_key_duration")) or 1.0


def get_config_parameter(env, key, default=False):
    """Return the value stored for the system parameter ``key``, or ``default`` when unset.

    Odoo 20 removed ``get_param`` and ``set_param`` from ``ir.config_parameter`` and replaced
    them by typed accessors (``ir_config_parameter.py:66-129``); ``get_str`` answers the
    stored text. Odoo 18 and 19 answer it through ``get_param`` (``:60``).
    """
    icp = env["ir.config_parameter"].sudo()
    if ODOO_MAJOR >= 20:
        return icp.get_str(key, default)
    return icp.get_param(key, default)


def set_config_parameter(env, key, value):
    """Store ``value`` as the text of the system parameter ``key`` (see ``get_config_parameter``)."""
    icp = env["ir.config_parameter"].sudo()
    if ODOO_MAJOR >= 20:
        return icp.set_str(key, value)
    return icp.set_param(key, value)
