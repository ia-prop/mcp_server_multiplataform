# MCP Server Multiplataform

MCP access to Odoo for any AI client or AI manager: operate **every installed module**
(standard, Enterprise or custom) and run the **invoice lifecycle** (review, issue, send,
pay, credit) with scoped permissions, audit trail and multi-country e-invoicing.

Target: Odoo 18, 19 and 20; Community, Enterprise and custom modules.

## Layout

| Path | What | License |
| --- | --- | --- |
| `mcp_server_multiplataform/` | Odoo module: permissions, action registry, audit log, module self-description, invoice and EDI services | LGPL-3 |
| `src/odoo_mcp_multiplat/` | Python MCP server (`odoo-mcp-multiplat`): transports, toolsets, formatting | Apache-2.0 |
| `schema/` | JSON Schemas published by this project | Apache-2.0 |
| `docs/` | Documentation | Apache-2.0 |
| `tests/` | Python package tests | Apache-2.0 |
| `odd/tasks/` | Development feature documents | - |

## Status

Fase 0 (foundation): repository skeleton, module self-description schema, CI.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.10+.

```bash
uv sync                 # create .venv and install runtime + dev dependencies
uv run pytest           # tests
uv run ruff check .     # lint
uv run ruff format --check .
uv run ty check         # type check
uv run odoo-mcp-multiplat --version
```
