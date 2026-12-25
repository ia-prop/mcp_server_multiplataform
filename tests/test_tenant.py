"""Tests for multi-tenant registry and tenant resolution."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from odoo_mcp_multiplat.config import Settings
from odoo_mcp_multiplat.tenant import Tenant, TenantError, TenantRegistry


def test_tenant_dataclass_valid() -> None:
    tenant = Tenant(
        id="acme",
        name="Acme Corp",
        odoo_url="https://odoo.acme.com/",
        api_key="secret-key-123",
        timeout=45.0,
        active=True,
    )
    assert tenant.id == "acme"
    assert tenant.name == "Acme Corp"
    assert tenant.odoo_url == "https://odoo.acme.com"  # trailing slash stripped
    assert tenant.timeout == 45.0
    assert tenant.active is True

    # Ensure api_key is hidden in repr
    assert "secret-key-123" not in repr(tenant)

    # Settings property
    settings = tenant.settings
    assert isinstance(settings, Settings)
    assert settings.odoo_url == "https://odoo.acme.com"
    assert settings.api_key == "secret-key-123"
    assert settings.timeout == 45.0
    assert settings.call_url == "https://odoo.acme.com/mcp_multiplat/call"
    assert settings.health_url == "https://odoo.acme.com/mcp_multiplat/health"


def test_tenant_dataclass_frozen() -> None:
    tenant = Tenant(
        id="t1",
        name="Tenant 1",
        odoo_url="https://t1.example.com",
        api_key="key",
    )
    with pytest.raises(FrozenInstanceError):
        setattr(tenant, "name", "New Name")  # noqa: B010


def test_tenant_dataclass_validation() -> None:
    with pytest.raises(TenantError, match="id"):
        Tenant(id="", name="N", odoo_url="https://x.com", api_key="k")

    with pytest.raises(TenantError, match="odoo_url"):
        Tenant(id="t1", name="N", odoo_url="", api_key="k")

    with pytest.raises(TenantError, match="api_key"):
        Tenant(id="t1", name="N", odoo_url="https://x.com", api_key="")

    with pytest.raises(TenantError, match="timeout"):
        Tenant(id="t1", name="N", odoo_url="https://x.com", api_key="k", timeout=0)

    with pytest.raises(TenantError, match="timeout"):
        Tenant(id="t1", name="N", odoo_url="https://x.com", api_key="k", timeout=-5)


def test_tenant_registry_get_and_list() -> None:
    t1 = Tenant(id="t1", name="Tenant 1", odoo_url="https://t1.com", api_key="k1", active=True)
    t2 = Tenant(id="t2", name="Tenant 2", odoo_url="https://t2.com", api_key="k2", active=False)

    registry = TenantRegistry(tenants={"t1": t1, "t2": t2}, default_tenant_id="t1")

    assert len(registry) == 2
    assert "t1" in registry
    assert "t2" in registry
    assert "t3" not in registry

    assert registry.get("t1") == t1
    assert registry.get("t2") == t2

    with pytest.raises(TenantError, match="t3"):
        registry.get("t3")

    # List active only vs all
    assert registry.list_tenants(active_only=True) == [t1]
    assert registry.list_tenants(active_only=False) == [t1, t2]

    # Register dynamic
    t3 = Tenant(id="t3", name="Tenant 3", odoo_url="https://t3.com", api_key="k3")
    registry.register(t3)
    assert len(registry) == 3
    assert registry.get("t3") == t3


def test_tenant_resolution_priority() -> None:
    registry = TenantRegistry(default_tenant_id="fallback_tenant")

    # 1. Path takes highest priority
    resolved = registry.resolve_tenant_id(
        path="/t/path_tenant/call",
        headers={"X-Odoo-Tenant": "header_tenant"},
        query_params={"tenant": "query_tenant"},
    )
    assert resolved == "path_tenant"

    # Path at root or with trailing slash
    assert registry.resolve_tenant_id(path="/t/alpha") == "alpha"
    assert registry.resolve_tenant_id(path="/t/alpha/") == "alpha"
    assert registry.resolve_tenant_id(path="/prefix/t/sub-tenant_1/api") == "sub-tenant_1"

    # 2. Headers take priority over query and fallback
    resolved = registry.resolve_tenant_id(
        headers={"X-Odoo-Tenant": "hdr_tenant"},
        query_params={"tenant": "query_tenant"},
    )
    assert resolved == "hdr_tenant"

    # Case-insensitive headers: X-Odoo-Tenant
    assert registry.resolve_tenant_id(headers={"x-odoo-tenant": "lower_hdr"}) == "lower_hdr"

    # Case-insensitive headers: X-Tenant-ID
    assert registry.resolve_tenant_id(headers={"x-tenant-id": "id_hdr"}) == "id_hdr"
    assert registry.resolve_tenant_id(headers={"X-Tenant-ID": "id_hdr_upper"}) == "id_hdr_upper"

    # X-Odoo-Tenant takes precedence over X-Tenant-ID
    assert (
        registry.resolve_tenant_id(headers={"X-Odoo-Tenant": "primary", "X-Tenant-ID": "secondary"})
        == "primary"
    )

    # 3. Query params take priority over fallback
    resolved = registry.resolve_tenant_id(
        query_params={"tenant": "query_tenant"},
    )
    assert resolved == "query_tenant"
    assert registry.resolve_tenant_id(query_params={"TENANT": "upper_query"}) == "upper_query"

    # 4. Fallback when nothing matches
    assert registry.resolve_tenant_id() == "fallback_tenant"
    assert (
        registry.resolve_tenant_id(path="/other/path", headers={}, query_params={})
        == "fallback_tenant"
    )


def test_tenant_registry_from_env_json() -> None:
    tenants_json = json.dumps(
        {
            "tenant_a": {
                "url": "https://a.odoo.com",
                "api_key": "key-a",
                "name": "Tenant Alpha",
                "timeout": 20.0,
                "active": True,
            },
            "tenant_b": {
                "odoo_url": "https://b.odoo.com",
                "key": "key-b",
            },
        }
    )

    env = {
        "ODOO_TENANTS": tenants_json,
        "ODOO_DEFAULT_TENANT": "tenant_a",
    }

    registry = TenantRegistry.from_env(env)
    assert len(registry) == 2
    assert registry.default_tenant_id == "tenant_a"

    ta = registry.get("tenant_a")
    assert ta.id == "tenant_a"
    assert ta.name == "Tenant Alpha"
    assert ta.odoo_url == "https://a.odoo.com"
    assert ta.api_key == "key-a"
    assert ta.timeout == 20.0
    assert ta.active is True

    tb = registry.get("tenant_b")
    assert tb.id == "tenant_b"
    assert tb.name == "tenant_b"  # defaulted to tid
    assert tb.odoo_url == "https://b.odoo.com"
    assert tb.api_key == "key-b"
    assert tb.timeout == 30.0  # default
    assert tb.active is True  # default


def test_tenant_registry_from_env_json_errors() -> None:
    with pytest.raises(TenantError, match="Invalid JSON"):
        TenantRegistry.from_env({"ODOO_TENANTS": "{invalid-json"})

    with pytest.raises(TenantError, match="JSON object"):
        TenantRegistry.from_env({"ODOO_TENANTS": '["not", "a", "dict"]'})

    with pytest.raises(TenantError, match="empty"):
        TenantRegistry.from_env({"ODOO_TENANTS": "{}"})

    with pytest.raises(TenantError, match="missing required 'url'"):
        TenantRegistry.from_env({"ODOO_TENANTS": json.dumps({"t1": {"api_key": "k"}})})

    with pytest.raises(TenantError, match="missing required 'api_key'"):
        TenantRegistry.from_env({"ODOO_TENANTS": json.dumps({"t1": {"url": "https://x.com"}})})


def test_tenant_registry_from_env_file(tmp_path: Path) -> None:
    config_file = tmp_path / "tenants.json"

    data = {
        "prod": {
            "url": "https://prod.odoo.com",
            "api_key": "prod-key",
            "name": "Production",
        }
    }
    config_file.write_text(json.dumps(data), encoding="utf-8")

    registry = TenantRegistry.from_env({"ODOO_TENANTS_FILE": str(config_file)})
    assert len(registry) == 1
    assert "prod" in registry
    assert registry.get("prod").name == "Production"


def test_tenant_registry_from_env_file_missing() -> None:
    with pytest.raises(TenantError, match="not found"):
        TenantRegistry.from_env({"ODOO_TENANTS_FILE": "/non/existent/path/tenants.json"})


def test_tenant_registry_from_env_fallback_odoo_url() -> None:
    env = {
        "ODOO_URL": "https://single.odoo.com",
        "ODOO_MCP_KEY": "single-key",
        "ODOO_MCP_TIMEOUT": "15",
        "ODOO_DEFAULT_TENANT": "main",
        "ODOO_TENANT_NAME": "Main Odoo",
    }
    registry = TenantRegistry.from_env(env)
    assert len(registry) == 1
    assert registry.default_tenant_id == "main"
    tenant = registry.get("main")
    assert tenant.id == "main"
    assert tenant.name == "Main Odoo"
    assert tenant.odoo_url == "https://single.odoo.com"
    assert tenant.api_key == "single-key"
    assert tenant.timeout == 15.0


def test_tenant_registry_from_env_fallback_invalid_url() -> None:
    env = {
        "ODOO_URL": "invalid-url",
        "ODOO_MCP_KEY": "single-key",
    }
    with pytest.raises(TenantError, match="Failed to create default tenant"):
        TenantRegistry.from_env(env)


def test_tenant_registry_from_env_invalid_fields() -> None:
    with pytest.raises(TenantError, match="Invalid tenant ID"):
        TenantRegistry.from_env(
            {"ODOO_TENANTS": json.dumps({"": {"url": "https://x.com", "api_key": "k"}})}
        )

    with pytest.raises(TenantError, match="must be an object"):
        TenantRegistry.from_env({"ODOO_TENANTS": json.dumps({"t1": "not-a-dict"})})

    with pytest.raises(TenantError, match="invalid timeout"):
        TenantRegistry.from_env(
            {
                "ODOO_TENANTS": json.dumps(
                    {"t1": {"url": "https://x.com", "api_key": "k", "timeout": "not-a-num"}}
                )
            }
        )

    with pytest.raises(TenantError, match="timeout must be a positive number"):
        TenantRegistry.from_env(
            {
                "ODOO_TENANTS": json.dumps(
                    {"t1": {"url": "https://x.com", "api_key": "k", "timeout": -10}}
                )
            }
        )


def test_tenant_registry_from_env_no_config() -> None:
    with pytest.raises(TenantError, match="No tenant configuration found"):
        TenantRegistry.from_env({})
