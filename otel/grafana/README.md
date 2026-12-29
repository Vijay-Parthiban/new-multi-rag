# Grafana provisioning — dashboards and alerts

Idempotent files for the RAG Platform folder in Grafana. Apply them with
`apply.py`, which talks only to the Grafana HTTP API (Grafana Cloud or self-hosted).

## What is created

Folder **RAG Platform** (`rag-platform`):

| Dashboard | UID | Panels |
|---|---|---|
| Overview | `rag-platform-overview` | range totals, test/prod split, turn p50/p95 overall and by trace mode, stage p50/p95, chunks p95 by retrieval mode, retrieval/trace-mode mix, LLM errors, guardrail blocks, log volume, error and recent logs |
| GenAI / LLM | `rag-genai-llm` | total tokens/calls/errors, tokens/s by model and type, completion p50/p95, calls/s, failures, avg input/output tokens, token/call split by model, error kinds |
| Traces | `rag-traces` | Tempo TraceQL trace tables for recent chats, LLM calls, test/prod chats, slow turns (> 10 s), and async metrics spans; includes a redaction legend |
| Offline Evaluation | `rag-offline-evaluation` | runs and failed rows, row p50/p95, run p95 by row count, judge failures by metric/reason |

Rule group **rag-platform** (7 rules, `alerts/rules.json`):

| UID | Condition | For | Severity |
|---|---|---|---|
| `rag-chat-p95-latency-warning` | chat p95 > 20 000 ms | 10m | warning |
| `rag-chat-p95-latency-critical` | chat p95 > 45 000 ms | 5m | critical |
| `rag-llm-error-spike` | LLM errors > 5 / 10m | 5m | warning |
| `rag-guardrail-block-spike` | guardrail blocks > 20 / 15m | 10m | warning |
| `genai-p95-operation-duration` | GenAI p95 > 60 s | 10m | warning |
| `rag-eval-rows-failed` | failed rows > 0 / 30m | 5m | warning |
| `rag-eval-judge-failures` | judge failures > 3 / 30m | 10m | warning |

The thresholds use the metric names the app already emits:

- `rag_chat_duration_milliseconds_bucket`, `rag_stage_duration_milliseconds_bucket`,
  `rag_chat_chunks_bucket`
- `rag_llm_errors_total{kind}`, `rag_guardrail_blocks_total{phase,guard}`
- `gen_ai_client_operation_duration_seconds_bucket`,
  `gen_ai_client_token_usage_*`
- `eval_row_duration_seconds_bucket`, `eval_run_duration_seconds_bucket`,
  `eval_rows_failed_total`, `eval_judge_failures_total{metric,reason}`

Grafana's Prometheus layer drops the dots (`gen_ai.client.token.usage` becomes
`gen_ai_client_token_usage_*`) and appends the unit to duration metrics: the app's
`rag.chat.duration` in milliseconds is `rag_chat_duration_milliseconds_bucket`, and
`gen_ai.client.operation.duration` in seconds is
`gen_ai_client_operation_duration_seconds_bucket`. Label dots also become underscores.

## Requirements

- A Grafana **service-account token** with `dashboards:write`, `folders:write`,
  `alert.rules:write`, `datasources:read` (role Admin), or an access-policy token with
  the equivalent scopes. `glc_…` Cloud API keys created for `grafana.com/api` are **not**
  accepted by the stack API (they answer `401 Invalid API key`); this repo's
  `.env.grafana` currently holds one of those, so it cannot apply these files as-is.
- A Prometheus/Mimir datasource (Grafana Cloud Metrics). Loki is optional: if no Loki
  datasource exists, the Overview dashboard drops its logs panels. Tempo is required for
  the Traces dashboard; if missing, its TraceQL panels are dropped.

## Apply

```bash
export GRAFANA_URL=https://<stack>.grafana.net
export GRAFANA_API_TOKEN=<service-account token>
python otel/grafana/apply.py --dry-run          # validates files, no network
python otel/grafana/apply.py --only dashboards
python otel/grafana/apply.py --only alerts
```

Datasource UIDs are discovered from `/api/datasources`; override with
`GRAFANA_PROM_DS_UID`, `GRAFANA_LOKI_DS_UID`, `GRAFANA_TEMPO_DS_UID`.

To route alert notifications, set `GRAFANA_ALERT_WEBHOOK_URL` (and optionally
`GRAFANA_ALERT_WEBHOOK_NAME`) before applying; the script creates the contact point but
leaves notification policies untouched — attach it in **Alerting → Notification
policies**, or by a `severity` matcher.

## Import by hand

Each dashboard carries `__inputs` for `DS_PROMETHEUS` and `DS_LOKI`, so
**Dashboards → Import → Upload JSON** prompts for the datasources. The alert rules are
API-format specs; use `apply.py` rather than pasting them into the UI.

## Notes

- The dashboards are read-only by convention, not by the API: `apply.py` uses
  `overwrite: true` and `X-Disable-Provenance`, so a UI edit survives until the next apply.
- Alert rule queries are instant PromQL with a 30-minute lookback; no data is `OK`
  (idle traffic is not an incident), counter rules return 0 via `or vector(0)`, and
  `execErrState` is `Error`.
- The evaluation dashboard shows runtime metrics only. Per-dataset coverage (sources,
  ground truth, reference contexts) is on the Offline Evaluation page, not exported as a
  metric.
