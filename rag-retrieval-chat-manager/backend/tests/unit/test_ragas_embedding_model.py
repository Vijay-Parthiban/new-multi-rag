"""RAGAS judge embeddings use the configured working model."""

from __future__ import annotations

from eval_core import ragas_client
from rag_shared.config import Settings


def test_ragas_embedding_model_defaults_to_collab():
    assert Settings().ragas_embedding_model == "collab-embeddinggemma-2"


def test_build_ragas_embeddings_uses_ragas_embedding_model(monkeypatch):
    calls = {}

    def fake_factory(*args, **kwargs):
        calls["args"] = args
        calls["kwargs"] = kwargs
        return object()

    monkeypatch.setattr("ragas.embeddings.embedding_factory", fake_factory)
    settings = Settings(ragas_embedding_model="collab-embeddinggemma-2")
    ragas_client.build_ragas_embeddings(settings)

    assert calls["kwargs"]["model"] == "collab-embeddinggemma-2"
