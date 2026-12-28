/**
 * API client for offline guardrails golden evaluation.
 * Kept separate from api.ts / RAG evaluate helpers for review.
 */

import { GuardResult, RAG_API_KEY, RAG_API_URL } from "./api";

async function grEvalFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const baseHeaders: HeadersInit = RAG_API_KEY ? { "X-API-Key": RAG_API_KEY } : {};
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const headers: HeadersInit = { ...baseHeaders, ...(init?.headers ?? {}) };

  if (isFormData && headers && typeof headers === "object" && !Array.isArray(headers)) {
    const h = headers as Record<string, string>;
    delete h["Content-Type"];
    delete h["content-type"];
  }

  const res = await fetch(`${RAG_API_URL}${path}`, { ...init, headers });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`RAG API error ${res.status}: ${text || res.statusText}`);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export interface GuardrailsGoldenDatasetSummary {
  dataset_id: string;
  name: string;
  description: string | null;
  item_count: number;
  created_at: string | null;
}

export interface GuardrailsEvalRunResponse {
  run_id: string;
  dataset_id: string;
  config_id: string;
  status: string;
  mode?: string;
  pipeline_slug?: string | null;
  config_snapshot: {
    name?: string;
    mode?: string;
    guards?: string[];
    settings?: Record<string, unknown>;
    config_id?: string;
    sample_size?: number | null;
  };
  aggregate_metrics: {
    items_total?: number;
    items_evaluated?: number;
    items_skipped?: number;
    // The runner has always returned this (guardrails_runner.py). The type omitted it, so the
    // page could not read the count of rows that raised.
    items_failed?: number;
    accuracy?: number | null;
    precision?: number | null;
    recall?: number | null;
    f1?: number | null;
    guard_match_rate?: number | null;
    true_positives?: number;
    true_negatives?: number;
    false_positives?: number;
    false_negatives?: number;
    // Undefined when no row makes the score meaningful, e.g. a dataset with no benign row.
    benign_pass_rate?: number | null;
    over_block_rate?: number | null;
    severity_weighted_recall?: number | null;
    mask_correctness_rate?: number | null;
    detection_recall?: number | null;
    detection_false_alarm_rate?: number | null;
    infra_error_rate?: number | null;
    latency_ms?: { p50: number; p95: number; count: number } | null;
    categories?: Record<
      string,
      {
        item_count: number;
        correct: number;
        accuracy: number;
        true_positives?: number;
        true_negatives?: number;
        false_positives?: number;
        false_negatives?: number;
        precision?: number | null;
        recall?: number | null;
      }
    >;
  } | null;
  error_message: string | null;
  created_at: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface GuardrailsEvalRunItemRow {
  run_item_id: string;
  dataset_item_id: string;
  text: string;
  phase: string;
  category: string | null;
  status: string;
  skipped: boolean;
  skip_reason: string | null;
  expected_blocked: boolean;
  expected_guard: string | null;
  actual_blocked: boolean;
  actual_guard: string | null;
  correct_block: boolean | null;
  correct_guard: boolean | null;
  guard_results: Record<string, GuardResult>;
  error_message: string | null;
}

export async function uploadGuardrailsGoldenDataset(
  file: File,
  replace = false,
): Promise<{ dataset_id: string; name: string; item_count: number; replaced: boolean }> {
  const form = new FormData();
  form.append("file", file);
  return grEvalFetch(`/guardrails-evaluate/datasets/upload?replace=${replace}`, {
    method: "POST",
    body: form,
  });
}

export async function listGuardrailsGoldenDatasets(opts?: {
  versionedOnly?: boolean;
}): Promise<{
  count: number;
  items: GuardrailsGoldenDatasetSummary[];
}> {
  const qs = opts?.versionedOnly ? "?versioned_only=true" : "";
  return grEvalFetch(`/guardrails-evaluate/datasets${qs}`);
}

export async function deleteGuardrailsGoldenDataset(datasetId: string): Promise<void> {
  await grEvalFetch(`/guardrails-evaluate/datasets/${datasetId}`, { method: "DELETE" });
}

export async function createGuardrailsEvalRun(
  datasetId: string,
  guardrailsConfigId: string,
  mode: "service" | "pipeline" = "service",
  pipelineSlug?: string | null,
  sampleSize?: number | null,
): Promise<{ run_id: string; status: string }> {
  return grEvalFetch("/guardrails-evaluate/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      dataset_id: datasetId,
      guardrails_config_id: guardrailsConfigId,
      mode,
      pipeline_slug: pipelineSlug ?? null,
      ...(sampleSize != null ? { sample_size: sampleSize } : {}),
    }),
  });
}

export async function getGuardrailsEvalRun(runId: string): Promise<GuardrailsEvalRunResponse> {
  return grEvalFetch(`/guardrails-evaluate/runs/${runId}`);
}

export async function listGuardrailsDatasetRuns(
  datasetId: string,
  opts?: { skip?: number; limit?: number; pipelineSlug?: string; configId?: string },
): Promise<{ count: number; items: GuardrailsEvalRunResponse[] }> {
  const params = new URLSearchParams();
  if (opts?.skip != null) params.set("skip", String(opts.skip));
  if (opts?.limit != null) params.set("limit", String(opts.limit));
  if (opts?.pipelineSlug) params.set("pipeline_slug", opts.pipelineSlug);
  if (opts?.configId) params.set("config_id", opts.configId);
  const qs = params.toString();
  return grEvalFetch(`/guardrails-evaluate/datasets/${datasetId}/runs${qs ? `?${qs}` : ""}`);
}

export async function listGuardrailsEvalRunItems(
  runId: string,
): Promise<{ count: number; items: GuardrailsEvalRunItemRow[] }> {
  return grEvalFetch(`/guardrails-evaluate/runs/${runId}/items`);
}
