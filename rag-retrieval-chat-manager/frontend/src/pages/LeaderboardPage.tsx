import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";

import PageHeader from "../components/PageHeader";
import StatusBadge from "../components/StatusBadge";
import {
  compareLeaderboardRuns,
  getLeaderboardRuns,
  listKnowledgeProducts,
  listPipelines,
  RAG_STRATEGY_LABELS,
  type DatasetKind,
  type KnowledgeProduct,
  type LeaderboardCompareResponse,
  type LeaderboardRunItem,
  type PipelineRecord,
} from "../api";
import {
  allMetrics,
  formatMetricValue,
  headlineMetrics,
  runQualityScores,
  runTotalLatencyMs,
  skipReasonLabel,
  STAGE_LABEL,
  STAGE_ORDER,
  type EvalStage,
  type MetricBag,
  type MetricDef,
  type MetricRow,
  type RunQualityScores,
} from "../utils/evalMetrics";
import { formatRelativeTime } from "../utils/format";

type Agg = {
  retrieval?: MetricBag;
  reranker?: MetricBag;
  generation?: MetricBag;
  coverage?: Record<string, Record<string, number>>;
  scopes?: Record<string, Agg>;
  item_count?: number;
};

type ScopeKey = "overall" | "core" | "strategy";
type SortKey = "overall" | "retrieval" | "reranker" | "generation" | "latency" | "created";
type SortDir = "asc" | "desc";

type ScopeView = {
  aggregate: Agg;
  coverage?: Record<string, Record<string, number>>;
  itemCount?: number;
};

type EnrichedRun = {
  run: LeaderboardRunItem;
  scores: RunQualityScores;
  latencyMs: number | null;
  pipeline: PipelineRecord | null;
};

function toAggregate(value: Record<string, any> | null | undefined): Agg {
  return value && typeof value === "object" ? (value as Agg) : {};
}

function stageBag(agg: Agg, stage: EvalStage): MetricBag | undefined {
  const value = agg[stage];
  return value && typeof value === "object" ? (value as MetricBag) : undefined;
}

function scopeView(agg: Agg, scope: ScopeKey): ScopeView {
  if (scope === "overall") {
    return { aggregate: agg, coverage: agg.coverage, itemCount: agg.item_count };
  }
  const scoped = (agg.scopes?.[scope] ?? {}) as Agg;
  return {
    aggregate: scoped,
    coverage: scoped.coverage,
    itemCount: scoped.item_count ?? agg.item_count,
  };
}

function metricRows(stage: EvalStage, view: ScopeView, includeAll: boolean): MetricRow[] {
  const block = stageBag(view.aggregate, stage);
  const coverage = view.coverage?.[stage];
  if (includeAll) return allMetrics(stage, block, coverage, view.itemCount);
  const rows = headlineMetrics(stage, block, coverage, view.itemCount);
  const seen = new Set(rows.map((row) => row.def.key));
  for (const row of allMetrics(stage, block, coverage, view.itemCount)) {
    if (row.def.kind === "strategy" && !seen.has(row.def.key)) rows.push(row);
  }
  return rows;
}

function scoreTone(value: number | null): string | undefined {
  if (value === null) return undefined;
  if (value >= 0.75) return "var(--success, #34d399)";
  if (value >= 0.5) return "var(--warning, #f59e0b)";
  return "var(--danger, #f87171)";
}

function formatScore(value: number | null): string {
  return value === null ? "—" : value.toFixed(3);
}

function formatDelta(key: string, delta: number | null): string {
  if (delta === null) return "—";
  const sign = delta > 0 ? "+" : "";
  if (key.endsWith("_ms")) return `${sign}${delta.toFixed(0)} ms`;
  return `${sign}${delta.toFixed(3)}`;
}

function formatLatency(value: number | null): string {
  if (value === null) return "—";
  return value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${Math.round(value)} ms`;
}

function strategyLabel(strategy: string | null | undefined): string {
  if (!strategy) return "—";
  return RAG_STRATEGY_LABELS[strategy]?.label ?? strategy;
}

function pipelineLabel(
  run: LeaderboardRunItem,
  pipelineBySlug: Record<string, PipelineRecord | undefined>,
): string {
  return pipelineBySlug[run.pipeline_slug ?? ""]?.name ?? run.pipeline_slug ?? "—";
}

function compareNullable(a: number | null, b: number | null, descending: boolean): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  if (a === b) return 0;
  return descending ? b - a : a - b;
}

function sortMetric(item: EnrichedRun, key: SortKey): number | null {
  if (key === "latency") return item.latencyMs;
  if (key === "created") {
    if (!item.run.created_at) return null;
    const parsed = Date.parse(item.run.created_at);
    return Number.isNaN(parsed) ? null : parsed;
  }
  return item.scores[key];
}

function MetricCell({ row, metricKey }: { row?: MetricRow; metricKey: string }) {
  if (!row) return <span className="muted" style={{ fontSize: "0.78rem" }}>—</span>;
  return (
    <>
      <div
        className="mono"
        style={{
          fontSize: "0.8rem",
          color: row.value === undefined ? "var(--warning, #f59e0b)" : undefined,
        }}
      >
        {row.value === undefined ? "Not scored" : formatMetricValue(metricKey, row.value)}
      </div>
      <div style={{ fontSize: "0.65rem", color: "var(--muted, #94a3b8)" }}>
        {row.skipReason
          ? row.value === undefined
            ? skipReasonLabel(row.skipReason)
            : `${row.coverage ?? "—"} rows · Partial: ${skipReasonLabel(row.skipReason)}`
          : row.coverage !== undefined
            ? `${row.coverage} rows`
            : ""}
      </div>
    </>
  );
}

function MetricComparisonTable({
  baselineAgg,
  candidateAgg,
  comparison,
  stage,
  scope,
  includeAll,
}: {
  baselineAgg: Agg;
  candidateAgg: Agg;
  comparison: LeaderboardCompareResponse;
  stage: EvalStage;
  scope: ScopeKey;
  includeAll: boolean;
}) {
  const baseView = scopeView(baselineAgg, scope);
  const candView = scopeView(candidateAgg, scope);
  const rows: Array<{ def: MetricDef; baseline?: MetricRow; candidate?: MetricRow }> = [];
  const rowIndex: Record<string, number> = {};
  const addRow = (row: MetricRow, side: "baseline" | "candidate") => {
    const existing = rowIndex[row.def.key];
    if (existing === undefined) {
      rowIndex[row.def.key] = rows.length;
      rows.push(side === "baseline" ? { def: row.def, baseline: row } : { def: row.def, candidate: row });
    } else if (side === "baseline") {
      rows[existing].baseline = row;
    } else {
      rows[existing].candidate = row;
    }
  };
  metricRows(stage, baseView, includeAll).forEach((row) => addRow(row, "baseline"));
  metricRows(stage, candView, includeAll).forEach((row) => addRow(row, "candidate"));

  if (!rows.length) {
    return (
      <p className="panel-empty" style={{ padding: "1.5rem 1rem" }}>
        No {includeAll ? "metrics" : "headline or strategy metrics"} recorded for {STAGE_LABEL[stage].toLowerCase()}
        {scope === "overall" ? "" : ` (${scope} profile)`}.
      </p>
    );
  }

  return (
    <div className="repo-table-wrap">
      <table className="repo-table">
        <thead>
          <tr>
            <th>Metric</th>
            <th>Baseline</th>
            <th>Candidate</th>
            <th title="Candidate minus baseline, computed from aggregate means">Δ aggregate</th>
            <th title="Paired bootstrap on dataset rows present in both runs">Paired Δ (matched rows)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ def, baseline, candidate }) => {
            const delta =
              baseline?.value !== undefined && candidate?.value !== undefined
                ? candidate.value - baseline.value
                : null;
            const paired = scope === "overall" ? comparison.stages?.[stage]?.[def.key] : undefined;
            return (
              <tr key={def.key}>
                <td title={def.description} style={{ verticalAlign: "top" }}>
                  <div style={{ fontSize: "0.8rem" }}>{def.label}</div>
                  <div style={{ fontSize: "0.64rem", color: "var(--muted, #94a3b8)", fontFamily: "monospace" }}>
                    {def.key}
                  </div>
                </td>
                <td style={{ verticalAlign: "top" }}>
                  <MetricCell row={baseline} metricKey={def.key} />
                </td>
                <td style={{ verticalAlign: "top" }}>
                  <MetricCell row={candidate} metricKey={def.key} />
                </td>
                <td style={{ verticalAlign: "top" }}>
                  <span className="mono" style={{ fontSize: "0.8rem" }}>
                    {formatDelta(def.key, delta)}
                  </span>
                </td>
                <td style={{ verticalAlign: "top" }}>
                  {paired ? (
                    <>
                      <div className="mono" style={{ fontSize: "0.8rem" }}>
                        {formatDelta(def.key, paired.delta)}
                      </div>
                      <div style={{ fontSize: "0.65rem", color: "var(--muted, #94a3b8)" }}>
                        n={paired.n} · 95% CI {formatMetricValue(def.key, paired.ci95_low)} …{" "}
                        {formatMetricValue(def.key, paired.ci95_high)} · p={paired.p_value.toFixed(3)}
                      </div>
                    </>
                  ) : (
                    <span className="muted" style={{ fontSize: "0.78rem" }}>—</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function RunComparisonPanel({
  comparison,
  pipelineBySlug,
  onSwap,
  onOpenRun,
}: {
  comparison: LeaderboardCompareResponse;
  pipelineBySlug: Record<string, PipelineRecord | undefined>;
  onSwap: () => void;
  onOpenRun: (runId: string) => void;
}) {
  const [stage, setStage] = useState<EvalStage>("retrieval");
  const [scope, setScope] = useState<ScopeKey>("overall");
  const [includeAll, setIncludeAll] = useState(false);

  const baseline = comparison.baseline;
  const candidate = comparison.run;
  const baseAgg = toAggregate(baseline.aggregate_metrics);
  const candAgg = toAggregate(candidate.aggregate_metrics);
  const baseScores = runQualityScores(baseAgg);
  const candScores = runQualityScores(candAgg);

  const scopeOptions: Array<{ key: ScopeKey; label: string }> = [
    { key: "overall", label: "Overall" },
  ];
  if (baseAgg.scopes?.core || candAgg.scopes?.core) {
    scopeOptions.push({ key: "core", label: "Core profile" });
  }
  if (baseAgg.scopes?.strategy || candAgg.scopes?.strategy) {
    scopeOptions.push({ key: "strategy", label: "Strategy profile" });
  }

  const sampleLabel = (run: LeaderboardRunItem): string => {
    const size = run.config?.sample_size;
    const seed = run.config?.seed;
    const base = typeof size === "number" ? `${size} rows` : "all rows";
    return typeof seed === "number" ? `${base} · seed ${seed}` : base;
  };
  const retrievalLabel = (run: LeaderboardRunItem): string => {
    const rerank = run.config?.rerank_enabled ? "on" : "off";
    return `${String(run.config?.retrieval_mode ?? "—")} · limit ${String(
      run.config?.retrieve_limit ?? "—",
    )} · rerank ${rerank}`;
  };
  const createdLabel = (iso: string | null): string => {
    if (!iso) return "—";
    const parsed = new Date(iso);
    return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleString();
  };

  const setupRows: Array<[string, string, string]> = [
    ["Pipeline", pipelineLabel(baseline, pipelineBySlug), pipelineLabel(candidate, pipelineBySlug)],
    ["Strategy", strategyLabel(baseline.rag_strategy), strategyLabel(candidate.rag_strategy)],
    ["Dataset", baseline.dataset_name, candidate.dataset_name],
    ["Core profile dataset", baseline.paired_dataset_name ?? "—", candidate.paired_dataset_name ?? "—"],
    ["Run", `${baseline.run_id.slice(0, 8)}…`, `${candidate.run_id.slice(0, 8)}…`],
    ["Status", baseline.status, candidate.status],
    ["Tier", String(baseline.config?.evaluation_tier ?? "—"), String(candidate.config?.evaluation_tier ?? "—")],
    ["Sample / seed", sampleLabel(baseline), sampleLabel(candidate)],
    ["Retrieval", retrievalLabel(baseline), retrievalLabel(candidate)],
    ["Chat model", String(baseline.config?.generation_model ?? "—"), String(candidate.config?.generation_model ?? "—")],
    ["Judge model", String(baseline.config?.judge_model ?? "service default"), String(candidate.config?.judge_model ?? "service default")],
    ["Created", createdLabel(baseline.created_at), createdLabel(candidate.created_at)],
  ];

  const scoreCards = [
    { label: "Overall", base: baseScores.overall, cand: candScores.overall },
    { label: "Retrieval", base: baseScores.retrieval, cand: candScores.retrieval },
    { label: "Reranker", base: baseScores.reranker, cand: candScores.reranker },
    { label: "Generation", base: baseScores.generation, cand: candScores.generation },
  ];

  return (
    <section className="panel" style={{ marginBottom: "1rem" }} aria-label="Run comparison">
      <div className="panel-header" style={{ flexWrap: "wrap", gap: "0.75rem" }}>
        <div style={{ display: "grid", gap: "0.2rem" }}>
          <h3 className="panel-title">Run comparison</h3>
          <span className="muted" style={{ fontSize: "0.75rem" }}>
            Delta = candidate − baseline. Paired statistics use dataset rows present in both runs.
          </span>
        </div>
        <button type="button" className="btn btn-secondary btn-sm" onClick={onSwap}>
          Swap baseline / candidate
        </button>
      </div>

      <div style={{ padding: "1rem", display: "grid", gap: "1rem" }}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "0.75rem" }}>
          {[
            { role: "Baseline", run: baseline },
            { role: "Candidate", run: candidate },
          ].map(({ role, run }) => (
            <div
              key={role}
              style={{
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "0.75rem",
                display: "grid",
                gap: "0.35rem",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                <span className="muted" style={{ fontSize: "0.68rem", textTransform: "uppercase", letterSpacing: "0.05em" }}>
                  {role}
                </span>
                <StatusBadge status={run.status} />
              </div>
              <strong style={{ fontSize: "0.9rem" }}>{pipelineLabel(run, pipelineBySlug)}</strong>
              <span className="muted" style={{ fontSize: "0.76rem" }}>
                {strategyLabel(run.rag_strategy)} · {run.run_id.slice(0, 8)}…
              </span>
              <span style={{ fontSize: "0.78rem" }} title={run.dataset_name}>{run.dataset_name}</span>
              {run.paired_dataset_name && (
                <span className="muted" style={{ fontSize: "0.72rem" }}>Core: {run.paired_dataset_name}</span>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                style={{ justifySelf: "start", marginTop: "0.2rem" }}
                onClick={() => onOpenRun(run.run_id)}
              >
                Open full metrics details
              </button>
            </div>
          ))}
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: "0.6rem" }}>
          {scoreCards.map((card) => {
            const delta = card.base !== null && card.cand !== null ? card.cand - card.base : null;
            return (
              <div
                key={card.label}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: 8,
                  padding: "0.65rem 0.75rem",
                  display: "grid",
                  gap: "0.2rem",
                }}
              >
                <span className="muted" style={{ fontSize: "0.7rem", textTransform: "uppercase", letterSpacing: "0.04em" }}>
                  {card.label}
                </span>
                <div style={{ display: "flex", gap: "0.35rem", alignItems: "baseline", flexWrap: "wrap" }}>
                  <span className="mono" style={{ color: scoreTone(card.base) }}>{formatScore(card.base)}</span>
                  <span className="muted">→</span>
                  <span className="mono" style={{ color: scoreTone(card.cand) }}>{formatScore(card.cand)}</span>
                </div>
                <span className="muted" style={{ fontSize: "0.72rem" }}>
                  Δ {formatDelta("score", delta)}
                </span>
              </div>
            );
          })}
        </div>

        <div className="repo-table-wrap">
          <table className="repo-table">
            <thead>
              <tr>
                <th>Run setup</th>
                <th>Baseline</th>
                <th>Candidate</th>
              </tr>
            </thead>
            <tbody>
              {setupRows.map(([label, base, cand]) => (
                <tr key={label}>
                  <td className="muted" style={{ fontSize: "0.78rem" }}>{label}</td>
                  <td style={{ fontSize: "0.78rem", overflowWrap: "anywhere" }}>{base}</td>
                  <td style={{ fontSize: "0.78rem", overflowWrap: "anywhere" }}>{cand}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <p className="muted" style={{ fontSize: "0.75rem", margin: 0 }}>
          {comparison.matched_items > 0
            ? `Paired statistics use ${comparison.matched_items} dataset row(s) present in both runs (${comparison.baseline_completed_items} completed baseline / ${comparison.candidate_completed_items} completed candidate).`
            : `These runs share no dataset row IDs (${comparison.baseline_completed_items} completed baseline / ${comparison.candidate_completed_items} completed candidate), so only the aggregate comparison is shown.`}
        </p>

        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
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
          <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", alignItems: "center" }}>
            {scopeOptions.map((option) => (
              <button
                key={option.key}
                type="button"
                className={`btn btn-sm ${scope === option.key ? "btn-primary" : "btn-ghost"}`}
                onClick={() => setScope(option.key)}
              >
                {option.label}
              </button>
            ))}
            <label className="muted" style={{ display: "flex", gap: "0.35rem", alignItems: "center", fontSize: "0.75rem" }}>
              <input
                type="checkbox"
                checked={includeAll}
                onChange={(event) => setIncludeAll(event.target.checked)}
              />
              all metrics
            </label>
          </div>
        </div>

        <MetricComparisonTable
          baselineAgg={baseAgg}
          candidateAgg={candAgg}
          comparison={comparison}
          stage={stage}
          scope={scope}
          includeAll={includeAll}
        />
      </div>
    </section>
  );
}

export default function LeaderboardPage() {
  const navigate = useNavigate();
  const [products, setProducts] = useState<KnowledgeProduct[]>([]);
  const [pipelines, setPipelines] = useState<PipelineRecord[]>([]);
  const [loadingMeta, setLoadingMeta] = useState(true);
  const [metaError, setMetaError] = useState<string | null>(null);
  const [refreshNonce, setRefreshNonce] = useState(0);

  const [productId, setProductId] = useState("");
  const [kind, setKind] = useState<DatasetKind | "">("");
  const [runs, setRuns] = useState<LeaderboardRunItem[]>([]);
  const [loadingRuns, setLoadingRuns] = useState(false);
  const [runsError, setRunsError] = useState<string | null>(null);

  const [sortKey, setSortKey] = useState<SortKey>("overall");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [comparison, setComparison] = useState<LeaderboardCompareResponse | null>(null);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoadingMeta(true);
    Promise.all([listKnowledgeProducts(), listPipelines()])
      .then(([productList, pipelineList]) => {
        if (cancelled) return;
        setProducts(productList);
        setPipelines(pipelineList);
        setMetaError(null);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setMetaError(err instanceof Error ? err.message : "Could not load Knowledge Products.");
      })
      .finally(() => {
        if (!cancelled) setLoadingMeta(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshNonce]);

  const selectedProduct = useMemo(
    () => products.find((product) => product.id === productId) ?? null,
    [products, productId],
  );

  const productPipelines = useMemo(
    () =>
      pipelines
        .filter((pipeline) => pipeline.knowledge_product_id === productId && Boolean(pipeline.slug))
        .sort((a, b) => a.name.localeCompare(b.name)),
    [pipelines, productId],
  );
  const slugsKey = useMemo(
    () =>
      productPipelines
        .map((pipeline) => pipeline.slug)
        .filter((slug): slug is string => Boolean(slug))
        .join("|"),
    [productPipelines],
  );

  const pipelineBySlug = useMemo(() => {
    const bySlug: Record<string, PipelineRecord | undefined> = {};
    for (const pipeline of pipelines) {
      if (pipeline.slug) bySlug[pipeline.slug] = pipeline;
    }
    return bySlug;
  }, [pipelines]);

  useEffect(() => {
    if (!productId || !kind) {
      setRuns([]);
      setLoadingRuns(false);
      setRunsError(null);
      return;
    }
    const slugs = slugsKey ? slugsKey.split("|") : [];
    if (!slugs.length) {
      setRuns([]);
      setLoadingRuns(false);
      setRunsError(null);
      return;
    }
    let cancelled = false;
    setLoadingRuns(true);
    setRunsError(null);
    setSelectedIds([]);
    setComparison(null);
    setCompareError(null);
    getLeaderboardRuns(kind, slugs)
      .then((response) => {
        if (cancelled) return;
        setRuns(response.items || []);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setRuns([]);
        setRunsError(err instanceof Error ? err.message : "Could not load leaderboard runs.");
      })
      .finally(() => {
        if (!cancelled) setLoadingRuns(false);
      });
    return () => {
      cancelled = true;
    };
  }, [productId, kind, slugsKey, refreshNonce]);

  const selectionKey = selectedIds.join("|");
  useEffect(() => {
    const ids = selectionKey ? selectionKey.split("|") : [];
    if (ids.length !== 2) {
      setComparison(null);
      setCompareLoading(false);
      setCompareError(null);
      return;
    }
    let cancelled = false;
    setComparison(null);
    setCompareLoading(true);
    setCompareError(null);
    compareLeaderboardRuns(ids[1], ids[0])
      .then((response) => {
        if (!cancelled) setComparison(response);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setComparison(null);
          setCompareError(err instanceof Error ? err.message : "Could not compare the selected runs.");
        }
      })
      .finally(() => {
        if (!cancelled) setCompareLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectionKey]);

  const enrichedRuns = useMemo<EnrichedRun[]>(
    () =>
      runs.map((run) => ({
        run,
        scores: runQualityScores(run.aggregate_metrics),
        latencyMs: runTotalLatencyMs(run.aggregate_metrics),
        pipeline: pipelineBySlug[run.pipeline_slug ?? ""] ?? null,
      })),
    [runs, pipelineBySlug],
  );

  const sortedRuns = useMemo(() => {
    const sorted = [...enrichedRuns];
    sorted.sort((a, b) => {
      const cmp = compareNullable(
        sortMetric(a, sortKey),
        sortMetric(b, sortKey),
        sortDir === "desc",
      );
      if (cmp !== 0) return cmp;
      const aCreated = a.run.created_at ? Date.parse(a.run.created_at) : 0;
      const bCreated = b.run.created_at ? Date.parse(b.run.created_at) : 0;
      if (aCreated !== bCreated) return bCreated - aCreated;
      return a.run.run_id.localeCompare(b.run.run_id);
    });
    return sorted;
  }, [enrichedRuns, sortKey, sortDir]);

  const directionLabel =
    sortKey === "created"
      ? sortDir === "desc"
        ? "Newest → Oldest"
        : "Oldest → Newest"
      : sortKey === "latency"
        ? sortDir === "asc"
          ? "Fastest → Slowest"
          : "Slowest → Fastest"
        : sortDir === "desc"
          ? "Best → Worst"
          : "Worst → Best";

  function handleProductChange(nextId: string) {
    setProductId(nextId);
    setKind("");
    setRuns([]);
    setSelectedIds([]);
    setComparison(null);
    setRunsError(null);
    setCompareError(null);
  }

  function handleKindChange(nextKind: DatasetKind) {
    setKind(nextKind);
    setSelectedIds([]);
    setComparison(null);
    setCompareError(null);
  }

  function toggleSelection(runId: string) {
    setSelectedIds((previous) => {
      if (previous.includes(runId)) return previous.filter((id) => id !== runId);
      if (previous.length >= 2) return previous;
      return [...previous, runId];
    });
  }

  function handleSortChange(nextKey: SortKey) {
    setSortKey(nextKey);
    setSortDir(nextKey === "latency" ? "asc" : "desc");
  }

  return (
    <div className="page" style={{ maxWidth: "1320px" }}>
      <PageHeader
        title="RAG Performance Leaderboard"
        description="Compare offline evaluation runs across every RAG strategy pipeline linked to one Knowledge Product. Select a product and dataset kind, sort runs best to worst, and pick two runs for a detailed metric comparison."
        breadcrumbs={[
          { label: "Overview", to: "/" },
          { label: "RAG Performance Leaderboard" },
        ]}
        actions={
          <button
            type="button"
            className="btn btn-secondary"
            disabled={loadingMeta || loadingRuns}
            onClick={() => setRefreshNonce((value) => value + 1)}
          >
            Refresh
          </button>
        }
      />

      {metaError && <div className="alert alert-error">{metaError}</div>}

      <div className="panel" style={{ marginBottom: "1rem" }}>
        <div className="panel-header">
          <h3 className="panel-title">Choose benchmark scope</h3>
        </div>
        <div style={{ padding: "1rem", display: "grid", gap: "1rem" }}>
          <label style={{ display: "grid", gap: "0.35rem", fontSize: "0.8rem" }}>
            <span className="muted">Knowledge Product</span>
            <select
              className="input"
              value={productId}
              disabled={loadingMeta}
              onChange={(event) => handleProductChange(event.target.value)}
            >
              <option value="">{loadingMeta ? "Loading Knowledge Products…" : "Select a Knowledge Product…"}</option>
              {products.map((product) => (
                <option key={product.id} value={product.id}>
                  {product.name}
                </option>
              ))}
            </select>
          </label>

          {productId ? (
            <fieldset
              style={{
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "0.75rem 0.9rem",
                margin: 0,
                display: "grid",
                gap: "0.55rem",
              }}
            >
              <legend className="muted" style={{ fontSize: "0.75rem", padding: "0 0.35rem" }}>
                Dataset kind
              </legend>
              <div style={{ display: "flex", gap: "1.25rem", flexWrap: "wrap" }}>
                {(["single_turn", "multi_turn"] as DatasetKind[]).map((option) => (
                  <label key={option} style={{ display: "flex", alignItems: "center", gap: "0.4rem", cursor: "pointer", fontSize: "0.85rem" }}>
                    <input
                      type="radio"
                      name="leaderboard-kind"
                      value={option}
                      checked={kind === option}
                      onChange={() => handleKindChange(option)}
                    />
                    {option === "single_turn" ? "Single-turn runs" : "Multi-turn runs"}
                  </label>
                ))}
              </div>
              <span className="muted" style={{ fontSize: "0.75rem" }}>
                {productPipelines.length
                  ? `${productPipelines.length} pipeline(s) linked to ${selectedProduct?.name ?? "this Knowledge Product"}.`
                  : "No pipelines are linked to this Knowledge Product."}
              </span>
            </fieldset>
          ) : (
            <span className="muted" style={{ fontSize: "0.78rem" }}>
              Pick a Knowledge Product to choose single-turn or multi-turn runs.
            </span>
          )}
        </div>
      </div>

      {productId && !kind && (
        <div className="panel" style={{ marginBottom: "1rem" }}>
          <p className="panel-empty" style={{ padding: "2rem 1rem" }}>
            Choose single-turn or multi-turn runs to load the leaderboard.
          </p>
        </div>
      )}

      {productId && kind && (
        <div className="panel" style={{ marginBottom: "1rem" }}>
          <div className="panel-header" style={{ flexWrap: "wrap", gap: "0.75rem" }}>
            <div style={{ display: "grid", gap: "0.15rem" }}>
              <h3 className="panel-title">Leaderboard</h3>
              <span className="muted" style={{ fontSize: "0.75rem" }}>
                {sortedRuns.length} run(s) · {productPipelines.length} pipeline(s) ·{" "}
                {selectedProduct?.name ?? "Knowledge Product"}
              </span>
            </div>
            <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
              <label className="muted" style={{ display: "flex", gap: "0.4rem", alignItems: "center", fontSize: "0.78rem" }}>
                Sort by
                <select
                  className="input"
                  value={sortKey}
                  onChange={(event) => handleSortChange(event.target.value as SortKey)}
                >
                  <option value="overall">Overall score</option>
                  <option value="retrieval">Retrieval score</option>
                  <option value="reranker">Reranker score</option>
                  <option value="generation">Generation score</option>
                  <option value="latency">Total latency</option>
                  <option value="created">Created</option>
                </select>
              </label>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setSortDir((previous) => (previous === "desc" ? "asc" : "desc"))}
              >
                {directionLabel}
              </button>
            </div>
          </div>

          {loadingRuns ? (
            <p className="panel-empty">Loading runs…</p>
          ) : runsError ? (
            <div style={{ padding: "1rem" }}>
              <div className="alert alert-error" style={{ margin: 0 }}>{runsError}</div>
            </div>
          ) : productPipelines.length === 0 ? (
            <p className="panel-empty">No pipelines are linked to this Knowledge Product.</p>
          ) : sortedRuns.length === 0 ? (
            <p className="panel-empty">
              No {kind === "single_turn" ? "single-turn" : "multi-turn"} runs found for this Knowledge Product.
            </p>
          ) : (
            <>
              <div className="repo-table-wrap">
                <table className="repo-table">
                  <thead>
                    <tr>
                      <th aria-label="Select for comparison" />
                      <th>Rank</th>
                      <th>Pipeline</th>
                      <th>Dataset</th>
                      <th title="Mean of scored headline quality metrics across stages">Overall</th>
                      <th>Retrieval</th>
                      <th>Reranker</th>
                      <th>Generation</th>
                      <th>Total latency</th>
                      <th>Status</th>
                      <th>Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sortedRuns.map(({ run, scores, latencyMs, pipeline }, index) => {
                      const selected = selectedIds.includes(run.run_id);
                      const disabled = !selected && selectedIds.length >= 2;
                      return (
                        <tr
                          key={run.run_id}
                          style={{ background: selected ? "var(--surface-2, rgba(255,255,255,0.04))" : undefined }}
                        >
                          <td>
                            <input
                              type="checkbox"
                              checked={selected}
                              disabled={disabled}
                              aria-label={`Select run ${run.run_id} for comparison`}
                              title={
                                disabled
                                  ? "Two runs are already selected; uncheck one to pick another."
                                  : "Select this run for comparison"
                              }
                              onChange={() => toggleSelection(run.run_id)}
                            />
                          </td>
                          <td className="mono">{index + 1}</td>
                          <td>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              style={{ padding: "0.15rem 0.35rem", height: "auto", textAlign: "left" }}
                              onClick={() => navigate(`/golden-evaluations/runs/${run.run_id}`)}
                              title="Open full run details"
                            >
                              <strong>{pipeline?.name ?? run.pipeline_slug ?? "Unknown pipeline"}</strong>
                            </button>
                            <div className="muted" style={{ fontSize: "0.7rem" }}>
                              {strategyLabel(run.rag_strategy)} · {run.run_id.slice(0, 8)}…
                            </div>
                          </td>
                          <td style={{ maxWidth: 280 }} title={run.dataset_name}>
                            <div style={{ fontSize: "0.78rem", overflowWrap: "anywhere" }}>{run.dataset_name}</div>
                            {run.paired_dataset_name && (
                              <div className="muted" style={{ fontSize: "0.68rem", overflowWrap: "anywhere" }}>
                                Core: {run.paired_dataset_name}
                              </div>
                            )}
                          </td>
                          <td className="mono">
                            <span style={{ color: scoreTone(scores.overall) }}>{formatScore(scores.overall)}</span>
                          </td>
                          <td className="mono">
                            <span style={{ color: scoreTone(scores.retrieval) }}>{formatScore(scores.retrieval)}</span>
                          </td>
                          <td className="mono">
                            <span style={{ color: scoreTone(scores.reranker) }}>{formatScore(scores.reranker)}</span>
                          </td>
                          <td className="mono">
                            <span style={{ color: scoreTone(scores.generation) }}>{formatScore(scores.generation)}</span>
                          </td>
                          <td className="mono">{formatLatency(latencyMs)}</td>
                          <td>
                            <StatusBadge status={run.status} />
                            <div className="muted" style={{ fontSize: "0.68rem", marginTop: "0.15rem" }}>
                              {run.progress.items_completed}/{run.progress.items_total}
                              {run.progress.items_failed ? ` · ${run.progress.items_failed} failed` : ""}
                            </div>
                          </td>
                          <td className="muted" style={{ fontSize: "0.75rem", whiteSpace: "nowrap" }}>
                            {run.created_at ? formatRelativeTime(run.created_at) : "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="muted" style={{ margin: 0, padding: "0.65rem 1.1rem", fontSize: "0.72rem", lineHeight: 1.5, borderTop: "1px solid var(--border-muted)" }}>
                Overall score is the mean of available stage quality scores; each stage score is the mean of its
                scored headline quality metrics (latency, tokens and signed MRR gain excluded). Select two runs
                (first = baseline, second = candidate) to compare.
              </p>
            </>
          )}
        </div>
      )}

      {compareLoading && (
        <div className="panel" style={{ marginBottom: "1rem" }}>
          <p className="panel-empty" style={{ padding: "1.5rem 1rem" }}>Loading run comparison…</p>
        </div>
      )}
      {compareError && <div className="alert alert-error">{compareError}</div>}
      {comparison && !compareLoading && (
        <RunComparisonPanel
          key={`${comparison.baseline.run_id}:${comparison.run.run_id}`}
          comparison={comparison}
          pipelineBySlug={pipelineBySlug}
          onSwap={() =>
            setSelectedIds((previous) =>
              previous.length === 2 ? [previous[1], previous[0]] : previous,
            )
          }
          onOpenRun={(runId) => navigate(`/golden-evaluations/runs/${runId}`)}
        />
      )}
    </div>
  );
}
