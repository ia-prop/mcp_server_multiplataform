# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP executor: runs one operation of a key policy with scope, permission and audit checks."""

import json
import logging
import re
import time
import uuid

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import get_config_parameter
from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import html2plaintext

from odoo import api, models

_logger = logging.getLogger(__name__)

MAX_TEXT = 500
# Parts of a key name that mark a secret, compared after lowercasing and reading ``-`` and
# spaces as ``_`` (``X-Api-Key`` reads as ``x_api_key``).
SENSITIVE_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "apikey",
    "api_key",
    "access_key",
    "private_key",
    "credential",
    "authorization",
)
LIMIT_PARAMS = "mcp_server_multiplataform.%s_limit"
DEFAULT_LIMITS = {"default": 25, "max": 100}

CONFIRMED_OPERATIONS = {
    "invoice_post",
    "invoice_register_payment",
    "invoice_reverse",
    "invoice_send",
    "invoice_edi_send",
    "invoice_edi_cancel",
}

# Operation -> scope code required on the key policy; ``None`` means the scope of the action.
OPERATION_SCOPES = {
    "capabilities": None,
    "search_read": "read",
    "read": "read",
    "count": "read",
    "create": "write",
    "write": "write",
    "unlink": "write",
    "call_action": None,
    "modules_list": "read",
    "module_describe": "read",
    "capability_find": "read",
    "description_draft": "admin",
    "register_actions_from_description": "admin",
    "invoice_create_draft": "billing",
    "invoice_review": "read",
    "invoice_status": "read",
    "invoice_pdf": "read",
    "invoice_post": "billing",
    "invoice_register_payment": "billing",
    "invoice_reverse": "billing",
    "invoice_send": "billing",
    "invoice_edi_supported": "read",
    "invoice_edi_status": "read",
    "invoice_edi_download": "read",
    "invoice_edi_send": "billing",
    "invoice_edi_cancel": "billing",
}
# Operations on the installed modules and their descriptions: the scope of the key is the
# only gate, there is no model and no permission line. The three that take a ``module``
# audit it in place of a model.
MODULE_OPERATIONS = frozenset(
    {
        "modules_list",
        "module_describe",
        "capability_find",
        "description_draft",
        "register_actions_from_description",
    }
)
# Invoice lifecycle operations handled by ``mcp.invoice.service``.
INVOICE_OPERATIONS = frozenset(
    {
        "invoice_create_draft",
        "invoice_review",
        "invoice_status",
        "invoice_pdf",
        "invoice_post",
        "invoice_register_payment",
        "invoice_reverse",
        "invoice_send",
    }
)
# Multi-country electronic invoicing operations handled by ``mcp.edi.service``.
EDI_OPERATIONS = frozenset(
    {
        "invoice_edi_supported",
        "invoice_edi_status",
        "invoice_edi_download",
        "invoice_edi_send",
        "invoice_edi_cancel",
    }
)
# ``mcp.action.source`` of an action registered from a description; its registry name is
# ``<module>_<action>`` so that two modules cannot collide.
REGISTERED_SOURCE = "module"
DEFAULT_MATCHES = 10
MAX_MATCHED = 5
MAX_INDEX_TEXT = 1000
# Searchable tokens of a capability query: lowercase runs of 3 or more alphanumeric characters.
TOKEN_PATTERN = re.compile(r"[^\W_]{3,}")
# Weight of a text of the capability index: a token found in it scores that much.
WEIGHT_TEXT = 1  # summaries, purposes, descriptions, examples
WEIGHT_NAME = 2  # tags, model names and their descriptions
WEIGHT_ACTION = 3  # action names and titles
# Operation -> permission operation checked on the key; ``call_action`` checks the
# permission of the action.
OPERATION_PERMISSIONS = {
    "read": "read",
    "search_read": "read",
    "count": "read",
    "create": "create",
    "write": "write",
    "unlink": "unlink",
    "call_action": "action",
}
# Permission operations covered by ``policy.all_models``; ``unlink`` and ``action`` always
# require an explicit permission line.
ALL_MODELS_OPERATIONS = frozenset({"read", "create", "write"})
# Model prefixes excluded from ``policy.all_models`` (credentials, system and configuration).
BLOCKED_MODEL_PREFIXES = (
    "ir.",
    "mcp.",
    "base.",
    "auth",
    "res.users",
    "res.groups",
    "res.config",
    "payment.provider",
    "fetchmail.",
    "iap.",
    "certificate.",
)


def _is_blocked_model(model):
    """Return whether ``model`` (BaseModel or model name) is excluded from ``all_models``."""
    if isinstance(model, models.BaseModel):
        if bool(getattr(model, "_transient", False)) or bool(getattr(model, "_abstract", False)):
            return True
        name = model._name
    else:
        name = str(model or "")
    if not name:
        return True
    return name.startswith(BLOCKED_MODEL_PREFIXES) or name.endswith(".config")
# Methods an action may never call: they bypass the record set, the ``read`` line or the
# access rules.
ACTION_DENYLIST = frozenset(
    {
        "browse",
        "copy",
        "create",
        "env",
        "exists",
        "fetch",
        "filtered",
        "load",
        "mapped",
        "name_create",
        "name_search",
        "read",
        "read_group",
        "search",
        "search_count",
        "search_fetch",
        "search_read",
        "sorted",
        "sudo",
        "unlink",
        "update",
        "with_company",
        "with_context",
        "with_env",
        "with_prefetch",
        "with_su",
        "with_user",
        "write",
    }
)


def _int_or_none(value):
    """Return ``value`` as an int, or None when it is not a plain integer."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _is_str(value):
    """Return whether ``value`` is a string."""
    return isinstance(value, str)


def _is_bool(value):
    """Return whether ``value`` is a plain boolean."""
    return isinstance(value, bool)


def _is_str_list(value):
    """Return whether ``value`` is a list of strings."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_id_list(value):
    """Return whether ``value`` is a list of plain integers."""
    return isinstance(value, list) and all(_int_or_none(item) is not None for item in value)


def _is_uint(value):
    """Return whether ``value`` is a plain integer greater than or equal to 0."""
    return _int_or_none(value) is not None and value >= 0


def _is_number(value):
    """Return whether ``value`` is an int or float, but not a bool."""
    return not isinstance(value, bool) and isinstance(value, (int, float))


# Optional parameter -> (type or callable check, description used in the error message).
PARAMETER_TYPES = (
    ("model", _is_str, "a model name"),
    ("action", _is_str, "an action name"),
    ("fields", _is_str_list, "a list of field names"),
    ("domain", list, "a list (an Odoo domain)"),
    ("ids", _is_id_list, "a list of record ids"),
    ("order", _is_str, "a string"),
    ("limit", _is_uint, "a positive integer"),
    ("offset", _is_uint, "a positive integer"),
    ("kwargs", dict, "an object of keyword arguments"),
    ("values", dict, "an object of field values"),
    ("module", _is_str, "a module name"),
    ("query", _is_str, "a string"),
    ("overwrite", _is_bool, "a boolean"),
    ("invoice_id", _is_uint, "a positive integer"),
    ("move_type", _is_str, "a string"),
    ("partner_id", _is_uint, "a positive integer"),
    ("invoice_date", _is_str, "a string"),
    ("invoice_date_due", _is_str, "a string"),
    ("lines", list, "a list"),
    ("dry_run", _is_bool, "a boolean"),
    ("confirmed", _is_bool, "a boolean"),
    ("idempotency_key", _is_str, "a string"),
    ("email_to", _is_str, "a string"),
    ("subject", _is_str, "a string"),
    ("payment_date", _is_str, "a string"),
    ("memo", _is_str, "a string"),
    ("amount", _is_number, "a number"),
    ("journal_id", _is_uint, "a positive integer"),
    ("currency_id", _is_uint, "a positive integer"),
    ("ref", _is_str, "a string"),
    ("reason", _is_str, "a string"),
    ("date", _is_str, "a string"),
    ("cancellation_type", _is_str, "a string"),
    ("replacement_uuid", _is_str, "a string"),
    ("file_format", _is_str, "a string"),
    ("adapter", _is_str, "a string"),
)


def _check_parameter_types(payload):
    """Raise ``invalid_request`` when an optional parameter of ``payload`` has a wrong type."""
    for name, check, expected in PARAMETER_TYPES:
        value = payload.get(name)
        if value is not None and not (
            isinstance(value, check) if isinstance(check, type) else check(value)
        ):
            raise McpError("invalid_request", f"{name} must be {expected}.", 400)


def _record_ids(value):
    """Return ``value`` as a list of record ids, or raise ``invalid_request``."""
    ids = [] if value is None else value
    if not isinstance(ids, list) or any(_int_or_none(record_id) is None for record_id in ids):
        raise McpError("invalid_request", "ids must be a list of record ids.", 400)
    return ids


def capability_tokens(query):
    """Return the searchable tokens of ``query`` (see ``TOKEN_PATTERN``)."""
    return TOKEN_PATTERN.findall((query or "").lower())


def capability_score(texts, tokens):
    """Return ``(score, matched_texts)`` of one module for the ``tokens`` of a query.

    ``texts`` lists ``(text, weight)`` pairs. Every token scores once, with the weight of
    its best text; the matched texts (those holding a token) are ordered by weight, then
    by position, up to ``MAX_MATCHED`` and without duplicates.
    """
    lowered = [(text.lower(), weight) for text, weight in texts]
    score = sum(
        max((weight for text, weight in lowered if token in text), default=0)
        for token in set(tokens)
    )
    hits = [
        (original, weight)
        for (text, weight), (original, _) in zip(lowered, texts, strict=True)
        if any(token in text for token in tokens)
    ]
    hits.sort(key=lambda hit: -hit[1])  # stable: equal weights keep their order
    return score, list(dict.fromkeys(original for original, _ in hits))[:MAX_MATCHED]


def description_texts(description):
    """Return the ``(text, weight)`` pairs of a curated or own ``description``."""
    texts = [(description.get("summary"), WEIGHT_TEXT)]
    texts += [(tag, WEIGHT_NAME) for tag in description.get("tags") or []]
    texts += [
        (obj.get("purpose"), WEIGHT_TEXT) for obj in description.get("business_objects") or []
    ]
    for action in description.get("actions") or []:
        texts += [
            (action.get("name"), WEIGHT_ACTION),
            (action.get("title"), WEIGHT_ACTION),
            (action.get("description"), WEIGHT_TEXT),
        ]
    texts += [
        (report.get("description"), WEIGHT_TEXT) for report in description.get("reports") or []
    ]
    texts += [(example.get("ask"), WEIGHT_TEXT) for example in description.get("examples") or []]
    return [(text, weight) for text, weight in texts if isinstance(text, str) and text]


class McpExecutor(models.AbstractModel):
    _name = "mcp.executor"
    _description = "MCP Operation Executor"

    @api.private
    @api.model
    def dispatch(self, policy, payload, request_id=None):
        """Run the operation of ``payload`` for the key ``policy`` and return the ``result``.

        Every failure raises ``McpError`` (with ``request_id`` attached) and, success or
        failure, exactly one audit entry is written with the request id returned by the
        controller. The text of an unexpected failure stays in the log and in the audit
        entry; the controller answers a generic message with the request id.
        """
        policy = policy.sudo()
        request_id = request_id or uuid.uuid4().hex
        started = time.time()
        info = {"operation": None, "model": None, "action_name": None, "res_id": None}
        error = None
        result = None
        try:
            result = self._run(policy, payload, info)
        except McpError as mcp_error:
            error = mcp_error
        except Exception as exc:  # noqa: BLE001 - any other failure is reported, never hidden
            error = self._unexpected_error(exc, request_id)
        self._audit(policy, payload, request_id, info, started, result, error)
        if error:
            error.request_id = request_id
            raise error
        return result

    @api.model
    def _unexpected_error(self, exc, request_id):
        """Log ``exc`` with its traceback and return its 500 error, internal for the client."""
        _logger.error(
            "MCP request %s failed with %s: %s",
            request_id,
            type(exc).__name__,
            exc,
            exc_info=exc,
        )
        return McpError("unexpected_error", f"{type(exc).__name__}: {exc}", 500, internal=True)

    def _run(self, policy, payload, info):
        """Apply the scope, permission and model checks, then run the operation."""
        operation = payload.get("operation")
        if not isinstance(operation, str) or operation not in OPERATION_SCOPES:
            raise McpError("invalid_request", f"Unknown operation {operation!r}.", 400)
        info["operation"] = operation
        _check_parameter_types(payload)
        action = self.env["mcp.action"]
        if operation == "call_action":
            action = self._find_action(payload.get("action"))
            info["action_name"] = action.name
            info["model"] = action.model
            scope_code = action.scope_id.code
        elif operation in INVOICE_OPERATIONS:
            info["model"] = "account.move"
            info["res_id"] = payload.get("invoice_id")
            scope_code = OPERATION_SCOPES[operation]
        elif operation in EDI_OPERATIONS:
            info["model"] = "account.move" if operation != "invoice_edi_supported" else None
            info["res_id"] = payload.get("invoice_id")
            scope_code = OPERATION_SCOPES[operation]
        else:
            # A module operation audits the module it works on in place of a model.
            info["model"] = payload.get("module" if operation in MODULE_OPERATIONS else "model")
            scope_code = OPERATION_SCOPES[operation]
        self._check_scope(policy, scope_code)
        
        # Confirmation required check
        if operation in CONFIRMED_OPERATIONS:
            if not payload.get("confirmed") and not (operation == "invoice_post" and payload.get("dry_run")):
                raise McpError(
                    "confirmation_required", 
                    f"The action {operation!r} requires the confirmation of the user.", 
                    409,
                    details={"operation": operation, "invoice_id": payload.get("invoice_id")}
                )

        if operation == "capabilities":
            return self._capabilities(policy)
        if payload.get("idempotency_key"):
            cached = self.env["mcp.idempotency.record"].get_result(
                payload["idempotency_key"], policy.user_id.id, operation
            )
            if cached is not None:
                info["res_id"] = (
                    cached.get("id") or cached.get("invoice_id") or cached.get("credit_note_id")
                )
                return cached
        # Every operation runs as the user of the key, never with the rights of the request.
        # ``mcp_request`` lets a business module tell an AI request from a person's one.
        env = self.env(
            user=policy.user_id.id, su=False, context={**self.env.context, "mcp_request": True}
        )
        if (
            operation in MODULE_OPERATIONS
            or operation in INVOICE_OPERATIONS
            or operation in EDI_OPERATIONS
        ):
            # Structural metadata and service operations: no model, no permission line.
            target = env
        else:
            model_name = info["model"]
            if not isinstance(model_name, str) or model_name not in self.env:
                raise McpError("not_found", f"Unknown model {model_name!r}.", 404)
            self._check_permission(
                policy, model_name, OPERATION_PERMISSIONS[operation], info["action_name"]
            )
            info["all_models"] = bool(policy.all_models)
            target = env[model_name]
        try:
            # A savepoint keeps the cursor usable for the audit entry after a database error.
            with self.env.cr.savepoint():
                if payload.get("idempotency_key") and not payload.get("dry_run"):
                    # Released with the savepoint when the operation fails.
                    self.env["mcp.idempotency.record"].reserve(
                        payload["idempotency_key"], policy.user_id.id, operation
                    )
                if operation == "call_action":
                    result = self._call_action(target, action, payload, info)
                elif operation in INVOICE_OPERATIONS:
                    result = self._run_invoice(target, operation, payload, info)
                elif operation in EDI_OPERATIONS:
                    result = self._run_edi(target, operation, payload, info)
                else:
                    result = getattr(self, f"_{operation}")(target, payload, info)
                if payload.get("idempotency_key") and not payload.get("dry_run"):
                    self.env["mcp.idempotency.record"].store_result(
                        payload["idempotency_key"],
                        policy.user_id.id,
                        operation,
                        result,
                        model=info.get("model"),
                        res_id=info.get("res_id"),
                    )
                return result
        except McpError:
            raise
        except AccessError as exc:
            raise McpError("access_error", str(exc), 403) from exc
        except (ValidationError, UserError) as exc:
            # a business validation message is meant for the user
            raise McpError("validation_error", str(exc), 400) from exc
        except ValueError as exc:
            # The ORM raises ValueError on a bad domain or an unknown field name: the detail
            # goes to the audit entry, the client only learns that its parameters are invalid.
            raise McpError("invalid_request", str(exc), 400, internal=True) from exc

    def _check_scope(self, policy, code):
        """Raise ``scope_required`` unless the policy grants the scope ``code`` (any scope if None)."""
        if code is None:
            if not policy.scope_ids:
                raise McpError("scope_required", "This key has no scope.", 403)
            return
        if not policy.has_scope(code):
            raise McpError("scope_required", f"This key lacks the '{code}' scope", 403)

    def _check_permission(self, policy, model, operation, action_name=None):
        """Raise ``permission_denied`` unless a permission line or ``all_models`` grants it."""
        permissions = policy.sudo().effective_permissions()
        if permissions.allows(model, operation, action_name):
            return
        if (
            policy.all_models
            and operation in ALL_MODELS_OPERATIONS
            and model in self.env
            and not _is_blocked_model(self.env[model])
        ):
            return
        target = f"{operation} on {model!r}"
        if action_name:
            target += f" with action {action_name!r}"
        raise McpError("permission_denied", f"This key may not {target}.", 403)

    @staticmethod
    def _can_read_model(model):
        """Return whether the current environment user has read access on ``model``."""
        if hasattr(model, "has_access"):
            return bool(model.has_access("read"))
        return bool(model.check_access_rights("read", raise_exception=False))

    def _safe_fields(self, model, requested_fields, default_all=True):
        """Reject sensitive requested fields or return all non-sensitive accessible fields."""
        if requested_fields:
            for field in requested_fields:
                if any(self._sensitive(seg.strip()) for seg in str(field).split(".")):
                    raise McpError(
                        "invalid_request",
                        f"Field {field!r} is sensitive and cannot be accessed.",
                        400,
                    )
            return requested_fields
        if default_all:
            safe = []
            for name in model.fields_get(attributes=()):
                if self._sensitive(name):
                    continue
                field = model._fields.get(name)
                if field is not None and field.relational:
                    comodel = model.env.get(field.comodel_name)
                    if comodel is not None and not self._can_read_model(comodel):
                        continue
                safe.append(name)
            return safe or ["id"]
        return []

    @staticmethod
    def _has_string_value(value):
        """Return whether a domain RHS ``value`` is a string or a sequence containing a string."""
        if isinstance(value, str):
            return True
        if isinstance(value, (list, tuple)):
            return any(isinstance(item, str) for item in value)
        return False

    def _check_field_path(
        self, model, field_path, check_blocked=False, enter_relation=False, operator=None, value=None
    ):
        """Validate ``field_path`` for sensitive segments and blocked-model traversal.

        Returns the target comodel when the path ends on a relational field (used for ``any``
        / ``not any`` sub-domains), or ``None``.
        """
        segments = str(field_path).split(".")
        for seg in segments:
            if self._sensitive(seg.strip()):
                raise McpError(
                    "invalid_request",
                    f"Field path {field_path!r} references a sensitive field.",
                    400,
                )
        current = model
        for idx, seg in enumerate(segments):
            if current is None:
                break
            field = current._fields.get(seg)
            if field is None:
                current = None
                break
            if field.relational:
                comodel_name = field.comodel_name
                comodel = current.env[comodel_name] if comodel_name in current.env else None
                target = comodel if comodel is not None else comodel_name
                if check_blocked and target is not None and _is_blocked_model(target):
                    # Any intermediate hop, ``any``/``not any`` entry, ``order`` clause,
                    # x2many leaf (queries the comodel table directly), non-FK operator
                    # (``ilike``, ``child_of``, etc.) or string RHS (triggers ``_name_search``)
                    # traverses the blocked comodel. Only plain many2one FK ID/bool checks
                    # (e.g. ``('user_id', '=', 2)`` or ``('user_id', '=', False)``) stay local.
                    traverses = (
                        idx < len(segments) - 1
                        or enter_relation
                        or field.type in ("one2many", "many2many")
                        or (
                            operator is not None
                            and (
                                operator not in ("=", "!=", "=?", "in", "not in")
                                or self._has_string_value(value)
                            )
                        )
                    )
                    if traverses:
                        raise McpError(
                            "permission_denied",
                            f"Path {field_path!r} traverses blocked model {comodel_name!r}.",
                            403,
                        )
                current = comodel
            else:
                current = None
        return current

    def _check_domain(self, model, domain, check_blocked=False):
        """Validate every field path (including ``any`` / ``not any`` sub-domains) in ``domain``."""
        for item in domain:
            if isinstance(item, str):
                continue
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                field_path, operator, value = item[0], item[1], item[2]
                op = " ".join(operator.lower().split()) if isinstance(operator, str) else ""
                is_any = op in ("any", "not any", "any!", "not any!")
                target_model = self._check_field_path(
                    model,
                    field_path,
                    check_blocked=check_blocked,
                    enter_relation=is_any,
                    operator=op,
                    value=value,
                )
                if is_any and isinstance(value, (list, tuple)):
                    self._check_domain(target_model, value, check_blocked=check_blocked)

    def _check_order(self, model, order, check_blocked=False):
        """Validate every field path in an ``order`` clause."""
        if not order:
            return
        for clause in order.split(","):
            parts = clause.strip().split()
            if not parts:
                continue
            self._check_field_path(
                model, parts[0], check_blocked=check_blocked, enter_relation=True
            )

    def _check_values(self, model, values, check_blocked=False):
        """Reject sensitive keys and (when enabled) x2many fields targeting blocked models."""
        for key, val in values.items():
            if self._sensitive(str(key).strip()):
                raise McpError(
                    "invalid_request",
                    f"Field {key!r} is sensitive and cannot be written.",
                    400,
                )
            field = model._fields.get(key) if model is not None else None
            comodel = None
            if field is not None and field.type in ("one2many", "many2many"):
                comodel_name = field.comodel_name
                comodel = model.env[comodel_name] if comodel_name in model.env else None
                target = comodel if comodel is not None else comodel_name
                if check_blocked and target is not None and _is_blocked_model(target):
                    raise McpError(
                        "permission_denied",
                        f"Field {key!r} targets blocked model {comodel_name!r}.",
                        403,
                    )
            if isinstance(val, (list, tuple)) and (
                field is None or field.type in ("one2many", "many2many")
            ):
                for cmd in val:
                    if (
                        isinstance(cmd, (list, tuple))
                        and len(cmd) >= 3
                        and not isinstance(cmd[0], bool)
                        and cmd[0] in (0, 1)
                        and isinstance(cmd[2], dict)
                    ):
                        self._check_values(comodel, cmd[2], check_blocked=check_blocked)

    def _find_action(self, name):
        """Return the active action ``name`` or raise ``not_found``."""
        action = (
            self.env["mcp.action"]
            .sudo()
            .search([("name", "=", name), ("active", "=", True)], limit=1)
        )
        if not action:
            raise McpError("not_found", f"Unknown action {name!r}.", 404)
        return action

    def _limits(self):
        """Return ``(default_limit, max_limit)`` from the system parameters, with sane defaults."""
        limits = []
        for key, fallback in DEFAULT_LIMITS.items():
            try:
                value = int(get_config_parameter(self.env, LIMIT_PARAMS % key, fallback))
            except (TypeError, ValueError):
                value = fallback
            limits.append(max(value, 1))
        return tuple(limits)

    # Operations

    def _capabilities(self, policy):
        user = policy.user_id
        scope_codes = policy.scope_ids.mapped("code")
        permissions = policy.sudo().effective_permissions()
        actions = []
        for action in self.env["mcp.action"].sudo().search([("active", "=", True)]):
            if action.scope_id.code not in scope_codes:
                continue
            if not permissions.allows(action.model, "action", action.name):
                continue
            actions.append(
                {
                    "id": action.id,
                    "name": action.name,
                    "model": action.model,
                    "method": action.method,
                    "description": action.description,
                    "scope": action.scope_id.code,
                    "confirmation_required": action.confirmation_required,
                    "destructive": action.destructive,
                    "idempotent": action.idempotent,
                }
            )
        default_limit, max_limit = self._limits()
        return {
            "user": {"id": user.id, "login": user.login, "name": user.name},
            "scopes": scope_codes,
            "all_models": bool(policy.all_models),
            "permissions": [
                {
                    "model": line.model,
                    "operation": line.operation,
                    "action": line.action_id.name or None,
                }
                for line in permissions
            ],
            "actions": actions,
            "limits": {"default_limit": default_limit, "max_limit": max_limit},
        }

    def _domain(self, payload):
        domain = payload.get("domain") or []
        if not isinstance(domain, list):
            raise McpError("invalid_request", "domain must be a list (an Odoo domain).", 400)
        return domain

    def _search_read(self, model, payload, info):
        default_limit, max_limit = self._limits()
        limit = _int_or_none(payload.get("limit"))
        if limit is None or limit < 1:
            limit = default_limit
        limit = min(limit, max_limit)
        offset = _int_or_none(payload.get("offset")) or 0
        if offset < 0:
            raise McpError("invalid_request", "offset must be a positive integer.", 400)
        check_blocked = bool(info.get("all_models"))
        order = payload.get("order")
        domain = self._domain(payload)
        self._check_domain(model, domain, check_blocked=check_blocked)
        self._check_order(model, order, check_blocked=check_blocked)
        fields = self._safe_fields(model, payload.get("fields"), default_all=True)
        total = model.search_count(domain)
        records = model.search(domain, offset=offset, limit=limit, order=order)
        return {
            "records": records.read(fields),
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def _read(self, model, payload, info):
        ids = _record_ids(payload.get("ids"))
        fields = self._safe_fields(model, payload.get("fields"), default_all=True)
        records = model.browse(ids).exists()
        info["res_id"] = ids[0] if ids else None
        return {
            "records": records.read(fields),
            "missing": [record_id for record_id in ids if record_id not in records.ids],
        }

    def _count(self, model, payload, info):
        domain = self._domain(payload)
        self._check_domain(model, domain, check_blocked=bool(info.get("all_models")))
        return {"count": model.search_count(domain)}

    def _create(self, model, payload, info):
        values = payload.get("values")
        if not isinstance(values, dict):
            raise McpError("invalid_request", "values must be an object of field values.", 400)
        self._check_values(model, values, check_blocked=bool(info.get("all_models")))
        fields = self._safe_fields(model, payload.get("fields"), default_all=False)
        record = model.create(values)
        info["res_id"] = record.id
        return {"id": record.id, "record": record.read(fields)[0] if fields else None}

    def _write(self, model, payload, info):
        ids = _record_ids(payload.get("ids"))
        values = payload.get("values")
        if not isinstance(values, dict):
            raise McpError("invalid_request", "values must be an object of field values.", 400)
        self._check_values(model, values, check_blocked=bool(info.get("all_models")))
        records = model.browse(ids).exists()
        missing = [record_id for record_id in ids if record_id not in records.ids]
        if missing:
            raise McpError("not_found", f"Records not found on {model._name}: {missing}.", 404)
        records.write(values)
        return {"updated": records.ids}

    def _unlink(self, model, payload, info):
        ids = _record_ids(payload.get("ids"))
        records = model.browse(ids).exists()
        missing = [record_id for record_id in ids if record_id not in records.ids]
        if missing:
            raise McpError("not_found", f"Records not found on {model._name}: {missing}.", 404)
        records.unlink()
        return {"deleted": records.ids}

    def _call_action(self, model, action, payload, info):
        ids = _record_ids(payload.get("ids"))
        info["res_id"] = ids[0] if ids else None
        if action.confirmation_required and payload.get("confirmed") is not True:
            raise McpError(
                "confirmation_required",
                f"The action {action.name!r} requires the confirmation of the user.",
                409,
                details={
                    "action": action.name,
                    "description": action.description,
                    "model": action.model,
                    "ids": ids,
                    "destructive": action.destructive,
                    "confirmation_required": True,
                },
            )
        method_name = action.method
        if (
            method_name in ACTION_DENYLIST
            or method_name.startswith("_")
            or not callable(getattr(model, method_name, None))
        ):
            raise McpError(
                "invalid_request",
                f"The method {method_name!r} is not an allowed action method.",
                400,
            )
        kwargs = payload.get("kwargs") or {}
        if not isinstance(kwargs, dict):
            raise McpError("invalid_request", "kwargs must be an object of keyword arguments.", 400)
        records = model.browse(ids).exists()
        result = getattr(records, method_name)(**kwargs)
        return {"result": self._jsonable(result), "ids": records.ids}

    # Invoice operations

    def _run_invoice(self, env, operation, payload, info):
        """Dispatch an invoice lifecycle operation to ``mcp.invoice.service``."""
        service = self.env["mcp.invoice.service"]
        if operation == "invoice_create_draft":
            result = service.invoice_create_draft(
                env,
                partner_id=payload.get("partner_id"),
                move_type=payload.get("move_type", "out_invoice"),
                invoice_date=payload.get("invoice_date"),
                invoice_date_due=payload.get("invoice_date_due"),
                lines=payload.get("lines"),
                currency_id=payload.get("currency_id"),
                ref=payload.get("ref"),
                journal_id=payload.get("journal_id"),
            )
            info["res_id"] = result["id"]
            return result
        if operation == "invoice_review":
            return service.invoice_review(env, payload.get("invoice_id"))
        if operation == "invoice_post":
            result = service.invoice_post(
                env,
                payload.get("invoice_id"),
                dry_run=payload.get("dry_run", False),
                confirmed=payload.get("confirmed", False),
            )
            if not payload.get("dry_run"):
                info["res_id"] = result.get("id")
            return result
        if operation == "invoice_status":
            return service.invoice_status(env, payload.get("invoice_id"))
        if operation == "invoice_pdf":
            return service.invoice_pdf(env, payload.get("invoice_id"))
        if operation == "invoice_register_payment":
            return service.invoice_register_payment(
                env,
                invoice_id=payload.get("invoice_id"),
                amount=payload.get("amount"),
                journal_id=payload.get("journal_id"),
                payment_date=payload.get("payment_date"),
                memo=payload.get("memo"),
            )
        if operation == "invoice_reverse":
            result = service.invoice_reverse(
                env,
                invoice_id=payload.get("invoice_id"),
                reason=payload.get("reason"),
                date=payload.get("date"),
                journal_id=payload.get("journal_id"),
            )
            info["res_id"] = result.get("credit_note_id")
            return result
        if operation == "invoice_send":
            return service.invoice_send(
                env,
                invoice_id=payload.get("invoice_id"),
                email_to=payload.get("email_to"),
                subject=payload.get("subject"),
            )
        raise McpError("invalid_request", f"Unknown invoice operation {operation!r}.", 400)

    # Electronic invoicing (EDI) operations

    def _run_edi(self, env, operation, payload, info):
        """Dispatch an electronic invoicing operation to ``mcp.edi.service``."""
        service = self.env["mcp.edi.service"]
        if operation == "invoice_edi_supported":
            return service.invoice_edi_supported(env)
        if operation == "invoice_edi_status":
            return service.invoice_edi_status(env, payload.get("invoice_id"))
        if operation == "invoice_edi_download":
            return service.invoice_edi_download(
                env, payload.get("invoice_id"), file_format=payload.get("file_format", "xml")
            )
        if operation == "invoice_edi_send":
            return service.invoice_edi_send(
                env, payload.get("invoice_id"), adapter=payload.get("adapter")
            )
        if operation == "invoice_edi_cancel":
            return service.invoice_edi_cancel(
                env,
                invoice_id=payload.get("invoice_id"),
                reason=payload.get("reason"),
                cancellation_type=payload.get("cancellation_type"),
                replacement_uuid=payload.get("replacement_uuid"),
            )
        raise McpError("invalid_request", f"Unknown EDI operation {operation!r}.", 400)

    # Modules and their descriptions

    def _installed_module(self, module_name):
        """Return the installed module ``module_name`` or raise ``not_found`` (404)."""
        module = (
            self.env["ir.module.module"].sudo().search([("name", "=", module_name)], limit=1)
            if isinstance(module_name, str) and module_name
            else self.env["ir.module.module"].sudo().browse()
        )
        if not module:
            raise McpError("not_found", f"Unknown module {module_name!r}.", 404)
        if module.state != "installed":
            raise McpError(
                "not_found",
                f"Module {module_name!r} is not installed (state: {module.state}).",
                404,
            )
        return module

    def _description_reader(self):
        """Return the description reader with ``sudo()``: it only reads structural metadata.

        Without it ``for_module`` fails for a plain user, because it searches
        ``ir.module.module``, that Odoo reserves to system users.
        """
        return self.env["mcp.module.description"].sudo()

    def _file_description(self, module_name):
        """Return the curated or own description of ``module_name``, or None without a file.

        Unlike ``for_module`` this never runs the automatic discovery, so it is cheap enough
        to be called for every installed module.
        """
        reader = self._description_reader()
        if reader._curated_path(module_name) or reader._own_path(module_name):
            return reader.for_module(module_name)
        return None

    def _registered_actions(self, module_name):
        """Return the names of the actions registered from the description of ``module_name``."""
        actions = (
            self.env["mcp.action"]
            .sudo()
            .with_context(active_test=False)
            .search([("source", "=", REGISTERED_SOURCE)])
        )
        return sorted(
            action.name for action in actions if action.name.startswith(f"{module_name}_")
        )

    def _modules_list(self, env, payload, info):
        """List the installed modules with the source of their description and its size."""
        query = (payload.get("query") or "").strip().lower()
        modules = []
        records = env["ir.module.module"].sudo().search([("state", "=", "installed")], order="name")
        for record in records:
            if query and query not in f"{record.name} {record.shortdesc or ''}".lower():
                continue
            found = self._file_description(record.name)
            description = found["description"] if found else {}
            modules.append(
                {
                    "name": record.name,
                    "shortdesc": record.shortdesc,
                    "state": record.state,
                    "description_source": found["source"] if found else "auto",
                    # the counts come from a file; discovery is never run here
                    "models": len(description.get("business_objects") or []),
                    "actions": len(description.get("actions") or []),
                }
            )
        return {"modules": modules}

    def _module_describe(self, env, payload, info):
        """Return the description of an installed module and the actions registered from it."""
        module = self._installed_module(payload.get("module"))
        result = self._description_reader().for_module(module.name)
        result["registered_actions"] = self._registered_actions(module.name)
        return result

    def _capability_index(self):
        """Return ``(module, source, summary, texts)`` for every installed module.

        ``texts`` lists ``(text, weight)`` pairs: for every module its short description,
        the plain text of its manifest description and the names and descriptions of its
        models (registry data only); for a module with a curated or own file also the
        texts of that description (``description_texts``).
        """
        models = {}
        for model in self.env["ir.model"].sudo().search([]):
            for module_name in (model.modules or "").split(","):
                models.setdefault(module_name.strip(), []).extend(
                    [(model.model, WEIGHT_NAME), (model.name, WEIGHT_NAME)]
                )
        index = []
        records = (
            self.env["ir.module.module"].sudo().search([("state", "=", "installed")], order="name")
        )
        for record in records:
            texts = [
                (record.shortdesc or "", WEIGHT_TEXT),
                (html2plaintext(record.description or "").strip()[:MAX_INDEX_TEXT], WEIGHT_TEXT),
                *models.get(record.name, []),
            ]
            found = self._file_description(record.name)
            summary = record.shortdesc or record.name
            if found:
                summary = found["description"].get("summary") or summary
                texts += description_texts(found["description"])
            index.append((record.name, found["source"] if found else "auto", summary, texts))
        return index

    def _capability_find(self, env, payload, info):
        """Return the installed modules matching ``query``, best first (``capability_score``)."""
        tokens = capability_tokens(payload.get("query"))
        if not tokens:
            raise McpError(
                "invalid_request", "query must hold at least 3 alphanumeric characters.", 400
            )
        _, max_limit = self._limits()
        limit = _int_or_none(payload.get("limit"))
        if limit is None or limit < 1:
            limit = DEFAULT_MATCHES
        limit = min(limit, max_limit)
        matches = []
        for module_name, source, summary, texts in self._capability_index():
            score, matched = capability_score(texts, tokens)
            if score:
                matches.append(
                    {
                        "module": module_name,
                        "score": score,
                        "summary": summary,
                        "source": source,
                        "matched": matched,
                    }
                )
        matches.sort(key=lambda match: (-match["score"], match["module"]))
        return {"matches": matches[:limit]}

    def _description_draft(self, env, payload, info):
        """Return the automatic description of an installed module as a draft to review and save."""
        module = self._installed_module(payload.get("module"))
        return {
            "module": module.name,
            "draft": self.env["ir.module.module"]._mcp_auto_description(module.name),
            "hint": (
                "Save it as static/description/mcp.json inside the module, review it, and "
                "validate it with odoo-mcp-multiplat validate-description."
            ),
        }

    def _register_actions_from_description(self, env, payload, info):
        """Register the actions of the description of a module into ``mcp.action`` (upsert).

        The registry name is ``<module>_<action>``. A missing action is created; an
        existing one is updated with ``overwrite`` or skipped. An action whose model is not
        registered is reported under ``invalid`` and never created.
        """
        module = self._installed_module(payload.get("module"))
        found = self._description_reader().for_module(module.name)
        if found["source"] == "none" or found["errors"]:
            raise McpError(
                "invalid_request",
                f"The description of module {module.name!r} has errors.",
                400,
                details={"errors": found["errors"]},
            )
        overwrite = payload.get("overwrite") is True
        actions = env["mcp.action"].with_context(active_test=False)
        ir_model = self.env["ir.model"].sudo()
        write_scope = self.env.ref("mcp_server_multiplataform.mcp_scope_write")
        result = {"created": [], "updated": [], "skipped": [], "invalid": []}
        for action in found["description"].get("actions") or []:
            model_name = action.get("model")
            model = (
                ir_model.search([("model", "=", model_name)], limit=1)
                if isinstance(model_name, str) and model_name
                else ir_model.browse()
            )
            name = f"{module.name}_{action.get('name')}"
            if not model:
                result["invalid"].append(
                    {"name": name, "reason": f"model {model_name!r} is not a registered model"}
                )
                continue
            values = {
                "description": (
                    f"[{module.name}] {action.get('description') or action.get('title') or action['name']}"
                ),
                "model_id": model.id,
                "method": action["method"],
                "confirmation_required": bool(action.get("confirmation_required")),
                "destructive": bool(action.get("destructive")),
                "idempotent": bool(action.get("idempotent")),
                "scope_id": write_scope.id,
                "source": REGISTERED_SOURCE,
            }
            existing = actions.search([("name", "=", name)], limit=1)
            if not existing:
                actions.create({"name": name, **values})
                result["created"].append(name)
            elif overwrite:
                existing.write(values)
                result["updated"].append(name)
            else:
                result["skipped"].append(name)
        return result

    # Audit

    def _audit(self, policy, payload, request_id, info, started, result, error):
        """Write the audit entry of one dispatch, whatever the rights of the current user."""
        model = info["model"]
        self.env["mcp.audit.log"].sudo()._log(
            request_id=request_id,
            user_id=policy.user_id.id,
            apikey_id=policy.apikey_id.id,
            scope_codes=",".join(policy.scope_ids.mapped("code")),
            operation=info["operation"],
            model=model if isinstance(model, str) else None,
            res_id=info["res_id"],
            action_name=info["action_name"],
            payload=self._sanitize(payload),
            result_summary=json.dumps(self._jsonable(self._sanitize(result)), default=str)[
                :MAX_TEXT
            ]
            if result is not None
            else None,
            success=error is None,
            error_code=error.code if error else None,
            error_message=error.message if error else None,
            duration_ms=int((time.time() - started) * 1000),
        )

    @api.model
    def _sanitize(self, value):
        """Drop the sensitive keys of the payload or result and truncate its strings."""
        if isinstance(value, dict):
            return {
                key: self._sanitize(item) for key, item in value.items() if not self._sensitive(key)
            }
        if isinstance(value, (list, tuple)):
            return [self._sanitize(item) for item in value]
        if isinstance(value, str) and len(value) > MAX_TEXT:
            return value[:MAX_TEXT]
        return value

    @staticmethod
    def _sensitive(key):
        """Return whether the name ``key`` marks a secret, whatever its case or separators."""
        lowered = str(key).lower().replace("-", "_").replace(" ", "_")
        return lowered == "key" or any(part in lowered for part in SENSITIVE_PARTS)

    @api.model
    def _jsonable(self, value):
        """Return a JSON-serializable copy of ``value`` (record sets as model and ids)."""
        if isinstance(value, models.BaseModel):
            return {"model": value._name, "ids": value.ids}
        if isinstance(value, dict):
            return {str(key): self._jsonable(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._jsonable(item) for item in value]
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        return str(value)
