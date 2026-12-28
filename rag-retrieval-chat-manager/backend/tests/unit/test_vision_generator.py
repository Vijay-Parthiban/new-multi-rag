from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from generation_core.vision_generator import VisionGenerator
from rag_shared.types import RerankedChunk


def _image_chunk() -> RerankedChunk:
    return RerankedChunk(
        id="page-7",
        content="",
        source_type="file_ingest",
        source_id="src-1",
        source_locator="tcs-report-flat.pdf",
        chunk_index=0,
        chunk_type="image",
        title="tcs-report-flat.pdf",
        retrieval_score=0.72,
        rerank_score=0.5,
        metadata={"image_base64": "aGVsbG8=", "mime_type": "image/png", "page_index": 7},
    )


def _response(content: str, *, finish_reason: str, reasoning_tokens: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content),
            )
        ],
        usage=SimpleNamespace(
            completion_tokens_details=SimpleNamespace(reasoning_tokens=reasoning_tokens)
        ),
    )


@patch("generation_core.vision_generator.OpenAI")
def test_reasoning_vision_truncation_retries_with_larger_budget(mock_openai) -> None:
    client = MagicMock()
    mock_openai.return_value = client
    client.chat.completions.create.side_effect = [
        _response("", finish_reason="length", reasoning_tokens=1010),
        _response(
            "In Q1 FY26, Communication & Media is shown at 5.8%.",
            finish_reason="stop",
            reasoning_tokens=1507,
        ),
    ]

    generator = VisionGenerator(
        base_url="http://localhost:4000",
        api_key="sk-test",
        model="vision-model",
    )
    answer = generator.generate(
        "What is the communication and media domain growth in 2026 first quarter?",
        [_image_chunk()],
        max_tokens=1024,
    )

    assert answer == "In Q1 FY26, Communication & Media is shown at 5.8%."
    calls = client.chat.completions.create.call_args_list
    assert [call.kwargs["max_tokens"] for call in calls] == [1024, 4096]


@patch("generation_core.vision_generator.OpenAI")
def test_vision_prompt_requires_image_citation_labels(mock_openai) -> None:
    client = MagicMock()
    mock_openai.return_value = client
    client.chat.completions.create.return_value = _response(
        "The value is 73% [Image 1].",
        finish_reason="stop",
    )

    generator = VisionGenerator(
        base_url="http://localhost:4000",
        api_key="sk-test",
        model="vision-model",
    )
    answer = generator.generate("What is the value?", [_image_chunk()], max_tokens=1024)

    assert answer == "The value is 73% [Image 1]."
    prompt = client.chat.completions.create.call_args.kwargs["messages"][0]["content"][0]["text"]
    assert "Cite the source image for every factual claim" in prompt
    assert "[Image 1]" in prompt


@patch("generation_core.vision_generator.OpenAI")
def test_normal_vision_answer_does_not_retry(mock_openai) -> None:
    client = MagicMock()
    mock_openai.return_value = client
    client.chat.completions.create.return_value = _response(
        "The answer",
        finish_reason="stop",
    )

    generator = VisionGenerator(
        base_url="http://localhost:4000",
        api_key="sk-test",
        model="vision-model",
    )
    answer = generator.generate("question", [_image_chunk()], max_tokens=1024)

    assert answer == "The answer"
    assert client.chat.completions.create.call_count == 1