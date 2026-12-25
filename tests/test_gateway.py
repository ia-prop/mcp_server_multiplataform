"""Tests for the Streamable-HTTP ASGI Gateway with OAuth 2.1 and multi-tenancy."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from odoo_mcp_multiplat.gateway import create_gateway_app
from odoo_mcp_multiplat.oauth import compute_pkce_challenge
from odoo_mcp_multiplat.tenant import Tenant, TenantRegistry


@pytest.fixture
def tenant_registry() -> TenantRegistry:
    tenant_a = Tenant(
        id="tenant_a",
        name="Tenant Alpha",
        odoo_url="https://odoo-a.example.com",
        api_key="sk-live-alpha",
    )
    tenant_b = Tenant(
        id="tenant_b",
        name="Tenant Beta",
        odoo_url="https://odoo-b.example.com",
        api_key="sk-live-beta",
    )
    return TenantRegistry(
        tenants={"tenant_a": tenant_a, "tenant_b": tenant_b},
        default_tenant_id="tenant_a",
    )


@pytest.fixture
def gateway_app(tenant_registry: TenantRegistry):
    return create_gateway_app(tenant_registry, oauth_enabled=True, secret_key="test-secret-key")


@pytest.fixture
def test_client(gateway_app):
    with TestClient(gateway_app, base_url="http://127.0.0.1:8000") as client:
        yield client


# --- Metadata endpoints --------------------------------------------------------


def test_oauth_protected_resource_metadata(test_client: TestClient) -> None:
    response = test_client.get("/.well-known/oauth-protected-resource")
    assert response.status_code == 200
    data = response.json()
    assert data["resource"] == "http://127.0.0.1:8000"
    assert data["authorization_servers"] == ["http://127.0.0.1:8000"]
    assert "scopes_supported" in data
    assert "read" in data["scopes_supported"]
    assert data["bearer_methods_supported"] == ["header"]


def test_oauth_authorization_server_metadata(test_client: TestClient) -> None:
    response = test_client.get("/.well-known/oauth-authorization-server")
    assert response.status_code == 200
    data = response.json()
    assert data["issuer"] == "http://127.0.0.1:8000"
    assert data["authorization_endpoint"] == "http://127.0.0.1:8000/oauth/authorize"
    assert data["token_endpoint"] == "http://127.0.0.1:8000/oauth/token"
    assert data["registration_endpoint"] == "http://127.0.0.1:8000/oauth/register"
    assert data["response_types_supported"] == ["code"]
    assert "authorization_code" in data["grant_types_supported"]
    assert "client_credentials" in data["grant_types_supported"]
    assert data["code_challenge_methods_supported"] == ["S256"]


# --- Dynamic Client Registration -----------------------------------------------


def test_oauth_register_client(test_client: TestClient) -> None:
    client_metadata = {
        "client_name": "Test Client App",
        "redirect_uris": ["https://app.example.com/callback"],
    }
    response = test_client.post("/oauth/register", json=client_metadata)
    assert response.status_code == 201
    data = response.json()
    assert "client_id" in data
    assert "client_secret" in data
    assert data["client_name"] == "Test Client App"


def test_oauth_register_invalid_json(test_client: TestClient) -> None:
    response = test_client.post(
        "/oauth/register",
        content="not-json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


# --- OAuth 2.1 PKCE Authorization Code Flow ------------------------------------


def test_full_oauth_pkce_flow_and_token_exchange(test_client: TestClient) -> None:
    # 1. Register client
    reg_resp = test_client.post(
        "/oauth/register",
        json={"client_name": "PKCE Client", "redirect_uris": ["https://client.test/callback"]},
    )
    assert reg_resp.status_code == 201
    client_info = reg_resp.json()
    client_id = client_info["client_id"]
    client_secret = client_info["client_secret"]

    # 2. Prepare PKCE parameters
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    challenge = compute_pkce_challenge(verifier)

    # 3. Request authorization (with redirect_uri)
    auth_resp = test_client.get(
        "/oauth/authorize",
        params={
            "client_id": client_id,
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "redirect_uri": "https://client.test/callback",
            "scope": "read write",
            "state": "xyz123",
            "tenant_id": "tenant_a",
        },
        follow_redirects=False,
    )
    assert auth_resp.status_code == 302
    location = auth_resp.headers["location"]
    parsed_loc = urlparse(location)
    query_params = parse_qs(parsed_loc.query)
    assert "code" in query_params
    assert query_params["state"][0] == "xyz123"
    auth_code = query_params["code"][0]

    # 4. Exchange code for access token at /oauth/token
    token_resp = test_client.post(
        "/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "code": auth_code,
            "code_verifier": verifier,
            "redirect_uri": "https://client.test/callback",
        },
    )
    assert token_resp.status_code == 200
    token_data = token_resp.json()
    assert "access_token" in token_data
    assert token_data["token_type"] == "Bearer"
    assert token_data["expires_in"] == 3600
    assert "read" in token_data["scope"]
    assert "write" in token_data["scope"]

    # 5. Reusing the authorization code fails (single-use grant)
    reuse_resp = test_client.post(
        "/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "code": auth_code,
            "code_verifier": verifier,
            "redirect_uri": "https://client.test/callback",
        },
    )
    assert reuse_resp.status_code == 400
    assert reuse_resp.json()["error"] == "invalid_grant"


def test_authorize_endpoint_without_redirect_uri_returns_json(test_client: TestClient) -> None:
    verifier = "some_random_verifier_string_at_least_43_chars_long"
    challenge = compute_pkce_challenge(verifier)

    response = test_client.get(
        "/oauth/authorize",
        params={
            "client_id": "public_app",
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "state_abc",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert "code" in data
    assert data["state"] == "state_abc"


def test_authorize_endpoint_validates_pkce_and_response_type(test_client: TestClient) -> None:
    # Missing client_id
    r1 = test_client.get("/oauth/authorize")
    assert r1.status_code == 400
    assert r1.json()["error"] == "invalid_request"

    # Unsupported response_type
    r2 = test_client.get("/oauth/authorize", params={"client_id": "app", "response_type": "token"})
    assert r2.status_code == 400
    assert r2.json()["error"] == "unsupported_response_type"

    # Missing code_challenge
    r3 = test_client.get("/oauth/authorize", params={"client_id": "app", "response_type": "code"})
    assert r3.status_code == 400
    assert r3.json()["error"] == "invalid_request"

    # Non-S256 code_challenge_method rejected (RFC 7636 / OAuth 2.1 plain rejection)
    r4 = test_client.get(
        "/oauth/authorize",
        params={
            "client_id": "app",
            "response_type": "code",
            "code_challenge": "abc",
            "code_challenge_method": "plain",
        },
    )
    assert r4.status_code == 400
    assert "OAuth 2.1 requires 'S256'" in r4.json()["error_description"]


def test_token_endpoint_invalid_code_verifier(test_client: TestClient) -> None:
    verifier = "valid_verifier_string_for_testing_purposes_12345"
    challenge = compute_pkce_challenge(verifier)

    auth_resp = test_client.get(
        "/oauth/authorize",
        params={
            "client_id": "client_pkce",
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    code = auth_resp.json()["code"]

    token_resp = test_client.post(
        "/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": "client_pkce",
            "code": code,
            "code_verifier": "wrong_verifier_string",
        },
    )
    assert token_resp.status_code == 400
    assert token_resp.json()["error"] == "invalid_grant"


def test_token_endpoint_client_credentials_grant(test_client: TestClient) -> None:
    reg_resp = test_client.post(
        "/oauth/register",
        json={"client_name": "Service Backend"},
    )
    client_info = reg_resp.json()
    client_id = client_info["client_id"]
    client_secret = client_info["client_secret"]

    token_resp = test_client.post(
        "/oauth/token",
        json={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "read billing",
            "tenant_id": "tenant_b",
        },
    )
    assert token_resp.status_code == 200
    data = token_resp.json()
    assert "access_token" in data
    assert data["token_type"] == "Bearer"
    assert "read" in data["scope"]
    assert "billing" in data["scope"]


def test_token_endpoint_unsupported_grant_type(test_client: TestClient) -> None:
    response = test_client.post(
        "/oauth/token",
        json={"grant_type": "password", "username": "user", "password": "pwd"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "unsupported_grant_type"


# --- Health Endpoints ----------------------------------------------------------


def test_gateway_health(test_client: TestClient) -> None:
    response = test_client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["gateway"] is True
    assert set(data["tenants"]) == {"tenant_a", "tenant_b"}


def test_tenant_health_valid_and_unknown(test_client: TestClient) -> None:
    # Valid tenant
    r_valid = test_client.get("/t/tenant_b/health")
    assert r_valid.status_code == 200
    data = r_valid.json()
    assert data["status"] == "ok"
    assert data["tenant"] == "tenant_b"
    assert data["name"] == "Tenant Beta"

    # Unknown tenant returns 404
    r_unknown = test_client.get("/t/unknown_tenant/health")
    assert r_unknown.status_code == 404
    assert r_unknown.json()["error"] == "not_found"


# --- MCP Authentication and Routing --------------------------------------------


def test_mcp_without_token_returns_401_with_www_authenticate(test_client: TestClient) -> None:
    response = test_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert response.status_code == 401
    auth_header = response.headers.get("WWW-Authenticate", "")
    assert 'error="invalid_token"' in auth_header
    assert "resource_metadata=" in auth_header
    assert "/.well-known/oauth-protected-resource" in auth_header


def test_mcp_with_invalid_token_returns_401(test_client: TestClient) -> None:
    response = test_client.post(
        "/mcp",
        headers={"Authorization": "Bearer not.a.valid.jwt"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert response.status_code == 401
    auth_header = response.headers.get("WWW-Authenticate", "")
    assert 'error="invalid_token"' in auth_header
    assert "resource_metadata=" in auth_header


def test_mcp_with_valid_token(test_client: TestClient, gateway_app) -> None:
    token_manager = gateway_app.state.token_manager
    token = token_manager.create_access_token(
        user="test_user",
        tenant_id="tenant_a",
        scopes=["read", "write"],
    )

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0"},
        },
    }

    response = test_client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json=init_payload,
    )
    assert response.status_code == 200
    assert "mcp-session-id" in response.headers
    assert "text/event-stream" in response.headers.get("content-type", "")


def test_tenant_mcp_routing_and_isolation(test_client: TestClient, gateway_app) -> None:
    token_manager = gateway_app.state.token_manager
    token_b = token_manager.create_access_token(
        user="user_b",
        tenant_id="tenant_b",
        scopes=["read"],
    )

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0"},
        },
    }

    # Accessing tenant_b route with tenant_b token succeeds
    r_ok = test_client.post(
        "/t/tenant_b/mcp",
        headers={"Authorization": f"Bearer {token_b}"},
        json=init_payload,
    )
    assert r_ok.status_code == 200
    assert "mcp-session-id" in r_ok.headers

    # Accessing tenant_a route with tenant_b token fails with 403 Forbidden
    r_forbidden = test_client.post(
        "/t/tenant_a/mcp",
        headers={"Authorization": f"Bearer {token_b}"},
        json=init_payload,
    )
    assert r_forbidden.status_code == 403
    assert r_forbidden.json()["error"] == "insufficient_scope"

    # Accessing unknown tenant returns 404
    token_unknown = token_manager.create_access_token(
        user="user_unk",
        tenant_id="unknown_tenant",
        scopes=["read"],
    )
    r_not_found = test_client.post(
        "/t/unknown_tenant/mcp",
        headers={"Authorization": f"Bearer {token_unknown}"},
        json=init_payload,
    )
    assert r_not_found.status_code == 404
    assert r_not_found.json()["error"] == "not_found"


def test_mcp_with_oauth_disabled(tenant_registry: TenantRegistry) -> None:
    app_no_auth = create_gateway_app(tenant_registry, oauth_enabled=False)
    with TestClient(app_no_auth, base_url="http://127.0.0.1:8000") as client:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        }

        # Works without token
        response = client.post("/mcp", json=init_payload)
        assert response.status_code == 200
        assert "mcp-session-id" in response.headers

        # Multi-tenant route also works without token
        resp_b = client.post("/t/tenant_b/mcp", json=init_payload)
        assert resp_b.status_code == 200
        assert "mcp-session-id" in resp_b.headers
