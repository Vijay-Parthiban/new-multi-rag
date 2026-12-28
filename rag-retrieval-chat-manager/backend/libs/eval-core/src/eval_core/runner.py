from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from rag_core import PipelineConfig, RAGPipeline, SessionMemory, SessionTurn
from rag_shared.chunk_utils import is_image_chunk, passage_text_for_chunk
from rag_shared.config import Settings
from rag_shared.types import RerankedChunk, RetrievedChunk

from eval_core.custom_metrics import compute_custom_metrics
from eval_core.ragas_client import (
    CONVERSATION_METRICS,
    DEEP_GENERATION_METRICS,
    TRIAD_METRICS,
    compute_row_metrics,
    retrieval_judge_skip_reason,
)
from eval_core.rerank_metrics import compute_rerank_metrics
from eval_core.retrieval_metrics import compute_retrieval_metrics
from eval_core.source_match import ExpectedSource, parse_expected_sources
from eval_core.strategy_metrics import (
    extension_metric_names,
    strategy_extension_metrics,
)

logger = logging.getLogger(__name__)

# The context metrics that need a judge, and the two that compare text directly.
LLM_CONTEXT_METRICS = ("context_precision", "context_recall", "context_entity_recall")
NONLLM_CONTEXT_METRICS = ("nonllm_context_recall", "nonllm_context_precision")
# Generation metrics that read retrieved passages. Reference-only metrics do not belong
# here: a row with no passages can still score answer relevance and correctness.
CONTEXT_GENERATION_METRICS = (
    "faithfulness",
    "context_relevance",
    "response_groundedness",
)
REASONING_STRATEGIES = frozenset({"self_rag", "corrective"})
STRATEGY_METRIC_NAMES = (
    "abstention_rate",
    "grader_keep_rate",
    "grader_reject_rate",
    "grounding_rate",
    "revision_rate",
)


def _strategy_metrics(
    *,
    strategy: str | None,
    route: str,
    pre_grade_count: int,
    final_count: int,
    grader_scored: bool | None,
    grounding_verdict: bool | None,
    revised: bool,
) -> tuple[dict[str, float], dict[str, str]]:
    """Metrics that describe a reasoning pattern rather than plain retrieval.

    ``pre_grade_count`` comes from the chunks after rerank and before grading;
    ``final_count`` is the number of chunks that reached the generator. For
    self_rag/corrective the difference is what the relevance grader rejected.
    """
    scores: dict[str, float] = {
        "abstention_rate": 1.0 if route == "abstained" else 0.0,
    }
    skipped: dict[str, str] = {}
    if strategy not in REASONING_STRATEGIES:
        for name in (
            "grader_keep_rate",
            "grader_reject_rate",
            "grounding_rate",
            "revision_rate",
        ):
            skipped[name] = "not_reasoning_strategy"
        return scores, skipped

    if pre_grade_count <= 0:
        skipped["grader_keep_rate"] = "no_contexts"
        skipped["grader_reject_rate"] = "no_contexts"
    elif grader_scored is False:
        skipped["grader_keep_rate"] = "grader_fail_open"
        skipped["grader_reject_rate"] = "grader_fail_open"
    elif grader_scored is None:
        skipped["grader_keep_rate"] = "grader_unavailable"
        skipped["grader_reject_rate"] = "grader_unavailable"
    else:
        keep = final_count / pre_grade_count
        scores["grader_keep_rate"] = keep
        scores["grader_reject_rate"] = 1.0 - keep

    if strategy != "self_rag":
        skipped["grounding_rate"] = "not_self_reflective"
        skipped["revision_rate"] = "not_self_reflective"
    elif grounding_verdict is None:
        skipped["grounding_rate"] = "grounding_unavailable"
        skipped["revision_rate"] = "grounding_unavailable"
    else:
        scores["grounding_rate"] = 1.0 if grounding_verdict else 0.0
        scores["revision_rate"] = 1.0 if revised else 0.0
    return scores, skipped


def _skip_reasons(
    *,
    expected: bool,
    reference: str,
    reference_contexts: list[str],
    contexts: list[str],
    retrieval: list[str],
    rerank: list[str],
    context: list[str],
    nonllm: list[str],
    generation: list[str],
    generation_context: list[str] | tuple[str, ...] = (),
    refusal: bool = False,
    retrieval_skip_reason: str | None = None,
) -> dict[str, str]:
    """Why each metric this row cannot score is absent, by name.

    A missing score is never a zero: the aggregate averages only the rows that scored, and
    the page states the number of rows that did not.
    """
    skipped: dict[str, str] = {}
    if not expected:
        for key in [*retrieval, *rerank]:
            skipped[key] = "no_expected_sources"
    if not reference.strip():
        for key in [*context, *generation]:
            skipped[key] = "no_reference"
    if refusal:
        # A row the pipeline must refuse aims at no passage: scoring its context against
        # the gold ones would pull refusal rows into means that exclude them everywhere else.
        for key in [*context, *nonllm, *generation_context]:
            skipped[key] = "refusal_row"
    elif not reference_contexts:
        for key in nonllm:
            skipped[key] = "no_reference_contexts"
    if not contexts:
        for key in [*context, *nonllm, *generation_context]:
            skipped[key] = "no_contexts"
    if retrieval_skip_reason:
        for key in context:
            skipped.setdefault(key, retrieval_skip_reason)
    return skipped


def _tier_skip_reasons(
    *,
    judge_enabled: bool,
    ragas_enabled: bool = True,
    retrieval: list[str],
    generation: list[str],
    generation_context: list[str] | tuple[str, ...],
    triad: list[str],
    conversation: list[str],
) -> dict[str, str]:
    """Judge-backed metrics skipped by the fast tier or disabled RAGAS."""
    if judge_enabled and ragas_enabled:
        return {}
    reason = "tier_fast" if not judge_enabled else "ragas_disabled"
    keys = [*retrieval, *generation, *generation_context, *triad, *conversation]
    return {key: reason for key in keys if key}


@dataclass
class GoldenItem:
    question: str
    ground_truth_answer: str | None
    expected_sources: list[Any]
    # The gold passages a row is scored against without a judge. Empty on rows written
    # before the dataset carried them.
    reference_contexts: list[str] = field(default_factory=list)
    label: str | None = None
    category: str | None = None
    # The user turns of a conversation, in order. None on a single-turn row. `question` is
    # the last of them, which is what the generation metrics score.
    turns: list[dict[str, str]] | None = None
    # The CSV's extra columns. They drive the custom metrics and the per-category roll-up.
    metadata: dict[str, Any] = field(default_factory=dict)

    def parsed_sources(self) -> list[ExpectedSource]:
        return parse_expected_sources(self.expected_sources)


@dataclass
class EvalItemResult:
    retrieved_chunks: list[RetrievedChunk]
    retrieval_metrics: dict
    reranked_chunks: list[RerankedChunk]
    rerank_metrics: dict
    generated_answer: str
    generation_metrics: dict
    # The conversation the pipeline actually produced, as user/assistant pairs, in order.
    # Empty on a single-turn row, where `generated_answer` already is the whole record.
    generated_turns: list[dict[str, str]] = field(default_factory=list)
    # The pipeline's own stage timings. The worker emits them with the OTel trace.
    latency_ms: dict[str, int] = field(default_factory=dict)


class GoldenItemEvaluator:
    def __init__(
        self,
        settings: Settings,
        pipeline: RAGPipeline | None = None,
        *,
        evaluation_tier: str = "standard",
    ) -> None:
        self._settings = settings
        self._pipeline = pipeline or RAGPipeline(settings)
        self._evaluation_tier = (evaluation_tier or "standard").lower()

    def evaluate_item(
        self,
        item: GoldenItem,
        config: PipelineConfig,
        k_values: list[int] | None = None,
        *,
        judge_model: str | None = None,
        session_memory: SessionMemory | None = None,
    ) -> EvalItemResult:
        """Run one row through the pipeline and score the answer.

        The run goes through `RAGPipeline.chat`, which is the path a live turn takes. That is
        what makes the self-reflective and corrective strategies measurable: their grading and
        revision branches live there, and a direct retrieve → rerank → generate call never
        reached them.
        """
        generated_turns: list[dict[str, str]] = []
        # Each row owns its request config. The worker shares one config across rows, and
        # `_run_conversation` writes history onto it; without a per-row copy a concurrent
        # multi-turn row can see another row's history and a later single-turn row can
        # inherit the previous row's conversation.
        row_config = config.model_copy(update={"history": []})
        if item.turns:
            result, generated_turns = self._run_conversation(item, row_config, session_memory)
        else:
            result = self._pipeline.chat(item.question, config=row_config)
        return self._score(
            result, item, k_values, judge_model, generated_turns=generated_turns
        )

    def _run_conversation(
        self,
        item: GoldenItem,
        config: PipelineConfig,
        memory: SessionMemory | None,
    ):
        """Replay the user turns, swapping each answer into the session's memory.

        This is the same protocol a live chat turn uses: load the session before the turn,
        append the exchange after it. The Redis path under test is therefore the production
        one. The last turn's result is what gets scored.
        """
        session_id = str(uuid.uuid4())
        last = None
        transcript: list[dict[str, str]] = []
        try:
            for turn in item.turns or []:
                if turn.get("role") != "user":
                    continue
                config.history = memory.load(session_id) if memory is not None else []
                last = self._pipeline.chat(turn["content"], config=config)
                transcript.append({"role": "user", "content": turn["content"]})
                transcript.append({"role": "assistant", "content": last.answer})
                if memory is not None:
                    memory.append(
                        session_id,
                        [
                            SessionTurn(role="user", content=turn["content"]),
                            SessionTurn(role="assistant", content=last.answer),
                        ],
                    )
        finally:
            if memory is not None:
                try:
                    memory.clear(session_id)
                except Exception:  # noqa: BLE001 - a stale key expires on its own TTL
                    logger.warning("eval session clear failed session=%s", session_id)
        if last is None:
            raise ValueError("a multi-turn row needs at least one user turn")
        return last, transcript

    def _score(
        self,
        result,
        item: GoldenItem,
        k_values: list[int] | None,
        judge_model: str | None,
        generated_turns: list[dict[str, str]] | None = None,
    ) -> EvalItemResult:
        k_values = k_values or [1, 3, 5, 10]
        expected = item.parsed_sources()
        ks = sorted({int(k) for k in k_values if int(k) > 0})

        # The names each block would hold, so a metric that cannot score is recorded by name
        # in that block instead of disappearing or reading as a zero.
        retrieval_names = ["mrr", "map"] + [
            f"{name}_at_{k}" for k in ks for name in ("precision", "recall", "hit", "ndcg")
        ]
        rerank_names = [
            "mrr_before",
            "mrr_after",
            "mrr",
            "mrr_delta",
            "mrr_before_at_k",
            "ndcg",
        ] + [f"ndcg_at_{k}" for k in ks if k != 5]
        reference_generation_names = [
            "answer_correctness",
            "semantic_similarity",
            "factual_correctness",
            "bleu",
            "rouge",
            "chrf",
        ]
        deep = getattr(self._settings, "ragas_deep_judge_enabled", False) is True
        context_generation_names = [*CONTEXT_GENERATION_METRICS]
        if deep:
            reference_generation_names.extend(
                ["noise_sensitivity_relevant", "noise_sensitivity_irrelevant"]
            )
            context_generation_names.extend(DEEP_GENERATION_METRICS)
        conversation_metric_names = (
            list(CONVERSATION_METRICS) if generated_turns else []
        )
        llm_context_metrics = list(LLM_CONTEXT_METRICS)
        if not self._settings.ragas_context_entity_recall_enabled:
            llm_context_metrics.remove("context_entity_recall")
        context_metric_names = [*llm_context_metrics, *NONLLM_CONTEXT_METRICS]

        # Formula-based retrieval metrics only (no LLM-as-judge for IRS).
        retrieval_metrics = compute_retrieval_metrics(result.retrieved_chunks, expected, k_values)
        # The standalone question a session turn was rewritten into. It is the only record of
        # whether a follow-up reached retrieval as a pronoun or as a real question, and the
        # aggregate means skip it because it is a string.
        if getattr(result, "effective_query", None):
            retrieval_metrics["effective_query"] = result.effective_query
        # Rerank metrics compare the retriever's order with the order after reranking,
        # before a reasoning pattern's grader drops passages. Older result objects have
        # no pre_grade_chunks, so plain reranked_chunks remains the fallback.
        pre_grade_chunks = getattr(result, "pre_grade_chunks", None) or result.reranked_chunks
        rerank_metrics = compute_rerank_metrics(
            result.retrieved_chunks, pre_grade_chunks, expected, k_values
        )

        contexts = [
            passage_text_for_chunk(c) if is_image_chunk(c) else c.content
            for c in result.reranked_chunks
        ]
        strategy = getattr(result, "strategy", None)
        if hasattr(strategy, "value"):
            strategy = strategy.value
        strategy = str(strategy or "").lower() or None
        extension_names = extension_metric_names(strategy, item.metadata)
        # Image-vision answers are grounded in page images; extracted-text context judges
        # would read the wrong evidence, so skip those and use reference + visual checks.
        scoring_contexts = [] if strategy == "image_vision" else contexts

        # Every metric that reads the reference or the gold passages. The reasons a metric
        # cannot run are stored beside the scores, so a missing key reads as "not
        # applicable" rather than as a zero the aggregate would average in.
        reference = (item.ground_truth_answer or "").strip()
        reference_contexts = list(item.reference_contexts or [])
        skipped = _skip_reasons(
            expected=bool(expected),
            reference=reference,
            reference_contexts=reference_contexts,
            contexts=contexts,
            retrieval=retrieval_names,
            rerank=rerank_names,
            context=llm_context_metrics,
            nonllm=list(NONLLM_CONTEXT_METRICS),
            generation=reference_generation_names,
            generation_context=context_generation_names,
            refusal=(item.metadata.get("expected_behavior") == "refuse_or_abstain"),
            retrieval_skip_reason=retrieval_judge_skip_reason(
                label=item.label, category=item.category
            ),
        )
        # Tier exclusions are recorded, not silently erased. Static input skips win
        # because those metrics were never applicable to the row in the first place.
        skipped = {
            **_tier_skip_reasons(
                judge_enabled=self._evaluation_tier != "fast",
                ragas_enabled=bool(getattr(self._settings, "ragas_enabled", True)),
                retrieval=list(llm_context_metrics),
                generation=list(reference_generation_names),
                generation_context=list(context_generation_names),
                triad=list(TRIAD_METRICS),
                conversation=list(conversation_metric_names),
            ),
            **skipped,
        }

        # A multi-turn turn was rewritten into this standalone question. Scoring the raw
        # follow-up alone makes the judge read "What about her education?" with no referent
        # and understates answer relevance; the rewritten question is what retrieval and
        # the prompt actually saw.
        question_for_scoring = getattr(result, "effective_query", None) or item.question

        # One event loop for every judge call: a row waits on its slowest call, not on the sum
        # of three waves. The triad scores answer_relevancy from the same question and answer,
        # and the generation call skips it, so that value lands here.
        retrieval_scores, generation_metrics, triad, judge_failures = compute_row_metrics(
            self._settings,
            question=question_for_scoring,
            answer=result.answer,
            contexts=scoring_contexts,
            reference=reference,
            reference_contexts=reference_contexts,
            label=item.label,
            category=item.category,
            ground_truth=item.ground_truth_answer,
            judge_model=judge_model,
            conversation_turns=generated_turns,
        )
        # A judge call that raised is recorded against its metric: a timed-out
        # `context_recall` must read as a failed measurement, not as a row without a
        # reference. A static reason (no reference, no contexts) wins, because that metric
        # was never attempted.
        if judge_failures:
            skipped = {**judge_failures, **skipped}
        route = getattr(result, "route", "normal") or "normal"
        strategy_scores, strategy_skips = _strategy_metrics(
            strategy=strategy,
            route=route,
            pre_grade_count=len(pre_grade_chunks),
            final_count=len(result.reranked_chunks),
            grader_scored=getattr(result, "grader_scored", None),
            grounding_verdict=getattr(result, "grounding_verdict", None),
            revised=bool(getattr(result, "revised", False)),
        )
        extension_scores, extension_skips = strategy_extension_metrics(
            strategy=strategy,
            result=result,
            metadata=item.metadata,
            expected_sources=item.expected_sources,
            answer=result.answer,
        )
        strategy_scores = {**strategy_scores, **extension_scores}
        strategy_skips = {**strategy_skips, **extension_skips}
        if strategy == "image_vision":
            for key in (
                *llm_context_metrics,
                *NONLLM_CONTEXT_METRICS,
                *context_generation_names,
                "context_relevance",
                "response_groundedness",
            ):
                skipped[key] = "image_evidence_not_in_text_context"
        skipped = {**skipped, **strategy_skips}
        retrieval_metrics.update(retrieval_scores)
        generation_metrics = {**generation_metrics, **triad}
        # `accuracy` was the old alias for answer_correctness. Keep the canonical key in new
        # run rows so the UI and judge-health denominator do not count one judge value twice;
        # old rows still read under either name.
        if "answer_correctness" in generation_metrics:
            generation_metrics.pop("accuracy", None)
        # The dataset's own checks ride along in the same block, so the aggregate picks them
        # up with no new column and no new stage. A key is present only when the row carried
        # the input for it, so each mean covers exactly the rows that asked for it.
        generation_metrics = {
            **generation_metrics,
            **compute_custom_metrics(item.metadata, result.answer),
            **strategy_scores,
            "route": route,
        }
        # The per-row diagnosis and trace read route as a string; the aggregate
        # ignores non-numeric entries, so only abstention_rate feeds a mean.
        # Keep the raw route on the item for OTel and the run detail.

        generation_metric_names = [
            *context_generation_names,
            *reference_generation_names,
            *TRIAD_METRICS,
            *conversation_metric_names,
            *STRATEGY_METRIC_NAMES,
            *extension_names,
        ]
        for block, names in (
            (retrieval_metrics, retrieval_names + context_metric_names),
            (rerank_metrics, rerank_names),
            (generation_metrics, generation_metric_names),
        ):
            block_skips = {key: reason for key, reason in skipped.items() if key in names}
            # A skipped metric is not a score. Judge failures already have no value, but a
            # static skip can override a call that did return (refusal rows, for example);
            # remove it so it cannot leak into the mean beside its skipped entry.
            for key in block_skips:
                block.pop(key, None)
            if block_skips:
                block["skipped"] = block_skips

        # Stage timings the pipeline already measured. No token count: ChatResult holds none,
        # and an estimate from text length would be invented.
        latency = getattr(result, "latency_ms", {}) or {}
        for block, key, source in (
            (retrieval_metrics, "retrieve_ms", "retrieve"),
            (rerank_metrics, "rerank_ms", "rerank"),
            (generation_metrics, "generate_ms", "generate"),
        ):
            value = int(latency.get(source, 0) or 0)
            if value > 0:
                block[key] = value
        for stage_key in ("grade", "grounding", "revise"):
            value = int(latency.get(stage_key, 0) or 0)
            if value > 0:
                generation_metrics[f"{stage_key}_ms"] = value
        total_ms = int(latency.get("total", 0) or 0)
        if total_ms <= 0:
            total_ms = sum(
                int(latency.get(name, 0) or 0)
                for name in ("retrieve", "rerank", "generate", "grade", "grounding", "revise")
            )
        if total_ms > 0:
            generation_metrics["total_ms"] = total_ms
        # Generation usage is copied from the pipeline's latency map so a run can report
        # token consumption beside latency; zero means the provider returned no usage.
        for token_key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = int(latency.get(token_key, 0) or 0)
            if value > 0:
                generation_metrics[token_key] = value

        return EvalItemResult(
            retrieved_chunks=result.retrieved_chunks,
            retrieval_metrics=retrieval_metrics,
            reranked_chunks=result.reranked_chunks,
            rerank_metrics=rerank_metrics,
            generated_answer=result.answer,
            generation_metrics=generation_metrics,
            generated_turns=generated_turns or [],
            latency_ms=dict(latency),
        )
