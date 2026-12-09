"""Configuration of the Python MCP server, read from environment variables.

Variables:
    ODOO_URL          base URL of the Odoo server (``https://example.com``), without a
                      trailing slash; it may hold a path prefix (``https://host/odoo``)
    ODOO_MCP_KEY      Odoo API key with an MCP policy; fallback variable ``ODOO_API_KEY``
    ODOO_MCP_TIMEOUT  timeout of every HTTP request, in seconds (default 30)

``Settings.from_env`` raises ``ConfigError`` when a variable is missing or invalid. The
error names the variables and never shows a value, so the API key cannot leak through it.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

CALL_PATH = "/mcp_multiplat/call"
HEALTH_PATH = "/mcp_multiplat/health"
DEFAULT_TIMEOUT = 30.0

_URL_VAR = "ODOO_URL"
_KEY_VAR = "ODOO_MCP_KEY"
_KEY_FALLBACK_VAR = "ODOO_API_KEY"
_TIMEOUT_VAR = "ODOO_MCP_TIMEOUT"
_URL_SCHEMES = ("http://", "https://")


class ConfigError(ValueError):
    """One or more configuration variables are missing or invalid.

    ``missing`` names those variables, in the order they are checked; the message names
    them too and never contains a value, in particular not the API key.
    """

    def __init__(self, missing: tuple[str, ...], message: str) -> None:
        super().__init__(message)
        self.missing = missing


@dataclass(frozen=True)
class Settings:
    """Everything the client needs to reach the MCP endpoint of one Odoo server."""

    odoo_url: str
    api_key: str = field(repr=False)
    timeout: float = DEFAULT_TIMEOUT

    @property
    def call_url(self) -> str:
        """URL of the audited entry point ``POST /mcp_multiplat/call``."""
        return self.odoo_url + CALL_PATH

    @property
    def health_url(self) -> str:
        """URL of the public ``GET /mcp_multiplat/health``."""
        return self.odoo_url + HEALTH_PATH

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Build the settings from ``environ``, the process environment by default."""
        source = os.environ if environ is None else environ

        problems: list[str] = []
        missing: list[str] = []

        odoo_url = source.get(_URL_VAR, "").strip().rstrip("/")
        if not odoo_url:
            problems.append(f"{_URL_VAR} is not set")
            missing.append(_URL_VAR)
        elif not odoo_url.startswith(_URL_SCHEMES):
            problems.append(f"{_URL_VAR} must start with http:// or https://")
            missing.append(_URL_VAR)

        api_key = source.get(_KEY_VAR, "").strip() or source.get(_KEY_FALLBACK_VAR, "").strip()
        if not api_key:
            problems.append(f"{_KEY_VAR} (or {_KEY_FALLBACK_VAR}) is not set")
            missing.append(_KEY_VAR)

        timeout = DEFAULT_TIMEOUT
        raw_timeout = source.get(_TIMEOUT_VAR, "").strip()
        if raw_timeout:
            try:
                parsed = float(raw_timeout)
            except ValueError:
                parsed = math.nan
            if math.isfinite(parsed) and parsed > 0:
                timeout = parsed
            else:
                problems.append(f"{_TIMEOUT_VAR} must be a number of seconds greater than 0")
                missing.append(_TIMEOUT_VAR)

        if problems:
            raise ConfigError(tuple(missing), "Invalid configuration: " + "; ".join(problems))

        return cls(odoo_url=odoo_url, api_key=api_key, timeout=timeout)
