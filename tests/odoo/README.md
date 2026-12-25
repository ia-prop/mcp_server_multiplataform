# Odoo module tests (Docker)

Runs the Odoo test suite of `mcp_server_multiplataform` (`TransactionCase`, tagged
`at_install`) against the official `odoo:18` image with a throw-away PostgreSQL 16
database. Nothing is installed on the host and no `.venv` is created.

```bash
tests/odoo/run_odoo_tests.sh                 # Odoo 18
tests/odoo/run_odoo_tests.sh 19              # another version (image must be pulled)
tests/odoo/run_odoo_tests.sh 18 --test-tags /mcp_server_multiplataform:test_mcp_scope
```

Any extra argument is passed to `odoo` after the defaults, so it overrides them.

## What it does

1. Creates the Docker network `mcp-odoo-test` and starts `postgres:16` as `mcp-odoo-pg`
   (user, password and a fresh database named `test`).
2. Runs `odoo -d test -i mcp_server_multiplataform,account --test-enable
   --test-tags /mcp_server_multiplataform --stop-after-init --log-level=test` with the module
   mounted read-only in `/mnt/extra-addons`.
3. Removes both containers on exit.

## Reading the result

The script exits with the Odoo exit code: `0` when every test passes, non-zero when a
test fails or the module cannot be installed (Odoo returns `1` for failed tests). Look
for these lines in the output:

```text
odoo.tests.stats: mcp_server_multiplataform: 12 tests 1.23s 456 queries
Module mcp_server_multiplataform: 0 failures, 0 errors of 12 tests
```

A failure is reported per test with a traceback at `ERROR`/`CRITICAL` level. Python may
warn that it cannot write `__pycache__` under the read-only mount; that is harmless.

The database is recreated on every run, so the tests always start from a fresh install.
