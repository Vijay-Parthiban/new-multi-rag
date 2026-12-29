from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

import platform_common.auth as auth
from platform_common.auth import (
    ROLE_ADMIN,
    ROLE_EDITOR,
    ROLE_VIEWER,
    AuthConfig,
    required_role,
    verify_keycloak_token,
)

ISSUER = "http://localhost:8081/realms/multi-rag"
AUDIENCE = "rag-api"
SERVICE_KEY = "svc-key"


@pytest.fixture(scope="module")
def rsa_keys():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return private_pem, private_key.public_key()


def _token(private_pem, roles: list[str], **overrides) -> str:
    now = int(time.time())
    payload = {
        "sub": "user-1",
        "preferred_username": "alice",
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "realm_access": {"roles": roles},
    }
    payload.update(overrides)
    return jwt.encode(payload, private_pem, algorithm="RS256", headers={"kid": "test"})


def _config(**overrides) -> AuthConfig:
    values = {
        "api_key": SERVICE_KEY,
        "keycloak_enabled": True,
        "keycloak_issuer": ISSUER,
        "keycloak_audience": AUDIENCE,
        "keycloak_jwks_url": f"{ISSUER}/protocol/openid-connect/certs",
    }
    values.update(overrides)
    return AuthConfig(**values)


def test_policy_roles_by_route():
    assert required_role("GET", "/api/pipelines") == ROLE_VIEWER
    assert required_role("POST", "/chat/stream") == ROLE_VIEWER
    assert required_role("POST", "/api/assistants/rag/chat") == ROLE_VIEWER
    assert required_role("POST", "/api/assistants/rag/chat/stream") == ROLE_VIEWER
    assert required_role("POST", "/api/pipelines/query") == ROLE_VIEWER
    assert required_role("POST", "/evaluate/runs") == ROLE_EDITOR
    assert required_role("PUT", "/api/dataset-profiles/1/datasets") == ROLE_EDITOR
    assert required_role("DELETE", "/api/sources/1") == ROLE_ADMIN
    assert required_role("POST", "/api/internal/knowledge-products/1/archive") == ROLE_ADMIN


def test_valid_token_extracts_roles_and_identity(rsa_keys):
    _, public_key = rsa_keys
    token = _token(rsa_keys[0], [ROLE_EDITOR])
    principal = verify_keycloak_token(
        token, _config(), signing_key_lookup=lambda _url, _token: public_key
    )
    assert principal.subject == "user-1"
    assert principal.username == "alice"
    assert principal.via == "keycloak"
    assert principal.can(ROLE_VIEWER)
    assert principal.can(ROLE_EDITOR)
    assert not principal.can(ROLE_ADMIN)


@pytest.mark.parametrize(
    "overrides",
    [
        {"exp": int(time.time()) - 60},
        {"aud": "some-other-api"},
        {"iss": "http://localhost:8081/realms/other"},
        {"sub": ""},
    ],
)
def test_invalid_token_is_rejected(rsa_keys, overrides):
    _, public_key = rsa_keys
    token = _token(rsa_keys[0], [ROLE_VIEWER], **overrides)
    with pytest.raises(HTTPException) as exc:
        verify_keycloak_token(token, _config(), signing_key_lookup=lambda _url, _token: public_key)
    assert exc.value.status_code == 401


def test_dependency_enforces_authentication_and_role_matrix(rsa_keys, monkeypatch):
    private_pem, public_key = rsa_keys
    monkeypatch.setattr(auth, "_signing_key_for", lambda _url, _token: public_key)

    app = FastAPI(dependencies=[Depends(auth.make_verify_request(lambda: _config()))])

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/otlp/v1/traces")
    def otlp():
        return {"ok": True}

    @app.get("/read")
    def read():
        return {"ok": True}

    @app.post("/chat/stream")
    def chat_stream():
        return {"ok": True}

    @app.post("/write")
    def write():
        return {"ok": True}

    @app.delete("/delete")
    def delete():
        return {"ok": True}

    client = TestClient(app)
    viewer = {"Authorization": f"Bearer {_token(private_pem, [ROLE_VIEWER])}"}
    editor = {"Authorization": f"Bearer {_token(private_pem, [ROLE_EDITOR])}"}
    admin = {"Authorization": f"Bearer {_token(private_pem, [ROLE_ADMIN])}"}

    assert client.get("/health").status_code == 200
    assert client.post("/otlp/v1/traces").status_code == 200
    assert client.get("/read").status_code == 401
    assert client.get("/read", headers={"Authorization": "Bearer broken"}).status_code == 401
    assert client.get("/read", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/read", headers=viewer).status_code == 200
    assert client.post("/chat/stream", headers=viewer).status_code == 200
    assert client.post("/write", headers=viewer).status_code == 403
    assert client.post("/write", headers=editor).status_code == 200
    assert client.delete("/delete", headers=editor).status_code == 403
    assert client.delete("/delete", headers=admin).status_code == 200
    assert client.delete("/delete", headers={"X-API-Key": SERVICE_KEY}).status_code == 200


def test_legacy_api_key_mode_still_works():
    disabled = _config(keycloak_enabled=False, api_key="legacy-key")
    app = FastAPI(dependencies=[Depends(auth.make_verify_request(lambda: disabled))])

    @app.get("/read")
    def read():
        return {"ok": True}

    client = TestClient(app)
    assert client.get("/read").status_code == 401
    assert client.get("/read", headers={"X-API-Key": "legacy-key"}).status_code == 200
    open_config = _config(keycloak_enabled=False, api_key="")
    open_app = FastAPI(dependencies=[Depends(auth.make_verify_request(lambda: open_config))])

    @open_app.get("/read")
    def open_read():
        return {"ok": True}

    assert TestClient(open_app).get("/read").status_code == 200
