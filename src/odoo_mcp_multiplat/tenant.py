"""Multi-tenant registry and tenant resolution for Odoo MCP multi-platform."""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from odoo_mcp_multiplat.config import DEFAULT_TIMEOUT, ConfigError, Settings

_PATH_TENANT_RE = re.compile(r"/t/(?P<tenant>[a-z0-9_-]+)(?:/|$)")


class TenantError(ValueError):
    """Raised when tenant configuration, resolution or retrieval fails."""


@dataclass(frozen=True)
class Tenant:
    """Configuration for one Odoo tenant."""

    id: str
    name: str
    odoo_url: str
    api_key: str = field(repr=False)
    timeout: float = DEFAULT_TIMEOUT
    active: bool = True

    def __post_init__(self) -> None:
        if not self.id or not isinstance(self.id, str):
            raise TenantError("Tenant id must be a non-empty string")
        if not self.odoo_url or not isinstance(self.odoo_url, str):
            raise TenantError("Tenant odoo_url must be a non-empty string")
        if not self.api_key or not isinstance(self.api_key, str):
            raise TenantError("Tenant api_key must be a non-empty string")
        if not (math.isfinite(self.timeout) and self.timeout > 0):
            raise TenantError("Tenant timeout must be a positive number of seconds")
        object.__setattr__(self, "odoo_url", self.odoo_url.rstrip("/"))

    @property
    def settings(self) -> Settings:
        """Return the Settings representation for reaching this tenant's Odoo backend."""
        return Settings(odoo_url=self.odoo_url, api_key=self.api_key, timeout=self.timeout)


class TenantRegistry:
    """Registry managing multi-tenant routing, resolution and loading."""

    def __init__(
        self,
        tenants: dict[str, Tenant] | None = None,
        default_tenant_id: str = "default",
    ) -> None:
        self._tenants: dict[str, Tenant] = dict(tenants) if tenants else {}
        self.default_tenant_id: str = default_tenant_id

    def __len__(self) -> int:
        return len(self._tenants)

    def __contains__(self, tenant_id: str) -> bool:
        return tenant_id in self._tenants

    def register(self, tenant: Tenant) -> None:
        """Register or update a tenant in the registry."""
        self._tenants[tenant.id] = tenant

    def get(self, tenant_id: str) -> Tenant:
        """Return the Tenant for tenant_id or raise TenantError naming the tenant_id."""
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            raise TenantError(f"Tenant {tenant_id!r} not found")
        return tenant

    def list_tenants(self, active_only: bool = True) -> list[Tenant]:
        """Return tenants, optionally filtered to only active ones."""
        if active_only:
            return [t for t in self._tenants.values() if t.active]
        return list(self._tenants.values())

    def resolve_tenant_id(
        self,
        headers: Mapping[str, str] | None = None,
        query_params: Mapping[str, str] | None = None,
        path: str | None = None,
    ) -> str:
        """Resolve a tenant ID from path, headers, or query params, with fallback."""
        # 1. Path: regex /t/(?P<tenant>[a-z0-9_-]+)/?
        if path:
            match = _PATH_TENANT_RE.search(path)
            if match:
                return match.group("tenant")

        # 2. Headers: X-Odoo-Tenant, X-Tenant-ID (case-insensitive)
        if headers:
            normalized = {k.lower(): v.strip() for k, v in headers.items() if isinstance(v, str)}
            for header_name in ("x-odoo-tenant", "x-tenant-id"):
                val = normalized.get(header_name)
                if val:
                    return val

        # 3. Query params: tenant
        if query_params:
            for k, v in query_params.items():
                if k.lower() == "tenant" and isinstance(v, str) and v.strip():
                    return v.strip()

        # 4. Fallback to default_tenant_id
        return self.default_tenant_id

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> TenantRegistry:
        """Build TenantRegistry from environment variables or mapping."""
        env = os.environ if environ is None else environ
        default_id = env.get("ODOO_DEFAULT_TENANT", "default").strip() or "default"

        # 1. If ODOO_TENANTS is set:
        raw_tenants_json = env.get("ODOO_TENANTS")
        if raw_tenants_json is not None and raw_tenants_json.strip():
            try:
                data = json.loads(raw_tenants_json)
            except (json.JSONDecodeError, ValueError) as err:
                raise TenantError(f"Invalid JSON in ODOO_TENANTS: {err}") from err
            tenants = cls._parse_tenants_dict(data)
            return cls(tenants=tenants, default_tenant_id=default_id)

        # 2. If ODOO_TENANTS_FILE is set:
        tenants_file = env.get("ODOO_TENANTS_FILE")
        if tenants_file is not None and tenants_file.strip():
            path = Path(tenants_file.strip())
            if not path.is_file():
                raise TenantError(f"ODOO_TENANTS_FILE not found: {tenants_file}")
            try:
                content = path.read_text(encoding="utf-8")
                data = json.loads(content)
            except (json.JSONDecodeError, ValueError) as err:
                raise TenantError(f"Invalid JSON in {tenants_file}: {err}") from err
            except OSError as err:
                raise TenantError(f"Cannot read {tenants_file}: {err}") from err
            tenants = cls._parse_tenants_dict(data)
            return cls(tenants=tenants, default_tenant_id=default_id)

        # 3. Default/fallback: if ODOO_URL is set:
        if "ODOO_URL" in env and env["ODOO_URL"].strip():
            try:
                settings = Settings.from_env(env)
            except ConfigError as err:
                raise TenantError(
                    f"Failed to create default tenant from environment: {err}"
                ) from err
            tenant_name = env.get("ODOO_TENANT_NAME", "Default Tenant").strip() or "Default Tenant"
            tenant = Tenant(
                id=default_id,
                name=tenant_name,
                odoo_url=settings.odoo_url,
                api_key=settings.api_key,
                timeout=settings.timeout,
                active=True,
            )
            return cls(tenants={tenant.id: tenant}, default_tenant_id=default_id)

        raise TenantError(
            "No tenant configuration found in environment (ODOO_TENANTS, ODOO_TENANTS_FILE, or ODOO_URL)"
        )

    @staticmethod
    def _parse_tenants_dict(data: Any) -> dict[str, Tenant]:
        if not isinstance(data, dict):
            raise TenantError(
                "Tenant configuration must be a JSON object mapping tenant IDs to configurations"
            )
        if not data:
            raise TenantError("Tenant configuration JSON object is empty")

        tenants: dict[str, Tenant] = {}
        for tid, tinfo in data.items():
            if not isinstance(tid, str) or not tid.strip():
                raise TenantError(f"Invalid tenant ID: {tid!r}")
            if not isinstance(tinfo, dict):
                raise TenantError(f"Tenant configuration for {tid!r} must be an object")

            url = tinfo.get("odoo_url") or tinfo.get("url")
            if not url or not isinstance(url, str):
                raise TenantError(f"Tenant {tid!r} missing required 'url' or 'odoo_url'")

            api_key = tinfo.get("api_key") or tinfo.get("key")
            if not api_key or not isinstance(api_key, str):
                raise TenantError(f"Tenant {tid!r} missing required 'api_key'")

            name = tinfo.get("name")
            if not name or not isinstance(name, str):
                name = tid

            raw_timeout = tinfo.get("timeout", DEFAULT_TIMEOUT)
            try:
                timeout = float(raw_timeout)
            except (ValueError, TypeError) as err:
                raise TenantError(f"Tenant {tid!r} has invalid timeout: {raw_timeout}") from err
            if not (math.isfinite(timeout) and timeout > 0):
                raise TenantError(f"Tenant {tid!r} timeout must be a positive number")

            active = bool(tinfo.get("active", True))

            tenants[tid] = Tenant(
                id=tid,
                name=name,
                odoo_url=url,
                api_key=api_key,
                timeout=timeout,
                active=active,
            )
        return tenants
