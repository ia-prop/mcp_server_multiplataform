"""OAuth 2.1 authorization layer, PKCE verification, JWT tokens, and client registry."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections.abc import Sequence
from typing import Any

DEFAULT_SCOPES: tuple[str, ...] = ("read", "write", "billing", "admin")
DEFAULT_CODE_EXPIRY_SECONDS = 600
DEFAULT_TOKEN_EXPIRY_SECONDS = 3600


class OAuthError(Exception):
    """OAuth 2.1 protocol error with status code and error description."""

    def __init__(self, error: str, error_description: str = "", status_code: int = 400) -> None:
        message = f"{error}: {error_description}" if error_description else error
        super().__init__(message)
        self.error: str = error
        self.error_description: str = error_description
        self.status_code: int = status_code

    def to_dict(self) -> dict[str, str]:
        """Return dict representation suitable for JSON error responses."""
        data = {"error": self.error}
        if self.error_description:
            data["error_description"] = self.error_description
        return data


def _b64url_encode(data: bytes) -> str:
    """Encode bytes into base64url string without trailing padding."""
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(s: str) -> bytes:
    """Decode unpadded base64url string into bytes."""
    pad = len(s) % 4
    if pad:
        s += "=" * (4 - pad)
    return base64.urlsafe_b64decode(s)


def compute_pkce_challenge(verifier: str) -> str:
    """Compute S256 code challenge from a code_verifier (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return _b64url_encode(digest)


def verify_pkce(verifier: str, challenge: str, method: str = "S256") -> bool:
    """Verify PKCE code_verifier against code_challenge using SHA-256 (S256).

    OAuth 2.1 rejects plain and requires S256.
    """
    if method != "S256":
        return False
    if not verifier or not challenge:
        return False
    try:
        computed = compute_pkce_challenge(verifier)
        return hmac.compare_digest(computed, challenge.rstrip("="))
    except (UnicodeEncodeError, ValueError):
        return False


class TokenManager:
    """HMAC-SHA256 (HS256) JWT access token manager."""

    def __init__(
        self,
        secret: str | bytes,
        issuer: str = "https://mcp-gateway",
        default_expiry: int = DEFAULT_TOKEN_EXPIRY_SECONDS,
    ) -> None:
        if not secret:
            raise ValueError("Token secret cannot be empty")
        self._secret: bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
        self.issuer: str = issuer.rstrip("/")
        self.default_expiry: int = default_expiry

    def create_access_token(
        self,
        user: str,
        tenant_id: str,
        scopes: list[str],
        client_id: str | None = None,
        expiry_seconds: int | None = None,
    ) -> str:
        """Create a signed HS256 JWT access token."""
        now = int(time.time())
        expiry = expiry_seconds if expiry_seconds is not None else self.default_expiry

        payload: dict[str, Any] = {
            "sub": user,
            "tenant_id": tenant_id,
            "scope": " ".join(scopes),
            "iss": self.issuer,
            "iat": now,
            "exp": now + expiry,
            "jti": uuid.uuid4().hex,
        }
        if client_id is not None:
            payload["client_id"] = client_id

        header = {"alg": "HS256", "typ": "JWT"}

        header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
        payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")

        encoded_header = _b64url_encode(header_bytes)
        encoded_payload = _b64url_encode(payload_bytes)

        signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
        sig = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        encoded_sig = _b64url_encode(sig)

        return f"{encoded_header}.{encoded_payload}.{encoded_sig}"

    def verify_token(self, token: str) -> dict[str, Any]:
        """Verify token structure, HS256 signature, expiration and issuer.

        Returns decoded payload dict or raises OAuthError with status 401.
        """
        if not token or not isinstance(token, str):
            raise OAuthError("invalid_token", "Token must be a non-empty string", 401)

        parts = token.split(".")
        if len(parts) != 3:
            raise OAuthError("invalid_token", "Malformed token: expected 3 segments", 401)

        encoded_header, encoded_payload, encoded_sig = parts

        try:
            actual_sig = _b64url_decode(encoded_sig)
        except Exception as err:
            raise OAuthError("invalid_token", f"Invalid signature encoding: {err}", 401) from err

        signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
        expected_sig = hmac.new(self._secret, signing_input, hashlib.sha256).digest()

        if not hmac.compare_digest(expected_sig, actual_sig):
            raise OAuthError("invalid_token", "Token signature verification failed", 401)

        try:
            header_bytes = _b64url_decode(encoded_header)
            header = json.loads(header_bytes.decode("utf-8"))
        except Exception as err:
            raise OAuthError("invalid_token", f"Malformed token header: {err}", 401) from err

        if (
            not isinstance(header, dict)
            or header.get("alg") != "HS256"
            or header.get("typ") != "JWT"
        ):
            raise OAuthError("invalid_token", "Unsupported algorithm or token type", 401)

        try:
            payload_bytes = _b64url_decode(encoded_payload)
            payload = json.loads(payload_bytes.decode("utf-8"))
        except Exception as err:
            raise OAuthError("invalid_token", f"Malformed token payload: {err}", 401) from err

        if not isinstance(payload, dict):
            raise OAuthError("invalid_token", "Token payload must be an object", 401)

        exp = payload.get("exp")
        if exp is None or not isinstance(exp, (int, float)):
            raise OAuthError("invalid_token", "Token missing expiration (exp)", 401)

        if time.time() >= exp:
            raise OAuthError("invalid_token", "Token has expired", 401)

        if self.issuer and payload.get("iss") != self.issuer:
            raise OAuthError("invalid_token", f"Invalid token issuer: expected {self.issuer}", 401)

        return payload


class OAuthClientRegistry:
    """Registry for OAuth 2.1 clients with dynamic registration (RFC 7591)."""

    def __init__(self, clients: dict[str, dict[str, Any]] | None = None) -> None:
        self._clients: dict[str, dict[str, Any]] = dict(clients) if clients else {}

    def __len__(self) -> int:
        return len(self._clients)

    def __contains__(self, client_id: str) -> bool:
        return client_id in self._clients

    def register(self, client_metadata: dict[str, Any]) -> dict[str, Any]:
        """Register a client dynamically according to RFC 7591."""
        if not isinstance(client_metadata, dict):
            raise OAuthError(
                "invalid_client_metadata", "Client metadata must be a JSON object", 400
            )

        client_id = client_metadata.get("client_id") or uuid.uuid4().hex
        auth_method = client_metadata.get("token_endpoint_auth_method", "client_secret_post")

        client_secret = client_metadata.get("client_secret")
        if not client_secret and auth_method != "none":
            client_secret = secrets.token_urlsafe(32)

        now = int(time.time())
        record: dict[str, Any] = {
            **client_metadata,
            "client_id": client_id,
            "client_id_issued_at": now,
            "token_endpoint_auth_method": auth_method,
        }
        if client_secret:
            record["client_secret"] = client_secret
            record["client_secret_expires_at"] = 0

        self._clients[client_id] = record
        return record

    def get(self, client_id: str) -> dict[str, Any] | None:
        """Return client record by ID, or None if not found."""
        return self._clients.get(client_id)

    def authenticate(self, client_id: str, client_secret: str | None = None) -> dict[str, Any]:
        """Authenticate a client by ID and secret."""
        client = self._clients.get(client_id)
        if client is None:
            raise OAuthError("invalid_client", f"Unknown client {client_id!r}", 401)

        expected_secret = client.get("client_secret")
        auth_method = client.get("token_endpoint_auth_method")

        if expected_secret:
            if client_secret is None:
                raise OAuthError("invalid_client", "Client secret required", 401)
            if not hmac.compare_digest(expected_secret, client_secret):
                raise OAuthError("invalid_client", "Client secret mismatch", 401)
        elif auth_method == "none":
            # Public client (e.g. SPA / mobile with PKCE) - no secret required
            pass
        elif client_secret:
            raise OAuthError("invalid_client", "Client secret mismatch", 401)

        return client


class AuthCodeStore:
    """In-memory store for single-use OAuth 2.1 authorization codes with PKCE."""

    def __init__(self, expiry_seconds: int = DEFAULT_CODE_EXPIRY_SECONDS) -> None:
        self.expiry_seconds: int = expiry_seconds
        self._codes: dict[str, dict[str, Any]] = {}

    def create_code(
        self,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        code_challenge_method: str,
        user: str,
        tenant_id: str,
        scopes: list[str],
    ) -> str:
        """Generate and store an authorization code bound to PKCE parameters."""
        if code_challenge_method != "S256":
            raise OAuthError(
                "invalid_request",
                f"Unsupported code_challenge_method: {code_challenge_method!r}. OAuth 2.1 requires S256",
                400,
            )
        if not code_challenge:
            raise OAuthError("invalid_request", "code_challenge is required", 400)

        code = secrets.token_urlsafe(32)
        expires_at = time.time() + self.expiry_seconds

        self._codes[code] = {
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
            "user": user,
            "tenant_id": tenant_id,
            "scopes": list(scopes),
            "expires_at": expires_at,
        }
        return code

    def consume_code(
        self,
        code: str,
        client_id: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> dict[str, Any]:
        """Validate and consume a single-use authorization code with PKCE verification."""
        code_data = self._codes.pop(code, None)
        if code_data is None:
            raise OAuthError(
                "invalid_grant", "Authorization code is invalid or has already been used", 400
            )

        if time.time() > code_data["expires_at"]:
            raise OAuthError("invalid_grant", "Authorization code has expired", 400)

        if code_data["client_id"] != client_id:
            raise OAuthError("invalid_grant", "Client ID mismatch for authorization code", 400)

        if code_data["redirect_uri"] != redirect_uri:
            raise OAuthError("invalid_grant", "Redirect URI mismatch for authorization code", 400)

        if not verify_pkce(
            code_verifier, code_data["code_challenge"], code_data["code_challenge_method"]
        ):
            raise OAuthError(
                "invalid_grant", "PKCE verification failed: invalid code_verifier", 400
            )

        return code_data


def protected_resource_metadata(
    resource_url: str,
    auth_server_url: str,
    scopes: Sequence[str] = DEFAULT_SCOPES,
) -> dict[str, Any]:
    """Return OAuth 2.0 Protected Resource Metadata (RFC 9728)."""
    return {
        "resource": resource_url.rstrip("/"),
        "authorization_servers": [auth_server_url.rstrip("/")],
        "scopes_supported": list(scopes),
        "bearer_methods_supported": ["header"],
    }


def authorization_server_metadata(
    issuer_url: str,
    scopes: Sequence[str] = DEFAULT_SCOPES,
) -> dict[str, Any]:
    """Return OAuth 2.0 Authorization Server Metadata (RFC 8414)."""
    base = issuer_url.rstrip("/")
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "client_credentials"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": [
            "client_secret_basic",
            "client_secret_post",
            "none",
        ],
        "scopes_supported": list(scopes),
    }
