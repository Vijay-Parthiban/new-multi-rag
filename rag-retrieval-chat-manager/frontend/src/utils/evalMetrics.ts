/**
 * The evaluation metric catalogue.
 *
 * The backend stores every numeric key (means, standard errors, confidence bounds,
 * latency and token counters). Rendering that object directly buries the few scores
 * that answer "is this run good?" under hundreds of diagnostics. This module keeps
 * one shared vocabulary for the compact scorecard and the complete metrics view.
 */

export type EvalStage = "retrieval" | "reranker" | "generation";

export type MetricKind = "quality" | "diagnostic" | "latency" | "token" | "strategy";

export interface MetricDef {
  key: string;
  label: string;
  stage: EvalStage;
  group: string;
  headline: boolean;
  kind: MetricKind;
  description: string;
}

export type MetricBag = Record<string, unknown> & { skipped?: Record<string, string> };

export const STAGE_ORDER: EvalStage[] = ["retrieval", "reranker", "generation"];

export const STAGE_LABEL: Record<EvalStage, string> = {
  retrieval: "Retrieval",
  reranker: "Reranker",
  generation: "Generation",
};

const AUXILIARY_KEY = /^(stderr_|ci95_low_|ci95_high_)/;

export function metricAuxiliary(
  block: MetricBag | null | undefined,
  rawKey: string,
): { stderr?: number; ciLow?: number; ciHigh?: number } {
  if (!block) return {};
  const key = rawKey.replace(/^mean_/, "");
  const read = (prefix: string) => {
    const value = block[`${prefix}${key}`] ?? block[`mean_${prefix}${key}`];
    return typeof value === "number" && Number.isFinite(value) ? value : undefined;
  };
  return {
    stderr: read("stderr_"),
    ciLow: read("ci95_low_"),
    ciHigh: read("ci95_high_"),
  };
}

export function skipReasonLabel(reason: string | undefined): string {
  if (!reason) return "";
  const labels: Record<string, string> = {
    tier_fast: "skipped in fast tier (no LLM judge)",
    judge_error: "judge error",
    judge_timeout: "judge timeout",
    no_expected_sources: "no expected sources on row",
    no_reference: "no reference answer on row",
    no_reference_contexts: "no reference contexts on row",
    no_contexts: "no retrieved contexts",
    refusal_row: "refusal row",
    not_reasoning_strategy: "strategy diagnostic not applicable",
    not_self_reflective: "not a self-reflective strategy",
    grader_fail_open: "grader fail-open",
    grader_unavailable: "grader unavailable",
    grounding_unavailable: "grounding unavailable",
    image_evidence_not_in_text_context: "page-image evidence; text-context judge skipped",
    no_expected_pages: "no expected page citations on row",
    no_visual_citations: "answer cites no Image N reference",
    no_adaptive_queries: "no adaptive queries recorded",
    route_unavailable: "route not recorded",
    no_expected_route: "no expected route on row",
    no_expected_subqueries: "no expected subqueries on row",
    no_expected_sql: "no expected SQL on row",
    no_expected_result: "no expected result on row",
    no_expected_tables: "no expected tables on row",
    no_expected_columns: "no expected columns on row",
    not_recorded: "not recorded in this run",
    incorrect_label: "label is incorrect; retrieval judge skipped",
    unanswerable_category: "unanswerable/out-of-corpus row; retrieval judge skipped",
    ragas_disabled: "RAGAS judge metrics disabled for this run",
  };
  return labels[reason] ?? reason.replace(/_/g, " ");
}

const DEFS: MetricDef[] = [
  // Retrieval — the ranking and context-quality scores that decide whether evidence arrived.
  {
    key: "hit_at_1",
    label: "Hit@1",
    stage: "retrieval",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Any relevant source is the first retrieved result.",
  },
  {
    key: "hit_at_5",
    label: "Hit@5",
    stage: "retrieval",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Any relevant source is in the top five retrieved results.",
  },
  {
    key: "mrr",
    label: "MRR",
    stage: "retrieval",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Mean reciprocal rank of the first relevant source.",
  },
  {
    key: "map",
    label: "MAP",
    stage: "retrieval",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Mean average precision across retrieved results.",
  },
  {
    key: "ndcg_at_5",
    label: "NDCG@5",
    stage: "retrieval",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Ranking quality in the top five results.",
  },
  {
    key: "context_precision",
    label: "Context precision",
    stage: "retrieval",
    group: "Context quality",
    headline: true,
    kind: "quality",
    description: "Share of retrieved context that is relevant (LLM judge).",
  },
  {
    key: "context_recall",
    label: "Context recall",
    stage: "retrieval",
    group: "Context quality",
    headline: true,
    kind: "quality",
    description: "Share of reference claims covered by retrieved context (LLM judge).",
  },
  {
    key: "nonllm_context_recall",
    label: "Context recall (lexical)",
    stage: "retrieval",
    group: "Context quality",
    headline: true,
    kind: "quality",
    description: "Reference contexts matched by retrieved context using lexical similarity.",
  },
  {
    key: "nonllm_context_precision",
    label: "Context precision (lexical)",
    stage: "retrieval",
    group: "Context quality",
    headline: true,
    kind: "quality",
    description: "Share of retrieved contexts matching a reference context lexically.",
  },
  {
    key: "hit_at_3",
    label: "Hit@3",
    stage: "retrieval",
    group: "Ranking",
    headline: false,
    kind: "diagnostic",
    description: "Any relevant source is in the top three retrieved results.",
  },
  {
    key: "hit_at_10",
    label: "Hit@10",
    stage: "retrieval",
    group: "Ranking",
    headline: false,
    kind: "diagnostic",
    description: "Any relevant source is in the top ten retrieved results.",
  },
  ...["1", "3", "10"].flatMap((k) => [
    {
      key: `ndcg_at_${k}`,
      label: `NDCG@${k}`,
      stage: "retrieval" as const,
      group: "Ranking",
      headline: false,
      kind: "diagnostic" as const,
      description: `Ranking quality in the top ${k} results.`,
    },
  ]),
  ...["1", "3", "5", "10"].flatMap((k) => [
    {
      key: `precision_at_${k}`,
      label: `Precision@${k}`,
      stage: "retrieval" as const,
      group: "Ranking",
      headline: false,
      kind: "diagnostic" as const,
      description: `Share of the top ${k} retrieved results that are relevant.`,
    },
    {
      key: `recall_at_${k}`,
      label: `Recall@${k}`,
      stage: "retrieval" as const,
      group: "Ranking",
      headline: false,
      kind: "diagnostic" as const,
      description: `Share of relevant sources found in the top ${k} results.`,
    },
  ]),
  {
    key: "context_entity_recall",
    label: "Context entity recall",
    stage: "retrieval",
    group: "Context quality",
    headline: false,
    kind: "diagnostic",
    description: "Share of reference entities covered by retrieved context (LLM judge).",
  },
  {
    key: "retrieve_ms",
    label: "Retrieval latency",
    stage: "retrieval",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Mean retrieval latency.",
  },
  {
    key: "p50_retrieve_ms",
    label: "P50 retrieval latency",
    stage: "retrieval",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Median retrieval latency.",
  },
  {
    key: "p95_retrieve_ms",
    label: "P95 retrieval latency",
    stage: "retrieval",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "95th-percentile retrieval latency.",
  },

  // Reranker — whether the reranker moved relevant results upward.
  {
    key: "mrr_before",
    label: "MRR before rerank",
    stage: "reranker",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Mean reciprocal rank before reranking.",
  },
  {
    key: "mrr_after",
    label: "MRR after rerank",
    stage: "reranker",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Mean reciprocal rank after reranking.",
  },
  {
    key: "mrr_delta",
    label: "MRR gain",
    stage: "reranker",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "Change in MRR caused by reranking (positive is better).",
  },
  {
    key: "ndcg",
    label: "NDCG",
    stage: "reranker",
    group: "Ranking",
    headline: true,
    kind: "quality",
    description: "NDCG after reranking.",
  },
  {
    key: "kendall_tau",
    label: "Kendall τ",
    stage: "reranker",
    group: "Ranking",
    headline: false,
    kind: "diagnostic",
    description: "Rank correlation between retrieval order and reranked order.",
  },
  {
    key: "mrr",
    label: "MRR (reranked)",
    stage: "reranker",
    group: "Ranking",
    headline: false,
    kind: "diagnostic",
    description: "Mean reciprocal rank after reranking.",
  },
  {
    key: "mrr_before_at_k",
    label: "MRR before @k",
    stage: "reranker",
    group: "Ranking",
    headline: false,
    kind: "diagnostic",
    description: "Mean reciprocal rank before reranking at the configured cut.",
  },
  ...["1", "3", "10"].map((k) => ({
    key: `ndcg_at_${k}`,
    label: `NDCG@${k} (reranked)`,
    stage: "reranker" as const,
    group: "Ranking",
    headline: false,
    kind: "diagnostic" as const,
    description: `NDCG after reranking at ${k}.`,
  })),
  {
    key: "rerank_ms",
    label: "Rerank latency",
    stage: "reranker",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Mean reranking latency.",
  },
  {
    key: "p50_rerank_ms",
    label: "P50 rerank latency",
    stage: "reranker",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Median reranking latency.",
  },
  {
    key: "p95_rerank_ms",
    label: "P95 rerank latency",
    stage: "reranker",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "95th-percentile reranking latency.",
  },

  // Generation — answer quality and grounding.
  {
    key: "faithfulness",
    label: "Faithfulness",
    stage: "generation",
    group: "Grounding",
    headline: true,
    kind: "quality",
    description: "Share of answer claims supported by the retrieved context.",
  },
  {
    key: "response_groundedness",
    label: "Response groundedness",
    stage: "generation",
    group: "Grounding",
    headline: true,
    kind: "quality",
    description: "Whether the final response is grounded in the retrieved passages.",
  },
  {
    key: "context_relevance",
    label: "Context relevance",
    stage: "generation",
    group: "Grounding",
    headline: true,
    kind: "quality",
    description: "Whether the retrieved passages are relevant to the question.",
  },
  {
    key: "answer_relevancy",
    label: "Answer relevance",
    stage: "generation",
    group: "Answer quality",
    headline: true,
    kind: "quality",
    description: "Whether the answer addresses the user's question.",
  },
  {
    key: "answer_correctness",
    label: "Answer correctness",
    stage: "generation",
    group: "Answer quality",
    headline: true,
    kind: "quality",
    description: "Whether the answer agrees with the expected answer.",
  },
  {
    key: "factual_correctness",
    label: "Factual correctness",
    stage: "generation",
    group: "Answer quality",
    headline: true,
    kind: "quality",
    description: "Claim-level correctness against the expected answer.",
  },
  {
    key: "conversation_completeness",
    label: "Conversation completeness",
    stage: "generation",
    group: "Conversation",
    headline: true,
    kind: "quality",
    description: "Every user request in the conversation was answered.",
  },
  {
    key: "conversation_relevancy",
    label: "Conversation relevancy",
    stage: "generation",
    group: "Conversation",
    headline: true,
    kind: "quality",
    description: "Each assistant reply addressed the user's request.",
  },
  {
    key: "knowledge_retention",
    label: "Knowledge retention",
    stage: "generation",
    group: "Conversation",
    headline: true,
    kind: "quality",
    description: "Earlier-turn facts and constraints were preserved.",
  },
  {
    key: "semantic_similarity",
    label: "Semantic similarity",
    stage: "generation",
    group: "Answer quality",
    headline: false,
    kind: "diagnostic",
    description: "Embedding similarity to the expected answer.",
  },
  {
    key: "accuracy",
    label: "Accuracy (legacy)",
    stage: "generation",
    group: "Answer quality",
    headline: false,
    kind: "diagnostic",
    description: "Legacy alias for answer correctness.",
  },
  {
    key: "bleu",
    label: "BLEU",
    stage: "generation",
    group: "Diagnostics",
    headline: false,
    kind: "diagnostic",
    description: "Token-overlap proxy; diagnostic only.",
  },
  {
    key: "rouge",
    label: "ROUGE-L",
    stage: "generation",
    group: "Diagnostics",
    headline: false,
    kind: "diagnostic",
    description: "Token-overlap proxy; diagnostic only.",
  },
  {
    key: "chrf",
    label: "chrF",
    stage: "generation",
    group: "Diagnostics",
    headline: false,
    kind: "diagnostic",
    description: "Character n-gram overlap proxy; diagnostic only.",
  },
  {
    key: "behavior_match",
    label: "Behavior match",
    stage: "generation",
    group: "Strategy & custom",
    headline: true,
    kind: "quality",
    description: "Whether the pipeline followed the row's expected behavior.",
  },
  {
    key: "keypoint_coverage",
    label: "Keypoint coverage",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "quality",
    description: "Share of the row's expected keypoints present in the answer.",
  },
  {
    key: "abstention_rate",
    label: "Abstention rate",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of rows on which the pipeline abstained.",
  },
  {
    key: "grader_keep_rate",
    label: "Grader keep rate",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of passages kept by the relevance grader.",
  },
  {
    key: "grader_reject_rate",
    label: "Grader reject rate",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of passages rejected by the relevance grader.",
  },
  {
    key: "grounding_rate",
    label: "Grounding pass rate",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of self-reflective answers that passed grounding.",
  },
  {
    key: "revision_rate",
    label: "Revision rate",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of self-reflective answers that were revised.",
  },
  {
    key: "route_accuracy",
    label: "Route accuracy",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Whether the adaptive/reasoning route matched the row's expected route.",
  },
  {
    key: "subquery_recall",
    label: "Subquery recall",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of expected follow-up queries produced by adaptive retrieval.",
  },
  {
    key: "adaptive_rounds",
    label: "Adaptive retrieval rounds",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Retrieval rounds the adaptive strategy executed.",
  },
  {
    key: "sql_valid",
    label: "SQL valid",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Whether Structured RAG produced and executed a valid read-only query.",
  },
  {
    key: "sql_exact_match",
    label: "SQL exact match",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Normalized SQL equality against the expected query.",
  },
  {
    key: "execution_accuracy",
    label: "Execution accuracy",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Whether Structured RAG returned the expected result rows.",
  },
  {
    key: "table_recall",
    label: "Table recall",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of expected structured tables used by the query.",
  },
  {
    key: "column_recall",
    label: "Column recall",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of expected structured columns returned by the query.",
  },
  {
    key: "visual_citation_recall",
    label: "Visual citation recall",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of expected source pages present in the top visual evidence read by the model.",
  },
  {
    key: "visual_citation_precision",
    label: "Visual citation precision",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Share of Image N pages cited in the answer that match expected pages.",
  },
  {
    key: "over_refusal_rate",
    label: "Over-refusal rate",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Answerable rows the system abstained on.",
  },
  {
    key: "under_refusal_rate",
    label: "Under-refusal rate",
    stage: "generation",
    group: "Strategy & custom",
    headline: false,
    kind: "strategy",
    description: "Unanswerable rows the system answered instead of abstaining.",
  },
  {
    key: "context_utilization",
    label: "Context utilization",
    stage: "generation",
    group: "Deep diagnostics",
    headline: false,
    kind: "diagnostic",
    description: "Deep audit metric: how much retrieved evidence the answer uses.",
  },
  {
    key: "noise_sensitivity_relevant",
    label: "Noise sensitivity (relevant)",
    stage: "generation",
    group: "Deep diagnostics",
    headline: false,
    kind: "diagnostic",
    description: "Deep audit metric: sensitivity to noise in relevant context.",
  },
  {
    key: "noise_sensitivity_irrelevant",
    label: "Noise sensitivity (irrelevant)",
    stage: "generation",
    group: "Deep diagnostics",
    headline: false,
    kind: "diagnostic",
    description: "Deep audit metric: sensitivity to irrelevant context noise.",
  },
  {
    key: "generate_ms",
    label: "Generation latency",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Mean generation latency.",
  },
  {
    key: "total_ms",
    label: "Total latency",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Mean total retrieval-to-generation latency.",
  },
  {
    key: "grade_ms",
    label: "Grading latency",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Mean relevance-grader latency.",
  },
  {
    key: "grounding_ms",
    label: "Grounding latency",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Mean grounding-check latency.",
  },
  {
    key: "revise_ms",
    label: "Revision latency",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "latency",
    description: "Mean answer-revision latency.",
  },
  {
    key: "prompt_tokens",
    label: "Prompt tokens",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "token",
    description: "Mean prompt token usage reported by the provider.",
  },
  {
    key: "completion_tokens",
    label: "Completion tokens",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "token",
    description: "Mean completion token usage reported by the provider.",
  },
  {
    key: "total_tokens",
    label: "Total tokens",
    stage: "generation",
    group: "Performance",
    headline: false,
    kind: "token",
    description: "Mean total token usage reported by the provider.",
  },
];

const BY_KEY = new Map<string, MetricDef>(DEFS.map((d) => [`${d.stage}:${d.key}`, d]));

function prettify(key: string): string {
  return key
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function strategyCheckKeys(strategy: string | null | undefined): string[] {
  const value = (strategy ?? "").toLowerCase();
  const keys = [
    "abstention_rate",
    "grader_keep_rate",
    "grader_reject_rate",
    "grounding_rate",
    "revision_rate",
  ];
  if (["adaptive", "self_rag", "corrective"].includes(value)) keys.push("route_accuracy");
  if (value === "adaptive") keys.push("adaptive_rounds", "subquery_recall");
  if (value === "structured") {
    keys.push(
      "sql_valid",
      "sql_exact_match",
      "execution_accuracy",
      "table_recall",
      "column_recall",
    );
  }
  if (value === "image_vision") {
    keys.push("visual_citation_recall", "visual_citation_precision");
  }
  return keys;
}

export function metricDefFor(stage: EvalStage, rawKey: string): MetricDef {
  const key = rawKey.replace(/^mean_/, "");
  const known = BY_KEY.get(`${stage}:${key}`);
  if (known) return known;
  return {
    key,
    label: prettify(key),
    stage,
    group: "Other",
    headline: false,
    kind: "diagnostic",
    description: "Stored metric not in the curated catalogue; shown in full details.",
  };
}

function numericValue(block: MetricBag | null | undefined, key: string): number | undefined {
  if (!block) return undefined;
  const raw = block[key] ?? block[`mean_${key}`];
  return typeof raw === "number" && Number.isFinite(raw) ? raw : undefined;
}

export function metricSkipReason(block: MetricBag | null | undefined, key: string): string | undefined {
  const skipped = block?.skipped;
  if (!skipped || typeof skipped !== "object") return undefined;
  const reason = skipped[key];
  return typeof reason === "string" && reason.trim() ? reason : undefined;
}

export interface MetricRow {
  def: MetricDef;
  value?: number;
  coverage?: number;
  skipReason?: string;
}

export function headlineMetrics(
  stage: EvalStage,
  block: MetricBag | null | undefined,
  coverage?: Record<string, number> | null,
  itemCount?: number,
): MetricRow[] {
  const rows: MetricRow[] = [];
  for (const def of DEFS.filter((d) => d.stage === stage && d.headline)) {
    const value = numericValue(block, def.key);
    const skipReason = metricSkipReason(block, def.key);
    if (value === undefined && !skipReason) continue;
    rows.push({
      def,
      value,
      coverage: coverage?.[def.key] ?? (value !== undefined ? itemCount : undefined),
      skipReason,
    });
  }
  return rows;
}

export function allMetrics(
  stage: EvalStage,
  block: MetricBag | null | undefined,
  coverage?: Record<string, number> | null,
  itemCount?: number,
): MetricRow[] {
  const keys = new Set<string>();
  for (const [raw, value] of Object.entries(block || {})) {
    if (raw === "skipped") continue;
    const key = raw.replace(/^mean_/, "");
    if (AUXILIARY_KEY.test(key)) continue;
    if (typeof value === "number" && Number.isFinite(value)) keys.add(key);
  }
  for (const raw of Object.keys(block?.skipped || {})) {
    const key = raw.replace(/^mean_/, "");
    if (!AUXILIARY_KEY.test(key)) keys.add(key);
  }
  return [...keys]
    .map((key) => {
      const def = metricDefFor(stage, key);
      const value = numericValue(block, key);
      return {
        def,
        value,
        coverage: coverage?.[key] ?? (value !== undefined ? itemCount : undefined),
        skipReason: metricSkipReason(block, key),
      };
    })
    .sort((a, b) => {
      if (a.def.headline !== b.def.headline) return a.def.headline ? -1 : 1;
      const group = a.def.group.localeCompare(b.def.group);
      return group !== 0 ? group : a.def.label.localeCompare(b.def.label);
    });
}

export interface RunQualityScores {
  retrieval: number | null;
  reranker: number | null;
  generation: number | null;
  overall: number | null;
}

const SIGNED_QUALITY_KEYS: Record<string, true> = { mrr_delta: true };

function headlineQualityScore(stage: EvalStage, block: MetricBag | null | undefined): number | null {
  const values = headlineMetrics(stage, block)
    .filter(
      ({ def, value }) =>
        def.kind === "quality" &&
        !SIGNED_QUALITY_KEYS[def.key] &&
        typeof value === "number" &&
        value >= 0 &&
        value <= 1,
    )
    .map(({ value }) => value as number);
  if (!values.length) return null;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

/**
 * Mean quality score for a run: each stage averages its scored headline quality
 * metrics (latency, tokens and signed gains excluded), then overall averages the
 * available stages.
 */
export function runQualityScores(
  aggregate: { retrieval?: unknown; reranker?: unknown; generation?: unknown } | null | undefined,
): RunQualityScores {
  const retrieval = headlineQualityScore("retrieval", aggregate?.retrieval as MetricBag | undefined);
  const reranker = headlineQualityScore("reranker", aggregate?.reranker as MetricBag | undefined);
  const generation = headlineQualityScore("generation", aggregate?.generation as MetricBag | undefined);
  const stages = [retrieval, reranker, generation].filter((value): value is number => value !== null);
  return {
    retrieval,
    reranker,
    generation,
    overall: stages.length ? stages.reduce((sum, value) => sum + value, 0) / stages.length : null,
  };
}

export function runTotalLatencyMs(
  aggregate: { generation?: unknown } | null | undefined,
): number | null {
  const generation = aggregate?.generation as MetricBag | undefined;
  const value = generation?.mean_total_ms ?? generation?.total_ms;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function metricCoverageLabel(covered: number | undefined, total: number | undefined): string {
  if (covered === undefined) return "";
  return `${covered}/${total ?? "?"} rows`;
}

export function formatMetricValue(key: string, value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const bare = key.replace(/^mean_/, "");
  if (bare.endsWith("_ms")) return `${Math.round(value)} ms`;
  if (bare.endsWith("_tokens") || bare === "total_tokens") return `${Math.round(value)}`;
  if (bare === "kendall_tau" || bare === "mrr_delta") {
    return `${value >= 0 ? "+" : ""}${value.toFixed(3)}`;
  }
  return value.toFixed(3);
}

export function formatMetricPercent(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${(value * 100).toFixed(1)}%`;
}
