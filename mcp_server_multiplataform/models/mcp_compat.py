# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Runtime helpers that hide the differences between Odoo 18, 19 and 20."""

from odoo import release

# Odoo 20 requires a scope on every API key and compares it exactly when a bearer token is
# checked (``_check_apikey_credentials``: ``scope = %(scope)s``). Odoo 18 and 19 accept a
# global key (no scope) and match it for any requested scope (``scope IS NULL OR scope = %s``).
# MCP keys therefore carry ``mcp_multiplat`` on 20 and no scope on 18 and 19.
API_KEY_SCOPE_FOR_MCP = "mcp_multiplat" if release.version_info >= (20, 0) else None


def max_api_key_duration_days(user):
    """Return the maximum lifetime of an API key of ``user`` in days (rule of Odoo base).

    The longest duration allowed by the groups of the user, at least one day. Odoo 19 renamed
    ``groups_id`` to ``all_group_ids`` on ``res.users``.
    """
    groups_field = "all_group_ids" if "all_group_ids" in user._fields else "groups_id"
    return max(user[groups_field].mapped("api_key_duration")) or 1.0
