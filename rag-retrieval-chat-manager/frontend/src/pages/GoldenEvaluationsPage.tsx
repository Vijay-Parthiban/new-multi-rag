import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";

import ArchivedLink from "../components/ArchivedLink";
import PageHeader from "../components/PageHeader";
import TriadPanel from "../components/TriadPanel";
import {
  compareEvaluationRuns,
  createEvaluationRun,
  DatasetKind,
  DatasetProfileFile,
  destinationStoreLabel,
  EvalPipelineDefaults,
  EvalRunResponse,
  DatasetCoveragePreview,
  GuardrailsConfig,
  RunComparisonResponse,
  RunDiagnosis,
  getDatasetCoverage,
  getEvalPipelineDefaults,
  getEvaluationRun,
  getAssistant,
  getSyntheticProfile,
  getUploadedProfile,
  getLiteLLMModels,
  listPipelineRuns,
  listUploadedProfiles,
  listSyntheticProfiles,
  listGuardrailsConfigs,
  listPipelines,
  listPromptTemplates,
  PipelineRecord,
  PromptTemplate,
} from "../api";
import { formatRelativeTime } from "../utils/format";
import {
  EvalStage,
  allMetrics,
  headlineMetrics,
  formatMetricValue,
  metricDefFor,
  skipReasonLabel,
  STAGE_LABEL,
  STAGE_ORDER,
  strategyCheckKeys,
  type MetricBag,
  type MetricDef,
} from "../utils/evalMetrics";

const PAGE_SIZE = 10;

const EVALUABLE_STRATEGIES: readonly string[] = [
  "vector",
  "lexical",
  "hybrid",
  "self_rag",
  "corrective",
  "adaptive",
  "structured",
  "image_vision",
];

// The two radios the page offers. A kind the selected profile does not hold is frozen,
// not hidden, so the page says which dataset is missing.
const KIND_LABEL: Record<DatasetKind, string> = {
  single_turn: "Single-turn evaluation",
  multi_turn: "Multi-turn evaluation",
};

/** The shape of a run's stored aggregate. */
type Agg = {
  retrieval?: Record<string, number>;
  reranker?: Record<string, number>;
  generation?: Record<string, number>;
  coverage?: Record<string, Record<string, number>>;
  item_count?: number;
  judge_failures?: number;
  judge_error_rate?: number | null;
  categories?: Record<
    string,
    {
      retrieval?: Record<string, number>;
      reranker?: Record<string, number>;
      generation?: Record<string, number>;
      coverage?: Record<string, Record<string, number>>;
      item_count?: number;
    }
  >;
  scopes?: Record<
    string,
    {
      retrieval?: Record<string, number>;
      reranker?: Record<string, number>;
      generation?: Record<string, number>;
      coverage?: Record<string, Record<string, number>>;
      item_count?: number;
    }
  >;
};

/** A profile the Dataset Validator linked to a pipeline, with its active version's files. */
type OfflineProfile = {
  id: string;
  name: string;
  description: string | null;
  source: "synthetic" | "manual";
  profileType: "core" | "strategy";
  pipelineSlug: string | null;
  pipelineName: string | null;
  pipelineStrategy: string | null;
  versionNo: number | null;
  datasets: DatasetProfileFile[];
};

type ProfileSource = "synthetic" | "manual";

const MEMORY_BLOCK_MESSAGE =
  "This dataset holds multi-turn conversations, and the selected pipeline has no session memory. Enable a Redis destination on its Knowledge Product, or pick a single-turn dataset.";

function CoverageBadge({
  covered,
  total,
}: {
  covered: number | undefined;
  total: number | undefined;
}) {
  if (covered === undefined) return null;
  const partial = total !== undefined && covered < total;
  return (
    <span
      style={{
        fontSize: "0.66rem",
        color: partial ? "var(--warning, #f59e0b)" : "var(--muted, #94a3b8)",
      }}
    >
      {covered}/{total ?? "?"} rows
    </span>
  );
}

function MetricValueCard({
  label,
  metricKey,
  value,
  covered,
  total,
  skipReason,
  description,
  delta,
  paired,
}: {
  label: string;
  metricKey: string;
  value: number | undefined;
  covered: number | undefined;
  total: number | undefined;
  skipReason?: string;
  description?: string;
  delta?: number | null;
  paired?: { n: number; ci95_low: number; ci95_high: number; p_value: number };
}) {
  const notScored = value === undefined;
  return (
    <div
      title={description}
      style={{
        background: "var(--surface-2, rgba(255,255,255,0.04))",
        border: `1px solid ${notScored ? "rgba(245,158,11,0.32)" : "var(--border)"}`,
        borderRadius: 8,
        padding: "0.55rem 0.75rem",
        display: "flex",
        flexDirection: "column",
        gap: "0.15rem",
        minWidth: 0,
      }}
    >
      <span className="muted" style={{ fontSize: "0.72rem", lineHeight: 1.25 }}>
        {label}
      </span>
      <span
        className="mono"
        style={{
          fontSize: "1.05rem",
          fontWeight: 700,
          color: notScored ? "var(--muted, #94a3b8)" : undefined,
        }}
      >
        {notScored ? "Not scored" : formatMetricValue(metricKey, value)}
      </span>
      <div style={{ display: "flex", gap: "0.4rem", alignItems: "center", flexWrap: "wrap" }}>
        <CoverageBadge covered={covered} total={total} />
        {skipReason && (
          <span style={{ fontSize: "0.66rem", color: "var(--warning, #f59e0b)" }}>
            {notScored ? skipReasonLabel(skipReason) : `Partial · ${skipReasonLabel(skipReason)}`}
          </span>
        )}
      </div>
      {delta !== null && delta !== undefined && (
        <span
          className="mono"
          style={{
            fontSize: "0.68rem",
            color: delta >= 0 ? "var(--success, #10b981)" : "var(--danger, #ef4444)",
          }}
        >
          Δ {delta >= 0 ? "+" : ""}
          {delta.toFixed(3)}
        </span>
      )}
      {paired && (
        <span
          className="mono muted"
          style={{ fontSize: "0.64rem", lineHeight: 1.35 }}
          title="Candidate minus baseline over matched rows; paired bootstrap 95% CI and sign-flip p-value"
        >
          paired n={paired.n} · [{paired.ci95_low.toFixed(3)}, {paired.ci95_high.toFixed(3)}] · p={paired.p_value.toFixed(3)}
        </span>
      )}
    </div>
  );
}

function StageKpis({
  title,
  stage,
  metrics,
  coverage,
  itemCount,
}: {
  title: string;
  stage: EvalStage;
  metrics: Record<string, number> | undefined;
  coverage?: Record<string, number>;
  itemCount?: number;
}) {
  const rows = headlineMetrics(stage, metrics as MetricBag, coverage, itemCount);
  if (!rows.length) return null;
  return (
    <div className="panel" style={{ flex: 1, minWidth: 220 }}>
      <div className="panel-header">
        <h3 className="panel-title">{title}</h3>
        {itemCount !== undefined && (
          <span className="muted" style={{ fontSize: "0.72rem" }}>
            {itemCount} items
          </span>
        )}
      </div>
      <div style={{ padding: "0.65rem 0.85rem", display: "grid", gap: "0.45rem" }}>
        {rows.map(({ def, value, coverage: covered, skipReason }) => (
          <div
            key={def.key}
            title={def.description}
            style={{ display: "flex", justifyContent: "space-between", gap: "0.75rem", alignItems: "baseline" }}
          >
            <span className="muted" style={{ fontSize: "0.78rem", lineHeight: 1.25 }}>
              {def.label}
            </span>
            <span style={{ display: "flex", gap: "0.4rem", alignItems: "baseline", flexWrap: "wrap", justifyContent: "flex-end" }}>
              <strong
                className="mono"
                style={{
                  fontSize: "0.8rem",
                  color: value === undefined ? "var(--warning, #f59e0b)" : undefined,
                }}
              >
                {value === undefined ? "Not scored" : formatMetricValue(def.key, value)}
              </strong>
              {skipReason ? (
                <span style={{ fontSize: "0.65rem", color: "var(--warning, #f59e0b)" }}>
                  {skipReasonLabel(skipReason)}
                </span>
              ) : (
                <span className="muted" style={{ fontSize: "0.65rem" }}>
                  {covered ?? "—"}/{itemCount ?? "?"} rows
                </span>
              )}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function OverallKpis({
  agg,
  baseline,
  comparison,
  tier,
}: {
  agg: Agg;
  baseline?: Agg | null;
  comparison?: RunComparisonResponse | null;
  tier?: string;
}) {
  const [stage, setStage] = useState<EvalStage>("retrieval");
  const stageMetrics = agg[stage] as MetricBag | undefined;
  const rows = headlineMetrics(
    stage,
    stageMetrics,
    agg.coverage?.[stage],
    agg.item_count,
  );
  const skipped = (stageMetrics?.skipped ?? {}) as Record<string, string>;
  const skippedOther = Object.keys(skipped).filter(
    (key) => !rows.some((row) => row.def.key === key),
  );

  return (
    <div className="panel" style={{ marginBottom: "1rem" }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
        <h3 className="panel-title">Overall KPIs</h3>
        {typeof agg.judge_failures === "number" && agg.judge_failures > 0 && (
          <span className="muted" style={{ fontSize: "0.72rem" }}>
            {agg.judge_failures} judge failure{agg.judge_failures === 1 ? "" : "s"}
            {typeof agg.judge_error_rate === "number"
              ? ` · ${(agg.judge_error_rate * 100).toFixed(0)}% of judge metrics`
              : ""}
          </span>
        )}
        <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
          {STAGE_ORDER.map((key) => (
            <button
              key={key}
              type="button"
              className={`btn btn-sm ${stage === key ? "btn-primary" : "btn-ghost"}`}
              onClick={() => setStage(key)}
            >
              {STAGE_LABEL[key]}
            </button>
          ))}
        </div>
      </div>
      <div style={{ padding: "0.75rem 1rem" }}>
        <p className="muted" style={{ fontSize: "0.72rem", margin: "0 0 0.65rem" }}>
          Headline quality KPIs with per-metric row coverage. Full metrics, confidence intervals,
          latency and token diagnostics are under <strong>Open full metrics details</strong>.
        </p>
        {tier === "fast" && (
          <div className="alert alert-warn" style={{ marginBottom: "0.75rem", fontSize: "0.78rem" }}>
            Fast tier ran deterministic and lexical checks only. RAG triad, faithfulness and
            correctness judges were skipped; run Standard or Deep to score them.
          </div>
        )}
        {rows.length === 0 ? (
          <span className="muted">No headline metrics for {STAGE_LABEL[stage]} yet</span>
        ) : (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(165px, 1fr))",
              gap: "0.7rem",
            }}
          >
            {rows.map(({ def, value, coverage, skipReason }) => {
              const base = baseline?.[stage]?.[`mean_${def.key}`];
              const delta = typeof base === "number" && typeof value === "number" ? value - base : null;
              const paired = comparison?.stages?.[stage]?.[def.key];
              return (
                <MetricValueCard
                  key={def.key}
                  label={def.label}
                  metricKey={def.key}
                  value={value}
                  covered={coverage}
                  total={agg.item_count}
                  skipReason={skipReason}
                  description={def.description}
                  delta={delta}
                  paired={paired}
                />
              );
            })}
          </div>
        )}
        {skippedOther.length > 0 && (
          <p className="muted" style={{ fontSize: "0.72rem", margin: "0.6rem 0 0" }}>
            {skippedOther.length} additional diagnostic/strategy field{skippedOther.length === 1 ? "" : "s"} not scored
            (see <strong>Open full metrics details</strong> for reasons).
          </p>
        )}
      </div>
    </div>
  );
}

function scopeMetricRows(
  stage: EvalStage,
  block: MetricBag | undefined,
  coverage: Record<string, number> | undefined,
  itemCount: number | undefined,
) {
  const rows = headlineMetrics(stage, block, coverage, itemCount);
  const seen = new Set(rows.map((row) => row.def.key));
  for (const row of allMetrics(stage, block, coverage, itemCount)) {
    if (row.def.kind === "strategy" && !seen.has(row.def.key)) rows.push(row);
  }
  return rows;
}

function StrategyChecks({ agg, strategy }: { agg: Agg; strategy?: string | null }) {
  const block = agg.generation as MetricBag | undefined;
  const rows = allMetrics("generation", block, agg.coverage?.generation, agg.item_count).filter(
    (row) => row.def.kind === "strategy",
  );
  const seen = new Set(rows.map((row) => row.def.key));
  for (const key of strategyCheckKeys(strategy)) {
    if (!seen.has(key)) {
      rows.push({
        def: metricDefFor("generation", key),
        value: undefined,
        coverage: undefined,
        skipReason: "not_recorded",
      });
    }
  }
  rows.sort((a, b) => a.def.label.localeCompare(b.def.label));
  const scored = rows.filter((row) => row.value !== undefined).length;
  return (
    <div className="panel" style={{ marginBottom: "1rem" }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
        <h3 className="panel-title">Strategy checks</h3>
        <span className="muted" style={{ fontSize: "0.72rem" }}>
          {rows.length
            ? `${scored}/${rows.length} scored · strategy-specific metrics and skips`
            : "No strategy-specific checks recorded for this run"}
        </span>
      </div>
      {rows.length > 0 && (
        <div
          style={{
            padding: "0.75rem 1rem",
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(165px, 1fr))",
            gap: "0.7rem",
          }}
        >
          {rows.map(({ def, value, coverage, skipReason }) => (
            <MetricValueCard
              key={def.key}
              label={def.label}
              metricKey={def.key}
              value={value}
              covered={coverage}
              total={agg.item_count}
              skipReason={skipReason}
              description={def.description}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function ProfileComparison({ agg }: { agg: Agg }) {
  const scopes = Object.entries(agg.scopes || {});
  const [stage, setStage] = useState<EvalStage>("retrieval");
  if (!scopes.length) return null;
  const perScope = scopes.map(([name, block]) => ({
    name,
    itemCount: block.item_count ?? agg.item_count,
    rows: new Map(
      scopeMetricRows(
        stage,
        block[stage] as MetricBag | undefined,
        block.coverage?.[stage],
        block.item_count,
      ).map((row) => [row.def.key, row]),
    ),
  }));
  const definitions = new Map<string, MetricDef>();
  for (const scope of perScope) {
    for (const row of scope.rows.values()) {
      if (!definitions.has(row.def.key)) definitions.set(row.def.key, row.def);
    }
  }
  const ordered = [...definitions.values()];

  return (
    <div className="panel" style={{ marginBottom: "1rem" }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
        <h3 className="panel-title">Metrics by benchmark profile</h3>
        <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
          {STAGE_ORDER.map((key) => (
            <button
              key={key}
              type="button"
              className={`btn btn-sm ${stage === key ? "btn-primary" : "btn-ghost"}`}
              onClick={() => setStage(key)}
            >
              {STAGE_LABEL[key]}
            </button>
          ))}
        </div>
      </div>
      <div style={{ padding: "0.75rem 1rem" }}>
        {ordered.length === 0 ? (
          <span className="muted">No profile metrics for {STAGE_LABEL[stage]} yet.</span>
        ) : (
          <div className="repo-table-wrap">
            <table className="repo-table" style={{ width: "100%" }}>
              <thead>
                <tr>
                  <th>Metric</th>
                  {perScope.map((scope) => (
                    <th key={scope.name}>
                      {scope.name === "core"
                        ? "Core profile"
                        : scope.name === "strategy"
                          ? "Strategy profile"
                          : scope.name}
                      {scope.itemCount !== undefined ? ` · ${scope.itemCount} rows` : ""}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {ordered.map((def) => (
                  <tr key={def.key}>
                    <td title={def.description}>
                      <div style={{ fontSize: "0.8rem" }}>{def.label}</div>
                      <div style={{ fontSize: "0.64rem", color: "var(--muted, #94a3b8)", fontFamily: "monospace" }}>
                        {def.key}
                      </div>
                    </td>
                    {perScope.map((scope) => {
                      const row = scope.rows.get(def.key);
                      if (!row) {
                        return (
                          <td key={scope.name} className="muted" style={{ fontSize: "0.78rem" }}>
                            —
                          </td>
                        );
                      }
                      return (
                        <td key={scope.name} style={{ verticalAlign: "top" }}>
                          <div
                            className="mono"
                            style={{
                              fontSize: "0.82rem",
                              color: row.value === undefined ? "var(--warning, #f59e0b)" : undefined,
                            }}
                          >
                            {row.value === undefined ? "Not scored" : formatMetricValue(def.key, row.value)}
                          </div>
                          <div style={{ fontSize: "0.65rem", color: "var(--muted, #94a3b8)" }}>
                            {row.skipReason
                              ? row.value === undefined
                                ? skipReasonLabel(row.skipReason)
                                : `${row.coverage ?? "—"}/${scope.itemCount ?? "?"} rows · Partial: ${skipReasonLabel(row.skipReason)}`
                              : `${row.coverage ?? "—"}/${scope.itemCount ?? "?"} rows`}
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

interface PipelineStores {
  collection: string | null;
  embedding: string | null;
  sparse: string | null;
  opensearch: string | null;
  pgSchema: string | null;
  pgTable: string | null;
}

/**
 * The stores a pipeline's own turns read.
 *
 * A Knowledge-Product-backed pipeline leaves `qdrant_collection` and `embedding_model` empty,
 * because its stores live on the product's destinations, one per destination type. Reading the
 * legacy field would evaluate the service default collection instead of the pipeline's own,
 * which retrieves nothing and scores zero for a reason that has nothing to do with the pipeline.
 */
function pipelineStores(pipeline: PipelineRecord | null): PipelineStores {
  const product = pipeline?.knowledge_product;
  if (!product) {
    return {
      collection: pipeline?.qdrant_collection ?? null,
      embedding: pipeline?.embedding_model ?? null,
      sparse: pipeline?.sparse_embedding_model ?? null,
      opensearch: null as string | null,
      pgSchema: null as string | null,
      pgTable: null as string | null,
    };
  }
  const enabled = (destinationType: string) =>
    (product.destinations ?? []).find(
      (d) => d.destination_type === destinationType && d.enabled,
    );
  const name = (destinationType: string) => {
    const found = enabled(destinationType);
    return found ? destinationStoreLabel(found) : null;
  };
  const relational = enabled("relational_pgvector");
  const imageVision = pipeline?.rag_strategy === "image_vision";
  // The vector collection and the search index are stores; the sparse field is a model.
  return {
    collection: name("vector_qdrant"),
    embedding:
      (imageVision ? product.image_embedding_model : product.text_embedding_model) ??
      product.text_embedding_model ??
      null,
    sparse: product.sparse_embedding_model ?? null,
    opensearch: name("lexical_opensearch"),
    pgSchema: name("relational_pgvector"),
    pgTable: relational ? ((relational.config?.table_name as string) ?? null) : null,
  };
}

/** The retrieval label that matches a knowledge-product strategy. */
function retrievalModeForPipeline(pipeline: PipelineRecord, stores: PipelineStores): string {
  if (pipeline.rag_strategy === "structured") return "structured SQL";
  if (pipeline.rag_strategy === "lexical") return "sparse";
  if (["hybrid", "self_rag", "corrective", "adaptive"].includes(pipeline.rag_strategy)) {
    if (stores.collection && stores.opensearch) return "hybrid";
    if (stores.opensearch) return "sparse";
    return "dense";
  }
  return "dense";
}

function strategyConfigSummary(pipeline: PipelineRecord): string | null {
  const cfg = pipeline.strategy_config;
  if (pipeline.rag_strategy === "self_rag" || pipeline.rag_strategy === "corrective") {
    const parts = [`relevance threshold ${cfg?.relevance_threshold ?? "service default"}`];
    if (pipeline.rag_strategy === "self_rag") {
      parts.push(`max revisions ${cfg?.self_rag_max_revisions ?? 1}`);
    }
    return parts.join(" · ");
  }
  if (pipeline.rag_strategy === "adaptive") {
    return [
      `rounds ${cfg?.adaptive_max_retrieval_rounds ?? 2}`,
      `direct answer ${(cfg?.adaptive_allow_direct_answer ?? true) ? "on" : "off"}`,
      `router ${cfg?.adaptive_router_model ?? "service default"}`,
    ].join(" · ");
  }
  return null;
}

/**
 * The pipeline under test, stated rather than offered.
 *
 * A run measures this pipeline as it stands, so the page shows its configuration and
 * gives no control over the retrieval settings. One line states what the run will
 * read: the pipeline's own settings, which the run carries, with the deployment's
 * values filling any gap the record leaves.
 */
function PipelineSummary({
  pipeline,
  stores,
  defaults,
  templates,
  guardrails,
  memoryEnabled,
  memoryTtl,
  memoryReason,
}: {
  pipeline: PipelineRecord;
  stores: PipelineStores;
  defaults: EvalPipelineDefaults | null;
  templates: PromptTemplate[];
  guardrails: GuardrailsConfig[];
  memoryEnabled: boolean | null;
  memoryTtl: number | null;
  memoryReason: string | null;
}) {
  const product = pipeline.knowledge_product;
  const model = pipeline.model_settings;
  const templateName = pipeline.prompt_template_id
    ? templates.find((t) => t.id === pipeline.prompt_template_id)?.name || "set (name unavailable)"
    : "service default";
  const guardrailsName = pipeline.guardrails_config_id
    ? guardrails.find((g) => g.id === pipeline.guardrails_config_id)?.name ||
      "set (name unavailable)"
    : "none";
  const sampling = [
    model?.temperature != null ? `temperature ${model.temperature}` : null,
    model?.top_p != null ? `top_p ${model.top_p}` : null,
    model?.max_tokens != null ? `max_tokens ${model.max_tokens}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const strategySettings = strategyConfigSummary(pipeline);
  const structured = pipeline.rag_strategy === "structured";
  const usesLexical = ["lexical", "hybrid", "self_rag", "corrective", "adaptive"].includes(
    pipeline.rag_strategy,
  );
  const usesVector = !["lexical", "structured"].includes(pipeline.rag_strategy);
  const rows: [string, string][] = [
    ["Strategy", pipeline.rag_strategy],
    ...((strategySettings ? [["Strategy settings", strategySettings]] : []) as [
      string,
      string,
    ][]),
    ["Chat model", pipeline.chat_model || "service default"],
    ["Sampling", sampling || "service default"],
    ["Prompt template", templateName],
    ["Guardrails", guardrailsName],
    ["Knowledge product", product?.name || "none"],
    ["Modality", pipeline.modality || "text"],
    [
      // Stated before a dataset is picked, because it is what decides whether a multi-turn
      // dataset can run at all.
      "Memory",
      memoryEnabled
        ? `enabled · ${memoryTtl ?? "—"} s TTL`
        : `none · ${memoryReason ?? "the Knowledge Product has no enabled Redis destination"}`,
    ],
    [
      "Chunking",
      `${product?.chunk_strategy || "—"} · ${pipeline.chunk_size} size / ${pipeline.chunk_overlap} overlap`,
    ],
    [
      // The pipeline's own settings, because the run carries them. The deployment fills
      // a gap only where the record has none to give, which is what a pipeline written
      // before those columns existed looks like.
      "Retrieval",
      structured
        ? `structured SQL over ${
            stores.pgSchema && stores.pgTable
              ? `${stores.pgSchema}.${stores.pgTable}`
              : "the service schema"
          }`
        : `${retrievalModeForPipeline(pipeline, stores)} · ${
            pipeline.retrieve_limit ?? defaults?.retrieve_limit ?? "—"
          } chunks read · ${
            pipeline.rerank_enabled ?? defaults?.rerank_enabled ?? true
              ? `rerank on (${pipeline.rerank_model ?? defaults?.rerank_model ?? "default"}), top ${
                  pipeline.rerank_top_k ?? defaults?.top_k ?? "—"
                } reach the prompt`
              : "rerank off, all of them reach the prompt"
          }`,
    ],
    ...(usesVector
      ? ([
          ["Dense store", stores.collection || "service default collection"],
          [
            pipeline.rag_strategy === "image_vision"
              ? "Image embedding model"
              : "Embedding model",
            stores.embedding || "service default",
          ],
        ] as [string, string][])
      : []),
    ...(usesLexical
      ? ([
          [
            "Lexical store",
            stores.opensearch
              ? `${stores.opensearch}${stores.sparse ? ` · sparse ${stores.sparse}` : ""}`
              : "none",
          ],
        ] as [string, string][])
      : []),
    ...(structured
      ? ([
          [
            "Relational store",
            stores.pgSchema && stores.pgTable ? `${stores.pgSchema}.${stores.pgTable}` : "none",
          ],
        ] as [string, string][])
      : []),
  ];

  return (
    <div
      className="muted"
      style={{
        display: "grid",
        gridTemplateColumns: "auto 1fr",
        gap: "0.3rem 0.9rem",
        fontSize: "0.8rem",
        border: "1px solid rgba(255,255,255,0.08)",
        borderRadius: 6,
        padding: "0.7rem 0.8rem",
      }}
    >
      <div style={{ gridColumn: "1 / -1" }}>
        <strong>{pipeline.name}</strong>
        {pipeline.description ? <span> · {pipeline.description}</span> : null}
      </div>
      {rows.map(([label, value]) => (
        <Fragment key={label}>
          <span>{label}</span>
          <span className="mono">{value}</span>
        </Fragment>
      ))}
    </div>
  );
}

export default function GoldenEvaluationsPage() {
  // Only the profiles the Dataset Validator linked to the selected pipeline appear here.
  // They come from both authors: a synthetic profile and a manual profile.
  const [profiles, setProfiles] = useState<OfflineProfile[]>([]);
  const [profileId, setProfileId] = useState<string | null>(null);
  const [coreProfileId, setCoreProfileId] = useState<string | null>(null);
  const [profileSource, setProfileSource] = useState<ProfileSource>("synthetic");
  const [kind, setKind] = useState<DatasetKind>("single_turn");
  const [pipelines, setPipelines] = useState<PipelineRecord[]>([]);
  const [pipelineId, setPipelineId] = useState("");
  // The retrieval settings a run uses. They come from the deployment, not from this
  // page: a run measures the selected pipeline as it stands, so the page shows them
  // and offers no control over them.
  const [pipelineDefaults, setPipelineDefaults] = useState<EvalPipelineDefaults | null>(null);
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  const [guardrails, setGuardrails] = useState<GuardrailsConfig[]>([]);
  const [runs, setRuns] = useState<EvalRunResponse[]>([]);
  const [runsCount, setRunsCount] = useState(0);
  const [page, setPage] = useState(0);
  const [selectedRun, setSelectedRun] = useState<EvalRunResponse | null>(null);
  const [baselineId, setBaselineId] = useState("");
  const [baselineAgg, setBaselineAgg] = useState<Agg | null>(null);
  const [sampleSeed, setSampleSeed] = useState("");
  const [retrieveLimitOverride, setRetrieveLimitOverride] = useState("");
  const [rerankOverride, setRerankOverride] = useState("");
  const [topKOverride, setTopKOverride] = useState("");
  const [promptTemplateOverride, setPromptTemplateOverride] = useState("");
  const [evaluationTier, setEvaluationTier] = useState<"standard" | "fast" | "deep">("standard");
  const [rowConcurrency, setRowConcurrency] = useState(4);
  const [comparison, setComparison] = useState<RunComparisonResponse | null>(null);

  const navigate = useNavigate();

  // The backend reads the stage breakdown from the stored row metrics when it builds the run
  // response, so this follows the current attribution rules rather than a value frozen at
  // write time. Empty until at least one row scores.
  const runDiagnosis = useMemo<RunDiagnosis | null>(() => {
    const d = selectedRun?.diagnosis as RunDiagnosis | undefined;
    return d && "stage_counts" in d ? d : null;
  }, [selectedRun]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // How many rows of the evaluation set to run, and whether the built-in set is being fetched.
  const [rowsToTest, setRowsToTest] = useState(3);
  // Empty means the service default judge. The dropdown still offers "Service default" so
  // the choice is visible rather than implicit.
  const [judgeModel, setJudgeModel] = useState("");
  const [judgeModels, setJudgeModels] = useState<{ id: string; label: string }[]>([]);
  // Whether the selected pipeline's Knowledge Product has session memory, and why not. Null
  // while the answer is unknown, which is not the same as a definite "none".
  const [memoryEnabled, setMemoryEnabled] = useState<boolean | null>(null);
  const [memoryTtl, setMemoryTtl] = useState<number | null>(null);
  const [memoryReason, setMemoryReason] = useState<string | null>(null);
  // What the chosen dataset can score. Fetched when the dataset changes, so a row that
  // cannot score a stage is visible before the run spends minutes on it.
  const [coverage, setCoverage] = useState<DatasetCoveragePreview | null>(null);
  const [coreCoverage, setCoreCoverage] = useState<DatasetCoveragePreview | null>(null);

  const selectedPipeline = useMemo(
    () => pipelines.find((p) => p.id === pipelineId) || null,
    [pipelines, pipelineId],
  );
  const activePipelineSlug = selectedPipeline?.slug ?? null;
  const selectedProductId =
    selectedPipeline?.knowledge_product?.id ?? selectedPipeline?.knowledge_product_id ?? null;
  const productTemplates = useMemo(
    () =>
      templates.filter(
        (template) =>
          !selectedProductId || template.knowledge_product_id === selectedProductId,
      ),
    [templates, selectedProductId],
  );

  useEffect(() => {
    setPromptTemplateOverride("");
  }, [selectedProductId]);

  const effectiveJudgeModel =
    judgeModel || pipelineDefaults?.judge_model || selectedPipeline?.chat_model || "";
  const judgeSameAsGenerator = Boolean(
    effectiveJudgeModel &&
      selectedPipeline?.chat_model &&
      effectiveJudgeModel === selectedPipeline.chat_model,
  );

  // What the selected pipeline actually reads, and how large the selected set is.
  const stores = useMemo(() => pipelineStores(selectedPipeline), [selectedPipeline]);
  const selectedProfile = useMemo(() => {
    const profile = profiles.find((p) => p.id === profileId) ?? null;
    return profile &&
      profile.profileType === "strategy" &&
      profile.source === profileSource &&
      profile.pipelineSlug === selectedPipeline?.slug
      ? profile
      : null;
  }, [profiles, profileId, profileSource, selectedPipeline?.slug]);
  const selectedCoreProfile = useMemo(() => {
    const profile = profiles.find((p) => p.id === coreProfileId) ?? null;
    return profile &&
      profile.profileType === "core" &&
      profile.source === profileSource
      ? profile
      : null;
  }, [profiles, coreProfileId, profileSource]);
  const coreProfilesForSource = useMemo(
    () =>
      profiles.filter(
        (profile) => profile.profileType === "core" && profile.source === profileSource,
      ),
    [profiles, profileSource],
  );
  const strategyProfilesForSource = useMemo(
    () =>
      profiles.filter(
        (profile) =>
          profile.profileType === "strategy" &&
          profile.source === profileSource &&
          Boolean(selectedPipeline?.slug) &&
          profile.pipelineSlug === selectedPipeline?.slug,
      ),
    [profiles, profileSource, selectedPipeline?.slug],
  );
  const datasetSummary = (profile: OfflineProfile): string => {
    const single = profile.datasets.find((dataset) => dataset.kind === "single_turn");
    const multi = profile.datasets.find((dataset) => dataset.kind === "multi_turn");
    const parts = [
      single ? `${single.row_count ?? 0} single` : null,
      multi ? `${multi.row_count ?? 0} multi` : null,
    ].filter(Boolean);
    return parts.length > 0 ? parts.join(" · ") : "No active datasets";
  };

  // The newest upload of each kind. The API returns them newest first, so the first match
  // is the dataset a run uses.
  const datasetsByKind = useMemo(() => {
    const map: Record<DatasetKind, DatasetProfileFile[]> = { single_turn: [], multi_turn: [] };
    for (const file of selectedProfile?.datasets ?? []) {
      (map[file.kind] ?? map.single_turn).push(file);
    }
    return map;
  }, [selectedProfile]);
  const coreDatasetsByKind = useMemo(() => {
    const map: Record<DatasetKind, DatasetProfileFile[]> = { single_turn: [], multi_turn: [] };
    for (const file of selectedCoreProfile?.datasets ?? []) {
      (map[file.kind] ?? map.single_turn).push(file);
    }
    return map;
  }, [selectedCoreProfile]);

  const chosenDataset = datasetsByKind[kind][0] ?? null;
  const selectedDatasetId = chosenDataset?.dataset_id ?? null;
  const selectedDatasetCount = chosenDataset?.row_count ?? 0;
  const chosenCoreDataset = coreDatasetsByKind[kind][0] ?? null;
  const selectedCoreDatasetId = chosenCoreDataset?.dataset_id ?? null;
  const selectedCoreDatasetCount = chosenCoreDataset?.row_count ?? 0;

  const kindAvailable = (option: DatasetKind) =>
    datasetsByKind[option].length > 0 && coreDatasetsByKind[option].length > 0;

  useEffect(() => {
    if (kindAvailable(kind)) return;
    if (kindAvailable("single_turn")) setKind("single_turn");
    else if (kindAvailable("multi_turn")) setKind("multi_turn");
  }, [kind, datasetsByKind, coreDatasetsByKind]);

  useEffect(() => {
    let cancelled = false;
    const load = async (
      id: string | null,
      setter: (next: DatasetCoveragePreview | null) => void,
    ) => {
      if (!id) {
        setter(null);
        return;
      }
      try {
        const next = await getDatasetCoverage(id);
        if (!cancelled) setter(next);
      } catch {
        if (!cancelled) setter(null);
      }
    };
    void load(selectedDatasetId, setCoverage);
    void load(selectedCoreDatasetId, setCoreCoverage);
    return () => {
      cancelled = true;
    };
  }, [selectedDatasetId, selectedCoreDatasetId]);

  // The field starts at 3 for every profile and keeps whatever the user types. The same
  // count is sampled from Core and from the strategy profile in one paired run.
  const effectiveRows = Math.min(
    rowsToTest,
    selectedDatasetCount || rowsToTest,
    selectedCoreDatasetCount || rowsToTest,
  );

  // A multi-turn run drives the pipeline's session memory, so the page has to know whether
  // the selected pipeline has one. Only an assistant pipeline can: the memory lives on its
  // Knowledge Product's Redis destination, and no other pipeline reads a product at all.
  useEffect(() => {
    let cancelled = false;
    const slug = selectedPipeline?.slug;
    if (!selectedPipeline?.is_assistant || !slug) {
      setMemoryEnabled(false);
      setMemoryTtl(null);
      setMemoryReason("This pipeline is not an assistant pipeline, so it has no session memory.");
      return;
    }
    void getAssistant(slug)
      .then((config) => {
        if (cancelled) return;
        setMemoryEnabled(config.session_memory?.enabled ?? false);
        setMemoryTtl(config.session_memory?.ttl_seconds ?? null);
        setMemoryReason(config.session_memory?.reason ?? null);
      })
      .catch(() => {
        if (cancelled) return;
        // An unreachable probe must not block a single-turn run, so it reads as "no memory".
        setMemoryEnabled(false);
        setMemoryTtl(null);
        setMemoryReason("Could not read this pipeline's session memory setting.");
      });
    return () => {
      cancelled = true;
    };
  }, [selectedPipeline]);

  // The reasons a run is refused, each computed before the button is pressed.
  const strategy = selectedPipeline?.rag_strategy ?? "";
  const strategyBlocked = Boolean(selectedPipeline) && !EVALUABLE_STRATEGIES.includes(strategy);
  const datasetBlocked = kind === "multi_turn" && memoryEnabled === false;
  const pairBlocked =
    Boolean(selectedPipeline) &&
    (!selectedCoreProfile ||
      !selectedDatasetId ||
      !selectedCoreDatasetId ||
      selectedDatasetCount === 0 ||
      selectedCoreDatasetCount === 0);
  const blockMessage = strategyBlocked
    ? `This page cannot evaluate the '${strategy}' strategy.`
    : datasetBlocked
      ? MEMORY_BLOCK_MESSAGE
      : selectedPipeline && !selectedCoreProfile
        ? `No ${profileSource} Core profile exists for this Knowledge Product. Create one on Synthetic Datasets or Uploaded Datasets first.`
        : selectedPipeline && !selectedProfile
          ? "Select a strategy profile linked to this pipeline; every run evaluates Core and strategy profiles together."
          : pairBlocked
            ? "Both the Core profile and the strategy profile need an active dataset of the chosen kind."
            : null;

  const loadProfiles = useCallback(async (pipeline: PipelineRecord | null, source: ProfileSource) => {
    const slug = pipeline?.slug ?? null;
    // A Core profile belongs to the Knowledge Product; a strategy profile belongs to the
    // selected pipeline. Both stay inside the selected pipeline's Knowledge Product.
    const productId =
      pipeline?.knowledge_product?.id ?? pipeline?.knowledge_product_id ?? null;
    if (!slug && !productId) {
      setProfiles([]);
      setProfileId(null);
      setCoreProfileId(null);
      return;
    }
    const [synthetic, manual] = await Promise.all([listSyntheticProfiles(), listUploadedProfiles()]);
    const matches = (profile: {
      knowledge_product_id?: string | null;
      pipeline_slug?: string | null;
      profile_type?: "core" | "strategy";
    }) => {
      if ((profile.profile_type ?? "core") === "strategy") {
        return (
          Boolean(slug) &&
          profile.pipeline_slug === slug &&
          (!productId || profile.knowledge_product_id === productId)
        );
      }
      return Boolean(productId) && profile.knowledge_product_id === productId;
    };
    const linked = [
      ...synthetic
        .filter(matches)
        .map((profile) => ({
          id: profile.id,
          name: profile.name,
          description: profile.description,
          source: "synthetic" as const,
          profileType: profile.profile_type ?? ("core" as const),
          pipelineSlug: profile.pipeline_slug ?? null,
          pipelineName: profile.pipeline_name ?? null,
          pipelineStrategy: profile.pipeline_strategy ?? null,
        })),
      ...manual
        .filter(matches)
        .map((profile) => ({
          id: profile.id,
          name: profile.name,
          description: profile.description,
          source: "manual" as const,
          profileType: profile.profile_type ?? ("core" as const),
          pipelineSlug: profile.pipeline_slug ?? null,
          pipelineName: profile.pipeline_name ?? null,
          pipelineStrategy: profile.pipeline_strategy ?? null,
        })),
    ].sort((a, b) => a.name.localeCompare(b.name));
    const items = await Promise.all(
      linked.map(async (profile) => {
        const detail =
          profile.source === "synthetic"
            ? await getSyntheticProfile(profile.id)
            : await getUploadedProfile(profile.id);
        const active = detail.versions.find((version) => version.is_active) ?? detail.versions[0];
        return {
          ...profile,
          versionNo: active?.version_no ?? null,
          datasets: (active?.datasets ?? []).map((dataset) => ({
            dataset_id: dataset.id,
            kind: dataset.kind,
            filename: dataset.original_filename ?? null,
            format: dataset.source_format ?? null,
            row_count: dataset.row_count,
            bucket: null,
            key: null,
            created_at: dataset.created_at,
          })),
        };
      }),
    );
    setProfiles(items);
    const withRows = items.filter((profile) => profile.datasets.length > 0);
    setCoreProfileId((prev) => {
      const previous = prev ? items.find((profile) => profile.id === prev) : null;
      if (
        previous &&
        previous.profileType === "core" &&
        previous.source === source
      ) {
        return previous.id;
      }
      const preferredCore =
        withRows.find(
          (profile) => profile.profileType === "core" && profile.source === source,
        ) ??
        items.find((profile) => profile.profileType === "core" && profile.source === source);
      return preferredCore?.id ?? null;
    });
    setProfileId((prev) => {
      const previous = prev ? items.find((profile) => profile.id === prev) : null;
      const compatible =
        previous &&
        previous.profileType === "strategy" &&
        previous.source === source &&
        Boolean(slug) &&
        previous.pipelineSlug === slug;
      if (compatible && previous) return previous.id;
      // A paired run needs a strategy profile linked to this pipeline and the chosen source.
      const preferredStrategy =
        withRows.find(
          (profile) =>
            profile.profileType === "strategy" &&
            profile.source === source &&
            Boolean(slug) &&
            profile.pipelineSlug === slug,
        ) ??
        items.find(
          (profile) =>
            profile.profileType === "strategy" &&
            profile.source === source &&
            Boolean(slug) &&
            profile.pipelineSlug === slug,
        );
      return preferredStrategy?.id ?? null;
    });
  }, []);

  const loadRuns = useCallback(async (pipelineSlug: string, pageIndex: number) => {
    const res = await listPipelineRuns(pipelineSlug, {
      skip: pageIndex * PAGE_SIZE,
      limit: PAGE_SIZE,
    });
    setRuns(res.items || []);
    setRunsCount(res.count || 0);
  }, []);

  const refresh = useCallback(async () => {
    setError(null);
    try {
      const pipes = await listPipelines();
      setPipelines(pipes);
      setPipelineId((prev) => prev || pipes[0]?.id || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load golden evaluations");
    } finally {
    }
  }, []);

  // Core profiles are shared by the Knowledge Product; strategy profiles are narrowed
  // to the selected pipeline and the chosen synthetic/manual source.
  useEffect(() => {
    void loadProfiles(selectedPipeline ?? null, profileSource).catch((err) =>
      setError(err instanceof Error ? err.message : "Failed to load dataset profiles"),
    );
  }, [selectedPipeline, profileSource, loadProfiles]);

  useEffect(() => {
    if (!selectedPipeline || profiles.length === 0) return;
    if (profiles.some((profile) => profile.source === profileSource)) return;
    const alternative: ProfileSource = profileSource === "synthetic" ? "manual" : "synthetic";
    if (profiles.some((profile) => profile.source === alternative)) {
      setProfileSource(alternative);
    }
  }, [selectedPipeline, profiles, profileSource]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // The judge list comes from the same proxy catalog the Pipelines page uses. A failure here
  // leaves the list empty, which means every run uses the service default rather than failing.
  useEffect(() => {
    let cancelled = false;
    void getLiteLLMModels("chat")
      .then((models) => {
        if (!cancelled) setJudgeModels(models);
      })
      .catch(() => {
        if (!cancelled) setJudgeModels([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // What a run will use, and the names of the prompt template and guardrails config the
  // selected pipeline points at. A failure here costs the detail line and the two names, and
  // must not stop a run, so every call is caught on its own.
  useEffect(() => {
    let cancelled = false;
    void getEvalPipelineDefaults()
      .then((defaults) => {
        if (!cancelled) setPipelineDefaults(defaults);
      })
      .catch(() => {
        if (!cancelled) setPipelineDefaults(null);
      });
    void listPromptTemplates()
      .then((res) => {
        if (!cancelled) setTemplates(res.items || []);
      })
      .catch(() => {
        if (!cancelled) setTemplates([]);
      });
    void listGuardrailsConfigs()
      .then((res) => {
        if (!cancelled) setGuardrails(res.items || []);
      })
      .catch(() => {
        if (!cancelled) setGuardrails([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // The Runs panel is pipeline-scoped: every run made on the selected pipeline,
  // regardless of which dataset/profile/kind the run used.
  useEffect(() => {
    setSelectedRun(null);
    setBaselineId("");
    setBaselineAgg(null);
    setComparison(null);
    setPage(0);
  }, [activePipelineSlug]);

  useEffect(() => {
    if (!activePipelineSlug) {
      setRuns([]);
      setRunsCount(0);
      return;
    }
    let cancelled = false;
    void listPipelineRuns(activePipelineSlug, {
      skip: page * PAGE_SIZE,
      limit: PAGE_SIZE,
    })
      .then((res) => {
        if (cancelled) return;
        setRuns(res.items || []);
        setRunsCount(res.count || 0);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load runs");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activePipelineSlug, page]);

  // The id, not the run object. The tick is what replaces the object, so depending on the
  // object would tear the interval down and rebuild it on every tick, and a slow reply could
  // land after the user picked another run and put the old one back.
  const activeRunId =
    selectedRun && selectedRun.status !== "completed" && selectedRun.status !== "failed"
      ? selectedRun.run_id
      : null;

  // Follow a run while it works. The worker writes one row at a time and the run response
  // carries a stage breakdown read from those rows, so refreshing both here is what makes
  // the triad fill in as the run progresses rather than only at the end.
  useEffect(() => {
    if (!activeRunId) return;
    const id = window.setInterval(async () => {
      try {
        const updated = await getEvaluationRun(activeRunId);
        setSelectedRun(updated);
        if (activePipelineSlug) await loadRuns(activePipelineSlug, page);
      } catch {
        /* ignore transient poll errors */
      }
    }, 2500);
    return () => window.clearInterval(id);
  }, [activeRunId, activePipelineSlug, page, loadRuns]);

  const selectedRunId = selectedRun?.run_id ?? null;
  const selectedRunCompleted = selectedRun?.status === "completed";
  useEffect(() => {
    if (!baselineId || !selectedRunId || !selectedRunCompleted) {
      setComparison(null);
      return;
    }
    let alive = true;
    void compareEvaluationRuns(selectedRunId, baselineId)
      .then((res) => {
        if (alive) setComparison(res);
      })
      .catch(() => {
        if (alive) setComparison(null);
      });
    return () => {
      alive = false;
    };
  }, [baselineId, selectedRunId, selectedRunCompleted]);

  const totalPages = Math.max(1, Math.ceil(runsCount / PAGE_SIZE));



  async function onStartRun() {
    if (!selectedDatasetId || !selectedCoreDatasetId || !selectedPipeline?.slug) {
      setError("Select a pipeline with both a Core profile and a strategy profile dataset");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const parsedRetrieveLimit =
        retrieveLimitOverride.trim() === ""
          ? null
          : Math.trunc(Number(retrieveLimitOverride));
      const parsedTopK =
        topKOverride.trim() === "" ? null : Math.trunc(Number(topKOverride));
      if (
        (parsedRetrieveLimit !== null &&
          (!Number.isFinite(parsedRetrieveLimit) ||
            parsedRetrieveLimit < 1 ||
            parsedRetrieveLimit > 256)) ||
        (parsedTopK !== null &&
          (!Number.isFinite(parsedTopK) || parsedTopK < 1 || parsedTopK > 256))
      ) {
        setError("Retrieval overrides must be between 1 and 256.");
        return;
      }
      // The backend resolves the pipeline's strategy, stores, retrieval settings,
      // models, prompt and session memory from pipeline_slug. Only explicit
      // overrides travel here, so a pipeline edited elsewhere cannot leave a stale
      // copy in this request.
      const created = await createEvaluationRun(selectedDatasetId, {
        pipeline_slug: selectedPipeline.slug,
        // The runner samples this count from each paired dataset, so send the clamped
        // count the page displays for both Core and strategy.
        sample_size: effectiveRows,
        seed:
          sampleSeed.trim() === "" || !Number.isFinite(Number(sampleSeed))
            ? null
            : Math.trunc(Number(sampleSeed)),
        evaluation_tier: evaluationTier,
        deep_judge_metrics: evaluationTier === "deep",
        row_concurrency: rowConcurrency,
        // Empty means the service default judge.
        judge_model: judgeModel || null,
        // One run scores the strategy profile and the Core profile together.
        paired_dataset_id: selectedCoreDatasetId,
        ...(parsedRetrieveLimit !== null ? { retrieve_limit: parsedRetrieveLimit } : {}),
        ...(parsedTopK !== null ? { top_k: parsedTopK } : {}),
        ...(rerankOverride ? { rerank_enabled: rerankOverride === "on" } : {}),
        ...(promptTemplateOverride ? { prompt_template_id: promptTemplateOverride } : {}),
      });
      const run = await getEvaluationRun(created.run_id);
      setSelectedRun(run);
      setPage(0);
      await loadRuns(selectedPipeline.slug, 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start run");
    } finally {
      setBusy(false);
    }
  }

  async function onPickBaseline(id: string) {
    setBaselineId(id);
    if (!id) {
      setBaselineAgg(null);
      return;
    }
    try {
      const run = await getEvaluationRun(id);
      setBaselineAgg((run.aggregate_metrics || {}) as Agg);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load the baseline run");
      setBaselineAgg(null);
    }
  }

  async function onSelectRun(run: EvalRunResponse) {
    setSelectedRun(run);
    setBaselineId("");
    setBaselineAgg(null);
    setComparison(null);
    if (run.status === "completed") {
      try {
        const fresh = await getEvaluationRun(run.run_id);
        setSelectedRun(fresh);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load run details");
      }
    }
  }

  const agg = (selectedRun?.aggregate_metrics || {}) as Agg;

  const categoryEntries = Object.entries(agg.categories || {});
  const selectableBaselines = selectedRun
    ? runs.filter(
        (run) =>
          run.run_id !== selectedRun.run_id &&
          run.dataset_id === selectedRun.dataset_id,
      )
    : [];

  return (
    <div className="page">
      <PageHeader
        title="Offline Evaluation"
        description="Pick a pipeline configuration, run a random sample of the evaluation set through it, and read the retrieval, rerank and generation scores."
        breadcrumbs={[
          { label: "Overview", to: "/" },
          { label: "Offline Evaluation" },
        ]}
        actions={
          <>
            <ArchivedLink section="offline-evaluation" />
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                // The pipeline list and the profiles both change outside this page, so one
                // click has to reload both or a newly linked profile never appears.
                void refresh();
                void loadProfiles(selectedPipeline ?? null, profileSource);
                if (selectedPipeline?.slug) {
                  void loadRuns(selectedPipeline.slug, page).catch((err) =>
                    setError(err instanceof Error ? err.message : "Failed to load runs"),
                  );
                }
              }}
              disabled={busy}
            >
              Refresh
            </button>
          </>
        }
      />

      {error && (
        <div className="alert alert-error" style={{ marginBottom: "1rem" }}>
          {error}
        </div>
      )}

      <div className="panel" style={{ marginBottom: "1rem" }}>
        <div className="panel-header">
          <h3 className="panel-title">Pipeline</h3>
        </div>
        <div style={{ padding: "1rem", display: "grid", gap: "0.75rem" }}>
          <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
            Pipeline configuration
            <select
              className="input"
              value={pipelineId}
              onChange={(e) => setPipelineId(e.target.value)}
            >
              {pipelines.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} · {p.rag_strategy}
                  {p.knowledge_product ? ` · ${p.knowledge_product.name}` : ""}
                </option>
              ))}
            </select>
          </label>
          {selectedPipeline && (
            <PipelineSummary
              pipeline={selectedPipeline}
              stores={stores}
              defaults={pipelineDefaults}
              templates={templates}
              guardrails={guardrails}
              memoryEnabled={memoryEnabled}
              memoryTtl={memoryTtl}
              memoryReason={memoryReason}
            />
          )}
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1.2fr) minmax(0, 1fr)", gap: "1rem", marginBottom: "1rem" }}>
        <div className="panel">
          <div className="panel-header" style={{ gap: "0.5rem", flexWrap: "wrap" }}>
            <h3 className="panel-title">Dataset profile</h3>
          </div>
          <div style={{ padding: "1rem", display: "grid", gap: "1rem" }}>
            {!selectedPipeline ? (
              <p className="muted" style={{ margin: 0, fontSize: "0.85rem", lineHeight: 1.5 }}>
                Select a pipeline configuration to see its Knowledge Product&apos;s Core profile
                and the strategy profiles linked to that pipeline.
              </p>
            ) : (
              <>
                <div className="dv-source" role="group" aria-label="Profile author">
                  {(["synthetic", "manual"] as ProfileSource[]).map((option) => (
                    <button
                      key={option}
                      type="button"
                      className={`dv-source-opt${
                        profileSource === option ? " dv-source-opt--on" : ""
                      }`}
                      aria-pressed={profileSource === option}
                      onClick={() => setProfileSource(option)}
                    >
                      {option === "synthetic" ? "Synthetic profiles" : "Manual profiles"}
                    </button>
                  ))}
                </div>

                <div className="dv-contents">
                  <h4 className="dv-contents-title">
                    Core profile ·{" "}
                    {selectedPipeline.knowledge_product?.name ??
                      selectedPipeline.knowledge_product_id}
                  </h4>
                  {coreProfilesForSource.length === 0 ? (
                    <p className="muted" style={{ margin: 0, fontSize: "0.78rem", lineHeight: 1.5 }}>
                      No {profileSource} Core profile exists for this Knowledge Product yet.
                      Create one on {profileSource === "synthetic" ? "Synthetic" : "Uploaded"}{" "}
                      Datasets.
                    </p>
                  ) : (
                    <div className="sd-cards" style={{ marginTop: 0 }}>
                      {coreProfilesForSource.map((profile) => (
                        <button
                          key={profile.id}
                          type="button"
                          className="sd-card"
                          onClick={() => setCoreProfileId(profile.id)}
                          style={{
                            textAlign: "left",
                            borderColor:
                              selectedCoreProfile?.id === profile.id
                                ? "var(--accent, #6366f1)"
                                : undefined,
                          }}
                        >
                          <span className="sd-card-name">{profile.name}</span>
                          <span className="sd-card-kp">
                            Core profile ·{" "}
                            {profile.source === "synthetic" ? "Synthetic" : "Manual"}
                          </span>
                          <span className="sd-card-kp">
                            {profile.description ?? "No description"}
                          </span>
                          <span className="sd-card-kp">
                            Active version {profile.versionNo ? `v${profile.versionNo}` : "—"} ·{" "}
                            {datasetSummary(profile)}
                          </span>
                          <span className="sd-card-foot">
                            <span className="sd-card-count">
                              {profile.datasets.length > 0
                                ? `${profile.datasets.length} dataset${
                                    profile.datasets.length === 1 ? "" : "s"
                                  }`
                                : "No datasets"}
                            </span>
                            <span className="sd-card-open">
                              {selectedCoreProfile?.id === profile.id
                                ? "Selected"
                                : "Use core profile"}
                            </span>
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="dv-contents">
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: "0.75rem",
                      flexWrap: "wrap",
                    }}
                  >
                    <h4 className="dv-contents-title">
                      Strategy profiles linked to {selectedPipeline.name}
                    </h4>
                  </div>
                  {strategyProfilesForSource.length === 0 ? (
                    <p className="muted" style={{ margin: 0, fontSize: "0.78rem", lineHeight: 1.5 }}>
                      No {profileSource} strategy profile is linked to this pipeline for this
                      Knowledge Product yet.
                    </p>
                  ) : (
                    <div className="sd-cards" style={{ marginTop: 0 }}>
                      {strategyProfilesForSource.map((profile) => (
                        <button
                          key={profile.id}
                          type="button"
                          className="sd-card"
                          onClick={() => setProfileId(profile.id)}
                          style={{
                            textAlign: "left",
                            borderColor:
                              selectedProfile?.id === profile.id
                                ? "var(--accent, #6366f1)"
                                : undefined,
                          }}
                        >
                          <span className="sd-card-name">{profile.name}</span>
                          <span className="sd-card-kp">
                            Strategy profile · {selectedPipeline.name}
                          </span>
                          <span className="sd-card-kp">
                            {profile.description ?? "No description"}
                          </span>
                          <span className="sd-card-kp">
                            Active version {profile.versionNo ? `v${profile.versionNo}` : "—"} ·{" "}
                            {datasetSummary(profile)}
                          </span>
                          <span className="sd-card-foot">
                            <span className="sd-card-count">
                              {profile.datasets.length > 0
                                ? `${profile.datasets.length} dataset${
                                    profile.datasets.length === 1 ? "" : "s"
                                  }`
                                : "No datasets"}
                            </span>
                            <span className="sd-card-open">
                              {selectedProfile?.id === profile.id ? "Selected" : "Use profile"}
                            </span>
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}

            {selectedCoreProfile && selectedProfile && (
              <p className="muted" style={{ margin: 0, fontSize: "0.78rem", lineHeight: 1.5 }}>
                <strong>Paired run:</strong> Core: {selectedCoreProfile.name} (
                {selectedCoreDatasetCount || "—"} available) + Strategy: {selectedProfile.name} (
                {selectedDatasetCount || "—"} available). One click evaluates both profiles with
                the same run configuration.
              </p>
            )}

            <div style={{ display: "grid", gap: "0.5rem" }}>
              {(Object.keys(KIND_LABEL) as DatasetKind[]).map((option) => {
                const files = datasetsByKind[option];
                const coreFiles = coreDatasetsByKind[option];
                const available = files.length > 0 && coreFiles.length > 0;
                const checked = kind === option && available;
                return (
                  <label
                    key={option}
                    style={{
                      display: "flex",
                      gap: "0.5rem",
                      alignItems: "flex-start",
                      padding: "0.5rem 0.6rem",
                      borderRadius: 6,
                      border: `1px solid ${checked ? "var(--accent, #6366f1)" : "var(--border)"}`,
                      opacity: available ? 1 : 0.5,
                      cursor: available ? "pointer" : "not-allowed",
                    }}
                  >
                    <input
                      type="radio"
                      name="dataset-kind"
                      value={option}
                      checked={checked}
                      disabled={!available || !selectedProfile || !selectedCoreProfile}
                      onChange={() => setKind(option)}
                      style={{ marginTop: 2 }}
                    />
                    <span style={{ display: "grid", gap: "0.1rem" }}>
                      <span style={{ fontSize: "0.85rem" }}>{KIND_LABEL[option]}</span>
                      <span className="muted" style={{ fontSize: "0.72rem" }}>
                        {available
                          ? `${files[0].row_count ?? "?"} strategy + ${
                              coreFiles[0].row_count ?? "?"
                            } core rows · ${files[0].filename ?? "dataset"} + ${
                              coreFiles[0].filename ?? "dataset"
                            }`
                          : "Both profiles need an active dataset of this kind"}
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>

            {[
              { label: "Core profile", value: coreCoverage, testId: "dataset-coverage-core" },
              { label: "Strategy profile", value: coverage, testId: "dataset-coverage" },
            ].map(
              ({ label, value, testId }) =>
                value && (
                  <div
                    key={label}
                    data-testid={testId}
                    style={{ display: "grid", gap: "0.4rem" }}
                  >
                    <span className="muted" style={{ fontSize: "0.72rem", lineHeight: 1.5 }}>
                      {label} coverage · {value.rows_with_expected_sources}/{value.items_total}{" "}
                      sources · {value.rows_with_reference_contexts}/{value.items_total}{" "}
                      reference contexts · {value.rows_with_ground_truth}/{value.items_total}{" "}
                      answers
                    </span>
                    {value.warnings.map((warning) => (
                      <div
                        key={`${label}-${warning}`}
                        className="alert alert-warn"
                        style={{ fontSize: "0.75rem", lineHeight: 1.5, margin: 0 }}
                      >
                        {warning}
                      </div>
                    ))}
                  </div>
                ),
            )}
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Run configuration</h3>
            <span className="fabric-meta">Applies to Core and strategy profiles</span>
          </div>
          <div style={{ padding: "1rem", display: "grid", gap: "0.75rem" }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.75rem", maxWidth: 420 }}>
              <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                Rows to test (Core + strategy)
                <input
                  className="input"
                  type="number"
                  min={1}
                  max={500}
                  value={rowsToTest}
                  onChange={(e) => setRowsToTest(Math.max(1, Number(e.target.value) || 1))}
                  style={{ width: 110 }}
                />
              </label>
              <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                Sample seed (optional)
                <input
                  className="input"
                  type="number"
                  placeholder="random"
                  value={sampleSeed}
                  onChange={(e) => setSampleSeed(e.target.value)}
                  style={{ width: 160 }}
                />
              </label>
            </div>
            <details style={{ fontSize: "0.8rem" }}>
              <summary className="muted" style={{ cursor: "pointer" }}>
                Optional fair-comparison overrides
              </summary>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: "0.75rem",
                  marginTop: "0.6rem",
                  maxWidth: 520,
                }}
              >
                <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                  Retrieval count override
                  <input
                    className="input"
                    type="number"
                    min={1}
                    max={256}
                    placeholder={String(selectedPipeline?.retrieve_limit ?? "")}
                    value={retrieveLimitOverride}
                    onChange={(e) => setRetrieveLimitOverride(e.target.value)}
                  />
                </label>
                <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                  Rerank top K override
                  <input
                    className="input"
                    type="number"
                    min={1}
                    max={256}
                    placeholder={String(selectedPipeline?.rerank_top_k ?? "")}
                    value={topKOverride}
                    onChange={(e) => setTopKOverride(e.target.value)}
                  />
                </label>
                <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                  Rerank override
                  <select
                    className="input"
                    value={rerankOverride}
                    onChange={(e) => setRerankOverride(e.target.value)}
                  >
                    <option value="">Pipeline setting</option>
                    <option value="on">On</option>
                    <option value="off">Off</option>
                  </select>
                </label>
                <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                  Prompt template override
                  <select
                    className="input"
                    value={promptTemplateOverride}
                    onChange={(e) => setPromptTemplateOverride(e.target.value)}
                  >
                    <option value="">Pipeline default</option>
                    {productTemplates.map((template) => (
                      <option key={template.id} value={template.id}>
                        {template.name}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <p className="muted" style={{ fontSize: "0.72rem", margin: "0.5rem 0 0" }}>
                Leave blank to use the selected pipeline. Use identical overrides across pipelines
                to compare RAG strategies fairly.
              </p>
            </details>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.75rem", maxWidth: 640 }}>
              <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                Evaluation tier
                <select
                  className="input"
                  value={evaluationTier}
                  onChange={(e) =>
                    setEvaluationTier(e.target.value as "standard" | "fast" | "deep")
                  }
                >
                  <option value="standard">Standard — core metrics</option>
                  <option value="fast">Fast — no LLM judge</option>
                  <option value="deep">Deep audit — extra judges</option>
                </select>
              </label>
              <label className="muted" style={{ display: "grid", gap: "0.25rem" }}>
                Parallel rows
                <input
                  className="input"
                  type="number"
                  min={1}
                  max={16}
                  value={rowConcurrency}
                  onChange={(e) =>
                    setRowConcurrency(Math.min(16, Math.max(1, Number(e.target.value) || 1)))
                  }
                  style={{ width: 110 }}
                />
              </label>
            </div>
            <p className="muted" style={{ fontSize: "0.75rem", margin: 0 }}>
              {effectiveRows} row{effectiveRows === 1 ? "" : "s"} from Core and {effectiveRows}{" "}
              from the strategy profile ({effectiveRows * 2} total), chosen at random. A fixed
              sample seed reproduces the same row sets for baseline comparisons. Each row costs
              one retrieval, one generation and one scoring pass.
              {effectiveRows < rowsToTest
                ? " One profile has fewer rows than requested, so both datasets run their available rows up to that limit."
                : ""}
            </p>
            <p className="muted" style={{ fontSize: "0.75rem", margin: 0 }}>
              <strong>Standard</strong> runs the complete core metric suite (retrieval, reranking,
              lexical context metrics, RAG triad, faithfulness, correctness, strategy and custom
              checks). <strong>Fast</strong> runs deterministic and lexical checks only and records
              every skipped LLM metric as <code>tier_fast</code>. <strong>Deep audit</strong> adds
              context entity recall, context utilization and noise sensitivity. Parallel rows
              control throughput; lower it for a rate-limited judge endpoint.
            </p>
            {/* The backend resolves the pipeline's own settings from pipeline_slug. The
                fair-comparison overrides above are the only retrieval settings this page can
                send, and the evaluator runs through RAGPipeline.chat so reasoning-pattern
                branches are scored rather than skipped. */}
            <label className="muted" style={{ display: "grid", gap: "0.25rem", maxWidth: 320 }}>
              LLM-as-a-judge (optional)
              <select
                className="input"
                value={judgeModel}
                onChange={(e) => setJudgeModel(e.target.value)}
              >
                <option value="">Service default</option>
                {judgeModels.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>
            <p className="muted" style={{ fontSize: "0.75rem", margin: 0 }}>
              The model that grades faithfulness, answer relevancy, correctness and the
              retrieval scores. A stronger judge is slower and costs more; the same judge across
              two runs is what makes their scores comparable.
            </p>
            {judgeSameAsGenerator && (
              <div className="alert alert-warn" style={{ fontSize: "0.75rem", margin: 0 }}>
                This judge matches the pipeline's chat model. Use a separate judge for release
                decisions or cross-strategy comparisons to avoid self-preference bias; change
                it in the dropdown above.
              </div>
            )}
            {selectedPipeline?.guardrails_config_id && (
              <div className="alert alert-warn" style={{ fontSize: "0.75rem", margin: 0 }}>
                Offline Evaluation does not apply this pipeline's guardrails config. It measures
                retrieval, reranking, prompt and generation; use Guard Evaluation for the
                guardrail path.
              </div>
            )}
            {blockMessage && (
              <div className="alert alert-warn" style={{ fontSize: "0.8rem", margin: 0 }}>
                {blockMessage}
              </div>
            )}
            <button
              type="button"
              className="btn btn-primary"
              disabled={
                busy ||
                !selectedDatasetId ||
                !selectedCoreDatasetId ||
                !pipelineId ||
                strategyBlocked ||
                datasetBlocked ||
                pairBlocked
              }
              onClick={() => void onStartRun()}
            >
              {busy
                ? "Running…"
                : `Run evaluation on ${effectiveRows} Core + ${effectiveRows} strategy row${
                    effectiveRows === 1 ? "" : "s"
                  }`}
            </button>
          </div>
        </div>
      </div>

      <div className="panel" style={{ marginBottom: "1rem" }}>
        <div className="panel-header">
          <h3 className="panel-title">Runs</h3>
          {selectedPipeline && (
            <span className="muted" style={{ fontSize: "0.78rem" }}>
              All runs for {selectedPipeline.name}
            </span>
          )}
        </div>
        {!selectedPipeline ? (
          <p className="panel-empty">Select a pipeline to see its evaluation runs.</p>
        ) : runs.length === 0 ? (
          <p className="panel-empty">No evaluation runs for this pipeline yet.</p>
        ) : (
          <>
            <div className="repo-table-wrap">
              <table className="repo-table">
                <thead>
                  <tr>
                    <th>Run</th>
                    <th>Status</th>
                    <th>Tier</th>
                    <th>Progress</th>
                    <th>Dataset</th>
                    <th>Created</th>
                    <th>Config</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((run) => (
                    <tr
                      key={run.run_id}
                      onClick={() => void onSelectRun(run)}
                      style={{
                        cursor: "pointer",
                        background:
                          selectedRun?.run_id === run.run_id ? "var(--surface-2, transparent)" : undefined,
                      }}
                    >
                      <td className="mono">{run.run_id.slice(0, 8)}…</td>
                      <td>{run.status}</td>
                      <td>
                        <span
                          style={{
                            fontSize: "0.72rem",
                            padding: "0.1rem 0.4rem",
                            borderRadius: 4,
                            border: "1px solid var(--border)",
                            color:
                              (run.config?.evaluation_tier || "standard") === "fast"
                                ? "var(--warning, #f59e0b)"
                                : "var(--muted, #94a3b8)",
                          }}
                        >
                          {run.config?.evaluation_tier || "standard"}
                        </span>
                      </td>
                      <td className="mono">
                        {run.progress.items_completed}/{run.progress.items_total}
                        {run.progress.items_failed ? ` (${run.progress.items_failed} failed)` : ""}
                      </td>
                      <td className="muted" style={{ fontSize: "0.75rem" }}>
                        {run.config?.primary_dataset_name || `Dataset ${run.dataset_id.slice(0, 8)}…`}
                        {run.config?.paired_dataset_name && (
                          <div>Core: {run.config.paired_dataset_name}</div>
                        )}
                      </td>
                      <td className="muted">
                        {run.created_at ? formatRelativeTime(run.created_at) : "—"}
                      </td>
                      <td className="muted" style={{ fontSize: "0.75rem" }}>
                        {(() => {
                          const routerOn = run.config?.router_enabled;
                          const mode = run.config?.rag_mode || "normal";
                          const loops = run.config?.self_corrective_max_loops ?? 3;
                          const routeLabel = routerOn
                            ? `⚡ Auto (${(run.config?.router_mode || "llm") === "heuristic" ? "heuristic" : "LLM"})`
                            : mode === "self_corrective"
                              ? `🔄 SC (×${loops})`
                              : "🔍 Normal RAG";
                          return (
                            <>
                              {run.config?.retrieval_mode || "—"} · limit {run.config?.retrieve_limit ?? "—"} ·
                              rerank {run.config?.rerank_enabled ? "on" : "off"}
                              {run.config?.generation_model && (
                                <> · <span style={{ fontFamily: "monospace" }}>{run.config.generation_model}</span></>
                              )}
                              {" · "}{routeLabel}
                              {run.config?.paired_dataset_id && <> · paired Core + strategy</>}
                            </>
                          );
                        })()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "0.75rem 1rem",
              }}
            >
              <span className="muted" style={{ fontSize: "0.875rem" }}>
                Page {page + 1} of {totalPages} · {runsCount} runs
              </span>
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={page <= 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                >
                  ◀
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={page + 1 >= totalPages}
                  onClick={() => setPage((p) => p + 1)}
                >
                  ▶
                </button>
              </div>
            </div>
          </>
        )}
      </div>

      {selectedRun && (
        <>
          {/* The triad leads. It is the part that names a stage, so everything below it
              is the evidence for that reading rather than the headline. */}
          <div style={{ marginBottom: "1rem" }}>
            <TriadPanel
              triad={runDiagnosis?.triad ?? {}}
              diagnosis={runDiagnosis}
              unscoredMessage={
                selectedRun.config?.evaluation_tier === "fast"
                  ? "Fast tier skips LLM triad judges. Use Standard for complete core scoring or Deep audit for additional diagnostics."
                  : undefined
              }
            />
          </div>

          <div
            style={{
              display: "flex",
              gap: "0.75rem",
              alignItems: "center",
              marginBottom: "1rem",
              flexWrap: "wrap",
            }}
          >
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => navigate(`/golden-evaluations/runs/${selectedRun.run_id}`)}
            >
              Open full metrics details
            </button>
            <span className="muted" style={{ fontSize: "0.78rem" }}>
              Complete metric table with coverage, skips, confidence intervals and diagnostics,
              plus per-question answers, passages and stage diagnosis.
            </span>
          </div>

              {/* ── Overall KPIs with stage tabs + chart ────────────────── */}
              {selectableBaselines.length > 0 && (
                <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: "0.5rem" }}>
                  <label
                    className="muted"
                    style={{ display: "flex", gap: "0.5rem", alignItems: "center", fontSize: "0.8rem" }}
                  >
                    Compare with
                    <select
                      className="input"
                      value={baselineId}
                      onChange={(e) => void onPickBaseline(e.target.value)}
                    >
                      <option value="">No baseline</option>
                      {selectableBaselines.map((r) => (
                        <option key={r.run_id} value={r.run_id}>
                          Run {r.run_id.slice(0, 8)} · {r.status}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              )}
              <OverallKpis
                agg={agg}
                baseline={baselineAgg}
                comparison={comparison}
                tier={selectedRun.config?.evaluation_tier}
              />

              <StrategyChecks agg={agg} strategy={selectedRun.config?.rag_strategy} />

              <ProfileComparison agg={agg} />

              {/* ── Per-Category KPIs ───────────────────────────────────── */}
              {categoryEntries.length > 0 && (
                <div className="panel" style={{ marginBottom: "1rem" }}>
                  <div className="panel-header">
                    <h3 className="panel-title">Metrics by Category</h3>
                    <span className="muted" style={{ fontSize: "0.8rem" }}>{categoryEntries.length} categories</span>
                  </div>
                  <div style={{ padding: "0.75rem 1rem", display: "grid", gap: "1.25rem" }}>
                    {categoryEntries.map(([cat, catMetrics]) => (
                      <div key={cat}>
                        <div style={{ fontSize: "0.85rem", fontWeight: 600, marginBottom: "0.5rem", display: "flex", gap: "0.5rem", alignItems: "center" }}>
                          <span
                            style={{
                              background: "var(--surface-2, rgba(255,255,255,0.06))",
                              border: "1px solid var(--border)",
                              borderRadius: 4,
                              padding: "0.1rem 0.5rem",
                              fontSize: "0.75rem",
                              fontFamily: "monospace",
                            }}
                          >
                            {cat}
                          </span>
                          <span className="muted" style={{ fontSize: "0.75rem" }}>{catMetrics.item_count ?? 0} items</span>
                        </div>
                        <div style={{ display: "flex", gap: "1rem", flexWrap: "wrap" }}>
                          {(catMetrics.retrieval && Object.keys(catMetrics.retrieval).length > 0) && (
                            <StageKpis
                              title="Retrieval"
                              stage="retrieval"
                              metrics={catMetrics.retrieval}
                              coverage={catMetrics.coverage?.retrieval}
                              itemCount={catMetrics.item_count}
                            />
                          )}
                          {(catMetrics.reranker && Object.keys(catMetrics.reranker).length > 0) && (
                            <StageKpis
                              title="Reranker"
                              stage="reranker"
                              metrics={catMetrics.reranker}
                              coverage={catMetrics.coverage?.reranker}
                              itemCount={catMetrics.item_count}
                            />
                          )}
                          {(catMetrics.generation && Object.keys(catMetrics.generation).length > 0) && (
                            <StageKpis
                              title="Generation"
                              stage="generation"
                              metrics={catMetrics.generation}
                              coverage={catMetrics.coverage?.generation}
                              itemCount={catMetrics.item_count}
                            />
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

        </>
      )
      }
    </div >
  );
}
