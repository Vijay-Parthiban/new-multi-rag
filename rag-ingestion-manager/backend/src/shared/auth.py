"""FastAPI authentication dependency: Keycloak bearer tokens plus internal API keys."""
from __future__ import annotations

from platform_common.auth import AuthConfig, make_verify_request

from src.shared.config.settings import get_settings


def get_auth_config() -> AuthConfig:
    settings = get_settings()
    return AuthConfig(
        api_key=settings.api_key,
        keycloak_enabled=settings.keycloak_enabled,
        keycloak_issuer=settings.keycloak_issuer,
        keycloak_audience=settings.keycloak_audience,
        keycloak_jwks_url=settings.keycloak_jwks_url,
    )


verify_request = make_verify_request(get_auth_config)
