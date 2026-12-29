"""FastAPI authentication and role policy for Keycloak OIDC and internal API keys."""
from __future__ import annotations

import hmac
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any, Literal

import jwt
from fastapi import HTTPException, Query, Request, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientError, PyJWTError

ROLE_VIEWER = "rag-viewer"
ROLE_EDITOR = "rag-editor"
ROLE_ADMIN = "rag-admin"
ALL_ROLES = frozenset({ROLE_VIEWER, ROLE_EDITOR, ROLE_ADMIN})

# Probes, docs and the internal OTLP feedback receiver stay reachable without a user token.
PUBLIC_PATHS = frozenset({"/health", "/docs", "/openapi.json", "/redoc", "/otlp/v1/traces"})
_JWT_ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "ES256", "ES384", "ES512")

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_bearer = HTTPBearer(auto_error=False)

# POST endpoints that read or compute for a chat user. Other writes need an editor role.
_VIEWER_POST_PATHS = (
    re.compile(r"^/chat(?:/stream)?$"),
    re.compile(r"^/chat/sessions/[^/]+/close$"),
    re.compile(r"^/scrapes/query$"),
    re.compile(r"^/retrieve$"),
    re.compile(r"^/rerank$"),
    re.compile(r"^/generate$"),
    re.compile(r"^/api/assistants/[^/]+/chat(?:/stream)?$"),
    re.compile(r"^/api/assistants/[^/]+/sessions/[^/]+/close$"),
    re.compile(r"^/v1/assistants/[^/]+/chat/completions$"),
    re.compile(r"^/api/pipelines/query$"),
)


@dataclass(frozen=True)
class AuthConfig:
    api_key: str = ""
    keycloak_enabled: bool = False
    keycloak_issuer: str = ""
    keycloak_audience: str = "rag-api"
    keycloak_jwks_url: str = ""

    @property
    def jwks_url(self) -> str:
        return self.keycloak_jwks_url or f"{self.keycloak_issuer.rstrip('/')}/protocol/openid-connect/certs"


@dataclass(frozen=True)
class Principal:
    subject: str
    username: str
    roles: frozenset[str]
    via: Literal["keycloak", "api_key", "anonymous"]

    def can(self, required_role: str) -> bool:
        if self.via in {"api_key", "anonymous"}:
            return True
        if required_role == ROLE_VIEWER:
            return bool(self.roles & {ROLE_VIEWER, ROLE_EDITOR, ROLE_ADMIN})
        if required_role == ROLE_EDITOR:
            return bool(self.roles & {ROLE_EDITOR, ROLE_ADMIN})
        if required_role == ROLE_ADMIN:
            return ROLE_ADMIN in self.roles
        return False


def service_principal(via: Literal["api_key", "anonymous"] = "api_key") -> Principal:
    return Principal(subject="service", username="service", roles=ALL_ROLES, via=via)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def is_public_path(path: str) -> bool:
    normalized = path.rstrip("/") or "/"
    return normalized in PUBLIC_PATHS


def required_role(method: str, path: str) -> str:
    upper = method.upper()
    normalized = path.rstrip("/") or "/"
    if upper == "DELETE":
        return ROLE_ADMIN
    if (
        upper in {"POST", "PUT", "PATCH"}
        and normalized.startswith("/api/internal/knowledge-products/")
        and normalized.endswith("/archive")
    ):
        return ROLE_ADMIN
    if upper in {"GET", "HEAD", "OPTIONS"}:
        return ROLE_VIEWER
    if upper == "POST" and any(pattern.match(normalized) for pattern in _VIEWER_POST_PATHS):
        return ROLE_VIEWER
    if upper in {"POST", "PUT", "PATCH"}:
        return ROLE_EDITOR
    return ROLE_EDITOR


@lru_cache(maxsize=8)
def _jwks_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, cache_keys=True, lifespan=300, timeout=10)


def _signing_key_for(jwks_url: str, token: str) -> Any:
    return _jwks_client(jwks_url).get_signing_key_from_jwt(token).key


def _extract_roles(payload: dict[str, Any]) -> frozenset[str]:
    roles: set[str] = set()
    realm_access = payload.get("realm_access")
    if isinstance(realm_access, dict):
        role_values = realm_access.get("roles")
        if isinstance(role_values, list):
            roles.update(
                value for value in role_values if isinstance(value, str) and value in ALL_ROLES
            )
    resource_access = payload.get("resource_access")
    if isinstance(resource_access, dict):
        for client_access in resource_access.values():
            if not isinstance(client_access, dict):
                continue
            role_values = client_access.get("roles")
            if isinstance(role_values, list):
                roles.update(
                    value for value in role_values if isinstance(value, str) and value in ALL_ROLES
                )
    return frozenset(roles)


def verify_keycloak_token(
    token: str,
    config: AuthConfig,
    signing_key_lookup: Callable[[str, str], Any] | None = None,
) -> Principal:
    if not config.keycloak_issuer:
        raise HTTPException(status_code=503, detail="Keycloak issuer is not configured")
    lookup = signing_key_lookup or _signing_key_for
    try:
        key = lookup(config.jwks_url, token)
        payload = jwt.decode(
            token,
            key,
            algorithms=list(_JWT_ALGORITHMS),
            audience=config.keycloak_audience,
            issuer=config.keycloak_issuer,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=30,
        )
    except (PyJWTError, PyJWKClientError, ValueError, TypeError) as exc:
        raise _unauthorized("Invalid or expired bearer token") from exc

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject:
        raise _unauthorized("Invalid or expired bearer token")
    username = payload.get("preferred_username") or payload.get("email") or subject
    return Principal(
        subject=subject,
        username=str(username),
        roles=_extract_roles(payload),
        via="keycloak",
    )


def make_verify_request(get_config: Callable[[], AuthConfig]) -> Callable[..., Principal]:
    """Build the global FastAPI dependency that authenticates and enforces route roles."""

    async def verify_request(
        request: Request,
        api_key_header: Annotated[str | None, Security(_api_key_header)] = None,
        api_key_value: Annotated[str | None, Query(alias="api_key")] = None,
        bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)] = None,
    ) -> Principal:
        path = request.url.path
        if is_public_path(path):
            return Principal("public", "public", frozenset(), "anonymous")

        config = get_config()
        provided_key = api_key_header or api_key_value
        if config.keycloak_enabled:
            if bearer is not None and bearer.scheme.lower() == "bearer" and bearer.credentials:
                principal = verify_keycloak_token(bearer.credentials, config)
            elif (
                provided_key
                and config.api_key
                and hmac.compare_digest(provided_key, config.api_key)
            ):
                principal = service_principal("api_key")
            else:
                raise _unauthorized("Invalid or missing authentication credentials")
        elif config.api_key:
            if not provided_key or not hmac.compare_digest(provided_key, config.api_key):
                raise _unauthorized("Invalid or missing API key")
            principal = service_principal("api_key")
        else:
            principal = service_principal("anonymous")

        required = required_role(request.method, path)
        if not principal.can(required):
            raise HTTPException(status_code=403, detail=f"Role {required} required")
        request.state.principal = principal
        return principal

    return verify_request


def verify_api_key_value(expected: str, api_key: str | None, *, path: str = "") -> str:
    """Non-FastAPI helper for workers/clients validating an internal key."""
    if is_public_path(path):
        return ""
    if not expected:
        return ""
    if not api_key or not hmac.compare_digest(api_key, expected):
        raise PermissionError("Invalid or missing API key")
    return api_key
