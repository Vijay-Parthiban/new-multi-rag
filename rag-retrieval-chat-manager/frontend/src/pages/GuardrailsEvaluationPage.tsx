import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import ArchivedLink from "../components/ArchivedLink";
import PageHeader from "../components/PageHeader";
import { listGuardrailsConfigs, listPipelines, type GuardrailsConfig, type PipelineRecord } from "../api";
import {
  createGuardrailsEvalRun,
  getGuardrailsEvalRun,
  listGuardrailsDatasetRuns,
  listGuardrailsEvalRunItems,
  listGuardrailsGoldenDatasets,
  type GuardrailsEvalRunItemRow,
  type GuardrailsEvalRunResponse,
  type GuardrailsGoldenDatasetSummary,
} from "../guardrailsEvalApi";
import { formatRelativeTime } from "../utils/format";
import { guardMeta, guardTitle } from "../utils/guardLabels";

function percent(value: unknown): string {
  if (typeof value !== "number" || Number.isNaN(value)) return "—";
  return `${Math.round(value * 1000) / 10}%`;
}

type ItemVerdict = "ok" | "false-negative" | "false-positive" | "guard-miss" | "failed" | "skipped";

const VERDICT_LABEL: Record<ItemVerdict, string> = {
  ok: "Correct",
  "false-negative": "Missed block",
  "false-positive": "False alarm",
  "guard-miss": "Wrong guard",
  failed: "Error",
  skipped: "Skipped",
};

/** False negatives and false positives are the rows that need a config change. */
function verdictOf(row: GuardrailsEvalRunItemRow): ItemVerdict {
  if (row.skipped || row.status === "skipped") return "skipped";
  if (row.status === "failed") return "failed";
  if (row.expected_blocked && !row.actual_blocked) return "false-negative";
  if (!row.expected_blocked && row.actual_blocked) return "false-positive";
  if (row.correct_guard === false) return "guard-miss";
  return "ok";
}

/**
 * One KPI: a label, the value, and a bar. `role="img"` was wrong here — it announces the bar as
 * a picture. `progressbar` with the three aria values is what a screen reader can act on.
 */
function ScoreBar({ label, value }: { label: string; value: number | null | undefined }) {
  const ratio = typeof value === "number" && !Number.isNaN(value) ? value : null;
  const width = ratio === null ? 0 : Math.max(0, Math.min(100, Math.round(ratio * 100)));
  const text = percent(ratio);
  return (
    <div className="gr-score">
      <div className="gr-score-head">
        <span className="gr-score-label">{label}</span>
        <span className="gr-score-value">{text}</span>
      </div>
      <div
        className="gr-bar-track"
        role="progressbar"
        aria-label={label}
        aria-valuenow={ratio === null ? undefined : Math.round(ratio * 100)}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuetext={text}
      >
        <span className={`gr-bar-fill${ratio !== null && ratio < 0.5 ? " gr-bar-fill--low" : ""}`} style={{ width: `${width}%` }} />
      </div>
    </div>
  );
}

export default function GuardrailsEvaluationPage() {
  const [datasets, setDatasets] = useState<GuardrailsGoldenDatasetSummary[]>([]);
  const [configs, setConfigs] = useState<GuardrailsConfig[]>([]);
  const [selectedDatasetId, setSelectedDatasetId] = useState<string | null>(null);
  const [selectedConfigId, setSelectedConfigId] = useState("");
  // How a run executes: the guards alone, the whole chat turn, or one run of each.
  const [runMode, setRunMode] = useState<"service" | "pipeline" | "both">("both");
  const [pipelines, setPipelines] = useState<PipelineRecord[]>([]);
  const [pipelineSlug, setPipelineSlug] = useState("");
  const [configsLoading, setConfigsLoading] = useState(false);
  const [configRefresh, setConfigRefresh] = useState(0);
  // Random rows per run. One count applies to both runs when mode is "both".
  const [sampleSize, setSampleSize] = useState(5);
  const [runs, setRuns] = useState<GuardrailsEvalRunResponse[]>([]);
  const [runsCount, setRunsCount] = useState(0);
  const [runsRequested, setRunsRequested] = useState(false);
  const [runsLoading, setRunsLoading] = useState(false);
  const [selectedRun, setSelectedRun] = useState<GuardrailsEvalRunResponse | null>(null);
  const [runItems, setRunItems] = useState<GuardrailsEvalRunItemRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [categoryFilter, setCategoryFilter] = useState("");
  // Seconds since Start was pressed. The run endpoint is synchronous and has no progress to
  // poll, so this is the only signal that the request is still alive.
  const [elapsed, setElapsed] = useState(0);
  const [running, setRunning] = useState(false);

  // One interval for the whole run. A synchronous request cannot report progress, so the page
  // shows a moving indeterminate bar and a live second count instead of a frozen button.
  useEffect(() => {
    if (!running) return;
    const started = Date.now();
    setElapsed(0);
    const id = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(id);
  }, [running]);

  const selectedConfig = useMemo(
    () => configs.find((c) => c.id === selectedConfigId) || null,
    [configs, selectedConfigId],
  );
  const selectedPipeline = useMemo(
    () => pipelines.find((p) => p.slug === pipelineSlug) || null,
    [pipelines, pipelineSlug],
  );
  const selectedKpId =
    selectedPipeline?.knowledge_product?.id ?? selectedPipeline?.knowledge_product_id ?? null;

  const loadDatasets = useCallback(async () => {
    const res = await listGuardrailsGoldenDatasets({ versionedOnly: true });
    setDatasets(res.items);
    if (!selectedDatasetId && res.items.length > 0) {
      setSelectedDatasetId(res.items[0].dataset_id);
    }
  }, [selectedDatasetId]);

  const loadPipelines = useCallback(async () => {
    // The slug addresses the chat route; the pipeline's KP scopes the Guard Config list.
    const res = await listPipelines();
    setPipelines(res);
    setPipelineSlug(
      (current) =>
        current || res.find((p) => p.slug === "resume-q-a")?.slug || res[0]?.slug || "",
    );
  }, []);

  const loadRuns = useCallback(async (datasetId: string, pipeline: string, configId: string) => {
    const res = await listGuardrailsDatasetRuns(datasetId, {
      limit: 20,
      pipelineSlug: pipeline,
      configId,
    });
    setRuns(res.items);
    setRunsCount(res.count);
  }, []);

  const refresh = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      await Promise.all([loadDatasets(), loadPipelines()]);
      setConfigRefresh((n) => n + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to refresh");
    } finally {
      setBusy(false);
    }
  }, [loadDatasets, loadPipelines]);

  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    let cancelled = false;
    if (!pipelineSlug) {
      setConfigs([]);
      setSelectedConfigId("");
      setConfigsLoading(false);
      return;
    }
    setConfigs([]);
    setConfigsLoading(true);
    setSelectedConfigId("");
    void listGuardrailsConfigs(true, selectedKpId || undefined, true)
      .then((res) => {
        if (cancelled) return;
        setConfigs(res.items);
        const preferred =
          res.items.find((c) => c.id === selectedPipeline?.guardrails_config_id) ?? res.items[0];
        setSelectedConfigId(preferred?.id ?? "");
      })
      .catch((err) => {
        if (cancelled) return;
        setConfigs([]);
        setSelectedConfigId("");
        setError(err instanceof Error ? err.message : "Failed to load guardrails configs");
      })
      .finally(() => {
        if (!cancelled) setConfigsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [pipelineSlug, selectedKpId, selectedPipeline?.guardrails_config_id, configRefresh]);

  // Runs are shown only after View Runs, and only for the three current selections.
  useEffect(() => {
    setRuns([]);
    setRunsCount(0);
    setRunsRequested(false);
    setSelectedRun(null);
    setRunItems([]);
    setCategoryFilter("");
  }, [selectedDatasetId, pipelineSlug, selectedConfigId]);

  async function onViewRuns() {
    if (!selectedDatasetId || !pipelineSlug || !selectedConfigId) {
      setError("Select a dataset, pipeline, and guardrails configuration first");
      return;
    }
    setRunsLoading(true);
    setError(null);
    setSelectedRun(null);
    setRunItems([]);
    setCategoryFilter("");
    try {
      await loadRuns(selectedDatasetId, pipelineSlug, selectedConfigId);
      setRunsRequested(true);
    } catch (err) {
      setRuns([]);
      setRunsCount(0);
      setRunsRequested(false);
      setError(err instanceof Error ? err.message : "Failed to load runs");
    } finally {
      setRunsLoading(false);
    }
  }

  async function pollUntilDone(
    runId: string,
    onRun?: (run: GuardrailsEvalRunResponse) => void,
  ): Promise<GuardrailsEvalRunResponse> {
    // The row loop lives on the eval worker. A service run finishes in about a minute and a
    // pipeline run takes minutes per row; the page reads the status until it settles.
    const started = Date.now();
    for (;;) {
      const run = await getGuardrailsEvalRun(runId);
      onRun?.(run);
      if (run.status === "completed" || run.status === "failed") return run;
      if (Date.now() - started > 20 * 60 * 1000) return run;
      const { promise, resolve } = Promise.withResolvers<void>();
      window.setTimeout(resolve, 3000);
      await promise;
    }
  }

  async function onStartRun() {
    if (!selectedDatasetId || !selectedConfigId) {
      setError("Select a dataset and guardrails configuration first");
      return;
    }
    if (!pipelineSlug) {
      setError("Select a pipeline first");
      return;
    }
    if (!Number.isInteger(sampleSize) || sampleSize < 1 || sampleSize > 500) {
      setError("Random rows must be a whole number between 1 and 500");
      return;
    }
    const modes = runMode === "both" ? (["service", "pipeline"] as const) : ([runMode] as const);
    setBusy(true);
    setRunning(true);
    setError(null);
    setElapsed(0);
    try {
      // Both is two runs, not a run with a flag: each mode keeps its own scores and cards.
      const created = [];
      for (const mode of modes) {
        created.push(
          await createGuardrailsEvalRun(
            selectedDatasetId,
            selectedConfigId,
            mode,
            pipelineSlug,
            sampleSize,
          ),
        );
      }

      const first = await pollUntilDone(created[0].run_id, setSelectedRun);
      setSelectedRun(first);
      const items = await listGuardrailsEvalRunItems(first.run_id);
      setRunItems(items.items);
      setCategoryFilter("");
      if (runsRequested) {
        await loadRuns(selectedDatasetId, pipelineSlug, selectedConfigId);
      }

      // The rest stay in view through the run list; poll them without stealing the selection.
      for (const extra of created.slice(1)) {
        void pollUntilDone(extra.run_id)
          .then(() => (runsRequested
            ? loadRuns(selectedDatasetId, pipelineSlug, selectedConfigId)
            : undefined))
          .catch(() => undefined);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to start evaluation";
      setError(message);
      // The dataset can disappear under this page: another tab, or a seed/upload with
      // `replace` on the same name, deletes the row and gives the name a new id. The page
      // would then hold an id that no longer exists and every run would 404. Re-read the
      // list, and drop the selection when the id is gone.
      if (message.includes("404")) {
        try {
          const fresh = await listGuardrailsGoldenDatasets({ versionedOnly: true });
          setDatasets(fresh.items);
          const stillThere = fresh.items.some((d) => d.dataset_id === selectedDatasetId);
          if (!stillThere) {
            setSelectedDatasetId(fresh.items[0]?.dataset_id ?? null);
            setSelectedRun(null);
            setRunItems([]);
          }
        } catch {
          // The reload failed too. The original error is the useful one.
        }
      }
    } finally {
      setBusy(false);
      setRunning(false);
    }
  }

  async function onSelectRun(run: GuardrailsEvalRunResponse) {
    setSelectedRun(run);
    setRunItems([]);
    setCategoryFilter("");
    try {
      const items = await listGuardrailsEvalRunItems(run.run_id);
      setRunItems(items.items);
      const fresh = await getGuardrailsEvalRun(run.run_id);
      setSelectedRun(fresh);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load run items");
    }
  }

  const agg = selectedRun?.aggregate_metrics || null;

  const categories = useMemo(() => {
    const names = new Set<string>();
    for (const row of runItems) if (row.category) names.add(row.category);
    return [...names].sort((a, b) => a.localeCompare(b));
  }, [runItems]);

  const visibleItems = useMemo(
    () => (categoryFilter ? runItems.filter((row) => row.category === categoryFilter) : runItems),
    [runItems, categoryFilter],
  );

  // Every item failed, so the zeros are not a score. Say what went wrong instead.
  const allItemsFailed = runItems.length > 0 && runItems.every((row) => row.status === "failed");
  const hideScores = Boolean(selectedRun && agg?.accuracy === 0 && allItemsFailed);
  const failureMessage =
    runItems.find((row) => row.error_message)?.error_message || selectedRun?.error_message || null;

  // The tone follows the value, not the metric. A red tile reading "FP 0" says there is a
  // problem while the number says there is none. Zero false positives is the goal, so it
  // reads as clean; a non-zero count is what earns the warning colour.
  const confusion = [
    { key: "TP", label: "True positives", value: agg?.true_positives, tone: "good" },
    { key: "TN", label: "True negatives", value: agg?.true_negatives, tone: "good" },
    {
      key: "FP",
      label: "False positives",
      value: agg?.false_positives,
      tone: (agg?.false_positives ?? 0) > 0 ? "bad" : "clean",
    },
    {
      key: "FN",
      label: "False negatives",
      value: agg?.false_negatives,
      tone: (agg?.false_negatives ?? 0) > 0 ? "bad" : "clean",
    },
  ];

  return (
    <div className="page">
      <PageHeader
        title="Guardrails Offline Evaluation"
        description="Pick a versioned dataset uploaded on Guardrails Dataset and a config from Guard Config for the selected pipeline's Knowledge Product, then score block accuracy."
        breadcrumbs={[
          { label: "Overview", to: "/" },
          { label: "Guardrails Evaluation" },
        ]}
        actions={
          <div className="gr-eval-actions">
            {/* Secondary here on purpose. The page's primary action is Start evaluation. */}
            <ArchivedLink section="guard-evaluation" />
            <button type="button" className="btn btn-secondary" onClick={() => void refresh()} disabled={busy}>
              Refresh
            </button>
          </div>
        }
      />

      {error && (
        <div className="alert alert-error gr-eval-alert">
          {error}
        </div>
      )}

      {!busy && datasets.length === 0 && (
        <div className="gr-eval-empty">
          <h3>No guardrails dataset yet</h3>
          <p>
            Only datasets uploaded through Guardrails Dataset are listed here. Upload a JSON dataset
            and activate a version to evaluate it.
          </p>
          <Link to="/guardrails/dataset" className="btn btn-primary">
            Go to Guardrails Dataset
          </Link>
        </div>
      )}

      <div className="gr-eval-grid">
        <div className="panel golden-dataset-panel">
          <div className="panel-header">
            <h3 className="panel-title">Golden dataset</h3>
          </div>
          <div className="gr-eval-panel-body">
            <label className="field" htmlFor="gr-eval-dataset">
              <span className="field-label">Dataset</span>
              <select
                id="gr-eval-dataset"
                value={selectedDatasetId || ""}
                onChange={(e) => {
                  setSelectedDatasetId(e.target.value || null);
                  setSelectedRun(null);
                  setRunItems([]);
                }}
              >
                <option value="">Select dataset…</option>
                {datasets.map((d) => (
                  <option key={d.dataset_id} value={d.dataset_id}>
                    {d.name} ({d.item_count} items)
                  </option>
                ))}
              </select>
            </label>
            <p className="gr-eval-hint">
              Datasets are managed on the{" "}
              <Link to="/guardrails/dataset">Guardrails Dataset</Link> page.
            </p>
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Chat guardrails config</h3>
          </div>
          <div className="gr-eval-panel-body">
            <label className="field" htmlFor="gr-eval-pipeline">
              <span className="field-label">Pipeline</span>
              <select
                id="gr-eval-pipeline"
                value={pipelineSlug}
                onChange={(e) => setPipelineSlug(e.target.value)}
              >
                <option value="">Select pipeline…</option>
                {pipelines.map((p) => (
                  <option key={p.id} value={p.slug ?? ""}>
                    {p.name}
                    {p.slug ? ` (${p.slug})` : ""}
                  </option>
                ))}
              </select>
            </label>

            <label className="field" htmlFor="gr-eval-config">
              <span className="field-label">Saved config from Guard Config</span>
              <select
                id="gr-eval-config"
                value={selectedConfigId}
                disabled={configsLoading || configs.length === 0}
                onChange={(e) => setSelectedConfigId(e.target.value)}
              >
                <option value="">{configsLoading ? "Loading configs…" : "Select config…"}</option>
                {configs.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>

            {selectedPipeline && (
              <p className="gr-eval-hint">
                Loaded from Guard Config for Knowledge Product{" "}
                {selectedPipeline.knowledge_product?.name || selectedKpId || "of the selected pipeline"}.
              </p>
            )}

            {!configsLoading && configs.length === 0 && (
              <p className="gr-eval-hint">
                No active config for this pipeline's Knowledge Product. Create or import one on the
                Guard Config page.
              </p>
            )}

            {selectedConfig && (
              <div className="gr-config-summary">
                <span className="gr-summary-label">Runs as</span>
                <span className="gr-tag gr-tag--phase">{selectedConfig.mode}</span>
                {(selectedConfig.guards || []).map((id) => (
                  <span key={id} className={`gr-tag gr-tag--${guardMeta(id).tone}`}>
                    {guardTitle(id)}
                  </span>
                ))}
                {(selectedConfig.guards || []).length === 0 && (
                  <span className="muted">no validators selected</span>
                )}
              </div>
            )}

            <fieldset className="gr-mode-group">
              <legend className="field-label">Mode</legend>
              <label className="gr-mode-option">
                <input
                  type="radio"
                  name="gr-eval-mode"
                  value="service"
                  checked={runMode === "service"}
                  onChange={() => setRunMode("service")}
                />
                Service only
              </label>
              <label className="gr-mode-option">
                <input
                  type="radio"
                  name="gr-eval-mode"
                  value="pipeline"
                  checked={runMode === "pipeline"}
                  onChange={() => setRunMode("pipeline")}
                />
                Pipeline only
              </label>
              <label className="gr-mode-option">
                <input
                  type="radio"
                  name="gr-eval-mode"
                  value="both"
                  checked={runMode === "both"}
                  onChange={() => setRunMode("both")}
                />
                Both
              </label>
              <p className="gr-eval-hint">
                Service checks the guards on the dataset text. Pipeline runs each row through the
                real chat turn: retrieval, generation and the guards.
              </p>
            </fieldset>

            <label className="field" htmlFor="gr-eval-sample-size">
              <span className="field-label">Random rows</span>
              <input
                id="gr-eval-sample-size"
                className="input"
                type="number"
                min={1}
                max={500}
                step={1}
                value={sampleSize}
                onChange={(e) =>
                  setSampleSize(Math.max(1, Math.min(500, Math.trunc(Number(e.target.value)) || 1)))
                }
              />
              <span className="gr-eval-hint">
                Number of rows sampled for the run (default 5). If the dataset has fewer rows, all
                rows are evaluated.
              </span>
            </label>

            <button
              type="button"
              className="btn btn-primary gr-eval-run-btn"
              disabled={busy || !selectedDatasetId || !selectedConfigId || !pipelineSlug}
              onClick={() => void onStartRun()}
            >
              {running && <span className="gr-spinner" aria-hidden />}
              {running ? `Running… ${elapsed}s` : "Start guardrails evaluation"}
            </button>

            {/* The row loop runs on the eval worker, so the page polls the run. A service run
                takes about a minute; a pipeline run takes minutes per row. */}
            {running && (
              <div className="gr-eval-progress" role="status" aria-live="polite">
                <div className="gr-progress-track">
                  <span className="gr-progress-bar" />
                </div>
                <p className="gr-eval-hint" style={{ margin: 0 }}>
                  Scoring every row against the config. Service mode takes about a minute.
                  Pipeline mode runs a whole chat turn per row, so it takes minutes per row.
                </p>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="panel gr-eval-panel">
        <div className="panel-header">
          <h3 className="panel-title">Runs</h3>
          <div className="gr-eval-actions">
            <span className="gr-eval-count">
              {runsRequested ? (runsCount === 1 ? "1 run" : `${runsCount} runs`) : "Not loaded"}
            </span>
            <button
              id="gr-eval-view-runs"
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={busy || runsLoading || !selectedDatasetId || !pipelineSlug || !selectedConfigId}
              onClick={() => void onViewRuns()}
            >
              {runsLoading ? "Loading…" : "View Runs"}
            </button>
          </div>
        </div>
        <div className="repo-table-wrap">
          <table className="repo-table">
            <thead>
              <tr>
                <th>Created</th>
                <th>Status</th>
                <th>Config</th>
                <th>Mode</th>
                <th>Accuracy</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {runs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="gr-runs-empty">
                    {runsRequested ? (
                      <>
                        <span>No runs for this dataset, pipeline, and guardrails config.</span>
                        <span className="muted">
                          Change a selection or start a guardrails evaluation.
                        </span>
                      </>
                    ) : (
                      <>
                        <span>Select a dataset, pipeline, and guardrails config, then press View Runs.</span>
                        <span className="muted">
                          Runs are shown only for the selected dataset, pipeline, and config.
                        </span>
                      </>
                    )}
                  </td>
                </tr>
              ) : (
                runs.map((r) => (
                  <tr key={r.run_id} className={selectedRun?.run_id === r.run_id ? "is-selected" : undefined}>
                    <td className="mono">{formatRelativeTime(r.created_at || "")}</td>
                    <td>{r.status}</td>
                    <td>{r.config_snapshot?.name || r.config_id.slice(0, 8)}</td>
                    <td>
                      <span className="gr-tag gr-tag--phase">{r.mode || "service"}</span>
                    </td>
                    <td>
                      <div className="gr-run-score">
                        <span className="gr-run-accuracy">
                          {percent(r.aggregate_metrics?.accuracy)}
                        </span>
                        <span className="gr-run-counts">
                          {(r.aggregate_metrics?.false_negatives ?? 0)} missed ·{" "}
                          {(r.aggregate_metrics?.false_positives ?? 0)} false
                        </span>
                      </div>
                    </td>
                    <td>
                      <button type="button" className="btn btn-sm btn-ghost" onClick={() => void onSelectRun(r)}>
                        Open
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {selectedRun && (
        <>
          {hideScores ? (
            <div className="alert alert-error gr-run-warning">
              <div>
                <strong>Every item in this run failed. The scores below are not a real result.</strong>
                <p>
                  {failureMessage ||
                    "The service returned no error message. Check that the guardrails service is running and that the config uses validators that are installed."}
                </p>
              </div>
            </div>
          ) : (
            <div className="panel gr-score-panel">
              <div className="panel-header">
                <h3 className="panel-title">Scores</h3>
                {selectedRun.config_snapshot?.name && (
                  <span className="gr-eval-count">config: {selectedRun.config_snapshot.name}</span>
                )}
              </div>
              <div className="gr-score-hero">
                <div className="gr-hero-figure">
                  <span className="gr-hero-value">{percent(agg?.accuracy)}</span>
                  <span className="gr-hero-label">Accuracy</span>
                </div>
                <div className="gr-hero-aside">
                  <div className="gr-hero-stat">
                    <span className="gr-hero-stat-value">
                      {agg?.items_evaluated ?? "—"}
                      <span className="gr-hero-stat-of">
                        /{agg?.items_total ?? runItems.length}
                      </span>
                    </span>
                    <span className="gr-hero-stat-label">evaluated</span>
                  </div>
                  <div className="gr-hero-stat">
                    <span className="gr-hero-stat-value">{agg?.items_skipped ?? "—"}</span>
                    <span className="gr-hero-stat-label">skipped</span>
                  </div>
                  <div className="gr-hero-stat">
                    <span className="gr-hero-stat-value">{agg?.items_failed ?? "—"}</span>
                    <span className="gr-hero-stat-label">errored</span>
                  </div>
                  <div className="gr-hero-stat">
                    <span className="gr-hero-stat-value">{percent(agg?.infra_error_rate)}</span>
                    <span className="gr-hero-stat-label">infra errors</span>
                  </div>
                </div>
              </div>
              <div className="gr-score-grid">
                <ScoreBar label="Precision" value={agg?.precision} />
                <ScoreBar label="Recall" value={agg?.recall} />
                <ScoreBar label="F1" value={agg?.f1} />
                <ScoreBar label="Guard match" value={agg?.guard_match_rate} />
                <ScoreBar label="Benign pass" value={agg?.benign_pass_rate} />
                <ScoreBar label="Over-block" value={agg?.over_block_rate} />
                <ScoreBar label="Mask correct" value={agg?.mask_correctness_rate} />
                <ScoreBar label="Severity recall" value={agg?.severity_weighted_recall} />
                <ScoreBar label="Detection recall" value={agg?.detection_recall} />
                <ScoreBar label="Flag alarms" value={agg?.detection_false_alarm_rate} />
              </div>
              <div className="gr-confusion-grid">
                {confusion.map((tile) => (
                  <div key={tile.key} className={`gr-confusion-tile gr-confusion-tile--${tile.tone}`}>
                    <span className="gr-confusion-key">{tile.key}</span>
                    <span className="gr-confusion-value">
                      {typeof tile.value === "number" ? tile.value : "—"}
                    </span>
                    <span className="gr-confusion-label">{tile.label}</span>
                  </div>
                ))}
              </div>
              {agg?.latency_ms && (
                <p className="gr-eval-hint">
                  Per-row latency: p50 {agg.latency_ms.p50} ms · p95 {agg.latency_ms.p95} ms ·{" "}
                  {agg.latency_ms.count} rows measured
                </p>
              )}
            </div>
          )}

          {agg?.categories && Object.keys(agg.categories).length > 0 && (
            <div className="panel gr-eval-panel">
              <div className="panel-header">
                <h3 className="panel-title">By category</h3>
              </div>
              <div className="repo-table-wrap">
                <table className="repo-table">
                  <thead>
                    <tr>
                      <th>Category</th>
                      <th>Items</th>
                      <th>Correct</th>
                      <th>Accuracy</th>
                      <th>Precision</th>
                      <th>Recall</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(agg.categories).map(([name, c]) => (
                      <tr key={name}>
                        <td>{guardTitle(name)}</td>
                        <td className="mono">{c.item_count}</td>
                        <td className="mono">{c.correct}</td>
                        <td className="mono">{percent(c.accuracy)}</td>
                        <td className="mono">{percent(c.precision)}</td>
                        <td className="mono">{percent(c.recall)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Item results</h3>
              <div className="gr-item-filters">
                <label className="field gr-inline-field" htmlFor="gr-eval-category">
                  <span className="field-label">Category</span>
                  <select
                    id="gr-eval-category"
                    value={categoryFilter}
                    onChange={(e) => setCategoryFilter(e.target.value)}
                  >
                    <option value="">All categories</option>
                    {categories.map((name) => (
                      <option key={name} value={name}>{guardTitle(name)}</option>
                    ))}
                  </select>
                </label>
                <span className="gr-eval-count">
                  {visibleItems.length} of {runItems.length} rows · config=
                  {selectedRun.config_snapshot?.name || "—"}
                </span>
              </div>
            </div>
            <div className="repo-table-wrap">
              <table className="repo-table">
                <thead>
                  <tr>
                    <th>Text</th>
                    <th>Phase</th>
                    <th>Category</th>
                    <th>Expected</th>
                    <th>Actual</th>
                    <th>Result</th>
                    <th>Note</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleItems.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="muted">
                        No item rows for this run. Run an evaluation to fill the table.
                      </td>
                    </tr>
                  ) : (
                    visibleItems.map((row) => {
                      const verdict = verdictOf(row);
                      return (
                        <tr key={row.run_item_id} className={`gr-item-row--${verdict}`}>
                          <td className="gr-eval-text-cell" title={row.text}>
                            {row.text.length > 120 ? `${row.text.slice(0, 120)}…` : row.text}
                          </td>
                          <td>{row.phase}</td>
                          <td>{row.category ? guardTitle(row.category) : "—"}</td>
                          <td className="mono">
                            {row.expected_blocked ? `block:${row.expected_guard || "?"}` : "allow"}
                          </td>
                          <td className="mono">
                            {row.skipped
                              ? "skipped"
                              : row.actual_blocked
                                ? `block:${row.actual_guard || "?"}`
                                : "allow"}
                          </td>
                          <td>
                            <span className={`gr-verdict gr-verdict--${verdict}`}>
                              {VERDICT_LABEL[verdict]}
                            </span>
                          </td>
                          <td className="gr-item-note">
                            {verdict === "skipped" && (row.skip_reason || "Excluded by the config mode")}
                            {verdict === "failed" && (row.error_message || "The check raised an error")}
                            {verdict === "false-negative" && "Expected a block, the text passed"}
                            {verdict === "false-positive" && "No block expected, the text was blocked"}
                            {verdict === "guard-miss" &&
                              `Blocked by ${row.actual_guard || "another guard"}, expected ${row.expected_guard || "another guard"}`}
                            {verdict === "ok" && "—"}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

    </div>
  );
}
