#!/usr/bin/env bash
# Runs the Odoo test suite of mcp_server_multiplataform in Docker. Usage: run_odoo_tests.sh [ODOO_VERSION=18] [extra odoo args]
set -euo pipefail
VERSION="${1:-18}"; shift || true
MODULE_DIR="$(cd "$(dirname "$0")/../.." && pwd)/mcp_server_multiplataform"
docker network create mcp-odoo-test >/dev/null 2>&1 || true
docker rm -f mcp-odoo-run mcp-odoo-pg >/dev/null 2>&1 || true
trap 'docker rm -f mcp-odoo-run mcp-odoo-pg >/dev/null 2>&1 || true' EXIT
docker run -d --name mcp-odoo-pg --network mcp-odoo-test -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres postgres:16 >/dev/null
for _ in $(seq 1 60); do docker exec mcp-odoo-pg pg_isready -U odoo >/dev/null 2>&1 && break; sleep 1; done
docker run --rm --name mcp-odoo-run --network mcp-odoo-test \
  -v "$MODULE_DIR:/mnt/extra-addons/mcp_server_multiplataform:ro" \
  -e HOST=mcp-odoo-pg -e USER=odoo -e PASSWORD=odoo -e PGDATABASE=test \
  odoo:"$VERSION" -d test -i mcp_server_multiplataform --test-enable --test-tags /mcp_server_multiplataform \
  --stop-after-init --log-level=test "$@"
