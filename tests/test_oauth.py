"""Tests for OAuth 2.1 authorization, PKCE, JWT tokens, and client registry."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, cast

import pytest

from odoo_mcp_multiplat.oauth import (
    AuthCodeStore,
    OAuthClientRegistry,
    OAuthError,
    TokenManager,
    authorization_server_metadata,
    compute_pkce_challenge,
    protected_resource_metadata,
    verify_pkce,
)


def test_pkce_verification() -> None:
    # RFC 7636 Appendix B test vector
    rfc_verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    rfc_challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"

    assert compute_pkce_challenge(rfc_verifier) == rfc_challenge
    assert verify_pkce(rfc_verifier, rfc_challenge, method="S256") is True

    # Reject plain method (OAuth 2.1 requirement)
    assert verify_pkce(rfc_verifier, rfc_verifier, method="plain") is False
    assert verify_pkce(rfc_verifier, rfc_challenge, method="other") is False

    # Mismatch verifier / challenge
    assert verify_pkce("wrong_verifier", rfc_challenge, method="S256") is False
    assert verify_pkce(rfc_verifier, "wrong_challenge", method="S256") is False

    # Empty inputs
    assert verify_pkce("", rfc_challenge) is False
    assert verify_pkce(rfc_verifier, "") is False


def test_jwt_creation_and_verification() -> None:
    manager = TokenManager(
        secret="my-super-secret-key-32charslong!!", issuer="https://mcp.test.com"
    )

    token = manager.create_access_token(
        user="alice",
        tenant_id="tenant_1",
        scopes=["read", "write"],
        client_id="app_123",
        expiry_seconds=300,
    )

    # Standard JWT format: 3 segments
    parts = token.split(".")
    assert len(parts) == 3

    # Verification
    payload = manager.verify_token(token)
    assert payload["sub"] == "alice"
    assert payload["tenant_id"] == "tenant_1"
    assert payload["scope"] == "read write"
    assert payload["iss"] == "https://mcp.test.com"
    assert payload["client_id"] == "app_123"
    assert "jti" in payload
    assert isinstance(payload["iat"], int)
    assert isinstance(payload["exp"], int)
    assert payload["exp"] > payload["iat"]


def test_jwt_expired_token() -> None:
    manager = TokenManager(secret="secret", issuer="https://mcp.test.com")

    token = manager.create_access_token(
        user="bob",
        tenant_id="tenant_2",
        scopes=["read"],
        expiry_seconds=-10,  # Expired in past
    )

    with pytest.raises(OAuthError) as exc_info:
        manager.verify_token(token)

    assert exc_info.value.status_code == 401
    assert exc_info.value.error == "invalid_token"
    assert "expired" in exc_info.value.error_description.lower()


def test_jwt_tampered_signature() -> None:
    manager = TokenManager(secret="secret", issuer="https://mcp.test.com")
    token = manager.create_access_token(user="carol", tenant_id="t", scopes=["read"])

    parts = token.split(".")
    # Tamper with signature
    tampered_sig = parts[0] + "." + parts[1] + ".tampered_signature"
    with pytest.raises(OAuthError) as exc_info:
        manager.verify_token(tampered_sig)
    assert exc_info.value.status_code == 401
    assert exc_info.value.error == "invalid_token"

    # Tamper with payload
    tampered_payload = parts[0] + ".eyJzdWIiOiJoYWNrZXIifQ." + parts[2]
    with pytest.raises(OAuthError) as exc_info:
        manager.verify_token(tampered_payload)
    assert exc_info.value.status_code == 401
    assert exc_info.value.error == "invalid_token"

    # Verification with different secret
    other_manager = TokenManager(secret="different-secret", issuer="https://mcp.test.com")
    with pytest.raises(OAuthError) as exc_info:
        other_manager.verify_token(token)
    assert exc_info.value.status_code == 401
    assert exc_info.value.error == "invalid_token"


def test_jwt_issuer_mismatch_and_malformed() -> None:
    manager = TokenManager(secret="secret", issuer="https://mcp.test.com")
    token = manager.create_access_token(user="dave", tenant_id="t", scopes=["read"])

    # Manager with different expected issuer
    other_issuer_mgr = TokenManager(secret="secret", issuer="https://other.test.com")
    with pytest.raises(OAuthError) as exc_info:
        other_issuer_mgr.verify_token(token)
    assert exc_info.value.status_code == 401
    assert "issuer" in exc_info.value.error_description.lower()

    # Malformed tokens
    with pytest.raises(OAuthError) as exc_info:
        manager.verify_token("invalid-jwt")
    assert exc_info.value.status_code == 401

    with pytest.raises(OAuthError) as exc_info:
        manager.verify_token("")
    assert exc_info.value.status_code == 401


def test_oauth_client_registry() -> None:
    registry = OAuthClientRegistry()

    # Dynamic client registration (RFC 7591)
    client_info = registry.register(
        {
            "client_name": "Test MCP Client",
            "redirect_uris": ["https://myclient.app/callback"],
            "scope": "read write",
        }
    )

    client_id = client_info["client_id"]
    client_secret = client_info["client_secret"]
    assert client_id
    assert client_secret
    assert client_info["client_name"] == "Test MCP Client"
    assert client_info["client_id_issued_at"] <= int(time.time())

    # Authenticate successfully
    auth_client = registry.authenticate(client_id, client_secret)
    assert auth_client["client_id"] == client_id

    # Authenticate with bad secret
    with pytest.raises(OAuthError) as exc_info:
        registry.authenticate(client_id, "wrong_secret")
    assert exc_info.value.status_code == 401
    assert exc_info.value.error == "invalid_client"

    # Authenticate with missing secret for confidential client
    with pytest.raises(OAuthError) as exc_info:
        registry.authenticate(client_id, None)
    assert exc_info.value.status_code == 401

    # Authenticate with unknown client_id
    with pytest.raises(OAuthError) as exc_info:
        registry.authenticate("unknown_id", "any_secret")
    assert exc_info.value.status_code == 401

    # Public client (no secret required, PKCE client)
    pub_client = registry.register(
        {
            "client_name": "Public SPA",
            "token_endpoint_auth_method": "none",
        }
    )
    assert "client_secret" not in pub_client
    auth_pub = registry.authenticate(pub_client["client_id"], None)
    assert auth_pub["client_id"] == pub_client["client_id"]


def test_auth_code_flow_with_pkce() -> None:
    code_store = AuthCodeStore(expiry_seconds=600)

    verifier = "my-secret-pkce-verifier-string-at-least-43-chars-long"
    challenge = compute_pkce_challenge(verifier)

    # Rejection of non-S256 methods
    with pytest.raises(OAuthError) as exc_info:
        code_store.create_code(
            client_id="app_1",
            redirect_uri="https://app.com/cb",
            code_challenge=challenge,
            code_challenge_method="plain",
            user="alice",
            tenant_id="tenant_1",
            scopes=["read", "write"],
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.error == "invalid_request"

    # Successful code creation
    code = code_store.create_code(
        client_id="app_1",
        redirect_uri="https://app.com/cb",
        code_challenge=challenge,
        code_challenge_method="S256",
        user="alice",
        tenant_id="tenant_1",
        scopes=["read", "write"],
    )
    assert code
    assert isinstance(code, str)

    # Valid code consumption
    code_data = code_store.consume_code(
        code=code,
        client_id="app_1",
        redirect_uri="https://app.com/cb",
        code_verifier=verifier,
    )
    assert code_data["user"] == "alice"
    assert code_data["tenant_id"] == "tenant_1"
    assert code_data["scopes"] == ["read", "write"]

    # Single-use: consuming again must fail
    with pytest.raises(OAuthError) as exc_info:
        code_store.consume_code(
            code=code,
            client_id="app_1",
            redirect_uri="https://app.com/cb",
            code_verifier=verifier,
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.error == "invalid_grant"


def test_auth_code_mismatches_and_expiry() -> None:
    code_store = AuthCodeStore(expiry_seconds=600)
    verifier = "my-secret-pkce-verifier-string-at-least-43-chars-long"
    challenge = compute_pkce_challenge(verifier)

    # Mismatched client_id
    code = code_store.create_code(
        client_id="client_a",
        redirect_uri="https://a.com/cb",
        code_challenge=challenge,
        code_challenge_method="S256",
        user="user1",
        tenant_id="t1",
        scopes=["read"],
    )
    with pytest.raises(OAuthError) as exc_info:
        code_store.consume_code(code, "client_b", "https://a.com/cb", verifier)
    assert exc_info.value.status_code == 400
    assert exc_info.value.error == "invalid_grant"

    # Mismatched redirect_uri
    code = code_store.create_code(
        client_id="client_a",
        redirect_uri="https://a.com/cb",
        code_challenge=challenge,
        code_challenge_method="S256",
        user="user1",
        tenant_id="t1",
        scopes=["read"],
    )
    with pytest.raises(OAuthError) as exc_info:
        code_store.consume_code(code, "client_a", "https://other.com/cb", verifier)
    assert exc_info.value.status_code == 400
    assert exc_info.value.error == "invalid_grant"

    # Invalid code verifier
    code = code_store.create_code(
        client_id="client_a",
        redirect_uri="https://a.com/cb",
        code_challenge=challenge,
        code_challenge_method="S256",
        user="user1",
        tenant_id="t1",
        scopes=["read"],
    )
    with pytest.raises(OAuthError) as exc_info:
        code_store.consume_code(code, "client_a", "https://a.com/cb", "wrong-verifier")
    assert exc_info.value.status_code == 400
    assert exc_info.value.error == "invalid_grant"

    # Expired code
    expired_store = AuthCodeStore(expiry_seconds=-1)
    expired_code = expired_store.create_code(
        client_id="client_a",
        redirect_uri="https://a.com/cb",
        code_challenge=challenge,
        code_challenge_method="S256",
        user="user1",
        tenant_id="t1",
        scopes=["read"],
    )
    with pytest.raises(OAuthError) as exc_info:
        expired_store.consume_code(expired_code, "client_a", "https://a.com/cb", verifier)
    assert exc_info.value.status_code == 400
    assert exc_info.value.error == "invalid_grant"


def test_metadata_helpers() -> None:
    # RFC 9728 Protected Resource Metadata
    res_meta = protected_resource_metadata(
        resource_url="https://mcp.acme.com/mcp",
        auth_server_url="https://auth.acme.com",
        scopes=["read", "write", "billing", "admin"],
    )
    assert res_meta["resource"] == "https://mcp.acme.com/mcp"
    assert res_meta["authorization_servers"] == ["https://auth.acme.com"]
    assert res_meta["scopes_supported"] == ["read", "write", "billing", "admin"]
    assert res_meta["bearer_methods_supported"] == ["header"]

    # RFC 8414 Authorization Server Metadata
    as_meta = authorization_server_metadata("https://auth.acme.com/")
    assert as_meta["issuer"] == "https://auth.acme.com"
    assert as_meta["authorization_endpoint"] == "https://auth.acme.com/oauth/authorize"
    assert as_meta["token_endpoint"] == "https://auth.acme.com/oauth/token"
    assert as_meta["registration_endpoint"] == "https://auth.acme.com/oauth/register"
    assert as_meta["response_types_supported"] == ["code"]
    assert "authorization_code" in as_meta["grant_types_supported"]
    assert as_meta["code_challenge_methods_supported"] == ["S256"]
    assert "client_secret_post" in as_meta["token_endpoint_auth_methods_supported"]
    assert "read" in as_meta["scopes_supported"]


def test_token_manager_bytes_secret_and_validation() -> None:
    # Bytes secret
    manager = TokenManager(secret=b"bytes-secret-123", issuer="https://mcp.test.com")
    token = manager.create_access_token(user="u", tenant_id="t", scopes=["read"])
    payload = manager.verify_token(token)
    assert payload["sub"] == "u"

    # Empty secret
    with pytest.raises(ValueError, match="empty"):
        TokenManager(secret="")


def test_token_manager_malformed_payload_and_header() -> None:
    manager = TokenManager(secret="secret", issuer="https://mcp.test.com")

    # Header with unsupported algorithm
    bad_header = (
        base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
        .decode()
        .rstrip("=")
    )
    valid_payload = (
        base64.urlsafe_b64encode(json.dumps({"sub": "u", "exp": 9999999999}).encode())
        .decode()
        .rstrip("=")
    )
    token = f"{bad_header}.{valid_payload}.fakesig"
    with pytest.raises(OAuthError):
        manager.verify_token(token)

    # Missing exp
    valid_header = (
        base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        .decode()
        .rstrip("=")
    )
    no_exp_payload = (
        base64.urlsafe_b64encode(json.dumps({"sub": "u"}).encode()).decode().rstrip("=")
    )
    sig = (
        base64.urlsafe_b64encode(
            hmac.new(
                b"secret", f"{valid_header}.{no_exp_payload}".encode(), hashlib.sha256
            ).digest()
        )
        .decode()
        .rstrip("=")
    )
    token_no_exp = f"{valid_header}.{no_exp_payload}.{sig}"
    with pytest.raises(OAuthError, match="Missing or invalid expiration|missing expiration"):
        manager.verify_token(token_no_exp)


def test_oauth_client_registry_edge_cases() -> None:
    registry = OAuthClientRegistry()
    with pytest.raises(OAuthError, match="must be a JSON object"):
        registry.register(cast(dict[str, Any], "not-a-dict"))

    assert registry.get("non-existent") is None
    assert "non-existent" not in registry
    assert len(registry) == 0


def test_auth_code_store_edge_cases() -> None:
    store = AuthCodeStore()
    with pytest.raises(OAuthError, match="code_challenge is required"):
        store.create_code(
            client_id="c",
            redirect_uri="https://cb",
            code_challenge="",
            code_challenge_method="S256",
            user="u",
            tenant_id="t",
            scopes=["read"],
        )

    with pytest.raises(OAuthError, match="invalid or has already been used"):
        store.consume_code("non-existent-code", "c", "https://cb", "v")


def test_oauth_error_structure() -> None:
    err = OAuthError("invalid_request", "Parameter missing", 400)
    assert str(err) == "invalid_request: Parameter missing"
    assert err.error == "invalid_request"
    assert err.error_description == "Parameter missing"
    assert err.status_code == 400
    assert err.to_dict() == {"error": "invalid_request", "error_description": "Parameter missing"}

    err_no_desc = OAuthError("server_error")
    assert str(err_no_desc) == "server_error"
    assert err_no_desc.to_dict() == {"error": "server_error"}
