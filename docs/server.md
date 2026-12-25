# MCP server (`odoo-mcp-multiplat`)

The Python package is an MCP server over **stdio** that exposes the endpoint of the Odoo
module (`POST /mcp_multiplat/call`) to any MCP client: Claude Desktop, Claude Code, Cursor,
VS Code, Windsurf, Zed, Gemini CLI, n8n and the like. `server.py` builds one `MCPServer`
named `odoo-mcp-multiplat` with **13 tools** (`tools.py`), **2 resources and 1 resource
template** (`resources.py`) and **1 prompt** (`prompts.py`), each one operation of the
endpoint: the scopes, permission lines, confirmation gate and audit trail of
[odoo-core.md](odoo-core.md) apply unchanged.

## Requirements and installation

- Python 3.10 or later; the dependencies are `httpx`, `jsonschema`, the MCP Python SDK
  (`mcp>=2.2,<3`) and its type package `mcp-types` (`mcp-types>=2.2,<3`), which this package
  imports directly (`tools.py`, `prompts.py`); all declared in `pyproject.toml`.
- On the Odoo side: the module `mcp_server_multiplataform` installed, and an API key created
  with its MCP policy ([odoo-core.md](odoo-core.md), *Setup*).
- From a checkout, `uv sync` installs the dependencies of `uv.lock` and `uv run
  odoo-mcp-multiplat COMMAND` runs the command; `pip install .` installs the package.

## Configuration

`Settings.from_env` (`config.py`) reads three settings from the environment. Every problem
is raised together as a `ConfigError` whose message (`Invalid configuration: ...`) names the
variables and never shows a value (neither the API key nor the URL, which could hold
credentials); a refused `ODOO_URL` names its reason, for instance
`ODOO_URL must not contain user credentials`. `Settings.api_key` is also left out of `repr`.

| Variable | Meaning | Default | Validation |
| --- | --- | --- | --- |
| `ODOO_URL` | Base URL of the Odoo server; may hold a port and a path prefix (`http://localhost:8069/odoo`) | – | Required. Surrounding blanks and trailing slashes are removed, then the result is parsed as the HTTP client parses it: the scheme is `http` or `https` (case-insensitive), there is a host, the port is between 0 and 65535, and the URL carries no user credentials (`user:password@`), no query string and no fragment (a bare `?` or `#` included). It is kept as written. |
| `ODOO_MCP_KEY` | The Odoo API key carrying the MCP policy | – | Required. Surrounding blanks are removed; when unset or blank, `ODOO_API_KEY` is used instead. |
| `ODOO_MCP_TIMEOUT` | Timeout of every HTTP request, in seconds | `30` | Optional; blank means the default. Must be a finite number greater than 0 (`abc`, `0`, `-5`, `nan` and `inf` are refused). |

### Exit codes of `serve`

| Code | When |
| --- | --- |
| `0` | The server stopped after the client disconnected. A bare `odoo-mcp-multiplat`, `--help` and `--version` also exit 0. |
| `2` | `Settings.from_env` or `TenantRegistry.from_env` raised: the message is printed on stderr as `odoo-mcp-multiplat: Invalid configuration: ...`. A command line that argparse refuses also exits 2. |
| `3` | With `--health-check`, `client.health()` raised an `OdooMcpError`: the reason is printed on stderr and the server is not started. |

Whatever the exit path (a failed health check, a server that cannot be built or that fails
to run, a normal stop), `serve` closes its HTTP client before returning.

## Running

### stdio transport (local desktop clients)

```bash
odoo-mcp-multiplat serve                     # stdio, until the client disconnects
odoo-mcp-multiplat serve --transport stdio   # default transport
odoo-mcp-multiplat serve --health-check      # GET /mcp_multiplat/health first, exit 3 when it fails
```

The protocol travels on stdin and stdout; nothing else is written there (errors go to
stderr). The client calls `<ODOO_URL>/mcp_multiplat/call` with the bearer key and
`<ODOO_URL>/mcp_multiplat/health` (public) without it.

### streamable-http transport (remote clients, gateways, multi-tenant)

```bash
odoo-mcp-multiplat serve --transport streamable-http --host 127.0.0.1 --port 8000
odoo-mcp-multiplat serve --transport streamable-http --no-oauth   # without OAuth layer
```

Starts an ASGI gateway powered by Starlette and Uvicorn. Supports:
- **OAuth 2.1 protected resource metadata** at `/.well-known/oauth-protected-resource` (RFC 9728).
- **OAuth 2.1 authorization server metadata** at `/.well-known/oauth-authorization-server` (RFC 8414).
- **Dynamic Client Registration** at `/oauth/register` (RFC 7591).
- **PKCE Authorization Code flow** with S256 challenge at `/oauth/authorize` and token exchange at `/oauth/token`.
- **Client Credentials grant** at `/oauth/token`.
- **Bearer token authentication** on `/mcp`: unauthenticated requests receive 401 with `WWW-Authenticate: Bearer error="invalid_token", resource_metadata="..."`.
- **Multi-tenancy**:
  - Global endpoint `/mcp`: tenant resolved via `X-Odoo-Tenant` or `X-Tenant-ID` header, `?tenant=...` query, or default.
  - Per-tenant endpoint `/t/{tenant_id}/mcp`: explicitly routes to `tenant_id`.
  - Tenant health checks: `/health` (all tenants) and `/t/{tenant_id}/health`.

#### Multi-Tenant configuration

Set multiple Odoo backends via `ODOO_TENANTS` (JSON string) or `ODOO_TENANTS_FILE` (path to JSON file):

```json
{
  "company_a": {
    "url": "https://odoo-a.example.com",
    "api_key": "key-for-company-a",
    "name": "Company A"
  },
  "company_b": {
    "url": "https://odoo-b.example.com",
    "api_key": "key-for-company-b",
    "name": "Company B"
  }
}
```

### Client configuration

Claude Desktop (`claude_desktop_config.json`), Claude Code (`.mcp.json`) and Cursor
(`.cursor/mcp.json`) share the `mcpServers` object with `command`, `args` and `env`:

```json
{"mcpServers": {"odoo": {
  "command": "odoo-mcp-multiplat", "args": ["serve"],
  "env": {"ODOO_URL": "https://example.com", "ODOO_MCP_KEY": "<the API key>"}}}}
```

VS Code (`.vscode/mcp.json`) lists the server under `servers` with `type: "stdio"`:

```json
{"servers": {"odoo": {
  "type": "stdio", "command": "odoo-mcp-multiplat", "args": ["serve"],
  "env": {"ODOO_URL": "https://example.com", "ODOO_MCP_KEY": "<the API key>"}}}}
```

A desktop application does not always inherit the shell `PATH`: install the package, or
give the absolute path of the executable (`<environment>/bin/odoo-mcp-multiplat` after
`uv sync`; `UV_PROJECT_ENVIRONMENT` tells where the environment lives, see the README).

## Tools

`tools.py` registers one tool per endpoint operation (input schema from the type hints,
description from the docstring). Parameters, defaults and limits are those of the endpoint
([odoo-core.md](odoo-core.md), *Operations*); an optional parameter left empty is not sent.
The annotations are hints for the client: **read-only** (`read_only_hint` and
`idempotent_hint` true, `destructive_hint` false), **additive** (the three false) and
**destructive** (`destructive_hint` true, the other two false); `open_world_hint` is false
for every tool.

| Tool | Operation | Annotation | Scope and permission line needed | Purpose |
| --- | --- | --- | --- | --- |
| `odoo_capabilities` | `capabilities` | read-only | any one scope | What the key may do: user, scopes, permission lines, actions, limits. Call it first. |
| `odoo_modules_list` | `modules_list` | read-only | `read` | The installed modules, their state and description source; `query` narrows. |
| `odoo_module_describe` | `module_describe` | read-only | `read` | The description of one installed module and its registered actions. |
| `odoo_capability_find` | `capability_find` | read-only | `read` | "Which module should I use?": ranks the modules matching a need written in plain words. |
| `odoo_search_read` | `search_read` | read-only | `read`, and a `read` line on the model | Search with a domain and read in one call, paginated (`limit`, `offset`, `order`). |
| `odoo_read` | `read` | read-only | `read`, and a `read` line on the model | Read records by id; unknown ids are listed in `missing`. |
| `odoo_count` | `count` | read-only | `read`, and a `read` line on the model | Count the records matching a domain. |
| `odoo_create` | `create` | additive | `write`, and a `create` line on the model | Create one record. |
| `odoo_write` | `write` | destructive | `write`, and a `write` line on the model | Write values on existing records; returns the ids of the updated records. |
| `odoo_unlink` | `unlink` | destructive | `write`, and an `unlink` line on the model | Delete records; returns the ids of the deleted records. Irreversible through this server. |
| `odoo_call_action` | `call_action` | destructive | the action's scope, and an `action` line on its model | Run a registered action (a business method) on records. |
| `odoo_description_draft` | `description_draft` | read-only | `admin` | The auto-generated description of a module as a draft; writes nothing. |
| `odoo_register_actions` | `register_actions_from_description` | destructive | `admin` | Register the actions of a description as `<module>_<action>`. |
| `odoo_invoice_create_draft` | `invoice_create_draft` | additive | `billing` | Create a customer invoice or vendor bill in draft with partner, dates, lines. |
| `odoo_invoice_review` | `invoice_review` | read-only | `read` | Pre-posting checklist: partner data, VAT, lines, taxes, duplicates check. |
| `odoo_invoice_post` | `invoice_post` | destructive | `billing` | Validate/post an invoice; assigns sequence number; supports `dry_run=True`. |
| `odoo_invoice_status` | `invoice_status` | read-only | `read` | Full status: state, payment_state, amounts, PDF available, payments. |
| `odoo_invoice_pdf` | `invoice_pdf` | read-only | `read` | Render and download official QWeb PDF document as base64. |
| `odoo_invoice_send` | `invoice_send` | destructive-open | `billing` | Send invoice by email with PDF attached to customer. |
| `odoo_invoice_register_payment` | `invoice_register_payment` | destructive | `billing` | Register payment on posted invoice (amount, journal, date, memo). |
| `odoo_invoice_reverse` | `invoice_reverse` | destructive | `billing` | Create a credit note / reversal for a posted invoice. |
| `odoo_invoice_edi_supported` | `invoice_edi_supported` | read-only | `read` | List supported country EDI adapters (ES, MX, AR, CL, PE, CO) and whether each is installed. |
| `odoo_invoice_edi_status` | `invoice_edi_status` | read-only | `read` | Query electronic invoicing / tax authority status (UUID, CAE, CUFE, etc.). |
| `odoo_invoice_edi_send` | `invoice_edi_send` | destructive-open | `billing` | Send invoice electronically to tax authority (VeriFactu, CFDI, AFIP, DTE, SUNAT, DIAN). |
| `odoo_invoice_edi_cancel` | `invoice_edi_cancel` | destructive-open | `billing` | Request electronic cancellation with tax authority (SAT motive, etc.). |
| `odoo_invoice_edi_download` | `invoice_edi_download` | read-only | `read` | Download official signed electronic XML invoice document as base64. |

### The confirmation flow of `odoo_call_action`

When the action is flagged `confirmation_required`, Odoo stops the call before anything
runs with `confirmation_required` (409). The tool turns it into a normal result, not an
error: `status` `confirmation_required`, a `question`, the `details`, the `request_id` and
a `summary` ("Nothing ran. Confirmation required: ...").

`confirmation_prompt` (`odoo_client.py`) builds the question from the `details`: the action,
the first line of its description, the model, the ids (at most 10 are listed, then `...
(N records)`) and a `WARNING: the action is flagged as destructive.` when it is, for
instance `Odoo requires your confirmation before running 'archive_partner' (Archive the
selected partners) on res.partner for records 7. Proceed?`

The model shows the question to the user and calls the tool again with `confirmed: true`
only once the user agreed; the second call answers `{"status": "done", ...}` and nothing
ran in between. `confirmed` is sent to the endpoint only when it is true: `false` and an
omitted value both mean a first, unconfirmed call. The instructions of the server and the
prompt say: never confirm on your own.

## Resources and prompts

The resources `odoo://capabilities` (`capabilities`) and `odoo://modules` (`modules_list`),
and the templates `odoo://module/{name}` (`module_describe` on the installed module `name`),
`odoo://invoice/{id}` (`invoice_status` of invoice `id`), `odoo://invoice/{id}/pdf` (`invoice_pdf`
of invoice `id`), and `odoo://invoice/{id}/edi` (`invoice_edi_status` of invoice `id`) answer the indented JSON
of their operation (`application/json`); a `not_found` of the
endpoint surfaces as a resource-not-found error, any other `OdooMcpError` as a resource
error carrying the message (never the key).

The prompts:
- `odoo_module_guide(module)`: returns two user messages with the module description and working rules.
- `odoo_invoice_issue_guide()`: returns the step-by-step workflow for creating, reviewing, validating,
  sending, paying and reversing invoices in Odoo.

## How results are rendered

Every tool returns one object: the fields of the endpoint result plus a `summary` built by
`formatting.py` (`summarize_result`), which always wins over a field of the result with that
name; the structured fields are left untouched and the server applies no size cap of its own.

- **Records** (`render_records`): a first line `N records:` (`No records.` when empty), then
  one line per record, `#<id>: field=value | field=value` (for instance
  `#7: name=Azure | email=azure@example.com`); a record without fields prints `(no
  fields)`. `odoo_search_read` appends `(total T, limit L, offset O)` and `odoo_read` the
  line `Missing: ...`.
- **Values**: `null`, `true` and `false` as such; a string as it is; anything else as compact
  JSON. A string of at least 64 base64 characters mixing at least three of the four classes
  (lowercase, uppercase, digits, `+/`) prints as `[binary N chars]`; anything longer than 80
  characters is cut at 77 and ends with `...`.
- **The rest**: `odoo_count` prints `N records.`, `odoo_create` `Created record #<id>.`,
  `odoo_write` `Updated records: <ids>.` and `odoo_unlink` `Deleted records: <ids>.` (the
  endpoint returns the ids of the written and deleted records, `none` when the list is
  empty), `odoo_call_action` `Action done on records ...` plus the JSON of the method's
  result; the module-level operations are rendered as titled sections of one-line items;
  anything without a renderer, or a result that is not an object, as indented JSON.

## Errors

`OdooMcpClient` raises one exception type, `OdooMcpError` (`odoo_client.py`), with the
`code`, the `message`, the HTTP `status`, the `details` and the `request_id`. Its text is
the text of the tool, resource or prompt error: `[403 permission_denied] No permission line
grants read on res.partner. (request abc123)`, or `[network_error] Odoo could not be
reached: connection refused` without status and request id.

The request id names the entry of `mcp.audit.log` (*MCP › Audit Log*, readable by MCP
Administrators); it is absent when the request never reached the module. The codes of the
envelope are those of the module ([odoo-core.md](odoo-core.md), *Errors*); the client adds
five of its own:

| Code | When |
| --- | --- |
| `unauthorized` | Odoo itself answered 401 or 403 without an envelope: its bearer authentication refused the key, the request never reached the module. |
| `payload_too_large` | A 413 without an envelope (Odoo itself, or a proxy). |
| `protocol_error` | The answer is not a valid envelope: a login page, a JSON body without `ok`, an error without a code... |
| `network_error` | The request did not complete: connection refused, or a timeout of `ODOO_MCP_TIMEOUT`. |
| `health_error` | `--health-check` got a status other than 200 or a body that is not a JSON object. |

## Security notes

- The key travels only in the `Authorization: Bearer` header of the `POST
  <ODOO_URL>/mcp_multiplat/call` requests; the public health check
  (`GET /mcp_multiplat/health`) is sent without it. It is never logged (the package writes
  no log), never echoed in a tool, resource or prompt result, never part of a configuration
  or error message, and left out of `repr(Settings)`.
- The server runs with the rights of the Odoo user behind the key: every operation applies
  the Odoo access rights and record rules of that user and is audited. The tool annotations
  are hints for the client; the Odoo side decides what runs.
- On Odoo 18 and 19 the wizard creates a global Odoo API key: the policy restricts only the
  MCP endpoint, and the same token also works on the XML-RPC/JSON-RPC routes with the full
  rights of its user. On 20 the key carries the `mcp_multiplat` scope
  ([odoo-core.md](odoo-core.md)).

## Testing

The tests open no socket: `OdooMcpClient` accepts an httpx transport and the tests pass
`httpx.MockTransport` with a handler that answers the envelopes of the module
(`tests/test_odoo_client.py`, `tests/test_tools.py`). `tests/test_server.py` builds the
server over such a client and drives it with the in-memory client of the SDK
(`mcp.Client(server)`: `list_tools`, `call_tool`, `read_resource`, `get_prompt`).
`tests/test_cli.py` replaces `run_server`, so `serve` returns before touching stdio, and
asserts the exit codes 0, 2 and 3 and that the Odoo client is closed on every exit path;
`tests/test_formatting.py` covers the renderers.
