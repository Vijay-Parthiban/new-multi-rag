"""The models LiteLLM actually serves, and the choice of one per role.

A run used to name `nvidia-rerank` (end of life) and `nvidia-embed-textonly` (end of life)
because those names were configuration defaults. LiteLLM answered 400 only after the row had
paid for retrieval, so every run failed late and looked like an evaluator bug. The catalog
here answers the same question the proxy would: which names exist, and what each one is for.

`GET /v1/model/info` is the authority. It reports every configured model with a `mode`
(`chat`, `embedding`, `rerank`, `vision`) and a provider, so a role can be resolved without
guessing from the name. The list is cached briefly: it changes when the proxy is edited, not
between rows of a run.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

CHAT = "chat"
EMBEDDING = "embedding"
RERANK = "rerank"

# The names `dev.sh` and the compose files ship with. Used only when the catalog cannot be
# read, so a proxy that is briefly unreachable does not turn every run into a 400.
FALLBACK_CHAT_MODEL = "cc-deepseek-v4-flash"
FALLBACK_RERANK_MODEL = "nvidia-nemotron-3.5-rerank-8b"
FALLBACK_EMBEDDING_MODEL = "nvidia-embed-nemo3.5-1B-multimodal"

# Seconds a catalog read is reused. The proxy's model list is edited by hand.
CACHE_TTL_S = 300.0

_cache: dict[str, tuple[float, list["LiteLlmModel"]]] = {}


@dataclass(frozen=True)
class LiteLlmModel:
    name: str
    mode: str
    provider: str


def _parse(data: object) -> list[LiteLlmModel]:
    rows: list[object]
    if isinstance(data, dict):
        rows = data.get("data") or []
    elif isinstance(data, list):
        rows = data
    else:
        return []
    models: list[LiteLlmModel] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("model_name") or "").strip()
        if not name:
            continue
        info = row.get("model_info") or {}
        mode = str(info.get("mode") or "").strip().lower()
        provider = str(info.get("provider") or "").strip().lower()
        models.append(LiteLlmModel(name=name, mode=mode, provider=provider))
    return models


async def list_models(settings, *, refresh: bool = False) -> list[LiteLlmModel]:
    """Every model the proxy reports, cached for a few minutes.

    A catalog failure returns an empty list and is logged: callers then keep the name they
    were given, which is the same behaviour as before this module existed.
    """
    key = f"{settings.litellm_base_url.rstrip('/')}|{settings.openai_api_key}"
    cached = _cache.get(key)
    now = time.monotonic()
    if not refresh and cached and now - cached[0] < CACHE_TTL_S:
        return cached[1]
    url = f"{settings.litellm_base_url.rstrip('/')}/v1/model/info"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                url, headers={"Authorization": f"Bearer {settings.openai_api_key}"}
            )
            response.raise_for_status()
            models = _parse(response.json())
    except Exception as exc:  # noqa: BLE001 - an unavailable catalog is not a failed run
        logger.warning("model catalog unavailable url=%s error=%s", url, exc)
        return []
    _cache[key] = (now, models)
    return models


def names(models: list[LiteLlmModel], mode: str) -> list[str]:
    return [m.name for m in models if m.mode == mode]


def is_served(models: list[LiteLlmModel], name: str | None, mode: str) -> bool:
    """True when the catalog lists `name` for `mode`. An empty catalog accepts everything."""
    if not models or not name:
        return True
    return any(m.name == name and m.mode == mode for m in models)


async def resolve_model(
    settings,
    *,
    requested: str | None,
    mode: str,
    fallback: str,
) -> tuple[str, str | None]:
    """The model to run, and the name it replaced when the requested one is not served.

    The requested name wins when the catalog lists it for this mode. Otherwise the fallback
    is used, and the caller stores the replaced name so the run explains itself. An empty
    catalog cannot invalidate a name, so the request is kept.
    """
    models = await list_models(settings)
    if is_served(models, requested, mode):
        return (requested or fallback), None
    if is_served(models, fallback, mode):
        return fallback, requested
    candidates = names(models, mode)
    if candidates:
        return candidates[0], requested
    return (requested or fallback), None


def clear_cache() -> None:
    _cache.clear()
