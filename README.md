# MCP Server Multiplataform

MCP access to Odoo for any AI client or AI manager: operate **every installed module**
(standard, Enterprise or custom) and run the **invoice lifecycle** (review, issue, send,
pay, credit) with scoped permissions, audit trail and multi-country e-invoicing.

Target: Odoo 18, 19 and 20; Community, Enterprise and custom modules.

## Layout

| Path | What | License |
| --- | --- | --- |
| `mcp_server_multiplataform/` | Odoo module: permissions, action registry, audit log, module self-description, invoice and EDI services | LGPL-3 |
| `src/odoo_mcp_multiplat/` | Python MCP server (`odoo-mcp-multiplat`): transports, toolsets, formatting, module-description schema | Apache-2.0 |
| `docs/` | Documentation | Apache-2.0 |
| `tests/` | Python package tests | Apache-2.0 |
| `odd/tasks/` | Development feature documents | - |

## Status

Fase 0 (foundation): repository skeleton, module self-description schema, CI.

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
uv run odoo-mcp-multiplat --version
```

> **macOS note:** if the project lives in a folder synced by iCloud Drive or another
> File Provider, the sync agent sets the `hidden` flag on the `.pth` files of an
> in-project `.venv`, and Python silently skips them (imports fail with
> `ModuleNotFoundError`). Keep the environment outside the synced folder:
>
> ```bash
> export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/odoo-mcp-multiplat"
> uv sync
> ```
