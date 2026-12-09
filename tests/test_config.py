"""Tests for the environment-based configuration of the Python MCP server."""

from __future__ import annotations

import pytest

from odoo_mcp_multiplat.config import ConfigError, Settings

KEY = "sk-live-0123456789abcdef"
GOOD = {"ODOO_URL": "https://odoo.example.com", "ODOO_MCP_KEY": KEY}


# --- Settings.from_env: valid environments --------------------------------------


def test_from_env_reads_the_url_the_key_and_the_default_timeout() -> None:
    settings = Settings.from_env(GOOD)

    assert settings == Settings(odoo_url="https://odoo.example.com", api_key=KEY, timeout=30.0)
    assert settings.call_url == "https://odoo.example.com/mcp_multiplat/call"
    assert settings.health_url == "https://odoo.example.com/mcp_multiplat/health"


@pytest.mark.parametrize("url", ["https://odoo.example.com/", "https://odoo.example.com///"])
def test_from_env_strips_the_trailing_slashes(url: str) -> None:
    settings = Settings.from_env({**GOOD, "ODOO_URL": url})

    assert settings.odoo_url == "https://odoo.example.com"
    assert settings.call_url == "https://odoo.example.com/mcp_multiplat/call"


def test_from_env_keeps_a_path_prefix_and_a_port() -> None:
    settings = Settings.from_env({**GOOD, "ODOO_URL": "http://localhost:8069/odoo/"})

    assert settings.call_url == "http://localhost:8069/odoo/mcp_multiplat/call"
    assert settings.health_url == "http://localhost:8069/odoo/mcp_multiplat/health"


def test_from_env_reads_the_process_environment_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("ODOO_URL", "ODOO_MCP_KEY", "ODOO_API_KEY", "ODOO_MCP_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ODOO_URL", "https://odoo.example.com")
    monkeypatch.setenv("ODOO_MCP_KEY", KEY)

    assert Settings.from_env() == Settings(odoo_url="https://odoo.example.com", api_key=KEY)


def test_from_env_falls_back_to_odoo_api_key() -> None:
    settings = Settings.from_env({"ODOO_URL": "https://odoo.example.com", "ODOO_API_KEY": KEY})

    assert settings.api_key == KEY


def test_from_env_prefers_odoo_mcp_key_over_the_fallback() -> None:
    settings = Settings.from_env({**GOOD, "ODOO_API_KEY": "another-key"})

    assert settings.api_key == KEY


def test_a_blank_odoo_mcp_key_falls_back_to_odoo_api_key() -> None:
    settings = Settings.from_env(
        {"ODOO_URL": "https://odoo.example.com", "ODOO_MCP_KEY": "   ", "ODOO_API_KEY": KEY}
    )

    assert settings.api_key == KEY


@pytest.mark.parametrize(
    ("value", "expected"),
    [("5", 5.0), ("12.5", 12.5), (" 30 ", 30.0)],
)
def test_from_env_parses_the_timeout(value: str, expected: float) -> None:
    assert Settings.from_env({**GOOD, "ODOO_MCP_TIMEOUT": value}).timeout == expected


def test_a_blank_timeout_means_the_default() -> None:
    assert Settings.from_env({**GOOD, "ODOO_MCP_TIMEOUT": ""}).timeout == 30.0


def test_settings_repr_does_not_show_the_key() -> None:
    settings = Settings.from_env(GOOD)

    assert KEY not in repr(settings)
    assert KEY not in str(settings)
    assert "odoo_url=" in repr(settings)


@pytest.mark.parametrize(
    "url",
    [
        "HTTPS://ODOO.EXAMPLE.COM/odoo/",
        "http://[::1]:8069",
        "https://odoo.example.com/odoo",
    ],
    ids=["upper-case-scheme-and-host", "ipv6-and-port", "path-prefix"],
)
def test_from_env_accepts_every_well_formed_base_url_and_keeps_it_as_written(url: str) -> None:
    settings = Settings.from_env({**GOOD, "ODOO_URL": url})

    assert settings.odoo_url == url.rstrip("/")
    assert settings.call_url == url.rstrip("/") + "/mcp_multiplat/call"


# --- Settings.from_env: missing and invalid variables ---------------------------


def test_missing_url_and_key_raise_one_config_error_naming_both() -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({})

    error = excinfo.value
    assert isinstance(error, ValueError)
    assert error.missing == ("ODOO_URL", "ODOO_MCP_KEY")
    assert "ODOO_URL" in str(error)
    assert "ODOO_MCP_KEY" in str(error)
    assert "ODOO_API_KEY" in str(error)


def test_missing_url_raises_a_config_error_that_never_shows_the_key() -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({"ODOO_MCP_KEY": KEY, "ODOO_MCP_TIMEOUT": "5"})

    error = excinfo.value
    assert error.missing == ("ODOO_URL",)
    assert "ODOO_URL" in str(error)
    assert KEY not in str(error)
    assert KEY not in repr(error)


def test_missing_key_raises_a_config_error_naming_the_key_variable() -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({"ODOO_URL": "https://odoo.example.com", "ODOO_API_KEY": "  "})

    error = excinfo.value
    assert error.missing == ("ODOO_MCP_KEY",)
    assert "ODOO_MCP_KEY" in str(error)
    assert "ODOO_API_KEY" in str(error)


@pytest.mark.parametrize(
    "url",
    [
        "odoo.example.com",
        "//odoo.example.com",
        "ftp://odoo.example.com",
        "localhost:8069",
    ],
)
def test_url_without_an_http_scheme_raises_a_config_error(url: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({**GOOD, "ODOO_URL": url})

    error = excinfo.value
    assert error.missing == ("ODOO_URL",)
    assert "ODOO_URL" in str(error)
    assert "http" in str(error)
    assert KEY not in str(error)


@pytest.mark.parametrize(
    "url",
    [
        "https://admin:s3cret@db.corp.example",
        "https://admin@db.corp.example",
        "https://db.corp.example?db=prod",
        "https://db.corp.example/odoo?",
        "https://db.corp.example/#prod",
        "https://",
        "https://db.corp.example:abc",
        "https://db.corp.example:99999",
        "https://od\too.example.com",
    ],
    ids=[
        "user-and-password",
        "user",
        "query",
        "empty-query",
        "fragment",
        "no-host",
        "port-not-a-number",
        "port-out-of-range",
        "non-printable-character",
    ],
)
def test_url_that_is_not_a_plain_base_url_raises_a_config_error_naming_no_value(url: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({**GOOD, "ODOO_URL": url})

    error = excinfo.value
    assert error.missing == ("ODOO_URL",)
    for text in (str(error), repr(error)):
        assert "ODOO_URL" in text
        assert KEY not in text
        # The URL is a value too (it may hold credentials): none of it is ever echoed.
        assert "corp.example" not in text
        assert "admin" not in text
        assert "s3cret" not in text
        assert "99999" not in text


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://odoo.example.com", "must start with http:// or https://"),
        ("https://", "must contain a host"),
        ("https:/odoo.example.com", "must contain a host"),
        ("https://admin:s3cret@odoo.example.com", "must not contain user credentials"),
        ("https://odoo.example.com?db=prod", "must not contain a query string"),
        ("https://odoo.example.com/#prod", "must not contain a fragment"),
        ("https://odoo.example.com:99999", "must use a port between 0 and 65535"),
        ("https://odoo.example.com:abc", "is not a valid URL"),
    ],
)
def test_each_refused_url_names_its_reason(url: str, reason: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({**GOOD, "ODOO_URL": url})

    assert str(excinfo.value) == f"Invalid configuration: ODOO_URL {reason}"


def test_an_invalid_url_is_reported_with_the_other_problems() -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env(
            {"ODOO_URL": "https://odoo.example.com?db=prod", "ODOO_MCP_TIMEOUT": "abc"}
        )

    error = excinfo.value
    assert error.missing == ("ODOO_URL", "ODOO_MCP_KEY", "ODOO_MCP_TIMEOUT")
    assert "ODOO_URL must not contain a query string" in str(error)


@pytest.mark.parametrize("value", ["abc", "0", "-5", "nan", "inf"])
def test_invalid_timeout_raises_a_config_error(value: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({**GOOD, "ODOO_MCP_TIMEOUT": value})

    error = excinfo.value
    assert error.missing == ("ODOO_MCP_TIMEOUT",)
    assert "ODOO_MCP_TIMEOUT" in str(error)
    assert KEY not in str(error)


def test_every_problem_is_reported_in_one_config_error() -> None:
    with pytest.raises(ConfigError) as excinfo:
        Settings.from_env({"ODOO_MCP_TIMEOUT": "abc"})

    assert excinfo.value.missing == ("ODOO_URL", "ODOO_MCP_KEY", "ODOO_MCP_TIMEOUT")
