"""The contract between an ingestion page-image record and this reader.

A text-with-images product writes one record per page: ``type`` "image", the page
text in ``content``, and the rendered page in ``image_base64``. This side must
recognise it as an image, rebuild the bytes for the model call, and still show the
page text wherever a reader has no vision model.
"""

import base64

from rag_core.assistant import (
    StrategyUnavailable,
    resolve_strategy,
    stores_for_product,
    strategies_for_product,
)
from rag_shared.chunk_utils import (
    generation_evidence_chunks,
    image_data_uri,
    is_image_chunk,
    passage_text_for_chunk,
    split_chunks,
    vision_image_uris,
)
from rag_shared.image_store import hydrate_image_chunks
from rag_shared.types import KpStores
from retrieval_core.hit_mapper import chunk_from_search_hit

PAGE_TEXT = "Quarterly capacity rose by 12 percent."
PAGE_BASE64 = "aGVsbG8="


def _hit(**overrides: object) -> dict:
    """One record as the fanout writes it, after the shared hit mapper."""
    return {
        "id": "point-1",
        "score": 0.81,
        "type": "image",
        "content": PAGE_TEXT,
        "text": PAGE_TEXT,
        "source_type": "file_ingest",
        "source_id": "src-1",
        "source_locator": "reports/q3.pdf",
        "chunk_index": 0,
        "title": "q3.pdf",
        "source_url": "reports/q3.pdf",
        "scrape_job_id": "src-1",
        "image_base64": PAGE_BASE64,
        "image_ref": {"bucket": "source-bucket", "key": "page.png"},
        "mime_type": "image/png",
        "file_name": "q3.pdf",
        "page_index": 1,
        "file_key": "reports/q3.pdf",
        **overrides,
    }


def test_a_page_image_record_reads_as_an_image_with_a_text_caption() -> None:
    chunk = chunk_from_search_hit(_hit())

    assert is_image_chunk(chunk)
    assert image_data_uri(chunk) == f"data:image/png;base64,{PAGE_BASE64}"
    text_chunks, image_chunks = split_chunks([chunk])
    assert text_chunks == []
    assert image_chunks == [chunk]
    # The sources panel and the answer judge read words, not bytes.
    assert passage_text_for_chunk(chunk) == PAGE_TEXT


def test_a_text_record_is_unchanged() -> None:
    chunk = chunk_from_search_hit(
        _hit(type="text", image_base64=None, mime_type=None)
    )

    assert not is_image_chunk(chunk)
    assert image_data_uri(chunk) is None
    assert passage_text_for_chunk(chunk) == chunk.content


def test_a_text_images_product_serves_only_the_page_image_strategy() -> None:
    destinations = [
        {
            "destination_type": "vector_qdrant",
            "enabled": True,
            "config": {"collection_name": "kp_x"},
        },
        {
            "destination_type": "lexical_opensearch",
            "enabled": True,
            "config": {"index_name": "kp:x"},
        },
    ]

    assert strategies_for_product(destinations, "text_images") == ["image_vision"]
    # The same product without the page-image modality keeps its text modes.
    assert strategies_for_product(destinations) == [
        "vector",
        "lexical",
        "hybrid",
        "self_rag",
        "corrective",
        "adaptive",
    ]


def test_image_vision_uses_the_configured_retrieval_and_rerank_counts() -> None:
    from rag_core.schemas import PipelineConfig

    off = PipelineConfig(strategy="image_vision", rerank_enabled=False, retrieve_limit=12, top_k=4)
    on = PipelineConfig(strategy="image_vision", rerank_enabled=True, retrieve_limit=12, top_k=4)
    assert off.effective_top_k() == 12
    assert on.effective_top_k() == 4


def test_image_ref_is_kept_for_image_hydration() -> None:
    chunk = chunk_from_search_hit(_hit(image_base64=None))
    assert chunk.metadata["image_ref"] == {"bucket": "source-bucket", "key": "page.png"}


def test_hydrate_image_chunks_loads_every_selected_image(monkeypatch) -> None:
    from types import SimpleNamespace

    from rag_shared import image_store

    requested: list[tuple[str, str]] = []

    class Response:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self) -> bytes:
            return self._data

        def close(self) -> None:
            pass

        def release_conn(self) -> None:
            pass

    class Client:
        def get_object(self, bucket: str, key: str) -> Response:
            requested.append((bucket, key))
            return Response(f"image-{key}".encode())

    monkeypatch.setattr(image_store, "_minio_client", lambda settings: Client())
    chunks = [
        chunk_from_search_hit(
            _hit(
                id=f"point-{index}",
                image_base64=None,
                image_ref={"bucket": "source-bucket", "key": f"page-{index}.png"},
            )
        )
        for index in range(5)
    ]

    hydrated = hydrate_image_chunks(SimpleNamespace(), chunks)

    assert requested == [("source-bucket", f"page-{index}.png") for index in range(5)]
    assert [image_data_uri(chunk) for chunk in hydrated] == [
        "data:image/png;base64,"
        + base64.b64encode(f"image-page-{index}.png".encode()).decode()
        for index in range(5)
    ]


def test_generation_evidence_is_text_plus_the_images_the_vision_model_sees() -> None:
    text = chunk_from_search_hit(_hit(id="text", type="text", image_base64=None, image_ref=None))
    images = [
        chunk_from_search_hit(
            _hit(id=f"image-{index}", image_base64=PAGE_BASE64, image_ref=None)
        )
        for index in range(4)
    ]
    evidence = generation_evidence_chunks([*images, text])

    assert evidence == [*images, text]
    assert len(vision_image_uris(evidence)) == 4


def test_the_page_image_strategy_needs_the_vector_store() -> None:
    try:
        resolve_strategy("image_vision", KpStores())
    except StrategyUnavailable as exc:
        assert "vector_qdrant" in exc.missing
    else:
        raise AssertionError("image_vision must need the vector store")

    resolve_strategy(
        "image_vision",
        stores_for_product(
            [
                {
                    "destination_type": "vector_qdrant",
                    "enabled": True,
                    "config": {"collection_name": "kp_x"},
                }
            ]
        ),
    )
