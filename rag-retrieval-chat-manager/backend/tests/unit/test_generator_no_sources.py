from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from generation_core.generator import Generator
from generation_core.prompt_builder import EMPTY_ANSWER, NO_SOURCES_ANSWER
from rag_shared.types import RerankedChunk


def test_generate_returns_no_sources_message_when_chunks_empty() -> None:
    settings = MagicMock()
    settings.litellm_base_url = "http://localhost:4000"
    settings.openai_api_key = "sk-test"
    settings.chat_model = "test-model"
    settings.vision_model = "vision-model"
    settings.chat_max_tokens = 256
    settings.chat_temperature = 0.2

    generator = Generator(settings)
    result = generator.generate("What is the refund policy?", [])

    assert result.answer == NO_SOURCES_ANSWER
    assert result.text_chunk_count == 0
    assert result.image_chunk_count == 0


def _stream_generator(blocking_content: str):
    settings = MagicMock()
    settings.litellm_base_url = "http://localhost:4000"
    settings.openai_api_key = "sk-test"
    settings.chat_model = "test-model"
    settings.vision_model = "vision-model"
    settings.chat_max_tokens = 256
    settings.chat_temperature = 0.2

    class _Completions:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            if kwargs.get("stream"):
                return iter([])
            message = SimpleNamespace(content=blocking_content, role="assistant")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=message, finish_reason="stop")],
                usage=None,
                model="test-model",
            )

    completions = _Completions()
    generator = Generator(settings)
    generator._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return generator, completions


def _stream_chunk() -> RerankedChunk:
    return RerankedChunk(
        id="1",
        content="The Force Majeure clause excuses the Bank.",
        source_type="file_ingest",
        source_id="s",
        source_locator="policy.pdf",
        chunk_index=0,
        chunk_type="text",
        retrieval_score=0.9,
        rerank_score=-3.5,
    )


def test_empty_stream_falls_back_to_blocking_generation() -> None:
    generator, completions = _stream_generator("Force Majeure answer.")

    deltas = list(generator.generate_stream("explain force majeure", [_stream_chunk()]))

    assert deltas == ["Force Majeure answer."]
    assert completions.calls[0]["stream"] is True
    assert "stream" not in completions.calls[1]


def test_empty_stream_and_empty_fallback_returns_empty_answer_not_no_sources() -> None:
    generator, _ = _stream_generator("")

    deltas = list(generator.generate_stream("explain force majeure", [_stream_chunk()]))

    assert deltas == [EMPTY_ANSWER]
    assert EMPTY_ANSWER != NO_SOURCES_ANSWER
