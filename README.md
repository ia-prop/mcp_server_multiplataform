# MCP Server Multiplataform

MCP access to Odoo for any AI client or AI manager: operate **every installed module**
(standard, Enterprise or custom) and run the **invoice lifecycle** (review, issue, send,
pay, credit) with scoped permissions, audit trail and multi-country e-invoicing.

Target: Odoo 18, 19 and 20; Community, Enterprise and custom modules.

## Layout

| Path | What | License |
| --- | --- | --- |
| `mcp_server_multiplataform/` | Odoo module: scoped API keys, permissions, action registry, audit log and the `/mcp_multiplat/call` JSON endpoint ([docs/odoo-core.md](docs/odoo-core.md)); invoice and EDI services | LGPL-3 |
| `mcp_server_multiplataform_ai_bridge/` | Odoo 20 Enterprise bridge: auto-install addon connecting MCP Multiplataform actions to native `ai_mcp` (`/mcp`) | LGPL-3 |
| `src/odoo_mcp_multiplat/` | Python MCP server (`odoo-mcp-multiplat`): transports, toolsets, formatting, module-description schema | Apache-2.0 |
| `docs/` | Documentation: [module self-description](docs/module-description.md), [Odoo core](docs/odoo-core.md), [MCP server](docs/server.md), [CI and structural checks](docs/ci.md) | Apache-2.0 |
| `tests/` | Python package tests | Apache-2.0 |
| `odd/tasks/` | Development feature documents | - |

## Status

All phases (0 to 3) complete and verified across Odoo 18, 19, and 20:
- **Fase 0 (Foundation):** Schema `module-description-v1.json`, structural checker `check-odoo-module`, CI matrix.
- **Fase 1 (Core & Discovery):** Scoped API keys, policies, audit log, `/mcp_multiplat/call` endpoint, module self-description & auto-discovery, Python MCP server with stdio transport.
- **Fase 2 (Invoicing Lifecycle):** 8 invoice operations (create draft, pre-post review, dry-run/post, PDF generation, status, payments, credit notes, send) with idempotency keys.
- **Fase 2b (Multi-country EDI):** 10 EDI adapters (ES VeriFactu, TicketBAI, Facturae, SII; MX CFDI 4.0; AR AFIP/ARCA; CL SII DTE; PE SUNAT; CO DIAN; generic account_edi) with graceful degradation.
- **Fase 3 (Remote Gateway & Bridge):** ASGI Streamable-HTTP transport with OAuth 2.1 (PKCE S256, DCR, protected resource metadata), multi-tenant routing, and `ai_mcp` bridge addon for Odoo 20 Enterprise.

26 MCP tools, resources, and prompts available over both stdio and HTTP.

## MCP server

The Python package `odoo-mcp-multiplat` exposes the Odoo module's endpoint to any MCP client
(Claude Desktop, Claude Code, Cursor, VS Code, Gemini CLI, ChatGPT, n8n...) as 26 tools, resources and
prompts. It supports both local **stdio** transport and remote **streamable-http** transport with OAuth 2.1 and multi-tenancy.
Install the Odoo module, create an API key with its MCP policy, then configure the client (see [docs/server.md](docs/server.md)):

```json
{
  "mcpServers": {
    "odoo": {
      "command": "odoo-mcp-multiplat",
      "args": ["serve"],
      "env": { "ODOO_URL": "https://your-odoo.example.com", "ODOO_MCP_KEY": "your-key" }
    }
  }
}
```

To run as a remote multi-tenant Streamable HTTP gateway with OAuth 2.1:

```bash
odoo-mcp-multiplat serve --transport streamable-http --host 0.0.0.0 --port 8000
```

## Odoo module

`mcp_server_multiplataform` gives an AI client one audited, scoped JSON entry point:
`POST /mcp_multiplat/call`, authenticated with an Odoo API key (`Authorization: Bearer`).
Each key carries a policy of scopes (`read`, `write`, `billing`, `admin`) and permission
lines (model × operation); every operation runs as the key's user under the Odoo access
rights, and every request is written to an audit log. Setup, the operations and their
parameters, the error codes, a `curl` example, the audit trail, the Docker test runner and
the Odoo 18/19/20 compatibility notes are in [docs/odoo-core.md](docs/odoo-core.md).

## Module self-description

Any module can describe itself to the AI with a
`static/description/mcp.json` file: what it does, its objects, states, workflows,
callable actions, reports and examples. Modules without the file remain operable
through runtime discovery. See [docs/module-description.md](docs/module-description.md)
and the [examples](examples/). Validate a file with:

```bash
uv run odoo-mcp-multiplat validate-description path/to/module/static/description/mcp.json
```

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.10+.

```bash
uv sync                 # create the environment and install runtime + dev dependencies
uv run pytest           # tests
uv run ruff check .     # lint
uv run ruff format --check .
uv run ty check         # type check
uv run odoo-mcp-multiplat validate-description examples/account.mcp.json examples/vet_appointment.mcp.json
uv run odoo-mcp-multiplat check-odoo-module mcp_server_multiplataform mcp_server_multiplataform_ai_bridge   # Odoo module structure
uv run odoo-mcp-multiplat --version
```

GitHub Actions runs the same checks on every push and pull request for Python
3.10–3.13, then builds the package and verifies that the wheel bundles the
description schema; see [docs/ci.md](docs/ci.md). `check-odoo-module` works on any
module directory: it checks the manifest, the XML data files, an optional
`static/description/mcp.json` and forbidden content, without executing module code.

> **macOS note:** if the project lives in a folder synced by iCloud Drive or another
> File Provider, the sync agent sets the `hidden` flag on the `.pth` files of an
> in-project `.venv`, and Python silently skips them (imports fail with
> `ModuleNotFoundError`). Keep the environment outside the synced folder:
>
> ```bash
> export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/odoo-mcp-multiplat"
> uv sync
> ```
