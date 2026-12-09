# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""The MCP groups: filed under the ``MCP Server`` application on every supported version."""

from odoo import api, models

CATEGORY_XMLID = "mcp_server_multiplataform.module_category_mcp"
GROUP_XMLIDS = (
    "mcp_server_multiplataform.group_mcp_user",
    "mcp_server_multiplataform.group_mcp_admin",
)
PRIVILEGE_XMLID = "mcp_server_multiplataform.privilege_mcp"


class ResGroups(models.Model):
    _inherit = "res.groups"

    @api.model
    def _mcp_set_application(self):
        """File the MCP groups under ``MCP Server``; called from ``security/security.xml``.

        The link cannot be a plain ``<field>`` of the data file on the three versions: Odoo 19
        replaced ``res.groups.category_id`` (an ``ir.module.category``) with ``privilege_id``
        (a ``res.groups.privilege`` that is itself filed under an ``ir.module.category``), and
        a record of an unknown field stops the installation.
        """
        category = self.env.ref(CATEGORY_XMLID)
        groups = self.env.ref(GROUP_XMLIDS[0]) | self.env.ref(GROUP_XMLIDS[1])
        if "privilege_id" not in self._fields:
            groups.write({"category_id": category.id})
            return
        # Loaded like a record of the data file: the privilege has an XML id (so it is removed
        # with the module) and its values are updated on upgrade.
        privilege = self.env["res.groups.privilege"]._load_records(
            [
                {
                    "xml_id": PRIVILEGE_XMLID,
                    "values": {"name": category.name, "category_id": category.id},
                }
            ],
            True,
        )
        groups.write({"privilege_id": privilege.id})
