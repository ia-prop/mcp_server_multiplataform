# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Access rights and record rules of the module, loaded with the security model of the running version.

Odoo 18 and 19 keep them apart: ``ir.model.access`` (one row per model and group with four
permission flags) and ``ir.rule`` (a domain, optionally limited to groups). Odoo 20 replaced
both by ``ir.access``: one row per model and group that carries both the operations and the
domain of the records they apply to. The matrix below is therefore loaded as one record per
entry on 18 and 19, and on 20 as one record per access rule, where every record rule is folded
into the access of its group and keeps its XML id on that record.
"""

from odoo import api, models

MODULE = "mcp_server_multiplataform"

# What a group may do on a model, before its record rules: one row per model and group.
# ``model`` and ``group`` are the XML ids of the ir.model and of the res.groups records.
ACCESS_RULES = (
    {
        "xmlid": "access_mcp_scope_user",
        "name": "mcp.scope user",
        "model": "model_mcp_scope",
        "group": "group_mcp_user",
        "read": True,
        "write": False,
        "create": False,
        "unlink": False,
    },
    {
        "xmlid": "access_mcp_scope_admin",
        "name": "mcp.scope admin",
        "model": "model_mcp_scope",
        "group": "group_mcp_admin",
        "read": True,
        "write": True,
        "create": True,
        "unlink": True,
    },
    {
        "xmlid": "access_mcp_key_policy_user",
        "name": "mcp.key.policy user",
        "model": "model_mcp_key_policy",
        "group": "group_mcp_user",
        "read": True,
        "write": True,
        "create": True,
        "unlink": True,
    },
    # An administrator reaches this model through the access of the MCP users on 18 and 19
    # (the group implies it); on 20 the row carries the full access of the administrator rule.
    {
        "xmlid": "access_mcp_key_policy_admin",
        "name": "mcp.key.policy admin",
        "model": "model_mcp_key_policy",
        "group": "group_mcp_admin",
        "read": True,
        "write": True,
        "create": True,
        "unlink": True,
    },
    {
        "xmlid": "access_mcp_permission_user",
        "name": "mcp.permission user",
        "model": "model_mcp_permission",
        "group": "group_mcp_user",
        "read": True,
        "write": False,
        "create": False,
        "unlink": False,
    },
    {
        "xmlid": "access_mcp_permission_admin",
        "name": "mcp.permission admin",
        "model": "model_mcp_permission",
        "group": "group_mcp_admin",
        "read": True,
        "write": True,
        "create": True,
        "unlink": True,
    },
    {
        "xmlid": "access_mcp_action_user",
        "name": "mcp.action user",
        "model": "model_mcp_action",
        "group": "group_mcp_user",
        "read": True,
        "write": False,
        "create": False,
        "unlink": False,
    },
    {
        "xmlid": "access_mcp_action_admin",
        "name": "mcp.action admin",
        "model": "model_mcp_action",
        "group": "group_mcp_admin",
        "read": True,
        "write": True,
        "create": True,
        "unlink": True,
    },
    {
        "xmlid": "access_mcp_audit_log_admin",
        "name": "mcp.audit.log admin (read only)",
        "model": "model_mcp_audit_log",
        "group": "group_mcp_admin",
        "read": True,
        "write": False,
        "create": False,
        "unlink": False,
    },
    {
        "xmlid": "access_mcp_key_wizard_user",
        "name": "mcp.key.wizard user",
        "model": "model_mcp_key_wizard",
        "group": "group_mcp_user",
        "read": True,
        "write": True,
        "create": True,
        "unlink": True,
    },
)

# Which records of a model the group may reach with the operations of its access rule. The
# domain is evaluated as the current user, so ``user`` is available. Every rule is bound to a
# group and has an access rule for the same model and group.
RECORD_RULES = (
    {
        "xmlid": "rule_mcp_key_policy_user",
        "name": "MCP key policy: own keys",
        "model": "model_mcp_key_policy",
        "group": "group_mcp_user",
        "domain": '[("apikey_id.user_id", "=", user.id)]',
    },
    {
        "xmlid": "rule_mcp_key_policy_admin",
        "name": "MCP key policy: every key",
        "model": "model_mcp_key_policy",
        "group": "group_mcp_admin",
        "domain": '[(1, "=", 1)]',
    },
    {
        "xmlid": "rule_mcp_permission_user",
        "name": "MCP permission: global lines and lines of own keys",
        "model": "model_mcp_permission",
        "group": "group_mcp_user",
        "domain": '["|", ("policy_id", "=", False), ("policy_id.apikey_id.user_id", "=", user.id)]',
    },
    {
        "xmlid": "rule_mcp_permission_admin",
        "name": "MCP permission: every line",
        "model": "model_mcp_permission",
        "group": "group_mcp_admin",
        "domain": '[(1, "=", 1)]',
    },
    {
        "xmlid": "rule_mcp_key_wizard_user",
        "name": "MCP key wizard: own records only",
        "model": "model_mcp_key_wizard",
        "group": "group_mcp_user",
        "domain": '[("create_uid", "=", user.id)]',
    },
)


def _operation(entry):
    """The ``ir.access`` operation of an access rule.

    Odoo 20 names the operations as the initials of create, read, update and delete in that
    order (``crud``, ``ru``, ``r``, ...).
    """
    operation = (
        ("c" if entry["create"] else "")
        + ("r" if entry["read"] else "")
        + ("u" if entry["write"] else "")
        + ("d" if entry["unlink"] else "")
    )
    if not operation:
        raise ValueError(f"{entry['xmlid']}: the access rule grants no operation")
    return operation


class ResGroups(models.Model):
    _inherit = "res.groups"

    @api.model
    def _mcp_load_security(self):
        """Load the access rights and record rules; called from ``security/security.xml``.

        On Odoo 20 a record rule is folded into the access rule of its model and group: rows
        with a group are permissions combined with OR, so a group row without domain next to
        the rule of the same group would grant every record. On 18 and 19 each entry is its
        own record, as with a CSV and XML data file.
        """
        if "ir.access" in self.env:
            self._mcp_load_access()
        else:
            self._mcp_load_access_and_rules()

    @api.model
    def _mcp_load_access_and_rules(self):
        """Odoo 18 and 19: one ``ir.model.access`` per access rule, one ``ir.rule`` per rule."""
        self.env["ir.model.access"]._load_records(
            [
                {
                    "xml_id": f"{MODULE}.{entry['xmlid']}",
                    "values": {
                        "name": entry["name"],
                        "model_id": self.env.ref(f"{MODULE}.{entry['model']}").id,
                        "group_id": self._mcp_group(entry).id,
                        "perm_read": entry["read"],
                        "perm_write": entry["write"],
                        "perm_create": entry["create"],
                        "perm_unlink": entry["unlink"],
                    },
                }
                for entry in ACCESS_RULES
            ],
            True,
        )
        self.env["ir.rule"]._load_records(
            [
                {
                    "xml_id": f"{MODULE}.{entry['xmlid']}",
                    "values": {
                        "name": entry["name"],
                        "model_id": self.env.ref(f"{MODULE}.{entry['model']}").id,
                        "groups": [(6, 0, self._mcp_group(entry).ids)],
                        "domain_force": entry["domain"],
                    },
                }
                for entry in RECORD_RULES
            ],
            True,
        )

    @api.model
    def _mcp_load_access(self):
        """Odoo 20: one ``ir.access`` per access rule; a rule becomes the domain of its row."""
        rules = {(entry["model"], entry["group"]): entry for entry in RECORD_RULES}
        # A rule is only the domain of the access of its model and group: it needs that access.
        for key in rules.keys() - {(entry["model"], entry["group"]) for entry in ACCESS_RULES}:
            raise ValueError(f"{rules[key]['xmlid']}: no access rule for its model and group")
        accesses = self.env["ir.access"]._load_records(
            [
                {
                    "xml_id": f"{MODULE}.{entry['xmlid']}",
                    "values": {
                        "name": entry["name"],
                        "model_id": self.env.ref(f"{MODULE}.{entry['model']}").id,
                        "group_id": self._mcp_group(entry).id,
                        "operation": _operation(entry),
                        "domain": rules.get((entry["model"], entry["group"]), {}).get(
                            "domain", False
                        ),
                    },
                }
                for entry in ACCESS_RULES
            ],
            True,
        )
        # every rule keeps its XML id, on the access record that carries its domain
        for access, entry in zip(accesses, ACCESS_RULES, strict=True):
            rule = rules.get((entry["model"], entry["group"]))
            if rule:
                self.env["ir.model.data"]._update_xmlids(
                    [{"xml_id": f"{MODULE}.{rule['xmlid']}", "record": access, "noupdate": False}],
                    True,
                )

    def _mcp_group(self, entry):
        """The ``res.groups`` record of the entry (an empty recordset for a global rule)."""
        return self.env.ref(f"{MODULE}.{entry['group']}") if entry["group"] else self.browse()
