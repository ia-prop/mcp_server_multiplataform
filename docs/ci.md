# CI and structural checks

Every push to any branch and every pull request runs
[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) on `ubuntu-latest` for
Python 3.10, 3.11, 3.12 and 3.13, the versions `pyproject.toml` declares. The
matrix sets `UV_PYTHON`, so uv creates the project environment with that
interpreter and every `uv run` step uses it. The workflow needs no secrets and
only `contents: read`.

## Steps

1. **Install dependencies**: `uv sync` installs the runtime dependencies and the
   `dev` dependency group exactly as resolved in `uv.lock`; `UV_LOCKED=1` makes the
   job fail instead of re-resolving if the lock is out of date.
2. **Lint**: `uv run ruff check .`
3. **Formatting**: `uv run ruff format --check .`
4. **Type check**: `uv run ty check` on `src/` and `tests/`.
5. **Tests**: `uv run pytest`.
6. **Description examples**:
   `uv run odoo-mcp-multiplat validate-description examples/account.mcp.json examples/vet_appointment.mcp.json`
7. **Odoo module structure**:
   `uv run odoo-mcp-multiplat check-odoo-module mcp_server_multiplataform`
8. **Build**: `uv build`.
9. **Wheel content**:
   `uv run python -m zipfile -l dist/*.whl | grep "odoo_mcp_multiplat/schema/module-description-v1.json"`

The wheel check exists because the JSON schema is package data: if a packaging
change stops bundling it, `validate-description` and `check-odoo-module` fail at
runtime instead of at build time.

## `check-odoo-module`

```bash
uv run odoo-mcp-multiplat check-odoo-module PATH [PATH ...]
```

For each module directory the command prints `OK <path>` or `ERROR <path>`
followed by one `  - <problem>` line per problem. The exit code is `0` when every
module is valid and `1` otherwise. Each problem starts with the path of the file
it refers to, relative to the module directory. A path that is not a directory is
reported as `not a directory`.

Nothing in the module is imported or executed: the manifest is read with
`ast.literal_eval`, as Odoo does, XML files are only parsed and the other files
are only scanned as text. Rules:

1. `__manifest__.py` exists, parses and is a `dict`.
2. The manifest declares `name`, `version`, `license` and `depends`; each missing
   key is one problem.
3. `__init__.py` exists.
4. Every `.xml` file under the module is well-formed.
5. `static/description/mcp.json`, when present, validates against the module
   description schema ([module-description.md](module-description.md)); each
   validator error is one problem.
6. No `.py`, `.xml` or `.json` file contains `mcp_server_odoo` (the reference
   project; this repository is a clean-room implementation) or `OEEL` (no
   Enterprise-licensed code may be copied into it).

## Odoo module tests

The `odoo` job runs the Odoo test suite of `mcp_server_multiplataform` on Odoo 18, 19 and 20
(`strategy.matrix.odoo`, `timeout-minutes: 25`, `permissions: contents: read`) through
`tests/odoo/run_odoo_tests.sh <version>`: the script boots a `postgres:16` container and the
`odoo:<version>` image on a dedicated Docker network, installs the module read-only mounted
from `/mnt/extra-addons`, runs `--test-tags /mcp_server_multiplataform --stop-after-init`,
removes its containers and network on exit and returns a non-zero code when a test fails.
Locally the same command runs the three versions: 120 tests pass on Odoo 18 and 19, 196 on
Odoo 20 (the 20 image is a nightly; its API keys carry a suffix, handled by the tests).

## Running the same checks locally

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run ty check
uv run odoo-mcp-multiplat validate-description examples/account.mcp.json examples/vet_appointment.mcp.json
uv run odoo-mcp-multiplat check-odoo-module mcp_server_multiplataform
uv build && uv run python -m zipfile -l dist/*.whl | grep "odoo_mcp_multiplat/schema/module-description-v1.json"
tests/odoo/run_odoo_tests.sh 18   # and 19, 20
```

If the project lives in a folder synced by a File Provider, export
`UV_PROJECT_ENVIRONMENT` first (see the Development section of the README).

## When CI fails

- Fix the reported problem rather than silencing the check: no new ignores, no
  deleted steps.
- Run the failing command locally before pushing again; the list above is the same
  sequence the workflow runs.
- A failure that appears on one Python version only is a compatibility bug, not a
  flaky step.
