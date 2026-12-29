import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import {
  type EvalRunItemRow,
  type EvalRunResponse,
  type RunDiagnosis,
  getEvaluationRun,
  listEvaluationRunItems,
} from "../api";
import TriadPanel, { STAGE_TONE, stageLabel } from "../components/TriadPanel";
import {
  type EvalStage,
  type MetricBag,
  STAGE_LABEL,
  STAGE_ORDER,
  allMetrics,
  formatMetricValue,
  headlineMetrics,
  metricAuxiliary,
  metricDefFor,
  skipReasonLabel,
  strategyCheckKeys,
} from "../utils/evalMetrics";

/**
 * One evaluation run, in full.
 *
 * The top of the page answers "is this pipeline good" with the stage diagnosis and
 * configuration. The Full metrics details tab is the complete, grouped metric view
 * (headline first, diagnostics optional). The Question rows tab answers "where is it
 * bad": each row opens to its answer, expected answer, retrieved passages and row metrics.
 */

const POLL_MS = 5000;

type ScopeBlock = {
  retrieval?: MetricBag;
  reranker?: MetricBag;
  generation?: MetricBag;
  coverage?: Record<string, Record<string, number>>;
  item_count?: number;
};

type RunAggregate = ScopeBlock & {
  judge_failures?: number;
  judge_error_rate?: number | null;
  scopes?: Record<string, ScopeBlock>;
};

function parseRunId(pathname: string): string | null {
  const m = pathname.match(/^\/golden-evaluations\/runs\/([^/]+)/);
  return m ? m[1] : null;
}

function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString();
}

function duration(from: string | null, to: string | null): string {
  if (!from) return "—";
  const start = new Date(from).getTime();
  const end = to ? new Date(to).getTime() : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end)) return "—";
  const s = Math.max(0, Math.round((end - start) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

/** A row's own reading, with the sentence that justifies it. */
function RowDiagnosis({ item }: { item: EvalRunItemRow }) {
  const stage = item.diagnosis?.stage ?? "unknown";
  const tone = STAGE_TONE[stage] ?? STAGE_TONE.unknown;
  return (
    <div style={{ display: "grid", gap: "0.35rem" }}>
      <span className="status-badge" style={{ background: `${tone}22`, color: tone, justifySelf: "start" }}>
        {stageLabel(stage)}
      </span>
      {item.diagnosis?.reason && (
        <span style={{ fontSize: "0.72rem", color: "#94a3b8", lineHeight: 1.45 }}>{item.diagnosis.reason}</span>
      )}
    </div>
  );
}

/** The three numbers on one line, coloured, so the table stays scannable. */
function MiniTriad({ item }: { item: EvalRunItemRow }) {
  const cells: Array<[string, number | null | undefined]> = [
    ["CR", item.triad?.context_relevance],
    ["GR", item.triad?.response_groundedness],
    ["AR", item.triad?.answer_relevancy],
  ];
  return (
    <div style={{ display: "flex", gap: "0.5rem" }}>
      {cells.map(([label, value]) => (
        <span key={label} title={label} style={{ fontSize: "0.72rem", color: "#94a3b8" }}>
          {label}
          <strong
            style={{
              marginLeft: 3,
              color:
                value == null ? "#64748b" : value >= 0.7 ? "#34d399" : value >= 0.5 ? "#fbbf24" : "#f87171",
            }}
          >
            {value == null ? "—" : value.toFixed(2)}
          </strong>
        </span>
      ))}
    </div>
  );
}

function ChunkList({
  title,
  chunks,
  tone,
}: {
  title: string;
  chunks: Array<Record<string, unknown>>;
  tone: string;
}) {
  if (!chunks.length) {
    return (
      <div style={{ fontSize: "0.75rem", color: "#64748b" }}>
        {title}: none
      </div>
    );
  }
  return (
    <div style={{ display: "grid", gap: "0.4rem" }}>
      <div style={{ fontSize: "0.75rem", fontWeight: 700, color: tone }}>
        {title} ({chunks.length})
      </div>
      {chunks.slice(0, 8).map((c, i) => (
        <div
          key={i}
          style={{
            fontSize: "0.72rem",
            color: "#cbd5e1",
            lineHeight: 1.5,
            background: "rgba(15,23,42,0.55)",
            border: "1px solid rgba(148,163,184,0.14)",
            borderRadius: 6,
            padding: "0.45rem 0.6rem",
          }}
        >
          <div style={{ color: "#64748b", marginBottom: 3 }}>
            {String(c.file_name ?? c.source_id ?? "chunk")}
            {c.page_index != null ? ` · page ${Number(c.page_index) + 1}` : ""}
            {c.rerank_score != null ? ` · score ${Number(c.rerank_score).toFixed(3)}` : ""}
          </div>
          {String(c.content ?? c.text ?? "").slice(0, 320) || "(no text)"}
        </div>
      ))}
      {chunks.length > 8 && (
        <div style={{ fontSize: "0.7rem", color: "#64748b" }}>and {chunks.length - 8} more</div>
      )}
    </div>
  );
}

function MetricBlock({
  title,
  stage,
  metrics,
}: {
  title: string;
  stage: EvalStage;
  metrics: MetricBag | null | undefined;
}) {
  const block = metrics || ({} as MetricBag);
  const headline = headlineMetrics(stage, block);
  const all = allMetrics(stage, block);
  if (!all.length) return null;
  const skipped = all.filter((row) => row.skipReason);
  return (
    <div style={{ display: "grid", gap: "0.35rem", minWidth: 0 }}>
      <div style={{ fontSize: "0.7rem", fontWeight: 700, color: "#94a3b8" }}>{title}</div>
      {headline.length > 0 ? (
        <div style={{ display: "flex", gap: "0.3rem 0.9rem", flexWrap: "wrap" }}>
          {headline.map(({ def, value, skipReason }) => (
            <span key={def.key} title={def.description} style={{ fontSize: "0.7rem", color: "#64748b" }}>
              {def.label}{" "}
              <strong
                className="mono"
                style={{ color: value === undefined ? "#fbbf24" : "#cbd5e1" }}
              >
                {value === undefined ? "—" : formatMetricValue(def.key, value)}
              </strong>
              {skipReason && (
                <span style={{ color: "#fbbf24" }}> · {skipReasonLabel(skipReason)}</span>
              )}
            </span>
          ))}
        </div>
      ) : (
        <span style={{ fontSize: "0.7rem", color: "#64748b" }}>No headline metrics for this block.</span>
      )}
      <details style={{ fontSize: "0.68rem", color: "#64748b" }}>
        <summary style={{ cursor: "pointer" }}>
          All row metrics ({all.length}){skipped.length ? ` · ${skipped.length} skipped` : ""}
        </summary>
        <div style={{ display: "grid", gap: "0.2rem", marginTop: "0.35rem" }}>
          {all.map(({ def, value, skipReason }) => (
            <span key={def.key} style={{ display: "flex", justifyContent: "space-between", gap: "0.75rem" }}>
              <span>{def.label}</span>
              <span className="mono" style={{ color: value === undefined ? "#fbbf24" : "#cbd5e1" }}>
                {value === undefined ? skipReasonLabel(skipReason) || "Not scored" : formatMetricValue(def.key, value)}
              </span>
            </span>
          ))}
        </div>
      </details>
    </div>
  );
}

function RowMetrics({ item }: { item: EvalRunItemRow }) {
  return (
    <div
      className="panel"
      style={{
        padding: "0.65rem 0.75rem",
        display: "grid",
        gap: "0.7rem",
        gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))",
      }}
    >
      <MetricBlock title="Retrieval" stage="retrieval" metrics={item.retrieval_metrics} />
      <MetricBlock title="Reranker" stage="reranker" metrics={item.rerank_metrics} />
      <MetricBlock title="Generation" stage="generation" metrics={item.generation_metrics} />
    </div>
  );
}

/** Complete, grouped metric table for one run; raw stats stay under Diagnostics. */
function FullMetricsPanel({ run }: { run: EvalRunResponse }) {
  const agg = (run.aggregate_metrics || {}) as RunAggregate;
  const scopeKeys = Object.keys(agg.scopes || {});
  const [scope, setScope] = useState<string>("overall");
  const [stage, setStage] = useState<EvalStage>("retrieval");
  const [query, setQuery] = useState("");
  const [showDiagnostics, setShowDiagnostics] = useState(false);

  const block: ScopeBlock = scope === "overall" ? agg : agg.scopes?.[scope] || {};
  const stageMetrics = (block[stage] || {}) as MetricBag;
  const coverage = block.coverage?.[stage];
  const itemCount = block.item_count ?? agg.item_count;
  const allRows = allMetrics(stage, stageMetrics, coverage, itemCount);
  if (stage === "generation" && scope === "overall") {
    const seen = new Set(allRows.map((row) => row.def.key));
    for (const key of strategyCheckKeys(run.config?.rag_strategy)) {
      if (!seen.has(key)) {
        allRows.push({
          def: metricDefFor("generation", key),
          value: undefined,
          coverage: undefined,
          skipReason: "not_recorded",
        });
      }
    }
  }
  const needle = query.trim().toLowerCase();
  const rows = allRows.filter(({ def, skipReason }) => {
    // Strategy checks are part of the selected pipeline's evaluation, not
    // optional diagnostics, so keep them visible unless the user asks for
    // the full diagnostics set.
    if (!showDiagnostics && !def.headline && def.kind !== "strategy") return false;
    if (!needle) return true;
    return (
      def.label.toLowerCase().includes(needle) ||
      def.key.toLowerCase().includes(needle) ||
      def.group.toLowerCase().includes(needle) ||
      (skipReason || "").toLowerCase().includes(needle)
    );
  });
  const skippedVisible = rows.filter((row) => row.skipReason).length;

  return (
    <div className="panel" style={{ marginBottom: "1rem" }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: "0.6rem" }}>
        <div>
          <h3 className="panel-title">Full metrics details</h3>
          <span className="muted" style={{ fontSize: "0.72rem" }}>
            {STAGE_LABEL[stage]} · {scope === "overall" ? "Overall" : scope === "core" ? "Core profile" : scope === "strategy" ? "Strategy profile" : scope} ·{" "}
            {rows.length} metrics shown{skippedVisible ? ` · ${skippedVisible} not scored` : ""}
          </span>
        </div>
        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
          <button
            type="button"
            className={`btn btn-sm ${scope === "overall" ? "btn-primary" : "btn-ghost"}`}
            onClick={() => setScope("overall")}
          >
            Overall
          </button>
          {scopeKeys.map((key) => (
            <button
              key={key}
              type="button"
              className={`btn btn-sm ${scope === key ? "btn-primary" : "btn-ghost"}`}
              onClick={() => setScope(key)}
            >
              {key === "core" ? "Core profile" : key === "strategy" ? "Strategy profile" : key}
            </button>
          ))}
        </div>
      </div>
      <div style={{ padding: "0.75rem 1rem", display: "grid", gap: "0.7rem" }}>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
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
          <input
            className="input"
            placeholder="Filter metrics…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ width: 210, marginLeft: "auto", fontSize: "0.8rem" }}
          />
          <label className="muted" style={{ display: "flex", gap: "0.35rem", alignItems: "center", fontSize: "0.75rem" }}>
            <input
              type="checkbox"
              checked={showDiagnostics}
              onChange={(e) => setShowDiagnostics(e.target.checked)}
            />
            diagnostics
          </label>
        </div>
        {run.config?.evaluation_tier === "fast" && (
          <div className="alert alert-warn" style={{ fontSize: "0.78rem" }}>
            Fast tier skipped LLM judge metrics, including RAG triad, faithfulness and correctness.
            Run Standard or Deep to score them.
          </div>
        )}
        {run.status === "running" || run.status === "queued" ? (
          <p className="muted" style={{ fontSize: "0.75rem", margin: 0 }}>
            This run is still {run.status}; metric values and coverage fill in as rows complete.
          </p>
        ) : null}
        {rows.length === 0 ? (
          <div className="panel-empty">
            No metrics match this view.{!showDiagnostics ? " Enable diagnostics to see secondary and performance fields." : ""}
          </div>
        ) : (
          <div className="repo-table-wrap">
            <table className="repo-table" style={{ width: "100%" }}>
              <thead>
                <tr>
                  <th>Metric</th>
                  <th>Value</th>
                  <th>Coverage</th>
                  <th>Status / diagnostics</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ def, value, coverage: covered, skipReason }) => {
                  const aux = metricAuxiliary(stageMetrics, def.key);
                  const hasAux = aux.stderr !== undefined || aux.ciLow !== undefined;
                  return (
                    <tr key={def.key}>
                      <td>
                        <div style={{ fontSize: "0.82rem", color: "#e2e8f0" }} title={def.description}>
                          {def.label}
                        </div>
                        <div style={{ fontSize: "0.66rem", color: "#64748b", fontFamily: "monospace" }}>
                          {def.key} · {def.group}
                        </div>
                      </td>
                      <td className="mono" style={{ fontSize: "0.85rem", color: value === undefined ? "#fbbf24" : "#e2e8f0" }}>
                        {value === undefined ? "—" : formatMetricValue(def.key, value)}
                      </td>
                      <td className="muted" style={{ fontSize: "0.75rem" }}>
                        {covered !== undefined ? `${covered}/${itemCount ?? "?"} rows` : "—"}
                      </td>
                      <td style={{ fontSize: "0.72rem", color: skipReason ? "#fbbf24" : "#94a3b8" }}>
                        {skipReason
                          ? value === undefined
                            ? skipReasonLabel(skipReason)
                            : `Partial · ${skipReasonLabel(skipReason)}`
                          : value === undefined
                            ? "Not scored"
                            : def.headline
                              ? "Complete"
                              : "Diagnostic"}
                        {showDiagnostics && hasAux && (
                          <div className="mono" style={{ fontSize: "0.66rem", color: "#64748b", marginTop: 2 }}>
                            {aux.stderr !== undefined && `± ${aux.stderr.toFixed(3)}`}
                            {aux.ciLow !== undefined && aux.ciHigh !== undefined &&
                              ` · 95% CI [${aux.ciLow.toFixed(3)}, ${aux.ciHigh.toFixed(3)}]`}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export default function EvalRunDetailPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const runId = parseRunId(location.pathname);

  const [run, setRun] = useState<EvalRunResponse | null>(null);
  const [items, setItems] = useState<EvalRunItemRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [openItems, setOpenItems] = useState<Set<string>>(new Set());
  const [onlyProblems, setOnlyProblems] = useState(false);
  const [view, setView] = useState<"metrics" | "rows">("metrics");

  const load = useCallback(async (id: string) => {
    const [r, rows] = await Promise.all([getEvaluationRun(id), listEvaluationRunItems(id)]);
    setRun(r);
    setItems(rows);
  }, []);

  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    const tick = async () => {
      try {
        await load(runId);
        if (!cancelled) setError(null);
      } catch (e: unknown) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not read this run.");
      }
    };
    void tick();
    return () => {
      cancelled = true;
    };
  }, [runId, load]);

  // A running evaluation is worth watching, so the page follows it. The worker writes one
  // row at a time, so a poll picks up each finished row within the interval.
  const active = run?.status === "running" || run?.status === "queued";
  useEffect(() => {
    if (!runId || !active) return;
    const timer = setInterval(() => {
      void load(runId).catch(() => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [runId, active, load]);

  useEffect(() => {
    setOpenItems(new Set());
    setOnlyProblems(false);
    setView("metrics");
    setError(null);
  }, [runId]);

  const diagnosis = useMemo<RunDiagnosis | null>(() => {
    const d = run?.diagnosis as RunDiagnosis | undefined;
    return d && "stage_counts" in d ? d : null;
  }, [run]);

  const shown = useMemo(() => {
    if (!onlyProblems) return items;
    return items.filter((i) => (i.diagnosis?.stage ?? "unknown") !== "healthy");
  }, [items, onlyProblems]);

  if (!runId) {
    return <div className="alert alert-error">No run id in the address.</div>;
  }

  const toggle = (id: string) =>
    setOpenItems((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
        <button className="btn btn-ghost btn-sm" onClick={() => navigate("/golden-evaluations")}>
          ← Offline Evaluation
        </button>
        <h2 style={{ margin: 0, fontSize: "1.15rem" }}>
          Evaluation run {runId.slice(0, 8)}
        </h2>
        {run && (
          <span
            className="status-badge"
            style={{
              background:
                run.status === "failed"
                  ? "rgba(248,113,113,0.15)"
                  : active
                    ? "rgba(56,189,248,0.15)"
                    : "rgba(52,211,153,0.15)",
              color:
                run.status === "failed"
                  ? "#f87171"
                  : active
                    ? "#38bdf8"
                    : "#34d399",
            }}
          >
            {run.status}
          </span>
        )}
        {active && <span className="muted" style={{ fontSize: "0.75rem" }}>refreshing every 5s</span>}
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {run && (
        <div className="panel" style={{ padding: "0.9rem 1.1rem", display: "grid", gap: "0.6rem" }}>
          <div
            style={{
              display: "grid",
              gap: "0.75rem",
              gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
            }}
          >
            <Stat label="Rows done" value={`${run.progress.items_completed} / ${run.progress.items_total}`} />
            <Stat label="Failed" value={String(run.progress.items_failed)} />
            <Stat label="Elapsed" value={duration(run.started_at, run.completed_at)} />
            {typeof run.config?.sample_size === "number" && (
              <Stat
                label="Sample"
                value={`${run.config.sample_size} rows${
                  run.config.seed !== null && run.config.seed !== undefined
                    ? ` · seed ${run.config.seed}`
                    : ""
                }`}
              />
            )}
            <Stat label="Pipeline" value={String(run.config?.rag_strategy ?? "—")} />
            <Stat label="Retrieval" value={String(run.config?.retrieval_mode ?? "—")} />
            <Stat label="Rerank" value={run.config?.rerank_enabled ? "on" : "off"} />
            <Stat label="Chat model" value={String(run.config?.generation_model ?? "—")} />
            <Stat label="Judge" value={String(run.config?.judge_model ?? "service default")} />
            <Stat label="Tier" value={String(run.config?.evaluation_tier ?? "standard")} />
            {typeof run.config?.row_concurrency === "number" && (
              <Stat label="Parallel rows" value={String(run.config.row_concurrency)} />
            )}
            <Stat
              label="Prompt"
              value={
                run.config?.prompt_template_name
                  ? `${run.config.prompt_template_name}${
                      run.config.prompt_version_no ? ` v${run.config.prompt_version_no}` : ""
                    }`
                  : run.config?.prompt_template_id
                    ? `template ${String(run.config.prompt_template_id).slice(0, 8)}`
                    : run.config?.system_prompt
                      ? "custom"
                      : "built-in"
              }
            />
            <Stat label="Deep judge" value={run.config?.deep_judge_metrics ? "on" : "off"} />
            <Stat label="Started" value={when(run.started_at)} />
          </div>
          {run.config?.judge_same_as_generator && (
            <div className="alert alert-warn" style={{ fontSize: "0.75rem", margin: 0 }}>
              The judge model matches the pipeline chat model. Use a separate judge for release
              decisions to avoid self-preference bias.
            </div>
          )}
          <div style={{ fontSize: "0.72rem", color: "#64748b" }}>
            reads {String(run.config?.collection ?? "the service default collection")}
            {run.config?.embedding_model ? ` · embedding ${run.config.embedding_model}` : ""}
          </div>
        </div>
      )}

      {run?.error_message && (
        <div className={`alert ${run.status === "failed" ? "alert-error" : "alert-warn"}`}>
          {run.error_message}
        </div>
      )}

      {run && (
        <TriadPanel
          triad={diagnosis?.triad ?? {}}
          diagnosis={diagnosis}
          unscoredMessage={
            run.config?.evaluation_tier === "fast"
              ? "Fast tier skips LLM triad judges. Use Standard for complete core scoring or Deep audit for additional diagnostics."
              : undefined
          }
        />
      )}

      {run && (
        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
          <button
            type="button"
            className={`btn btn-sm ${view === "metrics" ? "btn-primary" : "btn-ghost"}`}
            onClick={() => setView("metrics")}
          >
            Full metrics details
          </button>
          <button
            type="button"
            className={`btn btn-sm ${view === "rows" ? "btn-primary" : "btn-ghost"}`}
            onClick={() => setView("rows")}
          >
            Question rows ({items.length})
          </button>
          <span className="muted" style={{ fontSize: "0.75rem" }}>
            {view === "metrics"
              ? "All metrics grouped by stage, with scope, coverage and diagnostics filters."
              : "Per-question answers, passages, scores and stage diagnosis."}
          </span>
        </div>
      )}

      {run && view === "metrics" && <FullMetricsPanel key={run.run_id} run={run} />}

      {run && view === "rows" && (
        <div className="panel">
          <div className="panel-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem" }}>
            <span className="panel-title">Rows ({shown.length}{onlyProblems ? ` of ${items.length}` : ""})</span>
            <label className="muted" style={{ fontSize: "0.75rem", display: "flex", gap: "0.35rem", alignItems: "center" }}>
              <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} />
              only rows with a problem
            </label>
          </div>

          {!shown.length && (
            <div className="panel-empty">
              {items.length ? "Every scored row passed." : active ? "Waiting for the first row." : "No rows."}
            </div>
          )}

          {shown.map((item) => {
            const open = openItems.has(item.item_id);
            return (
              <div key={item.item_id} style={{ borderTop: "1px solid rgba(148,163,184,0.12)", padding: "0.7rem 0.9rem" }}>
                <div style={{ display: "flex", gap: "1rem", alignItems: "flex-start" }}>
                  <button
                    className="btn btn-ghost btn-sm"
                    style={{ flexShrink: 0, minWidth: 30 }}
                    onClick={() => toggle(item.item_id)}
                    aria-expanded={open}
                  >
                    {open ? "−" : "+"}
                  </button>
                  <div style={{ flex: 1, display: "grid", gap: "0.35rem", minWidth: 0 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: "1rem", flexWrap: "wrap" }}>
                      <span style={{ fontSize: "0.85rem", color: "#e2e8f0" }}>{item.question ?? "(no question)"}</span>
                      <MiniTriad item={item} />
                    </div>
                    <div style={{ display: "flex", gap: "1rem", alignItems: "baseline", flexWrap: "wrap" }}>
                      <RowDiagnosis item={item} />
                      {item.benchmark_scope && (
                        <span
                          className="status-badge"
                          style={{
                            background: "rgba(99,102,241,0.14)",
                            color: "#a5b4fc",
                            fontSize: "0.68rem",
                          }}
                        >
                          {item.benchmark_scope === "core"
                            ? "Core profile"
                            : item.benchmark_scope === "strategy"
                              ? "Strategy profile"
                              : item.benchmark_scope}
                        </span>
                      )}
                      {item.category && (
                        <span style={{ fontSize: "0.7rem", color: "#64748b" }}>type: {item.category}</span>
                      )}
                      {item.status !== "completed" && (
                        <span style={{ fontSize: "0.7rem", color: "#f87171" }}>{item.status}</span>
                      )}
                    </div>
                    {item.error_message && (
                      <span style={{ fontSize: "0.72rem", color: "#f87171" }}>{item.error_message}</span>
                    )}

                    {open && (
                      <div style={{ display: "grid", gap: "0.6rem", marginTop: "0.5rem" }}>
                        {(item.generated_turns?.length ?? 0) > 0 && (
                          <div>
                            <div style={{ fontSize: "0.72rem", fontWeight: 700, color: "#94a3b8", marginBottom: 3 }}>
                              Conversation
                            </div>
                            <ol style={{ display: "grid", gap: "0.4rem", margin: 0, padding: 0, listStyle: "none" }}>
                              {item.generated_turns!.map((turn, index) => (
                                <li
                                  key={`${turn.role}-${index}`}
                                  style={{
                                    display: "grid",
                                    gridTemplateColumns: "64px 1fr",
                                    gap: "0.6rem",
                                    fontSize: "0.78rem",
                                    lineHeight: 1.5,
                                  }}
                                >
                                  <span
                                    style={{
                                      color: turn.role === "user" ? "#93c5fd" : "#94a3b8",
                                      fontWeight: 600,
                                    }}
                                  >
                                    {turn.role === "user" ? "User" : "Assistant"}
                                  </span>
                                  <span style={{ color: turn.role === "user" ? "#e2e8f0" : "#cbd5e1" }}>
                                    {turn.content}
                                  </span>
                                </li>
                              ))}
                            </ol>
                          </div>
                        )}
                        <div>
                          <div style={{ fontSize: "0.72rem", fontWeight: 700, color: "#94a3b8", marginBottom: 3 }}>
                            Answer
                          </div>
                          <div style={{ fontSize: "0.78rem", color: "#cbd5e1", lineHeight: 1.55 }}>
                            {item.generated_answer || "(empty)"}
                          </div>
                        </div>
                        {item.ground_truth_answer && (
                          <div>
                            <div style={{ fontSize: "0.72rem", fontWeight: 700, color: "#94a3b8", marginBottom: 3 }}>
                              Expected
                            </div>
                            <div style={{ fontSize: "0.78rem", color: "#cbd5e1", lineHeight: 1.55 }}>
                              {item.ground_truth_answer}
                            </div>
                          </div>
                        )}
                        <div style={{ display: "grid", gap: "0.75rem", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))" }}>
                          <ChunkList title="Retrieved" chunks={item.retrieved_chunks ?? []} tone="#38bdf8" />
                          <ChunkList title="After rerank (what the model read)" chunks={item.reranked_chunks ?? []} tone="#a78bfa" />
                        </div>
                        <RowMetrics item={item} />
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ display: "grid", gap: "0.15rem" }}>
      <span style={{ fontSize: "0.68rem", color: "#64748b", textTransform: "uppercase", letterSpacing: "0.04em" }}>
        {label}
      </span>
      <span style={{ fontSize: "0.85rem", color: "#e2e8f0", fontWeight: 600 }}>{value}</span>
    </div>
  );
}
