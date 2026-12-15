from __future__ import annotations

import asyncio

from eval_core import model_catalog
from eval_core.model_catalog import (
    CHAT,
    RERANK,
    LiteLlmModel,
    is_served,
    resolve_model,
)


def _settings() -> object:
    return type(
        "S",
        (),
        {"litellm_base_url": "http://proxy:4000", "openai_api_key": "sk-test"},
    )()


def test_parse_reads_mode_and_provider_from_the_proxy_payload():
    models = model_catalog._parse(
        {
            "data": [
                {
                    "model_name": "nvidia-nemotron-3.5-rerank-8b",
                    "model_info": {"mode": "rerank", "provider": "nvidia_nim"},
                },
                {"model_name": "cc-deepseek-v4-flash", "model_info": {"mode": "chat"}},
                {"model_name": "", "model_info": {"mode": "chat"}},
            ]
        }
    )

    assert [m.name for m in models] == [
        "nvidia-nemotron-3.5-rerank-8b",
        "cc-deepseek-v4-flash",
    ]
    assert models[0].mode == "rerank"
    assert models[0].provider == "nvidia_nim"
    assert models[1].provider == ""


def test_is_served_checks_name_and_mode():
    models = [LiteLlmModel("x-rerank", "rerank", "nvidia_nim")]

    assert is_served(models, "x-rerank", RERANK)
    assert not is_served(models, "x-rerank", CHAT)
    # An empty catalog cannot invalidate a name the caller already has.
    assert is_served([], "nvidia-rerank", RERANK)


def test_resolve_replaces_a_retired_reranker(monkeypatch):
    async def fake_list(settings, *, refresh=False):
        return [LiteLlmModel("nvidia-nemotron-3.5-rerank-8b", "rerank", "nvidia_nim")]

    monkeypatch.setattr(model_catalog, "list_models", fake_list)

    model, replaced = asyncio.run(
        resolve_model(
            _settings(),
            requested="nvidia-rerank",
            mode=RERANK,
            fallback="nvidia-nemotron-3.5-rerank-8b",
        )
    )

    assert model == "nvidia-nemotron-3.5-rerank-8b"
    assert replaced == "nvidia-rerank"


def test_resolve_keeps_a_served_model(monkeypatch):
    async def fake_list(settings, *, refresh=False):
        return [LiteLlmModel("cc-deepseek-v4-flash", "chat", "openai")]

    monkeypatch.setattr(model_catalog, "list_models", fake_list)

    model, replaced = asyncio.run(
        resolve_model(
            _settings(),
            requested="cc-deepseek-v4-flash",
            mode=CHAT,
            fallback="Gpt-oss-20b",
        )
    )

    assert model == "cc-deepseek-v4-flash"
    assert replaced is None


def test_resolve_without_a_catalog_keeps_the_request(monkeypatch):
    async def fake_list(settings, *, refresh=False):
        return []

    monkeypatch.setattr(model_catalog, "list_models", fake_list)

    model, replaced = asyncio.run(
        resolve_model(_settings(), requested="custom-judge", mode=CHAT, fallback="fallback")
    )

    assert model == "custom-judge"
    assert replaced is None


def test_a_wrong_mode_is_replaced_not_reused(monkeypatch):
    async def fake_list(settings, *, refresh=False):
        return [
            LiteLlmModel("Gpt-oss-20b", "chat", "groq"),
            LiteLlmModel("nvidia-nemotron-3.5-rerank-8b", "rerank", "nvidia_nim"),
        ]

    monkeypatch.setattr(model_catalog, "list_models", fake_list)

    model, replaced = asyncio.run(
        resolve_model(
            _settings(),
            requested="Gpt-oss-20b",
            mode=RERANK,
            fallback="nvidia-nemotron-3.5-rerank-8b",
        )
    )

    assert model == "nvidia-nemotron-3.5-rerank-8b"
    assert replaced == "Gpt-oss-20b"
