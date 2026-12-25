"""Tests for the ``odoo-mcp-multiplat`` command-line entry point."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

import odoo_mcp_multiplat.__main__ as cli
from odoo_mcp_multiplat import __version__
from odoo_mcp_multiplat.__main__ import main
from odoo_mcp_multiplat.odoo_client import (
    HEALTH_ERROR_CODE,
    OdooMcpClient,
    OdooMcpError,
)

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"
ACCOUNT = EXAMPLES_DIR / "account.mcp.json"


def test_version_flag_prints_version_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])

    assert excinfo.value.code == 0
    assert f"odoo-mcp-multiplat {__version__}" in capsys.readouterr().out


def test_help_lists_the_validate_description_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "validate-description" in capsys.readouterr().out


def test_help_lists_the_check_odoo_module_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "check-odoo-module" in out
    assert "check the structure of Odoo module directories" in out

    with pytest.raises(SystemExit) as excinfo:
        main(["check-odoo-module", "--help"])

    assert excinfo.value.code == 0
    assert "PATH [PATH ...]" in capsys.readouterr().out


# --- validate-description ------------------------------------------------------


def test_validate_description_accepts_a_valid_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate-description", str(ACCOUNT)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK")
    assert str(ACCOUNT) in out


def test_validate_description_reports_errors_and_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads(ACCOUNT.read_text(encoding="utf-8"))
    data["min_odoo_version"] = "17.0"
    data["actions"][0]["method"] = "not a method"
    bad = tmp_path / "mcp.json"
    bad.write_text(json.dumps(data), encoding="utf-8")

    assert main(["validate-description", str(bad)]) == 1
    out = capsys.readouterr().out
    assert str(bad) in out
    assert "ERROR" in out
    assert "min_odoo_version" in out
    assert "method" in out


def test_validate_description_missing_file_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "nope" / "mcp.json"
    assert main(["validate-description", str(missing)]) == 1
    assert str(missing) in capsys.readouterr().out


def test_validate_description_requires_at_least_one_path(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["validate-description"])

    assert excinfo.value.code == 2
    assert "arguments" in capsys.readouterr().err


# --- check-odoo-module ---------------------------------------------------------


def write_module(path: Path, *, init: bool = True) -> Path:
    """Create a minimal module directory (manifest with the four required keys)."""
    path.mkdir()
    (path / "__manifest__.py").write_text(
        '{"name": "Demo", "version": "1.0", "license": "LGPL-3", "depends": ["base"]}\n',
        encoding="utf-8",
    )
    if init:
        (path / "__init__.py").write_text("", encoding="utf-8")
    return path


def test_check_odoo_module_accepts_a_valid_module(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = write_module(tmp_path / "demo_module")
    assert main(["check-odoo-module", str(module)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK")
    assert str(module) in out


def test_check_odoo_module_reports_problems_and_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    valid = write_module(tmp_path / "valid_module")
    broken = write_module(tmp_path / "broken_module", init=False)

    assert main(["check-odoo-module", str(valid), str(broken)]) == 1

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"OK {valid}"
    assert lines[1] == f"ERROR {broken}"
    assert lines[2:] == ["  - __init__.py: file not found"]


# --- serve ----------------------------------------------------------------------


@pytest.fixture
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Remove the server settings and the stdio runner so ``serve`` cannot reach anything."""
    for name in ("ODOO_URL", "ODOO_MCP_KEY", "ODOO_API_KEY", "ODOO_MCP_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_help_lists_the_serve_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "serve" in capsys.readouterr().out

    with pytest.raises(SystemExit) as excinfo:
        main(["serve", "--help"])

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "--transport {stdio,streamable-http}" in out
    assert "--health-check" in out


def test_serve_without_settings_exits_two(
    clean_environment: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["serve"]) == 2

    err = capsys.readouterr().err
    assert "ODOO_URL" in err
    assert "ODOO_MCP_KEY" in err


def test_serve_rejects_an_unknown_transport(clean_environment: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["serve", "--transport", "unknown-transport"])

    assert excinfo.value.code == 2


def test_serve_checks_health_and_runs_the_server_over_stdio(
    clean_environment: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clean_environment.setenv("ODOO_URL", "https://odoo.example.com")
    clean_environment.setenv("ODOO_MCP_KEY", "sk-live-0123456789abcdef")
    seen: list[httpx.Request] = []
    run: list[tuple[Any, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "ok", "module": "mcp_server_multiplataform"})

    def fake_run_server(server: Any, transport: str) -> None:
        run.append((server, transport))

    monkeypatch.setattr(
        cli,
        "OdooMcpClient",
        lambda settings: OdooMcpClient(settings, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(cli, "run_server", fake_run_server)

    assert main(["serve", "--health-check"]) == 0

    (request,) = seen
    assert request.method == "GET"
    assert str(request.url) == "https://odoo.example.com/mcp_multiplat/health"
    (server, transport) = run[0]
    assert transport == "stdio"
    assert server.name == "odoo-mcp-multiplat"
    assert capsys.readouterr().err == ""


def test_serve_exits_three_when_the_health_check_fails(
    clean_environment: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clean_environment.setenv("ODOO_URL", "https://odoo.example.com")
    clean_environment.setenv("ODOO_MCP_KEY", "sk-live-0123456789abcdef")
    run: list[Any] = []
    monkeypatch.setattr(
        cli,
        "OdooMcpClient",
        lambda settings: OdooMcpClient(
            settings,
            transport=httpx.MockTransport(lambda request: httpx.Response(503, text="down")),
        ),
    )
    monkeypatch.setattr(cli, "run_server", lambda server, transport: run.append(server))

    assert main(["serve", "--health-check"]) == 3

    err = capsys.readouterr().err
    assert "health" in err.lower()
    assert "503" in err
    assert "sk-live" not in err
    assert run == []


def test_serve_without_health_check_starts_without_a_request(
    clean_environment: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean_environment.setenv("ODOO_URL", "https://odoo.example.com")
    clean_environment.setenv("ODOO_MCP_KEY", "sk-live-0123456789abcdef")
    seen: list[httpx.Request] = []
    run: list[str] = []
    monkeypatch.setattr(
        cli,
        "OdooMcpClient",
        lambda settings: OdooMcpClient(
            settings,
            transport=httpx.MockTransport(lambda request: httpx.Response(500)),
        ),
    )
    monkeypatch.setattr(cli, "run_server", lambda server, transport: run.append(transport))

    assert main(["serve"]) == 0
    assert run == ["stdio"]
    assert seen == []


# --- serve: the client is closed on every exit path ---------------------------------


class FakeClient:
    """A stand-in for ``OdooMcpClient`` whose ``close`` is recorded."""

    def __init__(self, _settings: Any) -> None:
        self.closed = False

    def health(self) -> dict[str, Any]:
        raise OdooMcpError(
            HEALTH_ERROR_CODE, "Odoo answered the health check with HTTP 503.", status=503
        )

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_clients(monkeypatch: pytest.MonkeyPatch) -> list[FakeClient]:
    """Make ``serve`` build ``FakeClient`` instances; the list holds them in creation order."""
    created: list[FakeClient] = []

    def build(settings: Any) -> FakeClient:
        client = FakeClient(settings)
        created.append(client)
        return client

    monkeypatch.setattr(cli, "OdooMcpClient", build)
    return created


@pytest.fixture
def valid_environment(clean_environment: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """A configuration ``Settings.from_env`` accepts (``clean_environment`` first)."""
    clean_environment.setenv("ODOO_URL", "https://odoo.example.com")
    clean_environment.setenv("ODOO_MCP_KEY", "sk-live-0123456789abcdef")
    return clean_environment


def test_serve_closes_the_client_when_the_health_check_fails(
    valid_environment: pytest.MonkeyPatch,
    fake_clients: list[FakeClient],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["serve", "--health-check"]) == 3

    assert "health" in capsys.readouterr().err.lower()
    (client,) = fake_clients
    assert client.closed is True


@pytest.mark.parametrize("arguments", [["serve"], ["serve", "--health-check"]])
def test_serve_closes_the_client_when_the_server_stops(
    valid_environment: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
    fake_clients: list[FakeClient],
    arguments: list[str],
) -> None:
    monkeypatch.setattr(FakeClient, "health", lambda self: {"status": "ok"})
    monkeypatch.setattr(cli, "run_server", lambda server, transport: None)

    assert main(arguments) == 0

    (client,) = fake_clients
    assert client.closed is True


def test_serve_closes_the_client_when_the_server_fails_to_run(
    valid_environment: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
    fake_clients: list[FakeClient],
) -> None:
    def failing_run_server(server: Any, transport: str) -> None:
        raise RuntimeError("stdio closed")

    monkeypatch.setattr(FakeClient, "health", lambda self: {"status": "ok"})
    monkeypatch.setattr(cli, "run_server", failing_run_server)

    with pytest.raises(RuntimeError, match="stdio closed"):
        main(["serve", "--health-check"])

    (client,) = fake_clients
    assert client.closed is True


@pytest.mark.usefixtures("clean_environment")
def test_serve_streamable_http_missing_environment_exits_two(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["serve", "--transport", "streamable-http"]) == 2
    err = capsys.readouterr().err
    assert "No tenant configuration found" in err


def test_serve_streamable_http_runs_with_custom_options(
    clean_environment: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clean_environment.setenv("ODOO_URL", "https://odoo.example.com")
    clean_environment.setenv("ODOO_MCP_KEY", "sk-live-0123456789abcdef")
    called: list[tuple[Any, str, int]] = []

    def fake_run_http(app: Any, host: str, port: int) -> None:
        called.append((app, host, port))

    monkeypatch.setattr(cli, "run_http_server", fake_run_http)

    assert (
        main(
            [
                "serve",
                "--transport",
                "streamable-http",
                "--host",
                "0.0.0.0",
                "--port",
                "9000",
                "--no-oauth",
            ]
        )
        == 0
    )

    assert len(called) == 1
    app, host, port = called[0]
    assert host == "0.0.0.0"
    assert port == 9000
    assert hasattr(app, "routes")


def test_serve_streamable_http_defaults(
    clean_environment: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clean_environment.setenv("ODOO_URL", "https://odoo.example.com")
    clean_environment.setenv("ODOO_MCP_KEY", "sk-live-0123456789abcdef")
    called: list[tuple[Any, str, int]] = []

    def fake_run_http(app: Any, host: str, port: int) -> None:
        called.append((app, host, port))

    monkeypatch.setattr(cli, "run_http_server", fake_run_http)

    assert main(["serve", "--transport", "streamable-http"]) == 0

    assert len(called) == 1
    _, host, port = called[0]
    assert host == "127.0.0.1"
    assert port == 8000
