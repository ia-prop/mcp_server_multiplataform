"""Streamable-HTTP ASGI gateway with OAuth 2.1 and multi-tenant support."""

from __future__ import annotations

import asyncio
import base64
import secrets
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from .oauth import (
    AuthCodeStore,
    OAuthClientRegistry,
    OAuthError,
    TokenManager,
    authorization_server_metadata,
    protected_resource_metadata,
)
from .server import build_server
from .tenant import Tenant, TenantError, TenantRegistry


class AsgiResponse(Response):
    """Response that delegates execution to an underlying ASGI sub-application."""

    def __init__(self, asgi_app: ASGIApp, rewrite_path: str | None = None) -> None:
        self.asgi_app = asgi_app
        self.rewrite_path = rewrite_path
        super().__init__()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.rewrite_path is not None:
            scope = dict(scope)
            scope["path"] = self.rewrite_path
            scope["raw_path"] = self.rewrite_path.encode("ascii")
        await self.asgi_app(scope, receive, send)


async def _parse_request_params(request: Request) -> dict[str, Any]:
    """Parse query parameters, form data or JSON body into a dictionary."""
    params: dict[str, Any] = dict(request.query_params)
    if request.method == "POST":
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                body_params = await request.json()
                if isinstance(body_params, dict):
                    params.update(body_params)
            except Exception:
                pass
        else:
            try:
                form = await request.form()
                for key, val in form.items():
                    if isinstance(val, str):
                        params[key] = val
            except Exception:
                pass
    return params


def _get_str_param(params: dict[str, Any], key: str, default: str | None = None) -> str | None:
    """Safely get string parameter."""
    val = params.get(key)
    if val is None:
        return default
    if isinstance(val, str):
        return val
    return str(val)


def create_gateway_app(
    tenant_registry: TenantRegistry,
    oauth_enabled: bool = True,
    secret_key: str | bytes | None = None,
    *,
    server_factory: Callable[[Tenant], MCPServer[dict[str, Any]]] | None = None,
    token_manager: TokenManager | None = None,
    client_registry: OAuthClientRegistry | None = None,
    auth_code_store: AuthCodeStore | None = None,
) -> Starlette:
    """Create a Starlette ASGI gateway app with OAuth 2.1 and multi-tenancy."""
    if token_manager is None:
        effective_secret = secret_key or secrets.token_bytes(32)
        token_manager = TokenManager(secret=effective_secret)

    if client_registry is None:
        client_registry = OAuthClientRegistry()

    if auth_code_store is None:
        auth_code_store = AuthCodeStore()

    tenant_servers: dict[str, MCPServer[dict[str, Any]]] = {}
    tenant_apps: dict[str, Starlette] = {}
    bg_tasks: dict[str, asyncio.Task[None]] = {}
    init_lock = asyncio.Lock()

    def _get_tenant_server(tenant_id: str) -> MCPServer[dict[str, Any]]:
        """Retrieve cached MCPServer or build a new one for tenant."""
        if tenant_id not in tenant_servers:
            tenant = tenant_registry.get(tenant_id)
            if server_factory is not None:
                tenant_servers[tenant_id] = server_factory(tenant)
            else:
                tenant_servers[tenant_id] = build_server(tenant.settings)
        return tenant_servers[tenant_id]

    async def _ensure_tenant_app(tenant_id: str) -> Starlette:
        """Ensure StreamableHTTP sub-app and its session manager are initialized."""
        if tenant_id in tenant_apps:
            return tenant_apps[tenant_id]

        async with init_lock:
            if tenant_id in tenant_apps:
                return tenant_apps[tenant_id]

            server = _get_tenant_server(tenant_id)
            security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
            sub_app = server.streamable_http_app(transport_security=security)
            session_manager = server._lowlevel_server._session_manager
            if session_manager is None:
                raise RuntimeError("Failed to initialize StreamableHTTPSessionManager")

            ready_event = asyncio.Event()

            async def _run_session_manager() -> None:
                async with session_manager.run():
                    ready_event.set()
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        pass

            task = asyncio.create_task(_run_session_manager())
            bg_tasks[tenant_id] = task
            await ready_event.wait()

            tenant_apps[tenant_id] = sub_app
            return sub_app

    async def oauth_protected_resource_endpoint(request: Request) -> JSONResponse:
        base_url = str(request.base_url).rstrip("/")
        metadata = protected_resource_metadata(
            resource_url=base_url,
            auth_server_url=base_url,
        )
        return JSONResponse(metadata)

    async def oauth_authorization_server_endpoint(request: Request) -> JSONResponse:
        base_url = str(request.base_url).rstrip("/")
        metadata = authorization_server_metadata(base_url)
        return JSONResponse(metadata)

    async def oauth_register_endpoint(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(
                {
                    "error": "invalid_request",
                    "error_description": "Request body must be valid JSON",
                },
                status_code=400,
            )
        if not isinstance(body, dict):
            return JSONResponse(
                {
                    "error": "invalid_request",
                    "error_description": "Client metadata must be a JSON object",
                },
                status_code=400,
            )
        try:
            client_data = client_registry.register(body)
            return JSONResponse(client_data, status_code=201)
        except OAuthError as exc:
            return JSONResponse(exc.to_dict(), status_code=exc.status_code)

    async def oauth_authorize_endpoint(request: Request) -> Response:
        params = await _parse_request_params(request)

        client_id = _get_str_param(params, "client_id")
        redirect_uri = _get_str_param(params, "redirect_uri")
        response_type = _get_str_param(params, "response_type")
        code_challenge = _get_str_param(params, "code_challenge")
        code_challenge_method = _get_str_param(params, "code_challenge_method", "S256")
        raw_scope = params.get("scope", "read")
        state = _get_str_param(params, "state")
        tenant_id = _get_str_param(params, "tenant_id", "default") or "default"
        user = _get_str_param(params, "user", "user") or "user"

        if not client_id:
            return JSONResponse(
                {"error": "invalid_request", "error_description": "client_id is required"},
                status_code=400,
            )
        if response_type != "code":
            return JSONResponse(
                {
                    "error": "unsupported_response_type",
                    "error_description": (
                        f"Unsupported response_type: {response_type!r}. OAuth 2.1 requires 'code'"
                    ),
                },
                status_code=400,
            )
        if not code_challenge:
            return JSONResponse(
                {"error": "invalid_request", "error_description": "code_challenge is required"},
                status_code=400,
            )
        if code_challenge_method != "S256":
            return JSONResponse(
                {
                    "error": "invalid_request",
                    "error_description": (
                        f"Unsupported code_challenge_method: {code_challenge_method!r}. "
                        "OAuth 2.1 requires 'S256'"
                    ),
                },
                status_code=400,
            )

        if isinstance(raw_scope, str):
            scopes = [s for s in raw_scope.split() if s]
        elif isinstance(raw_scope, (list, tuple)):
            scopes = [str(s) for s in raw_scope]
        else:
            scopes = ["read"]

        try:
            code = auth_code_store.create_code(
                client_id=client_id,
                redirect_uri=redirect_uri or "",
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                user=user,
                tenant_id=tenant_id,
                scopes=scopes,
            )
        except OAuthError as exc:
            return JSONResponse(exc.to_dict(), status_code=exc.status_code)

        if redirect_uri:
            redirect_params: dict[str, str] = {"code": code}
            if state is not None:
                redirect_params["state"] = state
            parsed = urlparse(redirect_uri)
            existing_q = dict(parse_qsl(parsed.query))
            existing_q.update(redirect_params)
            new_query = urlencode(existing_q)
            target = urlunparse(
                (
                    parsed.scheme,
                    parsed.netloc,
                    parsed.path,
                    parsed.params,
                    new_query,
                    parsed.fragment,
                )
            )
            return RedirectResponse(url=target, status_code=302)

        return JSONResponse({"code": code, "state": state}, status_code=200)

    async def oauth_token_endpoint(request: Request) -> JSONResponse:
        params = await _parse_request_params(request)

        # Support Basic auth header for client credentials
        auth_header = request.headers.get("authorization", "")
        client_id = _get_str_param(params, "client_id")
        client_secret = _get_str_param(params, "client_secret")
        if auth_header.startswith("Basic "):
            try:
                raw_basic = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
                if ":" in raw_basic:
                    basic_client_id, basic_client_secret = raw_basic.split(":", 1)
                    client_id = client_id or basic_client_id
                    client_secret = client_secret or basic_client_secret
            except Exception:
                pass

        grant_type = _get_str_param(params, "grant_type")
        if grant_type == "authorization_code":
            code = _get_str_param(params, "code")
            redirect_uri = _get_str_param(params, "redirect_uri")
            code_verifier = _get_str_param(params, "code_verifier")

            if not code or not client_id or not code_verifier:
                return JSONResponse(
                    {
                        "error": "invalid_request",
                        "error_description": "code, client_id, and code_verifier are required",
                    },
                    status_code=400,
                )

            if client_id in client_registry:
                try:
                    client_registry.authenticate(client_id, client_secret)
                except OAuthError as exc:
                    return JSONResponse(exc.to_dict(), status_code=exc.status_code)

            try:
                code_data = auth_code_store.consume_code(
                    code=code,
                    client_id=client_id,
                    redirect_uri=redirect_uri or "",
                    code_verifier=code_verifier,
                )
            except OAuthError as exc:
                return JSONResponse(exc.to_dict(), status_code=exc.status_code)

            token = token_manager.create_access_token(
                user=code_data["user"],
                tenant_id=code_data["tenant_id"],
                scopes=code_data["scopes"],
                client_id=client_id,
            )
            return JSONResponse(
                {
                    "access_token": token,
                    "token_type": "Bearer",
                    "expires_in": token_manager.default_expiry,
                    "scope": " ".join(code_data["scopes"]),
                }
            )

        if grant_type == "client_credentials":
            if not client_id:
                return JSONResponse(
                    {"error": "invalid_request", "error_description": "client_id is required"},
                    status_code=400,
                )
            try:
                client_registry.authenticate(client_id, client_secret)
            except OAuthError as exc:
                return JSONResponse(exc.to_dict(), status_code=exc.status_code)

            raw_scope = params.get("scope", "read")
            if isinstance(raw_scope, str):
                scopes = [s for s in raw_scope.split() if s]
            elif isinstance(raw_scope, (list, tuple)):
                scopes = [str(s) for s in raw_scope]
            else:
                scopes = ["read"]

            tenant_id = _get_str_param(params, "tenant_id", "default") or "default"
            user = _get_str_param(params, "user", client_id) or client_id

            token = token_manager.create_access_token(
                user=user,
                tenant_id=tenant_id,
                scopes=scopes,
                client_id=client_id,
            )
            return JSONResponse(
                {
                    "access_token": token,
                    "token_type": "Bearer",
                    "expires_in": token_manager.default_expiry,
                    "scope": " ".join(scopes),
                }
            )

        return JSONResponse(
            {
                "error": "unsupported_grant_type",
                "error_description": f"Unsupported grant_type: {grant_type!r}",
            },
            status_code=400,
        )

    async def health_endpoint(_request: Request) -> JSONResponse:
        tenants = [t.id for t in tenant_registry.list_tenants()]
        return JSONResponse(
            {
                "status": "ok",
                "gateway": True,
                "tenants": tenants,
            }
        )

    async def tenant_health_endpoint(request: Request) -> JSONResponse:
        tenant_id = request.path_params["tenant_id"]
        try:
            tenant = tenant_registry.get(tenant_id)
        except TenantError:
            return JSONResponse(
                {"error": "not_found", "error_description": f"Tenant {tenant_id!r} not found"},
                status_code=404,
            )
        return JSONResponse(
            {
                "status": "ok",
                "tenant": tenant.id,
                "name": tenant.name,
            }
        )

    def _authenticate(request: Request) -> tuple[dict[str, Any] | None, Response | None]:
        if not oauth_enabled:
            return None, None

        auth_header = request.headers.get("authorization", "").strip()
        base_url = str(request.base_url).rstrip("/")
        www_authenticate = (
            'Bearer error="invalid_token", '
            f'resource_metadata="{base_url}/.well-known/oauth-protected-resource"'
        )

        if not auth_header or not auth_header.startswith("Bearer "):
            return None, JSONResponse(
                {"error": "invalid_token", "error_description": "Missing Bearer token"},
                status_code=401,
                headers={"WWW-Authenticate": www_authenticate},
            )

        token = auth_header[7:].strip()
        try:
            payload = token_manager.verify_token(token)
            return payload, None
        except OAuthError as exc:
            return None, JSONResponse(
                exc.to_dict(),
                status_code=401,
                headers={"WWW-Authenticate": www_authenticate},
            )

    async def mcp_endpoint(request: Request) -> Response:
        payload, auth_error = _authenticate(request)
        if auth_error is not None:
            return auth_error

        path_tenant = request.path_params.get("tenant_id")
        if oauth_enabled and payload is not None:
            token_tenant = payload.get("tenant_id")
            if path_tenant and token_tenant and path_tenant != token_tenant:
                return JSONResponse(
                    {
                        "error": "insufficient_scope",
                        "error_description": (
                            f"Token tenant {token_tenant!r} does not match requested tenant {path_tenant!r}"
                        ),
                    },
                    status_code=403,
                )
            resolved_tenant_id = path_tenant or token_tenant or tenant_registry.default_tenant_id
        else:
            resolved_tenant_id = path_tenant or tenant_registry.resolve_tenant_id(
                headers=request.headers,
                query_params=request.query_params,
                path=request.url.path,
            )

        try:
            tenant = tenant_registry.get(resolved_tenant_id)
        except TenantError:
            return JSONResponse(
                {
                    "error": "not_found",
                    "error_description": f"Tenant {resolved_tenant_id!r} not found",
                },
                status_code=404,
            )

        sub_app = await _ensure_tenant_app(tenant.id)
        return AsgiResponse(sub_app, rewrite_path="/mcp")

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncGenerator[None, None]:
        try:
            yield
        finally:
            for task in bg_tasks.values():
                task.cancel()
            bg_tasks.clear()
            tenant_apps.clear()
            tenant_servers.clear()

    routes = [
        Route(
            "/.well-known/oauth-protected-resource",
            endpoint=oauth_protected_resource_endpoint,
            methods=["GET"],
        ),
        Route(
            "/.well-known/oauth-authorization-server",
            endpoint=oauth_authorization_server_endpoint,
            methods=["GET"],
        ),
        Route(
            "/oauth/register",
            endpoint=oauth_register_endpoint,
            methods=["POST"],
        ),
        Route(
            "/oauth/authorize",
            endpoint=oauth_authorize_endpoint,
            methods=["GET", "POST"],
        ),
        Route(
            "/oauth/token",
            endpoint=oauth_token_endpoint,
            methods=["POST"],
        ),
        Route(
            "/health",
            endpoint=health_endpoint,
            methods=["GET"],
        ),
        Route(
            "/t/{tenant_id}/health",
            endpoint=tenant_health_endpoint,
            methods=["GET"],
        ),
        Route(
            "/mcp",
            endpoint=mcp_endpoint,
            methods=["GET", "POST", "DELETE"],
        ),
        Route(
            "/t/{tenant_id}/mcp",
            endpoint=mcp_endpoint,
            methods=["GET", "POST", "DELETE"],
        ),
    ]

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state._get_tenant_server = _get_tenant_server
    app.state.tenant_registry = tenant_registry
    app.state.token_manager = token_manager
    app.state.client_registry = client_registry
    app.state.auth_code_store = auth_code_store
    return app
