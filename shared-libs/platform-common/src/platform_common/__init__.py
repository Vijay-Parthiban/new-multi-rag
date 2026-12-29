"""Shared platform primitives used by ingestion, web-scrapper, and rag-app."""

from platform_common.auth import (
    ALL_ROLES,
    ROLE_ADMIN,
    ROLE_EDITOR,
    ROLE_VIEWER,
    AuthConfig,
    Principal,
    make_verify_request,
    required_role,
    service_principal,
    verify_keycloak_token,
)
from platform_common.embeddings import (
    EmbeddingClient,
    SparseEmbeddingClient,
    get_sparse_embedding_client,
)
from platform_common.ssrf import UnsafeURLError, validate_public_http_url
from platform_common.types import (
    FILE_INGEST_SOURCE_TYPE,
    WEB_SCRAPE_SOURCE_TYPE,
    SearchMode,
    SourceTypeFilter,
)

__all__ = [
    "ALL_ROLES",
    "FILE_INGEST_SOURCE_TYPE",
    "ROLE_ADMIN",
    "ROLE_EDITOR",
    "ROLE_VIEWER",
    "WEB_SCRAPE_SOURCE_TYPE",
    "AuthConfig",
    "EmbeddingClient",
    "Principal",
    "SearchMode",
    "SourceTypeFilter",
    "SparseEmbeddingClient",
    "UnsafeURLError",
    "get_sparse_embedding_client",
    "make_verify_request",
    "required_role",
    "service_principal",
    "validate_public_http_url",
    "verify_keycloak_token",
]
