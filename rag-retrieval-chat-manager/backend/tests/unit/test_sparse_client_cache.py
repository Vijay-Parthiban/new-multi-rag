from unittest.mock import MagicMock, patch

from platform_common.embeddings import sparse as sparse_impl
from vector_core.sparse_client import get_sparse_embedding_client


def test_get_sparse_embedding_client_is_cached() -> None:
    sparse_impl.get_sparse_embedding_client.cache_clear()
    try:
        with patch.object(sparse_impl, "SparseEmbeddingClient") as mock_cls:
            mock_cls.return_value = MagicMock()
            first = get_sparse_embedding_client("Qdrant/bm25")
            second = get_sparse_embedding_client("Qdrant/bm25")
            assert first is second
            mock_cls.assert_called_once_with(model_name="Qdrant/bm25")
    finally:
        sparse_impl.get_sparse_embedding_client.cache_clear()
