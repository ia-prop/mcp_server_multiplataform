"""Text renderers of the results of the Odoo endpoint, made for a language model.

Every function is pure: it turns the JSON ``result`` of one operation into short, compact
text (one line per record, one block per section). ``summarize_result`` dispatches on the
operation name and falls back to pretty JSON for anything it does not know.
"""

from __future__ import annotations

import json
from typing import Any

VALUE_LIMIT = 80
"""Longest value printed in full; longer ones are cut and end with ``...``."""
BINARY_MIN_LENGTH = 64
"""Shortest string that can pass for binary data (base64 text)."""

_BASE64_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")


def _json(value: Any) -> str:
    """Return ``value`` as compact JSON."""
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def _pretty_json(value: Any) -> str:
    """Return ``value`` as indented JSON, or its ``repr`` when it cannot be serialized."""
    try:
        return json.dumps(value, indent=2, ensure_ascii=False, default=_unserializable)
    except (TypeError, ValueError):
        return repr(value)


def _unserializable(value: Any) -> str:
    raise TypeError(f"not serializable: {type(value).__name__}")


def _is_binary(text: str) -> bool:
    """Tell base64-looking data (attachments, images) apart from text worth printing."""
    compact = "".join(text.split())
    if len(compact) < BINARY_MIN_LENGTH or not set(compact) <= _BASE64_CHARS:
        return False
    classes = sum(
        any(char in group for char in compact)
        for group in (
            "abcdefghijklmnopqrstuvwxyz",
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
            "0123456789",
            "+/",
        )
    )
    return classes >= 3


def _value(value: Any) -> str:
    """Render one field value, shortly."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    text = value if isinstance(value, str) else _json(value)
    if _is_binary(text):
        return f"[binary {len(''.join(text.split()))} chars]"
    if len(text) > VALUE_LIMIT:
        return text[: VALUE_LIMIT - 3] + "..."
    return text


def _label(item: Any) -> str:
    """Render one item of a list: a scalar as text, an object by its name and purpose."""
    if not isinstance(item, dict):
        return _value(item)
    name = next((item[key] for key in ("name", "value", "state", "code") if item.get(key)), None)
    if name is None:
        return _value(item)
    text = str(name)
    if item.get("label"):
        text = f"{text} ({item['label']})"
    purpose = item.get("purpose") or item.get("description")
    return f"{text}: {purpose}" if purpose else text


def _join(items: Any) -> str:
    """Render a list (of scalars or of small dicts) as comma-separated text."""
    if not isinstance(items, list):
        return _value(items)
    return ", ".join(_label(item) for item in items) if items else "none"


def _blocks(*sections: tuple[str, str]) -> str:
    """Join the non-empty ``sections`` (title, body) with blank lines."""
    return "\n\n".join(f"{title}:\n{body}" for title, body in sections if body)


# --- records ----------------------------------------------------------------------


def render_records(records: list[dict]) -> str:
    """Render records one line each: ``#id: field=value | field=value``.

    Long values are cut at ``VALUE_LIMIT`` characters and base64-looking values are
    replaced by ``[binary N chars]``.
    """
    if not records:
        return "No records."
    lines = [f"{len(records)} records:"]
    for record in records:
        record_id = record.get("id")
        fields = " | ".join(
            f"{key}={_value(value)}" for key, value in record.items() if key != "id"
        )
        lines.append(f"#{record_id if record_id is not None else '?'}: {fields or '(no fields)'}")
    return "\n".join(lines)


# --- module description -----------------------------------------------------------


def _action_lines(action: dict) -> list[str]:
    flags = (
        f"confirmation={'required' if action.get('confirmation_required') else 'none'}",
        f"idempotent={str(bool(action.get('idempotent'))).lower()}",
        f"destructive={str(bool(action.get('destructive'))).lower()}",
    )
    name = action.get("name")
    head = f"- {name} ({action.get('title') or name}): {action.get('description') or ''}".rstrip()
    lines = [f"{head} [{' '.join(flags)}]"]
    if action.get("method"):
        lines.append(f"  Method: {action['method']}")
    if action.get("model"):
        lines.append(f"  Model: {action['model']}")
    for key in ("parameters", "kwargs", "preconditions", "effects"):
        if action.get(key):
            lines.append(f"  {key.capitalize()}: {_join(action[key])}")
    return lines


def _object_lines(obj: dict) -> list[str]:
    identifiers = obj.get("identifiers")
    line = f"- {obj.get('model')}: {obj.get('purpose') or ''}".rstrip()
    if identifiers:
        line += f" (identifiers: {_join(identifiers)})"
    lines = [line]
    states = obj.get("states")
    if states:
        lines.append(f"  States: {_join(states)}")
    key_fields = obj.get("key_fields") or []
    if key_fields:
        rendered = []
        for field in key_fields:
            if isinstance(field, dict):
                text = str(field.get("name"))
                if field.get("type"):
                    text += f" ({field['type']}{' , required' if field.get('required') else ''})"
                if field.get("purpose"):
                    text += f": {field['purpose']}"
                rendered.append(text)
            else:
                rendered.append(str(field))
        lines.append(f"  Key fields: {' | '.join(rendered)}")
    return lines


def render_description(description: dict) -> str:
    """Render a module description (``mcp.json`` shape) as titled sections.

    Sections: the summary, the description, the business objects with their states, the
    workflows and their transitions, the actions with their flags and parameters, the
    reports, the permissions and the examples. Empty sections are left out.
    """
    description = description if isinstance(description, dict) else {}
    summary = str(description.get("summary") or "").strip()
    header = (
        f"{description.get('module') or '?'}: {summary}"
        if summary
        else str(description.get("module") or "?")
    )
    sections: list[tuple[str, str]] = [("Module", header)]
    if description.get("description"):
        sections.append(("Description", str(description["description"]).strip()))
    tags = description.get("tags") or []
    if tags:
        sections.append(("Tags", _join(tags)))
    depends = description.get("depends") or []
    if depends:
        sections.append(("Depends on", _join(depends)))

    objects = description.get("business_objects") or []
    if objects:
        sections.append(
            ("Business objects", "\n".join(line for obj in objects for line in _object_lines(obj)))
        )

    workflows = description.get("workflows") or []
    if workflows:
        lines = []
        for workflow in workflows:
            lines.append(f"- {workflow.get('name')} ({workflow.get('model') or 'no model'}):")
            for transition in workflow.get("transitions") or []:
                sources = _join(transition.get("from") or [])
                text = f"  - {sources} -> {transition.get('to')} via {transition.get('action')}"
                if transition.get("description"):
                    text += f": {transition['description']}"
                lines.append(text)
        sections.append(("Workflows", "\n".join(lines)))

    actions = description.get("actions") or []
    if actions:
        sections.append(
            ("Actions", "\n".join(line for action in actions for line in _action_lines(action)))
        )

    reports = description.get("reports") or []
    if reports:
        lines = []
        for report in reports:
            line = f"- {report.get('name')} ({report.get('report_type') or 'report'}"
            if report.get("model"):
                line += f", {report['model']}"
            line += f"): {report.get('description') or ''}".rstrip()
            if report.get("report_ref"):
                line += f" [{report['report_ref']}]"
            lines.append(line)
        sections.append(("Reports", "\n".join(lines)))

    integrations = description.get("integrations") or []
    if integrations:
        sections.append(("Integrations", _join(integrations)))

    permissions = description.get("permissions") or []
    if permissions:
        lines = [
            f"- {permission.get('name')}: {permission.get('purpose') or ''}".rstrip()
            for permission in permissions
        ]
        sections.append(("Permissions", "\n".join(lines)))

    examples = description.get("examples") or []
    if examples:
        lines = []
        for example in examples:
            text = f"- Ask: {example.get('ask')}"
            if example.get("then"):
                text += f" Then: {example['then']}"
            lines.append(text)
        sections.append(("Examples", "\n".join(lines)))

    return _blocks(*sections)


# --- capabilities -----------------------------------------------------------------


def _flag(text: str, condition: Any) -> str:
    return f" [{text}]" if condition else ""


def render_capabilities(result: dict) -> str:
    """Render ``capabilities``: the user, the scopes, the limits, the permission lines, the actions."""
    user = result.get("user") or {}
    lines = []
    if user:
        lines.append(
            f"User: {user.get('name') or user.get('login')} ({user.get('login')}, id {user.get('id')})"
        )
    else:
        lines.append("User: unknown")
    lines.append(f"Scopes: {_join(result.get('scopes') or [])}")
    limits = result.get("limits") or {}
    if limits:
        lines.append(
            f"Limits: default {limits.get('default_limit')} records, max {limits.get('max_limit')}"
        )
    lines.append(f"Permission lines ({len(result.get('permissions') or [])}):")
    permissions = result.get("permissions") or []
    if permissions:
        lines += [
            f"- {line.get('model')}: {line.get('operation')}"
            + (f" ({line['action']})" if line.get("action") else "")
            for line in permissions
        ]
    else:
        lines.append("- No permission lines.")
    lines.append(f"Actions ({len(result.get('actions') or [])}):")
    actions = result.get("actions") or []
    if not actions:
        lines.append("- No actions available.")
    for action in actions:
        flags = (
            _flag("confirmation required", action.get("confirmation_required"))
            + _flag("destructive", action.get("destructive"))
            + _flag("idempotent", action.get("idempotent"))
        )
        lines.append(
            f"- {action.get('name')} on {action.get('model')} via {action.get('method')}"
            f" (scope {action.get('scope')}){flags}: {action.get('description') or ''}"
        )
    return "\n".join(lines)


# --- dispatch ---------------------------------------------------------------------


def _render_modules(result: dict) -> str:
    modules = result.get("modules") or []
    lines = [f"{len(modules)} modules:"]
    for module in modules:
        state = str(module.get("state") or "?")
        if module.get("description_source"):
            state += f", {module['description_source']}"
        lines.append(
            f"- {module.get('name')}: {module.get('shortdesc') or ''} ({state})".replace(
                ":  (", ": ("
            )
        )
    return "\n".join(lines)


def _render_matches(result: dict) -> str:
    matches = result.get("matches") or []
    if not matches:
        return "No module matched."
    return "\n".join(
        f"- {match.get('module')} (score {match.get('score')}, {match.get('source')}):"
        f" {match.get('summary') or ''} [matched: {_join(match.get('matched') or [])}]".replace(
            "  [", " ["
        )
        for match in matches
    )


def _render_registration(result: dict) -> str:
    invalid = [
        f"{item.get('name')} ({item.get('reason')})" if isinstance(item, dict) else str(item)
        for item in result.get("invalid") or []
    ]
    return " | ".join(
        f"{label}: {_join(items)}"
        for label, items in (
            ("Created", result.get("created") or []),
            ("Updated", result.get("updated") or []),
            ("Skipped", result.get("skipped") or []),
            ("Invalid", invalid),
        )
    )


def _render_module_describe(result: dict) -> str:
    lines = [f"{result.get('module') or '?'} ({result.get('source') or 'unknown source'})"]
    description = result.get("description")
    if description:
        lines.append(render_description(description))
    lines.append(f"Registered actions: {_join(result.get('registered_actions') or [])}")
    if result.get("errors"):
        lines.append("Errors: " + "; ".join(str(error) for error in result["errors"]))
    return "\n".join(lines)


def summarize_result(operation: str, result: Any) -> str:
    """Return a short text for the ``result`` of ``operation``.

    Known operations get their renderer; anything else (and any non-object result) is
    returned as pretty JSON.
    """
    if not isinstance(result, dict):
        return _pretty_json(result)
    if operation == "capabilities":
        return render_capabilities(result)
    if operation == "search_read":
        text = render_records(result.get("records") or [])
        if result.get("total") is not None:
            text += f"\n(total {result['total']}, limit {result.get('limit')}, offset {result.get('offset')})"
        return text
    if operation == "read":
        text = render_records(result.get("records") or [])
        if result.get("missing"):
            text += f"\nMissing: {_join(result['missing'])}"
        return text
    if operation == "count":
        return f"{result.get('count')} records."
    if operation == "create":
        text = f"Created record #{result.get('id')}."
        if result.get("record"):
            text += "\n" + render_records([result["record"]])
        return text
    # The executor returns the ids of the written and deleted records, never a count.
    if operation == "write":
        return f"Updated records: {_join(result.get('updated') or [])}."
    if operation == "unlink":
        return f"Deleted records: {_join(result.get('deleted') or [])}."
    if operation == "call_action":
        ids = result.get("ids") or []
        records = f"records {_join(ids)}" if ids else "no records"
        return f"Action done on {records}. Result: {_json(result.get('result'))}"
    if operation == "modules_list":
        return _render_modules(result)
    if operation == "capability_find":
        return _render_matches(result)
    if operation == "register_actions_from_description":
        return _render_registration(result)
    if operation == "description_draft":
        text = f"Draft description for module {result.get('module') or '?'}"
        if result.get("hint"):
            text += f". Hint: {result['hint']}"
        return text + "\n" + render_description(result.get("draft") or {})
    if operation == "module_describe":
        return _render_module_describe(result)
    if operation == "invoice_create_draft":
        return f"Draft invoice #{result.get('id')} ({result.get('name') or '/'}) created for partner #{result.get('partner_id')}: amount untaxed {result.get('amount_untaxed', 0.0)}, total {result.get('amount_total', 0.0)} ({result.get('lines_count', 0)} lines)."
    if operation == "invoice_review":
        status_text = "CAN POST" if result.get("can_post") else "CANNOT POST"
        lines = [
            f"Invoice #{result.get('invoice_id')} ({result.get('name') or '/'}): {status_text} (state: {result.get('state')})"
        ]
        if result.get("blocking_issues"):
            lines.append("Blocking issues: " + "; ".join(result["blocking_issues"]))
        if result.get("warnings"):
            lines.append("Warnings: " + "; ".join(result["warnings"]))
        totals = result.get("totals") or {}
        lines.append(
            f"Totals: untaxed {totals.get('amount_untaxed', 0.0)}, tax {totals.get('amount_tax', 0.0)}, total {totals.get('amount_total', 0.0)}"
        )
        return "\n".join(lines)
    if operation == "invoice_post":
        if result.get("dry_run"):
            return f"Simulation: Invoice #{result.get('invoice_id')} would be posted successfully."
        return f"Invoice #{result.get('id')} posted as '{result.get('name')}'. Total: {result.get('amount_total', 0.0)}, residual: {result.get('amount_residual', 0.0)}."
    if operation == "invoice_status":
        return (
            f"Invoice #{result.get('id')} ({result.get('name')}): "
            f"state={result.get('state')}, payment_state={result.get('payment_state')}, "
            f"total={result.get('amount_total', 0.0)}, residual={result.get('amount_residual', 0.0)}, "
            f"PDF available={result.get('has_pdf')}."
        )
    if operation == "invoice_pdf":
        return f"Invoice #{result.get('invoice_id')} PDF '{result.get('filename')}' ({result.get('file_size')} bytes)."
    if operation == "invoice_send":
        return f"Invoice #{result.get('invoice_id')} sent to {result.get('email_to') or 'customer'} (message #{result.get('message_id')})."
    if operation == "invoice_register_payment":
        return f"Payment registered for invoice #{result.get('invoice_id')}: payment_state={result.get('payment_state')}, residual={result.get('amount_residual', 0.0)}."
    if operation == "invoice_reverse":
        return f"Credit note #{result.get('credit_note_id')} ({result.get('name')}) created for invoice #{result.get('reversed_move_id')}."
    if operation == "invoice_edi_supported":
        adapters = result if isinstance(result, list) else []
        installed = [f"{a.get('country')}: {a.get('name')}" for a in adapters if a.get("installed")]
        return f"EDI Supported Adapters: {len(adapters)} registered. Installed: {', '.join(installed) or 'none'}."
    if operation == "invoice_edi_status":
        return (
            f"Invoice #{result.get('invoice_id')} EDI status "
            f"({result.get('country') or 'no country'}, adapter: {result.get('adapter') or 'none'}): "
            f"state={result.get('state')}, signed={result.get('is_signed')}, "
            f"identifier={result.get('legal_identifier') or 'none'}."
        )
    if operation == "invoice_edi_send":
        return f"Invoice #{result.get('invoice_id')} EDI sent via {result.get('adapter') or 'EDI'}: state={result.get('state')}."
    if operation == "invoice_edi_cancel":
        return f"Invoice #{result.get('invoice_id')} EDI cancellation requested: state={result.get('state')}."
    if operation == "invoice_edi_download":
        return f"Invoice #{result.get('invoice_id')} EDI document '{result.get('filename')}' ({result.get('file_size')} bytes, format: {result.get('format')})."
    return _pretty_json(result)
