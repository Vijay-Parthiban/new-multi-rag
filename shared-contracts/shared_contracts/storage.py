"""Versioned contracts for the stores ingestion writes and retrieval reads.

Changing a field listed here is a breaking store contract change: bump
STORE_CONTRACT_VERSION and update both writers and readers together.
"""

from __future__ import annotations

STORE_CONTRACT_VERSION = "1"
SYNC_VERSION_KEY_PREFIX = "knowledge:sync:version"

QDRANT_PAYLOAD_REQUIRED = (
    "source_type",
    "source_id",
    "source_locator",
    "file_key",
    "file_name",
    "title",
    "page_index",
    "chunk_index",
    "modality",
    "record_type",
    "type",
    "content",
    "text",
    "knowledge_product_id",
    "store_contract_version",
)

QDRANT_PAYLOAD_OPTIONAL = (
    "original_name",
    "image_ref",
    "parent_ref",
    "image_base64",
    "mime_type",
    "created_at",
)

QDRANT_PAYLOAD_FIELDS = QDRANT_PAYLOAD_REQUIRED + QDRANT_PAYLOAD_OPTIONAL

OPENSEARCH_DOC_FIELDS = (
    "file_key",
    "page_index",
    "chunk_index",
    "modality",
    "image_ref",
    "record_type",
    "parent_ref",
    "content",
    "text",
    "source_id",
    "source_locator",
    "created_at",
    "sparse_model",
    "bm25_k1",
    "bm25_b",
    "store_contract_version",
)

# Columns retrieval selects from the relational destination, in order.
POSTGRES_CHUNK_READ_COLUMNS = (
    "id",
    "file_key",
    "source_id",
    "page_index",
    "chunk_index",
    "modality",
    "record_type",
    "parent_ref",
    "content",
    "created_at",
)

# Columns the ingestion writer inserts (embedding is written separately).
POSTGRES_CHUNK_WRITE_COLUMNS = (
    "file_key",
    "source_id",
    "page_index",
    "chunk_index",
    "modality",
    "record_type",
    "parent_ref",
    "content",
    "embedding",
)

STRUCTURED_META_TABLE = "_structured_tables"


def sync_version_key(product_id: str) -> str:
    return f"{SYNC_VERSION_KEY_PREFIX}:{product_id}"


STRUCTURED_META_COLUMNS = (
    "id",
    "table_name",
    "file_key",
    "source_id",
    "format",
    "row_count",
    "loaded_at",
)
