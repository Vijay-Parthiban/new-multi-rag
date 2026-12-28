from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import os
import threading
import time
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

if TYPE_CHECKING:
    from openai import AsyncOpenAI
    from rag_shared.config import Settings

logger = logging.getLogger(__name__)

# RAGAS's legacy metrics report usage from a background thread unless this is set. The
# collections API the rest of this module uses does not, so only the non-LLM pair would
# start outbound telemetry from the worker.
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "True")

EVAL_LABELS = frozenset({"correct", "partially_correct", "incorrect"})
SKIP_PRECISION_RECALL_CATEGORIES = frozenset({"out_of_corpus", "unanswerable"})

# Conversation-level aspects graded once per multi-turn row (RAGAS AspectCritic-style binary
# decisions, expressed as one structured judge call instead of three sequential calls).
CONVERSATION_METRICS = (
    "conversation_completeness",
    "conversation_relevancy",
    "knowledge_retention",
)
CONVERSATION_JUDGE_PROMPT = (
    "You audit a multi-turn RAG conversation. Return ONLY a JSON object with exactly these "
    "keys, each 0 or 1:\n"
    "- conversation_completeness: 1 if every user request is fully answered without the user "
    "having to repeat it, otherwise 0.\n"
    "- conversation_relevancy: 1 if each assistant reply addresses the user's request and "
    "stays on topic, otherwise 0.\n"
    "- knowledge_retention: 1 if the assistant preserves facts, constraints and context from "
    "earlier turns consistently, otherwise 0.\n"
    "Judge the whole conversation. Do not use outside knowledge. No prose or markdown outside "
    "the JSON object."
)
# Optional diagnostic metrics for a deliberate deep audit. They are claim-heavy judge calls
# and are therefore off by default; the normal run keeps the cheaper core metrics.
DEEP_GENERATION_METRICS = (
    "context_utilization",
    "noise_sensitivity_relevant",
    "noise_sensitivity_irrelevant",
)
# Compact fallback used only when the RAGAS claim-decomposition prompt makes a
# reasoning judge spend its whole output budget before emitting JSON.
FAITHFULNESS_FALLBACK_PROMPT = (
    "You grade whether an answer is faithful to retrieved contexts. "
    "Return ONLY a JSON object with keys supported_claims (integer), "
    "total_claims (integer), and faithfulness (number from 0 to 1). "
    "A claim is a factual statement in the answer. It is supported when the "
    "contexts state it or directly entail it. Ignore filler and meta statements."
)
FACTUAL_CORRECTNESS_FALLBACK_PROMPT = (
    "Compare a candidate answer with a reference answer. Return ONLY a JSON object with "
    "keys tp (integer), fp (integer), fn (integer), and factual_correctness (number from "
    "0 to 1). tp is the number of atomic factual claims in the answer supported by the "
    "reference; fp is the number of atomic factual claims in the answer not supported by "
    "the reference; fn is the number of atomic factual claims in the reference missing "
    "from the answer. factual_correctness is F1 = 2*tp/(2*tp+fp+fn), or 1.0 when both "
    "have no factual claims. Ignore filler, formatting and meta statements. No prose "
    "outside the JSON object."
)
CONTEXT_RECALL_FALLBACK_PROMPT = (
    "You grade how well retrieved contexts support a reference answer. Split the "
    "reference answer into atomic factual claims. A claim is supported when one or more "
    "retrieved contexts state it or directly entail it. Return ONLY a JSON object with "
    "keys supported_claims (integer), total_claims (integer), and context_recall "
    "(number from 0 to 1), where context_recall = supported_claims / total_claims, or "
    "1.0 when there are no factual claims. Ignore filler and meta statements. No prose "
    "outside the JSON object."
)

# One AsyncOpenAI client cannot be shared across event loops: httpx binds its pool to the
# loop that opened the connection. Rows each run on their own loop (`asyncio.run` from
# worker threads), so a module-global client made the second row wait on a closed loop and
# was the reason row concurrency had to be pinned to one. Keep one client per loop, and a
# fallback for callers that ask before any loop is running (tests, sync setup).
_ragas_openai_client: AsyncOpenAI | None = None
_ragas_loop_clients: WeakKeyDictionary[Any, Any] = WeakKeyDictionary()
_ragas_client_lock = threading.Lock()

# The output budget for one judge call. Every RAGAS metric answers in structured JSON, and
# the longest answer is a claim list or a statement list, one entry per sentence of the
# passages. Measured on the resume corpus: a five-passage row with a three-sentence answer
# needs about 5200 tokens for AnswerCorrectness, so 4096 truncated it and the metric
# failed. A failure reads as a missing score rather than a wrong one, which is why this
# looked like an intermittent judge problem instead of a budget problem.
# A reasoning judge spends part of this budget on thinking before it writes the JSON.
# 8192 was not enough for an 11-sentence answer: faithfulness returned truncated output,
# ragas retried it, and the retry alone added minutes to the row.
JUDGE_MAX_TOKENS = 35000


def _ragas_litellm_proxy_url(settings: "Settings") -> str:
    return (
        os.getenv("LITELLM_PROXY")
        or os.getenv("LITELLM_BASE_URL")
        or settings.litellm_base_url
    ).rstrip("/")


def _ragas_litellm_api_key(settings: "Settings") -> str:
    return (
        os.getenv("LITELLM_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or settings.openai_api_key
    )


def _ragas_openai_v1_base_url(settings: "Settings") -> str:
    base = _ragas_litellm_proxy_url(settings)
    if base.endswith("/v1"):
        return base
    return f"{base}/v1"


def _new_ragas_openai_client(settings: "Settings") -> "AsyncOpenAI":
    from openai import AsyncOpenAI

    return AsyncOpenAI(
        base_url=_ragas_openai_v1_base_url(settings),
        api_key=_ragas_litellm_api_key(settings),
        # The gateway stalls a request now and then: a run showed a 5.8-minute gap with
        # no answer. The SDK default waits 600 s and retries twice, so one stall holds a
        # row for half an hour. End the call at 180 s with one retry; the metric is
        # absent with its reason in the log and the row moves on.
        timeout=180.0,
        max_retries=1,
    )


def get_ragas_openai_client(settings: "Settings") -> "AsyncOpenAI":
    """The judge HTTP client for the current event loop.

    Each row's `asyncio.run` gets its own client, so two worker threads never share an
    httpx pool between two loops. A caller outside a running loop keeps one fallback
    singleton for compatibility.
    """
    global _ragas_openai_client
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is None:
        with _ragas_client_lock:
            if _ragas_openai_client is None:
                _ragas_openai_client = _new_ragas_openai_client(settings)
                logger.info(
                    "ragas_openai_client_ready base_url=%s",
                    _ragas_openai_v1_base_url(settings),
                )
            return _ragas_openai_client

    with _ragas_client_lock:
        client = _ragas_loop_clients.get(loop)
        if client is None:
            client = _new_ragas_openai_client(settings)
            _ragas_loop_clients[loop] = client
            logger.info(
                "ragas_openai_client_ready base_url=%s loop_scoped=true",
                _ragas_openai_v1_base_url(settings),
            )
        return client


async def close_ragas_openai_client() -> None:
    """Close and forget this event loop's judge client after a scoring phase."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    with _ragas_client_lock:
        client = _ragas_loop_clients.pop(loop, None)
    if client is None:
        return
    closer = getattr(client, "close", None)
    if closer is None:
        return
    try:
        result = closer()
        if inspect.isawaitable(result):
            await result
    except Exception as exc:  # noqa: BLE001 - cleanup must not hide a score
        logger.warning("ragas_openai_client_close_failed error=%s", exc)


def reset_ragas_openai_client() -> None:
    global _ragas_openai_client
    with _ragas_client_lock:
        _ragas_openai_client = None
        _ragas_loop_clients.clear()


def run_ragas_coro(coro):
    """Run one synchronous judge phase on its own loop and close its HTTP client."""
    async def runner():
        try:
            return await coro
        finally:
            await close_ragas_openai_client()

    return asyncio.run(runner())


def build_ragas_openai_client(settings: "Settings"):
    return get_ragas_openai_client(settings)


def build_ragas_llm(settings: "Settings", judge_model: str | None = None):
    """The judge LLM. A run may name its own model; otherwise the service default holds.

    `max_tokens` is set because every RAGAS metric answers in structured JSON: a claim
    list, a statement list, a verdict per item. A provider that defaults to a small output
    budget truncates that JSON, and RAGAS then reports the metric as failed rather than
    as a wrong score. That is why a run could store faithfulness for one row and none for
    the next row of the same dataset. 4096 leaves room for the longest list a row produces.
    """
    from ragas.llms import llm_factory

    return llm_factory(
        judge_model or settings.ragas_judge_model,
        client=build_ragas_openai_client(settings),
        max_tokens=JUDGE_MAX_TOKENS,
    )


def build_ragas_embeddings(settings: "Settings"):
    from ragas.embeddings import embedding_factory

    return embedding_factory(
        "openai",
        model=settings.ragas_embedding_model,
        client=build_ragas_openai_client(settings),
        interface="modern",
    )


def _score_value(result: object, *, metric_name: str) -> float | None:
    if result is None:
        return None
    if isinstance(result, BaseException):
        logger.warning("RAGAS %s failed: %s", metric_name, result)
        return None
    value = getattr(result, "value", result)
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    return numeric


# A judge call that raised is not the same as a metric that does not apply: the first is a
# failed measurement, the second is a row without the input. The block carries the first as
# `__failed__`, and the runner turns it into a skip reason (`judge_timeout`, `judge_error`)
# so the aggregate can count judge health instead of silently shrinking the metric set.
FAILURES_KEY = "__failed__"


def _failure_reason(result: object) -> str:
    if isinstance(result, (TimeoutError, asyncio.TimeoutError)):
        return "judge_timeout"
    if "timeout" in type(result).__name__.lower():
        return "judge_timeout"
    return "judge_error"


def _merge_failures(
    output: dict,
    jobs: list[tuple[str, Any]],
    results: list[Any],
    *,
    ignore: set[str] | frozenset[str] = frozenset(),
) -> None:
    failed = {
        name: _failure_reason(result)
        for (name, _), result in zip(jobs, results)
        if isinstance(result, BaseException) and name not in ignore
    }
    if failed:
        output[FAILURES_KEY] = failed


def retrieval_judge_skip_reason(
    *, label: str | None, category: str | None
) -> str | None:
    if label == "incorrect":
        return "incorrect_label"
    if category in SKIP_PRECISION_RECALL_CATEGORIES:
        return "unanswerable_category"
    return None


def _should_skip_precision_recall(*, label: str | None, category: str | None) -> bool:
    return retrieval_judge_skip_reason(label=label, category=category) is not None


def _normalize_contexts(contexts: list[str]) -> list[str]:
    return [str(c).strip() for c in contexts if c and str(c).strip()]


def _average_precision(verdicts: list[int]) -> float:
    """The AP formula ragas uses for context precision, over the per-context verdicts."""
    found = sum(verdicts) or 1e-10
    total = sum(
        (sum(verdicts[: i + 1]) / (i + 1)) * verdicts[i] for i in range(len(verdicts))
    )
    return total / found


async def _context_precision_score(
    llm: Any, *, question: str, reference: str, contexts: list[str]
) -> float:
    """Context precision with the per-context verdicts asked at once.

    ragas `ContextPrecision.ascore` awaits one judge call per context in a loop, so a
    five-context row waits five calls deep before the next metric starts. The verdicts do
    not depend on each other: ask them together and combine with ragas's own formula.
    """
    from ragas.metrics.collections import ContextPrecision

    async def verdict(context: str) -> int:
        result = await ContextPrecision(llm=llm).ascore(
            user_input=question, reference=reference, retrieved_contexts=[context]
        )
        value = getattr(result, "value", result)
        return 1 if value else 0

    verdicts = await asyncio.gather(*(verdict(context) for context in contexts))
    return _average_precision([int(v) for v in verdicts])


async def _timed_judge(name: str, task: Any) -> Any:
    """Await one judge call and log its wall time, so a slow metric is visible by name."""
    started = time.monotonic()
    try:
        return await task
    finally:
        logger.info("judge metric=%s elapsed=%.1fs", name, time.monotonic() - started)


async def calculate_retrieval_ragas_async(
    settings: "Settings",
    *,
    question: str,
    contexts: list[str],
    reference: str,
    label: str | None = None,
    category: str | None = None,
    include_context_recall: bool = True,
    judge_model: str | None = None,
) -> dict[str, float | None]:
    """RAGAS context metrics: precision, recall, and entity recall.

    NoiseSensitivity is not here. It awaits 2 + 2 x len(contexts) + 1 judge calls one at a
    time: 13 calls for a five-context row, about 13 minutes on a reasoning judge. The row's
    other twelve calls run together and finish in minutes, so that one metric set the pace
    for the whole run.
    """
    from ragas.metrics.collections import (
        ContextEntityRecall,
        ContextRecall,
    )

    if not settings.ragas_enabled:
        return {}

    if _should_skip_precision_recall(label=label, category=category):
        return {}

    contexts = _normalize_contexts(contexts)
    reference = reference.strip()
    if not contexts or not reference:
        logger.warning("Skipping retrieval RAGAS — missing contexts or reference")
        return {}

    # The run's judge. Without it these three metrics used the service default while
    # generation and the triad used the model the run names, so one row was graded by
    # two models.
    llm = build_ragas_llm(settings, judge_model)

    # ragas>=0.4 collections metrics use ascore(**fields), not single_turn_ascore(sample)
    jobs: list[tuple[str, Any]] = [
        (
            "context_precision",
            _context_precision_score(
                llm, question=question, reference=reference, contexts=contexts
            ),
        ),
    ]
    if settings.ragas_context_entity_recall_enabled:
        jobs.append(
            (
                "context_entity_recall",
                ContextEntityRecall(llm=llm).ascore(
                    reference=reference,
                    retrieved_contexts=contexts,
                ),
            )
        )
    if include_context_recall:
        async def _context_recall_job():
            try:
                return await ContextRecall(llm=llm).ascore(
                    user_input=question,
                    reference=reference,
                    retrieved_contexts=contexts,
                )
            except Exception as exc:  # noqa: BLE001 - compact fallback recovers judge failures
                logger.warning(
                    "ContextRecall judge failed (%s); using compact fallback", exc
                )
                return await _context_recall_fallback(
                    settings,
                    question=question,
                    reference=reference,
                    contexts=contexts,
                    judge_model=judge_model,
                )

        jobs.append(("context_recall", _context_recall_job()))
    # One failing judge call must not lose the others: every task runs, and a failed one is
    # simply absent from the block.
    results = await asyncio.gather(
        *(_timed_judge(name, task) for name, task in jobs), return_exceptions=True
    )
    scores: dict[str, float | None] = {}
    for (name, _), result in zip(jobs, results):
        value = _score_value(result, metric_name=name)
        if value is not None:
            scores[name] = value
    _merge_failures(scores, jobs, results)
    return scores


async def calculate_generation_ragas_async(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
    ground_truth: str | None = None,
    judge_model: str | None = None,
    include_answer_relevancy: bool = True,
) -> dict[str, float | None]:
    """RAGAS generation metrics: faithfulness, and accuracy vs expected response.

    `include_answer_relevancy=False` skips AnswerRelevancy. The triad already scores it from
    the same question and answer, and scoring it twice is one extra judge call plus one extra
    embedding call per row for a value the caller overwrites.
    """
    from ragas.metrics.collections import Faithfulness

    if not settings.ragas_enabled:
        return {}

    if not answer or not answer.strip():
        logger.warning("Skipping generation metrics — answer is empty")
        return {}

    contexts = _normalize_contexts(contexts)
    reference = (ground_truth or "").strip()
    if not contexts and not reference and not include_answer_relevancy:
        return {}

    llm = build_ragas_llm(settings, judge_model)

    # Faithfulness needs contexts; reference metrics do not. A row that retrieved no
    # passage can still be scored for answer correctness, similarity and string overlap
    # against its gold answer, so only faithfulness is dropped when contexts are empty.
    jobs: list[tuple[str, Any]] = []
    if contexts:
        faithfulness_scorer = Faithfulness(llm=llm)

        async def _faithfulness_job():
            try:
                return await faithfulness_scorer.ascore(
                    user_input=question,
                    response=answer,
                    retrieved_contexts=contexts,
                )
            except Exception as exc:  # noqa: BLE001 - compact fallback recovers judge failures
                logger.warning(
                    "Faithfulness judge failed (%s); using compact fallback", exc
                )
                return await _faithfulness_fallback(
                    settings,
                    question=question,
                    answer=answer,
                    contexts=contexts,
                    judge_model=judge_model,
                )

        jobs.append(("faithfulness", _faithfulness_job()))

    deep = getattr(settings, "ragas_deep_judge_enabled", False) is True
    if deep and contexts:
        from ragas.metrics.collections import ContextUtilization

        jobs.append(
            (
                "context_utilization",
                ContextUtilization(llm=llm).ascore(
                    user_input=question,
                    response=answer,
                    retrieved_contexts=contexts,
                ),
            )
        )
        if reference:
            from ragas.metrics.collections import NoiseSensitivity

            for mode, metric_name in (
                ("relevant", "noise_sensitivity_relevant"),
                ("irrelevant", "noise_sensitivity_irrelevant"),
            ):
                jobs.append(
                    (
                        metric_name,
                        NoiseSensitivity(llm=llm, mode=mode).ascore(
                            user_input=question,
                            response=answer,
                            reference=reference,
                            retrieved_contexts=contexts,
                        ),
                    )
                )

    # The embedding model serves answer relevancy, answer correctness and semantic
    # similarity. Its failure must not lose the judge-only metrics, so it is optional.
    embeddings = None
    embedding_error: Exception | None = None
    if include_answer_relevancy or reference:
        try:
            embeddings = build_ragas_embeddings(settings)
        except Exception as exc:  # noqa: BLE001 — optional metrics, not the run
            embedding_error = exc
            logger.warning("RAGAS embeddings unavailable: %s", exc)

    setup_failures: dict[str, str] = {}
    if include_answer_relevancy:
        if embeddings is not None:
            from ragas.metrics.collections import AnswerRelevancy

            relevancy_scorer = AnswerRelevancy(llm=llm, embeddings=embeddings)
            # AnswerRelevancy.ascore only accepts user_input + response in ragas 0.4
            jobs.append(
                (
                    "answer_relevancy",
                    relevancy_scorer.ascore(user_input=question, response=answer),
                )
            )
        elif embedding_error is not None:
            setup_failures["answer_relevancy"] = _failure_reason(embedding_error)

    if reference:
        from ragas.metrics.collections import (
            AnswerCorrectness,
            BleuScore,
            CHRFScore,
            FactualCorrectness,
            RougeScore,
            SemanticSimilarity,
        )

        if embeddings is not None:
            jobs.append(
                (
                    "answer_correctness",
                    AnswerCorrectness(llm=llm, embeddings=embeddings).ascore(
                        user_input=question,
                        response=answer,
                        reference=reference,
                    ),
                )
            )
            jobs.append(
                (
                    "semantic_similarity",
                    SemanticSimilarity(embeddings=embeddings).ascore(
                        reference=reference,
                        response=answer,
                    ),
                )
            )
        elif embedding_error is not None:
            reason = _failure_reason(embedding_error)
            setup_failures.update(
                {"answer_correctness": reason, "semantic_similarity": reason}
            )

        async def _factual_correctness_job():
            try:
                return await FactualCorrectness(llm=llm).ascore(
                    response=answer, reference=reference
                )
            except Exception as exc:  # noqa: BLE001 - compact fallback recovers judge failures
                logger.warning(
                    "FactualCorrectness judge failed (%s); using compact fallback", exc
                )
                return await _factual_correctness_fallback(
                    settings,
                    answer=answer,
                    reference=reference,
                    judge_model=judge_model,
                )

        jobs.extend(
            [
                ("factual_correctness", _factual_correctness_job()),
                ("bleu", BleuScore().ascore(reference=reference, response=answer)),
                (
                    "rouge",
                    RougeScore(rouge_type="rougeL", mode="fmeasure").ascore(
                        reference=reference,
                        response=answer,
                    ),
                ),
                ("chrf", CHRFScore().ascore(reference=reference, response=answer)),
            ]
        )

    if not jobs:
        return {FAILURES_KEY: setup_failures} if setup_failures else {}

    results = await asyncio.gather(
        *(_timed_judge(name, task) for name, task in jobs), return_exceptions=True
    )

    output: dict[str, float | None] = {}
    failed_results = {
        name: result
        for (name, _), result in zip(jobs, results)
        if isinstance(result, BaseException)
    }
    for (name, _), result in zip(jobs, results):
        value = _score_value(result, metric_name=name)
        if value is None:
            continue
        if name == "answer_correctness":
            # Older readers (and the page's allowlist) use `accuracy`.
            output["accuracy"] = value
        output[name] = value
    resolved: set[str] = set()
    ac_error = failed_results.get("answer_correctness")
    if (
        ac_error is not None
        and isinstance(output.get("factual_correctness"), (int, float))
        and isinstance(output.get("semantic_similarity"), (int, float))
    ):
        combined = 0.75 * float(output["factual_correctness"]) + 0.25 * float(
            output["semantic_similarity"]
        )
        output["answer_correctness"] = combined
        output["accuracy"] = combined
        resolved.add("answer_correctness")
        logger.warning(
            "AnswerCorrectness judge failed (%s); using factual/semantic fallback",
            ac_error,
        )
    _merge_failures(output, jobs, results, ignore=resolved)
    if setup_failures:
        output.setdefault(FAILURES_KEY, {}).update(setup_failures)
    return output


# The RAG triad. Each metric reads a different pair of the three inputs a turn
# produces, and that is what makes the three scores name a stage.
TRIAD_METRICS = ("context_relevance", "response_groundedness", "answer_relevancy")


async def calculate_triad_async(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
    judge_model: str | None = None,
) -> dict[str, float | None]:
    """The RAG triad: context relevance, response groundedness, answer relevancy.

    Each metric reads a different pair of the three inputs, so the scores locate the
    stage that failed:

        context_relevance      question + contexts   reads the retrieval result alone
        response_groundedness  answer   + contexts   reads the answer against its evidence
        answer_relevancy       question + answer     reads the answer against the question

    High context relevance with low groundedness means the right passages arrived and
    the model invented anyway. Both high with low answer relevancy means the answer is
    supported but does not address what was asked.

    None of the three needs a reference answer, so every row scores, including the
    unanswerable rows that ground truth cannot cover.

    RAGAS's own context_precision and context_recall need a reference and so do not
    run on those rows. The triad is the part that works on all of them, and the
    retrieval_metrics block carries the reference-based numbers beside it.
    """
    from ragas.metrics.collections import (
        AnswerRelevancy,
        ContextRelevance,
        ResponseGroundedness,
    )

    if not settings.ragas_enabled:
        return {}

    contexts = _normalize_contexts(contexts)
    answer_text = (answer or "").strip()
    if not answer_text:
        logger.warning("Skipping the triad — answer is empty")
        return {}

    # Answer relevancy reads only question + answer; context relevance and groundedness
    # need passages. A contextless row therefore still gets its answer-relevancy score
    # while the two context metrics are recorded as skipped by the runner.
    embeddings = None
    embedding_error: Exception | None = None
    try:
        embeddings = build_ragas_embeddings(settings)
    except Exception as exc:  # noqa: BLE001 — answer relevancy is optional on this path
        embedding_error = exc
        logger.warning("RAGAS embeddings unavailable for triad: %s", exc)

    needs_llm = bool(contexts) or embeddings is not None
    if not needs_llm:
        return (
            {FAILURES_KEY: {"answer_relevancy": _failure_reason(embedding_error)}}
            if embedding_error is not None
            else {}
        )

    llm = build_ragas_llm(settings, judge_model)

    # Each call is independent: one judge failure must not erase the other two, because
    # two scores with a gap are still a diagnosis and three blanks are not.
    calls: dict[str, Any] = {}
    if contexts:
        calls["context_relevance"] = ContextRelevance(llm=llm).ascore(
            user_input=question,
            retrieved_contexts=contexts,
        )
        calls["response_groundedness"] = ResponseGroundedness(llm=llm).ascore(
            response=answer_text,
            retrieved_contexts=contexts,
        )
    if embeddings is not None:
        calls["answer_relevancy"] = AnswerRelevancy(llm=llm, embeddings=embeddings).ascore(
            user_input=question,
            response=answer_text,
        )

    names = list(calls)
    results = await asyncio.gather(
        *(_timed_judge(name, task) for name, task in calls.items()),
        return_exceptions=True,
    )

    output: dict[str, float | None] = {}
    for name, result in zip(names, results, strict=True):
        value = _score_value(result, metric_name=name)
        if value is not None:
            output[name] = value
    _merge_failures(output, list(calls.items()), results)
    if embedding_error is not None and "answer_relevancy" not in calls:
        output.setdefault(FAILURES_KEY, {})["answer_relevancy"] = _failure_reason(
            embedding_error
        )
    return output


def compute_triad_metrics(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
    judge_model: str | None = None,
) -> dict[str, float | None]:
    return run_ragas_coro(
        calculate_triad_async(
            settings,
            question=question,
            answer=answer,
            contexts=contexts,
            judge_model=judge_model,
        )
    )


async def calculate_nonllm_context_async(
    *,
    question: str,
    contexts: list[str],
    reference_contexts: list[str],
) -> dict[str, float]:
    """Context recall and precision from text overlap: no judge, no RAGAS legacy import.

    RAGAS 0.4's non-LLM context classes are still on the deprecated legacy API. Their
    formula is a pure function over rapidfuzz Levenshtein normalized similarity, so keep the
    matching semantics local and remove the future-version dependency.
    """
    if not contexts or not reference_contexts:
        return {}
    try:
        from rapidfuzz import distance

        def similarity(left: str, right: str) -> float:
            return 1.0 - distance.Levenshtein.normalized_distance(left, right)

        # RAGAS NonLLMContextRecall: a reference passage is covered when its best match
        # with a retrieved passage is strictly above the 0.5 threshold.
        recall_verdicts = [
            1
            if max((similarity(context, reference) for context in contexts), default=0.0)
            > 0.5
            else 0
            for reference in reference_contexts
        ]
        recall = sum(recall_verdicts) / len(recall_verdicts)

        # RAGAS NonLLMContextPrecisionWithReference: a retrieved passage is relevant when
        # its best match with a reference passage is at or above the 0.5 threshold; combine
        # ordered verdicts with average precision.
        precision_verdicts = [
            1
            if max((similarity(context, reference) for reference in reference_contexts), default=0.0)
            >= 0.5
            else 0
            for context in contexts
        ]
        precision = _average_precision(precision_verdicts)
        return {
            "nonllm_context_recall": recall,
            "nonllm_context_precision": precision,
        }
    except Exception:
        # The metric is absent, not zero: the aggregate averages only the rows that scored.
        logger.warning("Non-LLM context metrics failed", exc_info=True)
        return {
            FAILURES_KEY: {
                "nonllm_context_recall": "nonllm_error",
                "nonllm_context_precision": "nonllm_error",
            }
        }


def _parse_json_object(text: str) -> dict[str, Any]:
    """Parse a judge JSON response, tolerating a markdown code fence around it."""
    stripped = (text or "").strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start < 0 or end < start:
        raise ValueError("judge returned no JSON object")
    payload = json.loads(stripped[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("judge JSON is not an object")
    return payload


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


async def _compact_judge_score(
    settings: "Settings",
    *,
    metric_name: str,
    system_prompt: str,
    payload: dict[str, Any],
    extract: Any,
    judge_model: str | None = None,
    attempts: int = 3,
) -> float:
    """Ask one compact JSON judge call, retrying transient empty or malformed responses."""
    model = judge_model or settings.ragas_judge_model
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        # Use a fresh client for each fallback attempt. The row's shared judge client is
        # also serving the other RAGAS metrics; when the primary Faithfulness or
        # ContextRecall call fails, a clean connection gives the compact retry a reliable
        # chance instead of inheriting whatever stalled the failed call.
        client = _new_ragas_openai_client(settings)
        try:
            response = await client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": json.dumps(payload, ensure_ascii=False),
                    },
                ],
                max_tokens=JUDGE_MAX_TOKENS,
                temperature=0.0,
                extra_body={"reasoning_effort": "low"},
            )
            content = response.choices[0].message.content or ""
            if not content.strip():
                raise ValueError(f"{metric_name} compact fallback returned empty content")
            numeric = _finite_number(extract(_parse_json_object(content)))
            if numeric is None:
                raise ValueError(
                    f"{metric_name} compact fallback returned no numeric score"
                )
            return max(0.0, min(1.0, numeric))
        except Exception as exc:  # noqa: BLE001 - retry a transient judge/parse failure
            last_error = exc
            logger.warning(
                "%s compact fallback attempt %d/%d failed: %s",
                metric_name,
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                await asyncio.sleep(min(5.0, float(attempt) * 2.0))
        finally:
            try:
                await client.close()
            except Exception:  # noqa: BLE001 - closing a failed client must not mask the score
                pass
    assert last_error is not None
    raise last_error


async def _factual_correctness_fallback(
    settings: "Settings",
    *,
    answer: str,
    reference: str,
    judge_model: str | None = None,
) -> float:
    """Score factual correctness with a compact judge call after a failed RAGAS call."""
    def extract(parsed: dict[str, Any]) -> float | None:
        value = _finite_number(parsed.get("factual_correctness"))
        if value is not None:
            return value
        tp = _finite_number(parsed.get("tp"))
        fp = _finite_number(parsed.get("fp"))
        fn = _finite_number(parsed.get("fn"))
        if tp is None or fp is None or fn is None:
            return None
        denominator = 2.0 * tp + fp + fn
        return 1.0 if denominator == 0 else (2.0 * tp) / denominator

    return await _compact_judge_score(
        settings,
        metric_name="factual_correctness",
        system_prompt=FACTUAL_CORRECTNESS_FALLBACK_PROMPT,
        payload={"answer": answer, "reference": reference},
        extract=extract,
        judge_model=judge_model,
    )


async def _faithfulness_fallback(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
    judge_model: str | None = None,
) -> float:
    """Score faithfulness with a compact judge call after a failed RAGAS call."""
    def extract(parsed: dict[str, Any]) -> float | None:
        value = _finite_number(parsed.get("faithfulness"))
        if value is not None:
            return value
        supported = _finite_number(parsed.get("supported_claims"))
        total = _finite_number(parsed.get("total_claims"))
        if supported is None or total is None or total <= 0:
            return None
        return supported / total

    return await _compact_judge_score(
        settings,
        metric_name="faithfulness",
        system_prompt=FAITHFULNESS_FALLBACK_PROMPT,
        payload={"question": question, "contexts": contexts, "answer": answer},
        extract=extract,
        judge_model=judge_model,
    )


async def _context_recall_fallback(
    settings: "Settings",
    *,
    question: str,
    reference: str,
    contexts: list[str],
    judge_model: str | None = None,
) -> float:
    """Score context recall with a compact judge call after a failed RAGAS call."""
    def extract(parsed: dict[str, Any]) -> float | None:
        value = _finite_number(parsed.get("context_recall"))
        if value is not None:
            return value
        supported = _finite_number(parsed.get("supported_claims"))
        total = _finite_number(parsed.get("total_claims"))
        if supported is None or total is None or total <= 0:
            return None
        return supported / total

    return await _compact_judge_score(
        settings,
        metric_name="context_recall",
        system_prompt=CONTEXT_RECALL_FALLBACK_PROMPT,
        payload={
            "question": question,
            "reference": reference,
            "contexts": contexts,
        },
        extract=extract,
        judge_model=judge_model,
    )


async def calculate_conversation_metrics_async(
    settings: "Settings",
    *,
    turns: list[dict[str, str]] | None,
    judge_model: str | None = None,
) -> dict[str, float | None]:
    """Grade conversation-level behaviour on the generated transcript.

    One structured judge call returns the three binary aspects; this measures what the
    single-turn final-answer metrics cannot see in a multi-turn conversation.
    """
    if not getattr(settings, "ragas_enabled", False) or not turns:
        return {}
    transcript = "\n".join(
        f"{str(turn.get('role') or 'user')}: {str(turn.get('content') or '')}"
        for turn in turns
    )
    model = judge_model or settings.ragas_judge_model
    try:
        client = build_ragas_openai_client(settings)
        response = await _timed_judge(
            "conversation_aspects",
            client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": CONVERSATION_JUDGE_PROMPT},
                    {"role": "user", "content": json.dumps({"turns": transcript}, ensure_ascii=False)},
                ],
                temperature=0.0,
                max_tokens=JUDGE_MAX_TOKENS,
            ),
        )
        content = response.choices[0].message.content or ""
        parsed = _parse_json_object(content)
        scores: dict[str, float | None] = {}
        failures: dict[str, str] = {}
        for name in CONVERSATION_METRICS:
            value = parsed.get(name)
            if isinstance(value, bool):
                value = int(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= float(value) <= 1:
                scores[name] = float(value)
            else:
                failures[name] = "judge_error"
        if failures:
            scores[FAILURES_KEY] = failures  # type: ignore[assignment]
        return scores
    except Exception as exc:  # noqa: BLE001 - a judge failure is a missing score, not a failed row
        logger.warning("Conversation judge failed: %s", exc)
        return {
            FAILURES_KEY: {name: _failure_reason(exc) for name in CONVERSATION_METRICS},
        }


def compute_conversation_metrics(
    settings: "Settings",
    *,
    turns: list[dict[str, str]] | None,
    judge_model: str | None = None,
) -> dict[str, float | None]:
    return run_ragas_coro(
        calculate_conversation_metrics_async(
            settings,
            turns=turns,
            judge_model=judge_model,
        )
    )


async def calculate_row_metrics_async(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
    reference: str,
    reference_contexts: list[str] | None = None,
    label: str | None = None,
    category: str | None = None,
    ground_truth: str | None = None,
    judge_model: str | None = None,
    conversation_turns: list[dict[str, str]] | None = None,
) -> tuple[
    dict[str, float | None], dict[str, float | None], dict[str, float | None], dict[str, str]
]:
    """Every call a row needs, in one event loop.

    The four groups are independent. Run together, a row waits on its slowest judge call
    instead of on the sum of three waves and the non-LLM pair.
    """
    results = await asyncio.gather(
        calculate_retrieval_ragas_async(
            settings,
            question=question,
            contexts=contexts,
            reference=reference,
            label=label,
            category=category,
            judge_model=judge_model,
        ),
        calculate_generation_ragas_async(
            settings,
            question=question,
            answer=answer,
            contexts=contexts,
            ground_truth=ground_truth,
            judge_model=judge_model,
            include_answer_relevancy=False,
        ),
        calculate_triad_async(
            settings,
            question=question,
            answer=answer,
            contexts=contexts,
            judge_model=judge_model,
        ),
        calculate_nonllm_context_async(
            question=question,
            contexts=contexts,
            reference_contexts=reference_contexts or [],
        ),
        calculate_conversation_metrics_async(
            settings,
            turns=conversation_turns,
            judge_model=judge_model,
        ),
        return_exceptions=True,
    )
    # A setup failure in one group (model factory, transport) must not fail the row and
    # erase the other groups. Record it against the metrics that group owns, the same way
    # a per-call judge failure is recorded.
    group_specs = (
        ("retrieval", ("context_precision", "context_recall", "context_entity_recall")),
        (
            "generation",
            (
                "faithfulness",
                "answer_correctness",
                "semantic_similarity",
                "factual_correctness",
                "bleu",
                "rouge",
                "chrf",
                *DEEP_GENERATION_METRICS,
            ),
        ),
        ("triad", ("context_relevance", "response_groundedness", "answer_relevancy")),
        ("nonllm", ("nonllm_context_recall", "nonllm_context_precision")),
        ("conversation", CONVERSATION_METRICS),
    )
    failures: dict[str, str] = {}
    groups: list[dict[str, float | None]] = []
    for (group_name, keys), result in zip(group_specs, results, strict=True):
        if isinstance(result, BaseException):
            reason = _failure_reason(result)
            logger.warning("RAGAS %s group failed: %s", group_name, result)
            failures.update({key: reason for key in keys})
            groups.append({})
            continue
        failures.update(result.pop(FAILURES_KEY, None) or {})
        groups.append(result)
    retrieval, generation, triad, nonllm, conversation = groups
    generation = {**generation, **conversation}
    # The non-LLM pair lands in the retrieval block: it scores the same two objects from
    # the dataset side, with no judge in the loop. A judge call that raised is pulled out
    # of every group and returned separately, so the caller can record it as a failed
    # measurement instead of letting the metric simply vanish.
    retrieval = {**retrieval, **nonllm}
    return retrieval, generation, triad, failures


def compute_row_metrics(settings: "Settings", **kwargs: Any) -> tuple[
    dict[str, float | None], dict[str, float | None], dict[str, float | None], dict[str, str]
]:
    return run_ragas_coro(calculate_row_metrics_async(settings, **kwargs))


async def calculate_eval_metrics_async(
    settings: "Settings",
    *,
    question: str,
    contexts: list[str],
    answer: str,
    ground_truth: str | None = None,
    label: str | None = None,
    category: str | None = None,
    include_context_recall: bool = True,
) -> dict[str, float | None]:
    """Combined RAGAS metrics for backward-compatible golden eval helpers."""
    reference = (ground_truth or "").strip() or answer.strip()
    retrieval_scores, generation_scores = await asyncio.gather(
        calculate_retrieval_ragas_async(
            settings,
            question=question,
            contexts=contexts,
            reference=reference,
            label=label,
            category=category,
            include_context_recall=include_context_recall,
        ),
        calculate_generation_ragas_async(
            settings,
            question=question,
            answer=answer,
            contexts=contexts,
            ground_truth=ground_truth,
        ),
    )
    retrieval_scores.pop(FAILURES_KEY, None)
    generation_scores.pop(FAILURES_KEY, None)
    if _should_skip_precision_recall(label=label, category=category):
        return generation_scores
    return {**retrieval_scores, **generation_scores}


def compute_retrieval_ragas_metrics(
    settings: "Settings",
    *,
    question: str,
    contexts: list[str],
    reference: str,
    label: str | None = None,
    category: str | None = None,
    include_context_recall: bool = True,
    judge_model: str | None = None,
) -> dict[str, float | None]:
    return run_ragas_coro(
        calculate_retrieval_ragas_async(
            settings,
            question=question,
            contexts=contexts,
            reference=reference,
            label=label,
            category=category,
            include_context_recall=include_context_recall,
            judge_model=judge_model,
        )
    )


def compute_generation_ragas_metrics(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
    ground_truth: str | None = None,
    judge_model: str | None = None,
    include_answer_relevancy: bool = True,
) -> dict[str, float | None]:
    return run_ragas_coro(
        calculate_generation_ragas_async(
            settings,
            question=question,
            answer=answer,
            contexts=contexts,
            ground_truth=ground_truth,
            judge_model=judge_model,
            include_answer_relevancy=include_answer_relevancy,
        )
    )


async def calculate_faithfulness_ragas_async(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
) -> dict[str, float | None]:
    """RAGAS faithfulness metric only."""
    from ragas.metrics.collections import Faithfulness

    if not settings.ragas_enabled:
        return {}

    if not answer or not answer.strip():
        logger.warning("Skipping faithfulness — answer is empty")
        return {}

    contexts = _normalize_contexts(contexts)
    if not contexts:
        logger.warning("Skipping faithfulness — no contexts")
        return {}

    llm = build_ragas_llm(settings)
    faithfulness_scorer = Faithfulness(llm=llm)
    result = await faithfulness_scorer.ascore(
        user_input=question,
        response=answer,
        retrieved_contexts=contexts,
    )
    f_val = _score_value(result, metric_name="faithfulness")
    if f_val is not None:
        return {"faithfulness": f_val}
    return {}


def compute_faithfulness_metrics(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
) -> dict[str, float | None]:
    return run_ragas_coro(
        calculate_faithfulness_ragas_async(
            settings,
            question=question,
            answer=answer,
            contexts=contexts,
        )
    )


def compute_generation_metrics(
    settings: "Settings",
    *,
    question: str,
    answer: str,
    contexts: list[str],
    ground_truth: str | None = None,
    label: str | None = None,
    category: str | None = None,
    include_context_recall: bool = True,
) -> dict[str, float | None]:
    """Sync wrapper used by eval worker and golden-item runner."""
    return run_ragas_coro(
        calculate_eval_metrics_async(
            settings,
            question=question,
            answer=answer,
            contexts=contexts,
            ground_truth=ground_truth,
            label=label,
            category=category,
            include_context_recall=include_context_recall,
        )
    )
