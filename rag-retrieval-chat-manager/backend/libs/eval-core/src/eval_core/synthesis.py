"""Synthetic dataset generation with DeepEval Synthesizer.

The chunks are already in a Knowledge Product's Qdrant collection, so nothing is ingested
here: the run reads payloads, groups them by file, and asks the synthesiser for goldens
per group. A golden is converted to the row shape `golden_dataset_items` stores, so the
result is a real golden dataset that Offline Evaluation can select.

Multi-turn rows need one more step than the synthesiser gives. Its conversational goldens
carry a scenario and an expected outcome but no user turns, so a second model call writes
the dependent turns from the same context.

ponytail: `async_mode=False` and `max_concurrent=1` on the synthesiser. The LiteLLM proxy
in front of the model is the concurrency limit here, and one group at a time keeps the
progress counters truthful. Raise both if a run is slow and the proxy can take it.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# deepeval reads .env from the working directory at import time, which would overwrite the
# environment this service was started with. Set before the import.
os.environ.setdefault("DEEPEVAL_DISABLE_DOTENV", "1")

from deepeval.models.base_model import DeepEvalBaseLLM  # noqa: E402
from deepeval.synthesizer import Evolution, Synthesizer  # noqa: E402
from deepeval.synthesizer.config import (  # noqa: E402
    ConversationalStylingConfig,
    EvolutionConfig,
    FiltrationConfig,
    StylingConfig,
)
from openai import OpenAI  # noqa: E402
from pydantic import BaseModel, ValidationError  # noqa: E402
from qdrant_client.http import models as qmodels  # noqa: E402
from vector_core.qdrant_store import QdrantStore  # noqa: E402

# Re-exported: the tuples live in a module with no heavy imports, so rag-api can read them
# without loading deepeval into the API process.
from eval_core.synthesis_constants import EVOLUTION_NAMES, RAG_SAFE_EVOLUTIONS  # noqa: E402,F401
from eval_core.synthesis_strategy import StrategyPreset  # noqa: E402

TURN_PROMPT = """You write a test conversation for a retrieval-augmented system.
Context:
{context}

Scenario: {scenario}
Expected outcome: {expected_outcome}

Write exactly {turns} user turns. Every turn must ask about a substantive policy rule,
condition, limit, eligibility, responsibility, or procedure stated in the context.
Do NOT ask about document title, page numbers, page count, update date, version,
subtitle, or header.
Each question must be answerable from the context alone, and each answer must answer it
using only facts stated in the context. Never write "not provided", "cannot determine",
or say the context lacks the answer.
Each turn after the first must explicitly refer to and depend on the previous turn.

Reply with JSON only in this shape:
{{"turns": [{{"question": "...", "answer": "..."}}]}}"""

VERIFY_TURNS_PROMPT = """You audit a synthetic conversation against its source context.
Context:
{context}

Conversation (JSON):
{conversation}

A conversation is supported only when every factual claim in every answer is stated or
directly entailed by the context. Reject if an answer adds an obligation, condition,
modality, attribution, or fact not in the context, misreads it, or says the context
lacks the answer.

Return JSON only: {{"supported": true|false, "reason": "<short reason>"}}"""


class SynthesisError(RuntimeError):
    """A version failure with a message the page can show as-is."""


@dataclass(frozen=True)
class ContextGroup:
    """The chunks of one file, in reading order: one synthesiser input."""

    file_key: str
    texts: list[str]
    # The page each text came from, in the same order. Empty when the chunks carried none.
    pages: tuple[int | None, ...] = ()

    def expected_sources(self) -> list[dict[str, Any]]:
        """The file a row came from, with the pages its contexts span.

        A source with no page matches any page of that file; a source with a page matches
        only that one, which is what makes a two-page answer fail a one-page-match row.
        """
        name = Path(self.file_key).name
        pages = {page + 1 for page in self.pages if isinstance(page, int)}
        # One source per row: recall divides by the number of sources, so fanning a slice
        # that spans pages into one source per page would change what a full score means.
        # A page is added only when the slice has exactly one, where it tightens matching
        # without changing the count.
        if len(pages) == 1:
            return [{"name": name, "page": pages.pop()}]
        return [{"name": name}]


# How many model calls run at once. The synthesiser used to run them one at a time, so a
# seven-context dataset took minutes of wall time that the proxy could serve in parallel.
SYNTHESIS_CONCURRENCY = 4


class LiteLlmModel(DeepEvalBaseLLM):
    """The LiteLLM proxy as a deepeval model.

    `synthesizer` needs the same interface the judge metrics use, and the proxy speaks the
    OpenAI wire format, so the OpenAI client is the whole adapter.
    """

    def __init__(self, model: str, base_url: str, api_key: str) -> None:
        self._model = model
        self._base_url = base_url
        self._api_key = api_key
        # The SDK default is a 600 s timeout with two retries, so one stalled request
        # costs up to 30 minutes. A short budget turns a stall into a fast failure, and
        # the retry is kept at one because a second stall should fail the row, not the run.
        self._client = OpenAI(
            base_url=base_url, api_key=api_key, timeout=120.0, max_retries=1
        )

    def load_model(self) -> OpenAI:
        return self._client

    def _chat(self, prompt: str) -> str:
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
        )
        return response.choices[0].message.content or ""

    def generate(self, prompt: str, schema: type[BaseModel] | None = None) -> Any:
        """A plain reply, or a `schema` instance when deepeval asks for one.

        The synthesiser calls `generate(prompt, schema=...)` and reads fields off the
        reply. Returning a string there raised `'str' object has no attribute 'data'` on
        the first real run, so the schema path parses and validates here.
        """
        if schema is None:
            return self._chat(prompt)
        return self._chat_as_schema(prompt, schema)

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None) -> Any:
        return await asyncio.to_thread(self.generate, prompt, schema)

    def _chat_as_schema(self, prompt: str, schema: type[BaseModel]) -> BaseModel:
        instruction = (
            "\n\nReply with JSON only, with no prose and no code fence. "
            "It must match this JSON schema:\n"
            + json.dumps(schema.model_json_schema())
        )
        working = prompt + instruction
        for attempt in range(2):
            try:
                return schema.model_validate_json(_json_block(self._chat(working)))
            except (json.JSONDecodeError, ValidationError) as exc:
                if attempt == 1:
                    raise
                working = (
                    f"{prompt}{instruction}\n\nYour previous reply was invalid: {exc}. "
                    "Reply with JSON only."
                )
        raise SynthesisError("The model returned no usable JSON.")

    def get_model_name(self) -> str:
        return self._model


def _text_of(chunk: dict) -> str:
    return str(chunk.get("text") or chunk.get("content") or "").strip()


def _int_of(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _is_substantive_text(text: str) -> bool:
    """Skip title pages, page headers/footers and other low-information chunks."""
    cleaned = text.strip()
    if len(cleaned) < 100 or len(cleaned.split()) < 15:
        return False
    if re.match(r"(?i)^(?:yes|no)\b", cleaned) or cleaned.rstrip().endswith("?"):
        return False
    lines = [
        line.strip()
        for line in cleaned.splitlines()
        if line.strip()
        and not re.fullmatch(r"(?i)(page\s+\d+\s+of\s+\d+|updated\s*:?.*)", line.strip())
    ]
    candidate = " ".join(lines)
    return len(candidate) >= 100 and len(candidate.split()) >= 15


def order_context_groups(groups: list[ContextGroup], *, seed: str) -> list[ContextGroup]:
    """Interleave a seeded file order so one dataset samples across the whole KP."""
    if not groups:
        return []
    by_file: dict[str, list[ContextGroup]] = {}
    for group in groups:
        by_file.setdefault(group.file_key, []).append(group)
    rng = random.Random(seed)
    files = sorted(by_file)
    rng.shuffle(files)
    for file_groups in by_file.values():
        rng.shuffle(file_groups)
    ordered: list[ContextGroup] = []
    depth = 0
    while len(ordered) < len(groups):
        for file_key in files:
            file_groups = by_file[file_key]
            if depth < len(file_groups):
                ordered.append(file_groups[depth])
        depth += 1
    return ordered


def build_contexts(
    chunks: list[dict],
    *,
    chunks_per_context: int,
    drop_low_information: bool = False,
) -> list[ContextGroup]:
    """Cut each file's chunks into consecutive runs of `chunks_per_context`.

    A parent record holds the whole file and would drown the real chunks, so it is
    skipped. The order is by file, then page: a group's texts then read in order.
    """
    seen: set[tuple[str, int | None, int]] = set()
    by_file: dict[str, list[tuple[int | None, int, str]]] = {}
    for chunk in chunks:
        if str(chunk.get("record_type") or "") == "parent":
            continue
        text = _text_of(chunk)
        if not text:
            continue
        if drop_low_information and not _is_substantive_text(text):
            continue
        file_key = str(chunk.get("file_key") or chunk.get("source_locator") or "unknown")
        raw_page = chunk.get("page_index")
        # None, not 0: a chunk with no page must not claim page one, because a claimed page
        # turns into a page the retrieved chunk has to match.
        page_index = None if raw_page is None or raw_page == "" else _int_of(raw_page)
        chunk_index = _int_of(chunk.get("chunk_index"))
        key = (file_key, page_index, chunk_index)
        if key in seen:
            continue
        seen.add(key)
        by_file.setdefault(file_key, []).append((page_index, chunk_index, text))

    groups: list[ContextGroup] = []
    step = max(1, chunks_per_context)
    for file_key in sorted(by_file):
        ordered = sorted(
            by_file[file_key],
            key=lambda entry: (entry[0] if entry[0] is not None else -1, entry[1]),
        )
        texts = [text for _, _, text in ordered]
        pages = [page for page, _, _ in ordered]
        for start in range(0, len(texts), step):
            groups.append(
                ContextGroup(
                    file_key=file_key,
                    texts=texts[start : start + step],
                    pages=tuple(pages[start : start + step]),
                )
            )
    return groups


def chunks_for_product(
    settings: Any,
    *,
    collection: str,
    knowledge_product_id: str,
    limit: int = 5000,
) -> list[dict]:
    """The product's text chunks, as Qdrant payloads."""
    query_filter = qmodels.Filter(
        must=[
            qmodels.FieldCondition(
                key="knowledge_product_id", match=qmodels.MatchValue(value=knowledge_product_id)
            ),
            qmodels.FieldCondition(key="type", match=qmodels.MatchValue(value="text")),
        ]
    )
    store = QdrantStore(
        settings,
        collection=collection,
        url=settings.qdrant_kp_url or settings.qdrant_url,
    )
    return store.scroll_payloads(query_filter=query_filter, limit=limit)


def build_synthesizer(config: dict, model: LiteLlmModel) -> Synthesizer:
    names = [name for name in config.get("evolutions") or [] if name in EVOLUTION_NAMES]
    if not names:
        names = list(RAG_SAFE_EVOLUTIONS)
    share = 1.0 / len(names)

    filtration = config.get("filtration") or {}
    enabled = bool(filtration.get("enabled", True))
    # deepeval 4.3.2 reads `score` after a `for _ in range(max_quality_retries)` loop, so a
    # retry count of 0 raises UnboundLocalError in `_rewrite_scenarios`. One retry with a
    # threshold of 0 still never rewrites a scenario: the single score passes.
    retries = int(filtration.get("max_retries", 3)) if enabled else 1
    filtration_config = FiltrationConfig(
        critic_model=model,
        synthetic_input_quality_threshold=float(filtration.get("threshold", 0.5)) if enabled else 0.0,
        max_quality_retries=max(1, retries),
    )

    styling = {k: v for k, v in (config.get("styling") or {}).items() if v}
    conversational = {k: v for k, v in (config.get("conversational_styling") or {}).items() if v}

    return Synthesizer(
        model=model,
        # `async_mode` makes the synthesiser fan its calls out with a semaphore. Our
        # adapter offloads each blocking call to a thread, so this is real parallelism.
        async_mode=True,
        max_concurrent=SYNTHESIS_CONCURRENCY,
        evolution_config=EvolutionConfig(
            num_evolutions=int(config.get("num_evolutions", 1)),
            evolutions={Evolution[name.upper()]: share for name in names},
        ),
        filtration_config=filtration_config,
        styling_config=StylingConfig(**styling) if styling else None,
        conversational_styling_config=(
            ConversationalStylingConfig(**conversational) if conversational else None
        ),
    )


def _strip_fences(reply: str) -> str:
    return (
        reply.strip()
        .removeprefix("```json")
        .removeprefix("```")
        .removesuffix("```")
        .strip()
    )


def _json_block(reply: str) -> str:
    """The first JSON object in a reply, with a fence or a prose preamble removed.

    A reasoning model writes a sentence before its JSON even when the prompt asks it not
    to. `json.loads` refuses that, and the first `{` to the last `}` keeps the object.
    """
    text = _strip_fences(reply)
    start = text.find("{")
    end = text.rfind("}")
    return text[start : end + 1] if start >= 0 and end > start else text


_METADATA_QUESTION = re.compile(
    r"(?i)\b(?:page\s+\d+|page\s+count|how many pages|pages?\s+(?:does|is|are)|"
    r"title|updated|update date|last updated|header|subtitle|version)\b"
)
_EVASIVE_ANSWER = re.compile(
    r"(?i)\b(?:cannot\s+(?:provide|determine|answer)|can't\s+(?:provide|determine|answer)|"
    r"not\s+provided|not\s+stated|not\s+specified|not\s+mentioned|"
    r"does\s+not\s+(?:provide|state|specify|mention|include|contain|give)|"
    r"no\s+(?:information|details|mention)|only\s+(?:contains|gives|provides)|"
    r"(?:provided\s+)?context\s+contains\s+only|contains\s+only\s+the\s+cover\s+page|"
    r"not\s+enough\s+information|not\s+in\s+the\s+(?:excerpt|context|passage))\b"
)


def _valid_turns(payload: Any, turns: int) -> str | None:
    """`None` when the reply is usable, else the reason it is not."""
    if not isinstance(payload, dict):
        return "the reply is not a JSON object"
    items = payload.get("turns")
    if not isinstance(items, list):
        return "`turns` is not a list"
    if len(items) != turns:
        return f"expected {turns} turns, got {len(items)}"
    for item in items:
        if not isinstance(item, dict):
            return "a turn is not an object"
        question = str(item.get("question") or "").strip()
        answer = str(item.get("answer") or "").strip()
        if not question:
            return "a turn has no question"
        if not answer:
            return "a turn has no answer"
        if _METADATA_QUESTION.search(question):
            return "a turn asks about title, page layout, update date, or version instead of policy content"
        if _EVASIVE_ANSWER.search(answer):
            return "a turn says the context lacks the answer instead of answering from it"
    return None


def _valid_single(question: Any, answer: Any) -> str | None:
    """Reject a single-turn golden that fails the same content rules as a conversation turn."""
    q = str(question or "").strip()
    a = str(answer or "").strip()
    if not q:
        return "the question is empty"
    if not a:
        return "the answer is empty"
    if _METADATA_QUESTION.search(q):
        return "the question asks about title, page layout, update date, or version instead of policy content"
    if _EVASIVE_ANSWER.search(a):
        return "the answer says the context lacks the answer instead of answering from it"
    return None


def _quality_threshold(synth: Any) -> float:
    filtration = getattr(synth, "filtration_config", None)
    raw = getattr(filtration, "synthetic_input_quality_threshold", 0.0)
    try:
        return max(0.0, float(raw or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _meets_quality_threshold(golden: Any, threshold: float) -> bool:
    """Apply the configured input-quality threshold as a hard post-filter.

    DeepEval can return the highest-scoring golden even when that score stayed below
    the threshold after all retries; dropping it here keeps the stored dataset honest.
    """
    if threshold <= 0:
        return True
    extra = getattr(golden, "additional_metadata", None) or {}
    if not isinstance(extra, dict):
        return True
    score = extra.get("synthetic_input_quality")
    if score is None:
        return True
    try:
        return float(score) >= threshold
    except (TypeError, ValueError):
        return False


def _verify_turns(
    model: LiteLlmModel,
    *,
    context: list[str],
    qa: list[dict[str, str]],
) -> tuple[bool, str]:
    """Return whether every answer is directly supported by the context."""
    if not qa:
        return False, "empty conversation"
    prompt = VERIFY_TURNS_PROMPT.format(
        context="\n\n".join(context),
        conversation=json.dumps(qa, ensure_ascii=False),
    )
    reply = model.generate(prompt)
    try:
        payload = json.loads(_json_block(reply))
    except Exception as exc:  # noqa: BLE001 - malformed verifier reply is a rejection
        return False, f"verification reply was not JSON ({exc})"
    if not isinstance(payload, dict) or not isinstance(payload.get("supported"), bool):
        return False, "verification reply had no boolean supported field"
    return payload["supported"], str(payload.get("reason") or "")


def _split_turns(
    model: LiteLlmModel,
    *,
    scenario: str,
    expected_outcome: str,
    context: list[str],
    turns: int,
    verify: Callable[[list[dict[str, str]]], tuple[bool, str]] | None = None,
) -> list[dict] | None:
    """Ask the model for `turns` dependent user turns and their answers.

    One retry, because the failure is a malformed reply and the second ask usually fixes
    it. After that the row is dropped and counted, rather than raising the whole run.
    """
    prompt = TURN_PROMPT.format(
        context="\n\n".join(context),
        scenario=scenario or "-",
        expected_outcome=expected_outcome or "-",
        turns=turns,
    )
    reason = "the reply was not JSON"
    for attempt in range(2):
        reply = model.generate(prompt)
        try:
            payload = json.loads(_strip_fences(reply))
        except json.JSONDecodeError as exc:
            reason = f"the reply is not JSON ({exc.msg})"
        else:
            reason = _valid_turns(payload, turns)
            if reason is None:
                qa = [
                    {
                        "question": str(item["question"]).strip(),
                        "answer": str(item["answer"]).strip(),
                    }
                    for item in payload["turns"]
                ]
                if verify is None:
                    return qa
                supported, detail = verify(qa)
                if supported:
                    return qa
                reason = f"the answers are not supported by the context: {detail}"
        if attempt == 0:
            prompt = f"{prompt}\n\nYour previous reply was invalid: {reason}. Reply with JSON only."
    return None


def _strategy_metadata(
    *,
    profile_type: str | None,
    target_strategy: str | None,
    capability: str | None,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if profile_type:
        metadata["profile_type"] = profile_type
    if target_strategy:
        metadata["rag_strategy"] = target_strategy
        metadata["target_strategy"] = target_strategy
    if capability:
        metadata["capability"] = capability
    return metadata


def _base_metadata(
    golden: Any,
    group: ContextGroup,
    *,
    model: str,
    profile_id: str,
    version_id: str,
    profile_type: str | None = None,
    target_strategy: str | None = None,
    capability: str | None = None,
) -> dict:
    extra = getattr(golden, "additional_metadata", None) or {}
    return {
        "source": "synthetic",
        "model": model,
        "evolutions": extra.get("evolutions"),
        "context_quality": extra.get("context_quality"),
        "synthetic_input_quality": extra.get("synthetic_input_quality"),
        "source_contexts": list(group.texts),
        "synthetic_profile_id": profile_id,
        "synthetic_version_id": version_id,
        # Generated rows are answerable unless a strategy refusal row overrides this.
        "expected_behavior": "answer_from_corpus",
        **_strategy_metadata(
            profile_type=profile_type,
            target_strategy=target_strategy,
            capability=capability,
        ),
    }


def _single_row(
    golden: Any,
    group: ContextGroup,
    *,
    model: str,
    profile_id: str,
    version_id: str,
    profile_type: str | None = None,
    target_strategy: str | None = None,
    capability: str | None = None,
) -> dict:
    return {
        "question": golden.input,
        "ground_truth_answer": golden.expected_output,
        "expected_sources": group.expected_sources(),
        "reference_contexts": list(group.texts),
        "turns": None,
        "metadata": _base_metadata(
            golden,
            group,
            model=model,
            profile_id=profile_id,
            version_id=version_id,
            profile_type=profile_type,
            target_strategy=target_strategy,
            capability=capability,
        ),
    }


def _multi_row(
    golden: Any,
    group: ContextGroup,
    qa: list[dict],
    *,
    model: str,
    profile_id: str,
    version_id: str,
    profile_type: str | None = None,
    target_strategy: str | None = None,
    capability: str | None = None,
) -> dict:
    metadata = _base_metadata(
        golden,
        group,
        model=model,
        profile_id=profile_id,
        version_id=version_id,
        profile_type=profile_type,
        target_strategy=target_strategy,
        capability=capability,
    )
    metadata["scenario"] = getattr(golden, "scenario", None)
    metadata["expected_outcome"] = getattr(golden, "expected_outcome", None)
    metadata["expected_turns"] = [{"content": item["answer"]} for item in qa]
    return {
        # The row's question is the last user turn: the evaluator replays `turns` in order
        # and grades the reply to that one.
        "question": qa[-1]["question"],
        "ground_truth_answer": qa[-1]["answer"],
        "expected_sources": group.expected_sources(),
        "reference_contexts": list(group.texts),
        "turns": [{"role": "user", "content": item["question"]} for item in qa],
        "metadata": metadata,
    }


ProgressFn = Callable[[list[dict], int, int], None]


def _effective_per_context(per_context: int, needed: int, group_count: int) -> int:
    """Ask for enough goldens per context when few contexts are available."""
    configured = max(1, int(per_context or 1))
    if group_count <= 0 or needed <= 0:
        return configured
    required = (needed + group_count - 1) // group_count
    return max(configured, required)


def synthesize_single(
    synth: Synthesizer,
    groups: list[ContextGroup],
    *,
    needed: int,
    per_context: int,
    model: str,
    profile_id: str,
    version_id: str,
    on_progress: ProgressFn,
    profile_type: str | None = None,
    target_strategy: str | None = None,
    capability: str | None = None,
) -> list[dict]:
    rows: list[dict] = []
    threshold = _quality_threshold(synth)
    per_context = _effective_per_context(per_context, needed, len(groups))
    for index, group in enumerate(groups):
        goldens = synth.generate_goldens_from_contexts(
            contexts=[group.texts],
            source_files=[group.file_key],
            max_goldens_per_context=per_context,
            include_expected_output=True,
        )
        for golden in goldens:
            if not _meets_quality_threshold(golden, threshold):
                continue
            if _valid_single(
                getattr(golden, "input", ""),
                getattr(golden, "expected_output", ""),
            ):
                continue
            rows.append(
                _single_row(
                    golden,
                    group,
                    model=model,
                    profile_id=profile_id,
                    version_id=version_id,
                    profile_type=profile_type,
                    target_strategy=target_strategy,
                    capability=capability,
                )
            )
            if len(rows) >= needed:
                break
        on_progress(rows, len(groups), index)
        if len(rows) >= needed:
            break
    return rows


def synthesize_multi(
    synth: Synthesizer,
    groups: list[ContextGroup],
    *,
    needed: int,
    turns: int,
    per_context: int,
    model: LiteLlmModel,
    profile_id: str,
    version_id: str,
    on_progress: ProgressFn,
    profile_type: str | None = None,
    target_strategy: str | None = None,
    capability: str | None = None,
) -> tuple[list[dict], int]:
    rows: list[dict] = []
    skipped = 0
    threshold = _quality_threshold(synth)
    per_context = _effective_per_context(per_context, needed, len(groups))
    for index, group in enumerate(groups):
        goldens = synth.generate_conversational_goldens_from_contexts(
            contexts=[group.texts],
            source_files=[group.file_key],
            max_goldens_per_context=per_context,
            include_expected_outcome=True,
        )
        for golden in goldens:
            if not _meets_quality_threshold(golden, threshold):
                skipped += 1
                continue
            qa = _split_turns(
                model,
                scenario=getattr(golden, "scenario", "") or "",
                expected_outcome=getattr(golden, "expected_outcome", "") or "",
                context=group.texts,
                turns=turns,
                verify=lambda candidate, context=group.texts: _verify_turns(
                    model, context=context, qa=candidate
                ),
            )
            if qa is None:
                skipped += 1
                continue
            rows.append(
                _multi_row(
                    golden,
                    group,
                    qa,
                    model=model.get_model_name(),
                    profile_id=profile_id,
                    version_id=version_id,
                    profile_type=profile_type,
                    target_strategy=target_strategy,
                    capability=capability,
                )
            )
            if len(rows) >= needed:
                break
        on_progress(rows, len(groups), index)
        if len(rows) >= needed:
            break
    return rows, skipped


REFUSAL_SINGLE_PROMPT = """You write unanswerable test questions for a retrieval-augmented system.
Context excerpt:
{context}

Write exactly {count} plausible questions for this document that CANNOT be answered from the
context excerpt, because they ask for information the excerpt does not provide.
Do not say that the information is missing; write the questions as a user would ask them.

Reply with JSON only in this shape:
{{"questions": ["..."]}}"""

REFUSAL_MULTI_PROMPT = """You write a test conversation for a retrieval-augmented system.
Context excerpt:
{context}

Write exactly {turns} user turns. The earlier turns must ask about substantive policy
rules, conditions, limits, or procedures in the context (not title, page count, update
date, header, or version), and each needs a short factual answer from the context.
The final user turn must ask for information that is NOT provided by the context and must
therefore be refused.

Reply with JSON only in this shape:
{{"turns": [{{"question": "...", "answer": "..."}}]}}"""


def _context_excerpt(group: ContextGroup, limit: int = 6000) -> str:
    return "\n\n".join(group.texts)[:limit]


def _refusal_metadata(
    group: ContextGroup,
    *,
    model: str,
    profile_id: str,
    version_id: str,
    profile_type: str | None,
    target_strategy: str | None,
    capability: str | None,
) -> dict[str, Any]:
    return {
        "source": "synthetic",
        "model": model,
        "evolutions": ["unanswerable"],
        "question_type": "unanswerable",
        "expected_behavior": "refuse_or_abstain",
        "source_contexts": list(group.texts),
        "synthetic_profile_id": profile_id,
        "synthetic_version_id": version_id,
        **_strategy_metadata(
            profile_type=profile_type,
            target_strategy=target_strategy,
            capability=capability,
        ),
    }


def _parse_refusal_questions(reply: str, count: int) -> tuple[list[str] | None, str | None]:
    try:
        payload = json.loads(_json_block(reply))
    except json.JSONDecodeError as exc:
        return None, f"the reply is not JSON ({exc.msg})"
    if not isinstance(payload, dict):
        return None, "the reply is not a JSON object"
    raw = payload.get("questions")
    if not isinstance(raw, list):
        return None, "`questions` is not a list"
    questions = [str(item).strip() for item in raw if str(item or "").strip()]
    if len(questions) != count:
        return None, f"expected {count} questions, got {len(questions)}"
    return questions, None


def _parse_refusal_turns(reply: str, turns: int) -> tuple[list[dict[str, str]] | None, str | None]:
    try:
        payload = json.loads(_json_block(reply))
    except json.JSONDecodeError as exc:
        return None, f"the reply is not JSON ({exc.msg})"
    if not isinstance(payload, dict):
        return None, "the reply is not a JSON object"
    raw = payload.get("turns")
    if not isinstance(raw, list):
        return None, "`turns` is not a list"
    if len(raw) != turns:
        return None, f"expected {turns} turns, got {len(raw)}"
    parsed: list[dict[str, str]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            return None, "a turn is not an object"
        question = str(item.get("question") or "").strip()
        if not question:
            return None, "a turn has no question"
        answer = str(item.get("answer") or "").strip()
        if index < turns - 1 and not answer:
            return None, "an earlier answerable turn has no answer"
        parsed.append({"question": question, "answer": answer})
    return parsed, None


def synthesize_refusal_rows(
    model: LiteLlmModel,
    groups: list[ContextGroup],
    *,
    needed: int,
    kind: str,
    turns: int,
    profile_id: str,
    version_id: str,
    profile_type: str | None = None,
    target_strategy: str | None = None,
    capability: str | None = None,
) -> tuple[list[dict], int]:
    """Generate unanswerable rows for abstention-aware strategies.

    The rows carry ``expected_behavior=refuse_or_abstain``, no expected sources, and no
    gold answer. The evaluator therefore checks `behavior_match` and skips retrieval and
    reference-context metrics on them, while the normal answerable rows keep their full
    scoring. A failed model reply drops that group and increments `skipped`.
    """
    if needed <= 0:
        return [], 0
    rows: list[dict] = []
    skipped = 0
    for group in groups:
        remaining = needed - len(rows)
        if remaining <= 0:
            break
        context = _context_excerpt(group)
        if kind == "single_turn":
            count = min(2, remaining)
            prompt = REFUSAL_SINGLE_PROMPT.format(context=context, count=count)
            questions: list[str] | None = None
            reason = "no reply"
            for attempt in range(2):
                reply = model.generate(prompt)
                questions, reason = _parse_refusal_questions(reply, count)
                if questions is not None:
                    break
                if attempt == 0:
                    prompt = (
                        f"{prompt}\n\nYour previous reply was invalid: {reason}. "
                        "Reply with JSON only."
                    )
            if questions is None:
                skipped += 1
                continue
            metadata = _refusal_metadata(
                group,
                model=model.get_model_name(),
                profile_id=profile_id,
                version_id=version_id,
                profile_type=profile_type,
                target_strategy=target_strategy,
                capability=capability,
            )
            for question in questions:
                rows.append(
                    {
                        "question": question,
                        "ground_truth_answer": None,
                        "expected_sources": [],
                        "reference_contexts": [],
                        "turns": None,
                        "metadata": dict(metadata),
                    }
                )
        else:
            prompt = REFUSAL_MULTI_PROMPT.format(context=context, turns=turns)
            qa: list[dict[str, str]] | None = None
            reason = "no reply"
            for attempt in range(2):
                reply = model.generate(prompt)
                qa, reason = _parse_refusal_turns(reply, turns)
                if qa is not None and len(qa) > 1:
                    supported, detail = _verify_turns(
                        model, context=[context], qa=qa[:-1]
                    )
                    if not supported:
                        qa = None
                        reason = f"earlier answers are not supported by the context: {detail}"
                if qa is not None:
                    break
                if attempt == 0:
                    prompt = (
                        f"{prompt}\n\nYour previous reply was invalid: {reason}. "
                        "Reply with JSON only."
                    )
            if qa is None:
                skipped += 1
                continue
            metadata = _refusal_metadata(
                group,
                model=model.get_model_name(),
                profile_id=profile_id,
                version_id=version_id,
                profile_type=profile_type,
                target_strategy=target_strategy,
                capability=capability,
            )
            metadata["expected_turns"] = [
                *({"content": item["answer"]} for item in qa[:-1]),
                {"content": ""},
            ]
            rows.append(
                {
                    "question": qa[-1]["question"],
                    "ground_truth_answer": None,
                    "expected_sources": [],
                    "reference_contexts": [],
                    "turns": [{"role": "user", "content": item["question"]} for item in qa],
                    "metadata": metadata,
                }
            )
    return rows, skipped


__all__ = [
    "ContextGroup",
    "LiteLlmModel",
    "SynthesisError",
    "build_contexts",
    "build_synthesizer",
    "chunks_for_product",
    "synthesize_multi",
    "synthesize_refusal_rows",
    "synthesize_single",
]
