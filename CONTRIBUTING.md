# Contributing to MCP Server Multiplataform

Thank you for your interest in contributing to **MCP Server Multiplataform**!

This project bridges Odoo with AI clients through the Model Context Protocol (MCP). It consists of:
1. **Odoo Modules (`mcp_server_multiplataform/`, `mcp_server_multiplataform_ai_bridge/`)**: LGPL-3 licensed backend modules providing scoped endpoints, permission management, invoicing workflows, and country EDI adapters.
2. **Python MCP Server (`src/odoo_mcp_multiplat/`)**: Apache-2.0 licensed MCP server offering stdio and Streamable-HTTP transports.

---

## Development Setup

The project uses [uv](https://docs.astral.sh/uv/) for Python dependency management.

### Prerequisites

* Python 3.10 or higher
* [uv](https://docs.astral.sh/uv/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`)
* Docker & Docker Compose (optional, for running Odoo test suites)

### Initializing the Environment

```bash
git clone https://github.com/vicbas/mcp_server_multiplataform.git
cd mcp_server_multiplataform

# Install runtime and development dependencies
uv sync
```

> **macOS Note:** If the repository is located within an iCloud or File Provider synced folder, store your virtual environment outside to prevent `UF_HIDDEN` flag issues with `.pth` files:
> ```bash
> export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/odoo-mcp-multiplat"
> uv sync
> ```

---

## Running Quality Checks

Before submitting changes, ensure all checks pass:

### 1. Python Linting, Formatting & Type Checks

```bash
# Code style and linting
uv run ruff check .

# Format checks
uv run ruff format --check .

# Static type checking
uv run ty check
```

### 2. Python Unit & Integration Tests

```bash
uv run pytest
```

### 3. Odoo Module Structural Checks

Ensure manifests, XML data files, and `mcp.json` descriptions conform to requirements:

```bash
# Check description files against JSON Schema
uv run odoo-mcp-multiplat validate-description examples/account.mcp.json examples/vet_appointment.mcp.json

# Check Odoo modules structure
uv run odoo-mcp-multiplat check-odoo-module mcp_server_multiplataform mcp_server_multiplataform_ai_bridge
```

### 4. Odoo Test Suite (Docker)

To run the Odoo tests across supported versions (18, 19, 20):

```bash
# Run tests for Odoo 18
tests/odoo/run_odoo_tests.sh 18

# Run tests for Odoo 19
tests/odoo/run_odoo_tests.sh 19

# Run tests for Odoo 20
tests/odoo/run_odoo_tests.sh 20
```

---

## Guidelines for Code Contributions

1. **Clean-room principle:** Never copy proprietary or closed-source code (e.g. Odoo Enterprise OEEL-1 code). Rely only on public flows and APIs.
2. **Cross-version compatibility:** Use `odoo_mcp_multiplat.mcp_compat` or runtime feature checks (`odoo.release.version_info`) rather than version branches in the main repository.
3. **Security first:** All MCP operations run as the API key's user (`su=False`) and respect Odoo ACLs and record rules. Sudo is restricted strictly to structural metadata or system audit logging.
4. **Test-first:** New tools or endpoints should include unit tests and corresponding Odoo tests where applicable.
5. **Commit style:** Write clear Conventional Commit messages (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`).
