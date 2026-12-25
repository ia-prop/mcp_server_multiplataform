"""The MCP tools: one per operation of the Odoo endpoint ``POST /mcp_multiplat/call``.

``OdooTools`` holds the tools as plain methods over an ``OdooMcpClient``, so they can be
unit-tested without the SDK; ``register_tools`` adds them to an ``MCPServer`` in a thin
loop (the SDK builds the input schema from the type hints and the description from the
docstring). Every tool returns a dictionary for structured output: the ``result`` of the
endpoint plus a ``summary`` written for the model (``formatting.summarize_result``).
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from .formatting import summarize_result
from .odoo_client import OdooMcpClient, OdooMcpError, confirmation_prompt

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
"""Reads Odoo without changing anything."""
ADDITIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
"""Writes, and may add records: not destructive, not idempotent."""
DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
"""Writes, and may change or remove existing records."""
DESTRUCTIVE_OPEN = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
"""Writes, and the registered action may reach outside Odoo (emails, e-invoicing)."""

TOOL_NAMES = (
    "odoo_capabilities",
    "odoo_modules_list",
    "odoo_module_describe",
    "odoo_capability_find",
    "odoo_search_read",
    "odoo_read",
    "odoo_count",
    "odoo_create",
    "odoo_write",
    "odoo_unlink",
    "odoo_call_action",
    "odoo_description_draft",
    "odoo_register_actions",
    "odoo_invoice_create_draft",
    "odoo_invoice_review",
    "odoo_invoice_post",
    "odoo_invoice_status",
    "odoo_invoice_pdf",
    "odoo_invoice_send",
    "odoo_invoice_register_payment",
    "odoo_invoice_reverse",
    "odoo_invoice_edi_supported",
    "odoo_invoice_edi_status",
    "odoo_invoice_edi_send",
    "odoo_invoice_edi_cancel",
    "odoo_invoice_edi_download",
)

ANNOTATIONS: dict[str, ToolAnnotations] = {
    name: READ_ONLY
    for name in (
        "odoo_capabilities",
        "odoo_modules_list",
        "odoo_module_describe",
        "odoo_capability_find",
        "odoo_search_read",
        "odoo_read",
        "odoo_count",
        "odoo_description_draft",
        "odoo_invoice_review",
        "odoo_invoice_status",
        "odoo_invoice_pdf",
        "odoo_invoice_edi_supported",
        "odoo_invoice_edi_status",
        "odoo_invoice_edi_download",
    )
} | {
    "odoo_create": ADDITIVE,
    "odoo_invoice_create_draft": ADDITIVE,
    "odoo_write": DESTRUCTIVE,
    "odoo_unlink": DESTRUCTIVE,
    "odoo_call_action": DESTRUCTIVE_OPEN,
    "odoo_register_actions": DESTRUCTIVE,
    "odoo_invoice_post": DESTRUCTIVE,
    "odoo_invoice_register_payment": DESTRUCTIVE,
    "odoo_invoice_reverse": DESTRUCTIVE,
    "odoo_invoice_send": DESTRUCTIVE_OPEN,
    "odoo_invoice_edi_send": DESTRUCTIVE_OPEN,
    "odoo_invoice_edi_cancel": DESTRUCTIVE_OPEN,
}


def _payload(operation: str, result: Any) -> dict[str, Any]:
    """Wrap the ``result`` of the endpoint as structured output with its summary.

    The text summary always wins: a field of the result named ``summary`` is replaced.
    """
    payload = dict(result) if isinstance(result, dict) else {"result": result}
    # Assigned last, so the text summary always wins over a field of the result.
    payload["summary"] = summarize_result(operation, result)
    return payload


class OdooTools:
    """The MCP tools as plain methods over one ``client``."""

    def __init__(self, client: OdooMcpClient) -> None:
        self.client = client

    def _call(self, operation: str, **params: Any) -> Any:
        """Run the operation without its empty parameters; turn an Odoo error into a tool error."""
        try:
            return self.client.call(
                operation, **{key: value for key, value in params.items() if value is not None}
            )
        except OdooMcpError as exc:
            raise ToolError(str(exc)) from exc

    # --- what may this key do -----------------------------------------------------

    def odoo_capabilities(self) -> dict[str, Any]:
        """List what the API key may do in Odoo: the user, the scopes, the permission lines (model and operation), the runnable actions with their flags, and the record limits.

        Scope needed: any one. No permission line. Call this first: the other tools fail with
        ``scope_required`` or ``permission_denied`` when the key lacks what they need.
        """
        return _payload("capabilities", self._call("capabilities"))

    # --- modules ------------------------------------------------------------------

    def odoo_modules_list(self, query: str | None = None) -> dict[str, Any]:
        """List the installed Odoo modules with their short description, state and how their description is available (curated, own, auto).

        Scope needed: ``read``. No permission line. ``query`` narrows the list by a
        case-insensitive match on the name or the short description.
        """
        return _payload("modules_list", self._call("modules_list", query=query))

    def odoo_module_describe(self, module: str) -> dict[str, Any]:
        """Describe an installed module for an AI: its business objects and their states, workflows, actions, reports, permissions and examples, plus the actions registered for ``odoo_call_action``.

        Scope needed: ``read``. No permission line. ``module`` is the technical name of an
        installed module (see ``odoo_modules_list``); anything else answers ``not_found``.
        """
        return _payload("module_describe", self._call("module_describe", module=module))

    def odoo_capability_find(self, query: str, limit: int | None = None) -> dict[str, Any]:
        """Answer "which Odoo module should I use?": rank the installed modules that match a need written in plain words.

        Scope needed: ``read``. No permission line. ``query`` needs a run of at least 3
        alphanumeric characters; ``limit`` defaults to 10 and is capped at ``max_limit``.
        Then call ``odoo_module_describe`` on the best match.
        """
        return _payload("capability_find", self._call("capability_find", query=query, limit=limit))

    def odoo_description_draft(self, module: str) -> dict[str, Any]:
        """Get the auto-generated description of an installed module as a draft, to review and save as its ``static/description/mcp.json``. Nothing is written anywhere.

        Scope needed: ``admin``. No permission line.
        """
        return _payload("description_draft", self._call("description_draft", module=module))

    def odoo_register_actions(self, module: str, overwrite: bool | None = None) -> dict[str, Any]:
        """Register the actions of a module description as runnable actions, named ``<module>_<action>``; existing ones are updated only with ``overwrite`` true, else skipped.

        Scope needed: ``admin``. Not idempotent for the registry: a second call with
        ``overwrite`` rewrites the actions. Invalid actions are listed, never created.
        """
        return _payload(
            "register_actions_from_description",
            self._call("register_actions_from_description", module=module, overwrite=overwrite),
        )

    # --- records ------------------------------------------------------------------

    def odoo_search_read(
        self,
        model: str,
        domain: list[Any] | None = None,
        fields: list[str] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        order: str | None = None,
    ) -> dict[str, Any]:
        """Search records of an Odoo model and read them in one call; returns the records, the total count and the pagination in force.

        Scope needed: ``read`` and a ``read`` permission line on ``model``. ``domain`` is an
        Odoo domain such as ``[["name", "ilike", "azure"]]``; ``fields`` empty means every
        field; ``limit`` defaults to the server default (25) and is capped at ``max_limit``
        (100) unless configured otherwise (see ``odoo_capabilities``).
        """
        return _payload(
            "search_read",
            self._call(
                "search_read",
                model=model,
                domain=domain,
                fields=fields,
                limit=limit,
                offset=offset,
                order=order,
            ),
        )

    def odoo_read(
        self, model: str, ids: list[int], fields: list[str] | None = None
    ) -> dict[str, Any]:
        """Read given records of an Odoo model by id; the ids that do not exist are listed in ``missing``.

        Scope needed: ``read`` and a ``read`` permission line on ``model``. ``fields``
        empty means every field.
        """
        return _payload("read", self._call("read", model=model, ids=ids, fields=fields))

    def odoo_count(self, model: str, domain: list[Any] | None = None) -> dict[str, Any]:
        """Count the records of an Odoo model that match a domain.

        Scope needed: ``read`` and a ``read`` permission line on ``model``. ``domain`` is an
        Odoo domain; empty means every record.
        """
        return _payload("count", self._call("count", model=model, domain=domain))

    def odoo_create(
        self, model: str, values: dict[str, Any], fields: list[str] | None = None
    ) -> dict[str, Any]:
        """Create one record of an Odoo model and return its id (and the record when ``fields`` is given).

        Scope needed: ``write`` and a ``create`` permission line on ``model``. ``values``
        holds the field values. Not idempotent: calling it twice creates two records.
        """
        return _payload("create", self._call("create", model=model, values=values, fields=fields))

    def odoo_write(self, model: str, ids: list[int], values: dict[str, Any]) -> dict[str, Any]:
        """Write field values on existing records of an Odoo model; returns the ids of the updated records.

        Scope needed: ``write`` and a ``write`` permission line on ``model``. The whole call
        is refused with ``not_found`` when one of ``ids`` does not exist. May change
        existing data: read the records first (``odoo_read``).
        """
        return _payload("write", self._call("write", model=model, ids=ids, values=values))

    def odoo_unlink(self, model: str, ids: list[int]) -> dict[str, Any]:
        """Delete records of an Odoo model; returns the ids of the deleted records. Destructive and irreversible through this server.

        Scope needed: ``write`` and an ``unlink`` permission line on ``model``. The whole
        call is refused with ``not_found`` when one of ``ids`` does not exist. Ask the user
        before calling it.
        """
        return _payload("unlink", self._call("unlink", model=model, ids=ids))

    # --- actions ------------------------------------------------------------------

    def odoo_call_action(
        self,
        action: str,
        ids: list[int] | None = None,
        kwargs: dict[str, Any] | None = None,
        confirmed: bool | None = None,
    ) -> dict[str, Any]:
        """Run a registered action (a business method such as ``post`` or ``archive``) on records; returns its result.

        Scope needed: the scope of the action and an ``action`` permission line on its
        model. ``kwargs`` are the keyword arguments of the method. When the result has
        ``status`` ``confirmation_required``, show its ``question`` to the user and only
        then call again with ``confirmed`` true: nothing has run yet. ``confirmed`` false
        is not sent. ``status`` ``done`` means the action ran.
        """
        params: dict[str, Any] = {"action": action, "ids": ids, "kwargs": kwargs}
        if confirmed is True:
            params["confirmed"] = True
        try:
            result = self.client.call(
                "call_action", **{key: value for key, value in params.items() if value is not None}
            )
        except OdooMcpError as exc:
            if not exc.confirmation_required:
                raise ToolError(str(exc)) from exc
            question = confirmation_prompt(exc) or (
                f"Odoo requires your confirmation before running '{action}'. Proceed?"
            )
            return {
                "status": "confirmation_required",
                "question": question,
                "details": exc.details,
                "request_id": exc.request_id,
                "summary": f"Nothing ran. Confirmation required: {question}",
            }
        payload = _payload("call_action", result)
        return {"status": "done", **payload}

    def odoo_invoice_create_draft(
        self,
        partner_id: int,
        move_type: str = "out_invoice",
        lines: list[dict[str, Any]] | None = None,
        invoice_date: str | None = None,
        invoice_date_due: str | None = None,
        currency_id: int | None = None,
        ref: str | None = None,
        journal_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Create a draft customer invoice or vendor bill in Odoo. Needs the 'billing' scope."""
        return _payload(
            "invoice_create_draft",
            self._call(
                "invoice_create_draft",
                partner_id=partner_id,
                move_type=move_type,
                lines=lines,
                invoice_date=invoice_date,
                invoice_date_due=invoice_date_due,
                currency_id=currency_id,
                ref=ref,
                journal_id=journal_id,
                idempotency_key=idempotency_key,
            ),
        )

    def odoo_invoice_review(self, invoice_id: int) -> dict[str, Any]:
        """Run a pre-posting checklist on an invoice (partner, lines, taxes, duplicates). Needs the 'read' scope."""
        return _payload("invoice_review", self._call("invoice_review", invoice_id=invoice_id))

    def odoo_invoice_post(
        self,
        invoice_id: int,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Post/validate an invoice, assigning its official sequence number. Use dry_run=True to simulate. Needs the 'billing' scope."""
        return _payload(
            "invoice_post",
            self._call(
                "invoice_post",
                invoice_id=invoice_id,
                dry_run=dry_run,
                idempotency_key=idempotency_key,
            ),
        )

    def odoo_invoice_status(self, invoice_id: int) -> dict[str, Any]:
        """Get the full status of an invoice: state, payment_state, amounts, PDF availability. Needs the 'read' scope."""
        return _payload("invoice_status", self._call("invoice_status", invoice_id=invoice_id))

    def odoo_invoice_pdf(self, invoice_id: int) -> dict[str, Any]:
        """Render and download the official QWeb PDF document of an invoice as base64. Needs the 'read' scope."""
        return _payload("invoice_pdf", self._call("invoice_pdf", invoice_id=invoice_id))

    def odoo_invoice_send(
        self,
        invoice_id: int,
        email_to: str | None = None,
        subject: str | None = None,
    ) -> dict[str, Any]:
        """Send an invoice by email with PDF attached. Needs the 'billing' scope."""
        return _payload(
            "invoice_send",
            self._call(
                "invoice_send",
                invoice_id=invoice_id,
                email_to=email_to,
                subject=subject,
            ),
        )

    def odoo_invoice_register_payment(
        self,
        invoice_id: int,
        amount: float | None = None,
        journal_id: int | None = None,
        payment_date: str | None = None,
        memo: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Register a payment on a posted invoice. Needs the 'billing' scope."""
        return _payload(
            "invoice_register_payment",
            self._call(
                "invoice_register_payment",
                invoice_id=invoice_id,
                amount=amount,
                journal_id=journal_id,
                payment_date=payment_date,
                memo=memo,
                idempotency_key=idempotency_key,
            ),
        )

    def odoo_invoice_reverse(
        self,
        invoice_id: int,
        reason: str | None = None,
        date: str | None = None,
        journal_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Create a credit note / reversal for a posted invoice. Needs the 'billing' scope."""
        return _payload(
            "invoice_reverse",
            self._call(
                "invoice_reverse",
                invoice_id=invoice_id,
                reason=reason,
                date=date,
                journal_id=journal_id,
                idempotency_key=idempotency_key,
            ),
        )

    def odoo_invoice_edi_supported(self) -> dict[str, Any]:
        """List the 10 supported country e-invoicing adapters (ES, MX, AR, CL, PE, CO, generic) and whether each module is installed. Needs the 'read' scope."""
        return _payload("invoice_edi_supported", self._call("invoice_edi_supported"))

    def odoo_invoice_edi_status(self, invoice_id: int) -> dict[str, Any]:
        """Query the electronic invoicing / tax authority status of an invoice (UUID, CAE, CUFE, signed XML, errors). Needs the 'read' scope."""
        return _payload(
            "invoice_edi_status", self._call("invoice_edi_status", invoice_id=invoice_id)
        )

    def odoo_invoice_edi_send(
        self,
        invoice_id: int,
        adapter: str | None = None,
    ) -> dict[str, Any]:
        """Send an invoice electronically to the tax authority (VeriFactu, CFDI, AFIP, DTE, SUNAT, DIAN, etc.). Needs the 'billing' scope."""
        return _payload(
            "invoice_edi_send",
            self._call("invoice_edi_send", invoice_id=invoice_id, adapter=adapter),
        )

    def odoo_invoice_edi_cancel(
        self,
        invoice_id: int,
        reason: str | None = None,
        cancellation_type: str | None = None,
        replacement_uuid: str | None = None,
    ) -> dict[str, Any]:
        """Request electronic cancellation of an invoice with the tax authority. Needs the 'billing' scope."""
        return _payload(
            "invoice_edi_cancel",
            self._call(
                "invoice_edi_cancel",
                invoice_id=invoice_id,
                reason=reason,
                cancellation_type=cancellation_type,
                replacement_uuid=replacement_uuid,
            ),
        )

    def odoo_invoice_edi_download(
        self,
        invoice_id: int,
        file_format: str = "xml",
    ) -> dict[str, Any]:
        """Download the official signed electronic XML invoice document as base64. Needs the 'read' scope."""
        return _payload(
            "invoice_edi_download",
            self._call("invoice_edi_download", invoice_id=invoice_id, file_format=file_format),
        )


def register_tools(server: MCPServer, client: OdooMcpClient) -> None:
    """Add every tool of ``TOOL_NAMES`` to ``server``, bound to ``client``."""
    tools = OdooTools(client)
    for name in TOOL_NAMES:
        server.add_tool(getattr(tools, name), name=name, annotations=ANNOTATIONS[name])
