# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP tool definitions: description, input schema and annotations of every operation."""

MOVE_TYPES = ["out_invoice", "out_refund", "in_invoice", "in_refund"]
CONFIRMED_HINT = (
    " Ask the user for explicit approval first, then call it with confirmed=true; "
    "never set confirmed on your own."
)


def _string(description, **extra):
    return {"type": "string", "description": description, **extra}


def _integer(description, minimum=0, **extra):
    return {"type": "integer", "minimum": minimum, "description": description, **extra}


def _number(description):
    return {"type": "number", "description": description}


def _boolean(description):
    return {"type": "boolean", "description": description}


def _object(description):
    return {"type": "object", "description": description}


def _date(description):
    return _string(f"{description} Format YYYY-MM-DD.")


MODEL = _string("Technical name of the Odoo model, for example res.partner.")
MODULE = _string("Technical name of an installed module, for example account.")
INVOICE_ID = _integer("Id of the invoice (account.move).", minimum=1)
JOURNAL_ID = _integer("Id of the accounting journal (account.journal).", minimum=1)
IDS = {
    "type": "array",
    "items": {"type": "integer"},
    "description": "Ids of the records, for example [1, 2].",
}
FIELDS = {
    "type": "array",
    "items": {"type": "string"},
    "description": (
        'Names of the fields to return, for example ["name", "email"]. '
        "Always set it: without it every field is read."
    ),
}
DOMAIN = {
    "type": "array",
    "items": {},
    "description": (
        "Odoo domain: a list of [field, operator, value] conditions, for example "
        '[["is_company", "=", true], ["name", "ilike", "acme"]]. Empty matches everything.'
    ),
}
LINES = {
    "type": "array",
    "description": "Invoice lines.",
    "items": {
        "type": "object",
        "properties": {
            "name": _string("Description of the line."),
            "price_unit": _number("Unit price without taxes. Default 0."),
            "quantity": _number("Quantity. Default 1."),
            "product_id": _integer("Id of the product (product.product).", minimum=1),
            "tax_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Ids of the taxes (account.tax); an empty list means no taxes.",
            },
        },
        "required": ["name"],
        "additionalProperties": False,
    },
}
CONFIRMED = _boolean("True only after the user explicitly approved this exact operation.")
IDEMPOTENCY_KEY = _string(
    "Unique key of this operation. Repeat the same key on a retry to avoid running it twice."
)


def _tool(description, properties=None, required=(), read_only=False, destructive=False):
    """Build one tool; an operation that is not read only also accepts ``idempotency_key``."""
    properties = dict(properties or {})
    if not read_only:
        properties["idempotency_key"] = IDEMPOTENCY_KEY
    annotations = {"readOnlyHint": read_only}
    if not read_only:
        annotations["destructiveHint"] = destructive
    return {
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
            "additionalProperties": False,
        },
        "annotations": annotations,
    }


TOOL_SCHEMAS = {
    "capabilities": _tool(
        "Return the user, scopes, model permissions, registered actions and limits of this key. "
        "Call it first to know what is allowed.",
        read_only=True,
    ),
    "search_read": _tool(
        "Search the records of a model with a domain and return the requested fields, "
        "with the total count for pagination.",
        {
            "model": MODEL,
            "domain": DOMAIN,
            "fields": FIELDS,
            "limit": _integer("Maximum number of records; the server applies its own cap.", 1),
            "offset": _integer("Number of records to skip."),
            "order": _string("Sort order, for example 'create_date desc'."),
        },
        ["model"],
        read_only=True,
    ),
    "read": _tool(
        "Read records whose ids are already known. Ids that do not exist are listed in missing.",
        {"model": MODEL, "ids": IDS, "fields": FIELDS},
        ["model", "ids"],
        read_only=True,
    ),
    "count": _tool(
        "Count the records matching a domain without reading them.",
        {"model": MODEL, "domain": DOMAIN},
        ["model"],
        read_only=True,
    ),
    "create": _tool(
        "Create one record. For invoices use invoice_create_draft instead.",
        {
            "model": MODEL,
            "values": _object('Field values of the new record, for example {"name": "Acme"}.'),
            "fields": FIELDS,
        },
        ["model", "values"],
    ),
    "write": _tool(
        "Update existing records: the same values are written on every id.",
        {"model": MODEL, "ids": IDS, "values": _object("Field values to write.")},
        ["model", "ids", "values"],
        destructive=True,
    ),
    "unlink": _tool(
        "Permanently delete records. It cannot be undone; ask the user before calling it.",
        {"model": MODEL, "ids": IDS},
        ["model", "ids"],
        destructive=True,
    ),
    "call_action": _tool(
        "Run a registered action on records. The available names are listed by capabilities. "
        "When the action answers confirmation_required, ask the user and repeat the call with "
        "confirmed=true.",
        {
            "action": _string("Registered name of the action, as returned by capabilities."),
            "ids": IDS,
            "kwargs": _object("Keyword arguments of the action method."),
            "confirmed": CONFIRMED,
        },
        ["action"],
        destructive=True,
    ),
    "modules_list": _tool(
        "List the installed modules, optionally filtered by name.",
        {"query": _string("Text contained in the technical or display name of the module.")},
        read_only=True,
    ),
    "module_describe": _tool(
        "Describe an installed module: its business objects, actions, reports and examples.",
        {"module": MODULE},
        ["module"],
        read_only=True,
    ),
    "capability_find": _tool(
        "Find which installed modules cover a need described in words, best match first.",
        {
            "query": _string("Words describing the need; at least 3 characters.", minLength=3),
            "limit": _integer("Maximum number of modules returned.", 1),
        },
        ["query"],
        read_only=True,
    ),
    "description_draft": _tool(
        "Generate a draft of the mcp.json description of an installed module. It saves nothing.",
        {"module": MODULE},
        ["module"],
        read_only=True,
    ),
    "register_actions_from_description": _tool(
        "Register the actions declared in the description of a module so call_action can run them.",
        {
            "module": MODULE,
            "overwrite": _boolean("Update the actions already registered. Default false."),
        },
        ["module"],
        destructive=True,
    ),
    "invoice_create_draft": _tool(
        "Create a draft invoice or credit note. It is not posted or sent.",
        {
            "partner_id": _integer("Id of the customer or vendor (res.partner).", 1),
            "move_type": _string(
                "Document type: customer invoice, customer credit note, vendor bill or "
                "vendor credit note. Default out_invoice.",
                enum=MOVE_TYPES,
            ),
            "invoice_date": _date("Invoice date."),
            "invoice_date_due": _date("Due date."),
            "lines": LINES,
            "currency_id": _integer("Id of the currency (res.currency).", 1),
            "ref": _string("External reference."),
            "journal_id": JOURNAL_ID,
        },
        ["partner_id"],
    ),
    "invoice_review": _tool(
        "Review an invoice and list its blocking issues and warnings. Call it before invoice_post.",
        {"invoice_id": INVOICE_ID},
        ["invoice_id"],
        read_only=True,
    ),
    "invoice_status": _tool(
        "Return the state and payment status of an invoice.",
        {"invoice_id": INVOICE_ID},
        ["invoice_id"],
        read_only=True,
    ),
    "invoice_pdf": _tool(
        "Return the PDF of an invoice.",
        {"invoice_id": INVOICE_ID},
        ["invoice_id"],
        read_only=True,
    ),
    "invoice_post": _tool(
        "Post a draft invoice: it gets its number and its accounting entries. "
        "Use dry_run=true to check it without posting." + CONFIRMED_HINT,
        {
            "invoice_id": INVOICE_ID,
            "dry_run": _boolean("Check whether it can be posted without posting it."),
            "confirmed": CONFIRMED,
        },
        ["invoice_id"],
        destructive=True,
    ),
    "invoice_register_payment": _tool(
        "Register and post a payment of a posted invoice." + CONFIRMED_HINT,
        {
            "invoice_id": INVOICE_ID,
            "amount": _number("Amount paid; the amount due when omitted."),
            "journal_id": JOURNAL_ID,
            "payment_date": _date("Payment date."),
            "memo": _string("Payment reference."),
            "confirmed": CONFIRMED,
        },
        ["invoice_id"],
        destructive=True,
    ),
    "invoice_reverse": _tool(
        "Create the credit note that reverses a posted invoice." + CONFIRMED_HINT,
        {
            "invoice_id": INVOICE_ID,
            "reason": _string("Reason of the reversal."),
            "date": _date("Date of the credit note."),
            "journal_id": JOURNAL_ID,
            "confirmed": CONFIRMED,
        },
        ["invoice_id"],
        destructive=True,
    ),
    "invoice_send": _tool(
        "Send an invoice by email to its customer or to another address." + CONFIRMED_HINT,
        {
            "invoice_id": INVOICE_ID,
            "email_to": _string("Recipient address; the customer of the invoice when omitted."),
            "subject": _string("Subject of the email."),
            "confirmed": CONFIRMED,
        },
        ["invoice_id"],
        destructive=True,
    ),
    "invoice_edi_supported": _tool(
        "List the electronic invoicing adapters and whether each one is available.",
        read_only=True,
    ),
    "invoice_edi_status": _tool(
        "Return the electronic invoicing status of an invoice.",
        {"invoice_id": INVOICE_ID},
        ["invoice_id"],
        read_only=True,
    ),
    "invoice_edi_download": _tool(
        "Return the electronic document (XML) of an invoice.",
        {
            "invoice_id": INVOICE_ID,
            "file_format": _string("Only xml is supported.", enum=["xml"]),
        },
        ["invoice_id"],
        read_only=True,
    ),
    "invoice_edi_send": _tool(
        "Send a posted invoice to the tax authority of its country." + CONFIRMED_HINT,
        {
            "invoice_id": INVOICE_ID,
            "adapter": _string(
                "Adapter returned by invoice_edi_supported; detected automatically when omitted."
            ),
            "confirmed": CONFIRMED,
        },
        ["invoice_id"],
        destructive=True,
    ),
    "invoice_edi_cancel": _tool(
        "Request the cancellation of an electronic invoice." + CONFIRMED_HINT,
        {
            "invoice_id": INVOICE_ID,
            "reason": _string("Reason of the cancellation."),
            "cancellation_type": _string("Cancellation code required by the authority."),
            "replacement_uuid": _string("UUID of the document that replaces it, if any."),
            "confirmed": CONFIRMED,
        },
        ["invoice_id"],
        destructive=True,
    ),
}


def get_tool_schemas():
    """Return the tool definitions by operation name."""
    return TOOL_SCHEMAS
