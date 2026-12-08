# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Automatic description of an installed module, built from the registry.

Fills a ``mcp.json``-shaped dict with the models the module defines or extends, their own
fields and states, the ``type="object"`` buttons of their form views, their reports and the
groups of the module. Workflows, integrations, examples and dependencies are not inferred.
"""

import logging
import re

from lxml import etree
from odoo.exceptions import UserError
from odoo.tools import html2plaintext

from odoo import _, api, models

from .mcp_module_description import running_series

_logger = logging.getLogger(__name__)

MAX_DESCRIPTION = 2000
MAX_KEY_FIELDS = 12
IDENTIFIER_FIELDS = ("name", "ref", "code")
TECHNICAL_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
# Tags that start a nested view inside a form; buttons below them belong to another model.
VIEW_TAGS = ("form", "list", "tree", "kanban", "calendar", "graph", "pivot")
# A button label mentioning one of these asks the user for a confirmation.
DESTRUCTIVE_VERBS = ("cancel", "delete", "archive", "reset", "unlink", "void")


def in_modules(modules, module_name):
    """Return whether ``module_name`` is one of the comma-separated ``modules`` of a model or field."""
    return module_name in [name.strip() for name in (modules or "").split(",")]


def _unique_name(base, used):
    """Return ``base``, or ``base_2``, ``base_3``... when already ``used``."""
    name, counter = base, 1
    while name in used:
        counter += 1
        name = f"{base}_{counter}"
    used.add(name)
    return name


def xml_id_of(record):
    """Return the first xml id of ``record`` (``module.name``) or ``None`` (``_get_external_ids``)."""
    xml_ids = record._get_external_ids()
    return next(iter(xml_ids.get(record.id) or xml_ids.get(record._origin.id) or []), None)


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    def mcp_inspect(self):
        """Return the automatic description of this installed module."""
        self.ensure_one()
        if self.state != "installed":
            raise UserError(
                _(
                    "Module %(name)s is not installed (state: %(state)s).",
                    name=self.name,
                    state=self.state,
                )
            )
        return self._mcp_auto_description(self.name)

    @api.model
    def _mcp_auto_description(self, module_name):
        """Return the ``mcp.json``-shaped description of ``module_name`` built from the registry.

        Structural metadata only (models, fields, views, reports, groups), read with ``sudo()``
        because it carries no business data; the model-level method does not check the state.
        """
        module = self.sudo().search([("name", "=", module_name)], limit=1)
        objects = self._mcp_business_objects(module_name)
        model_names = [obj["model"] for obj in objects]
        data = {
            "schema_version": 1,
            "module": module_name,
            "summary": module.shortdesc or module_name,
            "description": html2plaintext(module.description or "").strip()[:MAX_DESCRIPTION],
            "min_odoo_version": running_series(),
            "tags": [module_name],
            "depends": [],
            "business_objects": objects,
            "workflows": [],
            "actions": self._mcp_actions(model_names, module_name),
            "reports": self._mcp_reports(module_name, model_names),
            "integrations": [],
            "permissions": self._mcp_permissions(module_name),
            "examples": [],
        }
        return self.env["mcp.module.description"]._normalize(data)

    @api.model
    def _mcp_business_objects(self, module_name):
        """Return every model whose ``modules`` include ``module_name``."""
        objects = []
        for model in self.env["ir.model"].sudo().search([]):
            if not in_modules(model.modules, module_name):
                continue
            names = set(model.field_id.mapped("name"))
            objects.append(
                {
                    "model": model.model,
                    "purpose": model.name,
                    "identifiers": [name for name in IDENTIFIER_FIELDS if name in names],
                    "key_fields": self._mcp_key_fields(model, module_name),
                    "states": self._mcp_states(model.model),
                }
            )
        return sorted(objects, key=lambda obj: obj["model"])

    @staticmethod
    def _mcp_key_fields(model, module_name):
        """Return up to 12 fields of the model that ``module_name`` defines or extends."""
        fields = sorted(
            (field for field in model.field_id if in_modules(field.modules, module_name)),
            key=lambda field: field.name,
        )
        return [
            {
                "name": field.name,
                "type": field.ttype,
                "purpose": field.field_description,
                "required": field.required,
            }
            for field in fields[:MAX_KEY_FIELDS]
        ]

    def _mcp_states(self, model_name):
        """Return the static selection of the ``state`` field of ``model_name`` as name/label pairs."""
        records = self.env.get(model_name)
        field = records._fields.get("state") if records is not None else None
        if field is None or field.type != "selection" or not field.selection:
            return []
        selection = field.selection
        if callable(selection):
            return []
        return [
            {"name": value, "label": label}
            for value, label in selection
            if isinstance(value, str) and isinstance(label, str)
        ]

    @api.model
    def _mcp_actions(self, model_names, module_name):
        """Return the ``type="object"`` buttons of the form views of ``model_names``.

        Only views owned by ``module_name`` (first part of their xml id) count: a
        button added by another module belongs to that module. Views without an
        xml id (database-only) belong to no module.
        """
        actions = {}
        views = (
            self.env["ir.ui.view"]
            .sudo()
            .search([("type", "=", "form"), ("model", "in", model_names)])
        )
        for view in views:
            if (xml_id_of(view) or "").partition(".")[0] != module_name:
                continue
            root = self._mcp_view_root(view)
            if root is None:
                continue
            for button in root.iter("button"):
                if button.get("type") != "object":
                    continue
                name = button.get("name") or ""
                if name.startswith("_") or not TECHNICAL_NAME.match(name):
                    continue
                nested = next(button.iterancestors(VIEW_TAGS), None)
                if nested is not None and nested is not root:
                    continue
                key = (view.model, name)
                if key in actions:
                    continue
                actions[key] = self._mcp_button_action(view.model, name, button)
        return [actions[key] for key in sorted(actions)]

    @staticmethod
    def _mcp_button_action(model, name, button):
        title = button.get("string") or button.get("title") or name
        confirmation = any(verb in title.lower() for verb in DESTRUCTIVE_VERBS)
        return {
            "name": name,
            "title": title,
            "description": f"Button '{title}' on the {model} form; calls {name}",
            "model": model,
            "method": name,
            "confirmation_required": confirmation,
            "destructive": False,
            "idempotent": False,
        }

    @staticmethod
    def _mcp_view_root(view):
        """Return the parsed root of ``view``; ``arch_db`` is ``Text`` (18) or ``Json`` (19/20)."""
        arch = view.arch_db
        if isinstance(arch, dict):  # Json field: translations keyed by language code
            arch = next((value for value in arch.values() if isinstance(value, str)), None)
        if not isinstance(arch, str) or not arch.strip():
            return None
        try:
            return etree.fromstring(arch.encode("utf-8"))
        except etree.XMLSyntaxError as exc:
            _logger.warning("MCP: skipping malformed view %s (id %s): %s", view.name, view.id, exc)
            return None

    @api.model
    def _mcp_reports(self, module_name, model_names):
        """Return the reports of the module on the models it defines or extends."""
        reports = []
        used = set()
        for report in self.env["ir.actions.report"].sudo().search([("model", "in", model_names)]):
            xml_id = xml_id_of(report)
            if not xml_id or not xml_id.startswith(f"{module_name}."):
                continue
            xml_module, xml_name = xml_id.split(".", 1)
            base = re.sub(r"[^a-z0-9_]", "_", xml_name.lower())
            if not TECHNICAL_NAME.match(base):
                base = f"r_{base}" if base else "report"
            name = _unique_name(base, used)
            reports.append(
                {
                    "name": name,
                    "report_ref": xml_id,
                    "report_type": report.report_type,
                    "model": report.model,
                }
            )
        return sorted(reports, key=lambda report: report["name"])

    @api.model
    def _mcp_permissions(self, module_name):
        """Return the groups declared by ``module_name`` with their xml ids."""
        permissions = []
        for group in self.env["res.groups"].sudo().with_context(active_test=False).search([]):
            xml_id = xml_id_of(group)
            if xml_id and xml_id.startswith(f"{module_name}."):
                permissions.append({"name": group.name, "xml_id": xml_id})
        return sorted(permissions, key=lambda permission: permission["name"])
