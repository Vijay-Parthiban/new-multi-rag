# 13 — Testing and Acceptance

This document defines where tests live, how to run them, the current baseline, and one acceptance check per feature and page.

## 1. Test layout

| Project | Location | Kind |
|---|---|---|
| Retrieval backend | `backend/tests/unit/` | Unit files (including `test_structured.py`), pytest, no live services |
| Retrieval backend | `backend/tests/integration/` | 3 files, 13 tests, skipped unless `DATABASE_URL` / `QDRANT_URL` is set |
| Retrieval backend | `backend/scripts/e2e_*.py` | Live-stack scripts against 8001 / 8007 / 18000 / 6379 |
| Ingestion backend | `backend/tests/` | 11 pytest files, no live services |
| Ingestion backend | `backend/scripts/e2e_*.py` | Live-stack scripts against 8007 and the destination stores |
| Guardrails service | `guardrails-service/tests/check_*.py` | Runnable scripts inside the `guardrails` container |
| Frontends | `frontend/` | No test runner; TypeScript and Vite build are the checks |

Pytest config lives in `rag-retrieval-chat-manager/backend/pyproject.toml`: `testpaths = ["tests"]`, `asyncio_mode = "auto"`, and `pythonpath` lists every `libs/*/src`, so `uv run pytest` needs no installed editable package for the workspace libraries. Ingestion pytest needs no configuration beyond the workspace sync.

## 2. Commands

| Suite | Command (from the stated directory) | Expected |
|---|---|---|
| Retrieval unit | `cd rag-retrieval-chat-manager/backend && uv run pytest tests/unit -q` | Baseline in §3 |
| Retrieval integration | `cd rag-retrieval-chat-manager/backend && DATABASE_URL=... QDRANT_URL=... uv run pytest tests/integration -q` | 13 pass when both env vars point at a live stack; otherwise skipped |
| Retrieval guardrails unit | `uv run pytest tests/unit/test_guardrails_runner.py tests/unit/test_guardrails_aggregate.py -q` | All pass |
| Ingestion unit | `cd rag-ingestion-manager/backend && PYTHONPATH=. uv run --extra dev python -m pytest -q tests` | 89 passed |
| Ingestion isolated file | `uv run pytest tests/test_source_webscrape.py -q` | All pass |
| Retrieval TypeScript | `cd rag-retrieval-chat-manager/frontend && npx tsc -b` | Exit 0 |
| Retrieval build | `cd rag-retrieval-chat-manager/frontend && npm run build` | `dist/` written, exit 0 |
| Ingestion TypeScript | `cd rag-ingestion-manager/frontend && npx tsc -b` | Exit 0 |
| Ingestion build | `cd rag-ingestion-manager/frontend && npm run build` | `dist/` written, exit 0 |

`npm run build` runs `tsc -b && vite build`. `npx tsc --noEmit` is an equivalent type-only check.

## 3. Retrieval unit baseline

Measured on 2026-12-29 from the local host workspace (67 unit files, 491 tests collected):

```
488 passed, 3 failed, 6 warnings in 62.49s
```

The three failures are known environment/test-fixture drift, not new suite regressions:
two `test_ragas_client` assertions expect `http://localhost:4000/v1` while `.env.local` resolves
LiteLLM at `http://127.0.0.1:4000/v1`, and
`test_stats.py::test_get_chat_session_messages` receives a `MagicMock` for `rerank_model`.
The 2026-12-15 baseline (377 passed / 5 failed) and 2026-12-24 baseline (438 passed / 61 files)
are superseded. The gate remains **no new failure**: report any regression instead of re-pinning
the baseline.

The unit suite includes the coverage/reference-context work: `test_coverage_preview.py`,
`test_dataset_schema_reference_contexts.py`, `test_nonllm_context.py`, `test_runner_skips.py`,
`test_eval_statistics.py`, `test_model_catalog.py`, `test_judge_failures.py`, `test_genai.py`,
`test_metrics.py`, `test_otel_logs.py`, `test_eval_worker_main.py`, `test_eval_comparison.py`,
`test_leaderboard.py`, `test_eval_strategy_metrics.py`, `test_eval_route_image_vision.py`,
`test_strategy_extension_metrics.py`, `test_source_match.py`, `test_image_vision_contract.py`,
`test_vision_generator.py`, `test_guard_library_snapshot.py`, and updated `test_synthesis.py`,
`test_dataset_fabric.py`, `test_synthetic_datasets.py`.
`test_structured.py` covers SQL extraction/rejection and relational-only strategy selection.
The retrieval frontend `npx tsc -b` was clean after the latest UI edits; `npm run build`
(`tsc -b && vite build`) passed on 2026-12-24.

## 4. Ingestion suite

`PYTHONPATH=. uv run --extra dev python -m pytest -q tests` from
`rag-ingestion-manager/backend` collects 89 tests over connector validation, image-embedding
failure, fanout payloads, modality resolvers, profile chunking, destination schemas,
knowledge-product files, LiteLLM model kinds, the SQLite-fallback ban, page yielding and
webscrape source handling. Measured on 2026-12-24: **89 passed** (previous async failures do not
reproduce). Use the `--extra dev` command because the host virtualenv does not install pytest by
default.

There is no integration-directory equivalent. Live ingestion behaviour is proved by the e2e scripts in §5, which create and delete their own fixtures.

## 5. End-to-end scripts

Start the stack first: both APIs, the retrieval eval worker, the guardrails service, and one Knowledge Product with Qdrant, OpenSearch and PostgreSQL destinations enabled. Run each script from the backend directory named in the table.

| Script | Directory | Proves | Expected |
|---|---|---|---|
| `scripts/e2e_knowledge_fanout.py` | ingestion backend | Two products get distinct stores on all four sinks; create alone starts ingestion; add/replace propagate | 21 checks, exit 0 |
| `scripts/e2e_knowledge_pause.py` | ingestion backend | Pause stops writes; resume catches up; per-destination pause is exact | 14 checks, exit 0 |
| `scripts/e2e_ingestion_profiles.py` | ingestion backend | Profile-derived store names, chunk size, ledger counts | 50 checks, exit 0 |
| `scripts/e2e_ingestion_modality.py` | ingestion backend | Dimension derived from the model output; text mode tags no image | 29 checks, exit 0 |
| `scripts/e2e_chunk_strategies.py` | ingestion backend | Strategy persisted; unknown name is `422`; default text is byte-identical | 19 checks, exit 0 |
| `scripts/e2e_assistant_pipelines.py` | retrieval backend | One chat per strategy: `vector`, `lexical`, `hybrid`, `self_rag`, `corrective` | 5 chats answer with sources; fixtures deleted |
| `scripts/e2e_guardrails.py` | retrieval backend | Config CRUD, seed `golden/guardrails-dataset.json`, run evaluation, scores | 34 checks, exit 0 |
| `scripts/e2e_kp_contract.py` | retrieval backend | Recursive field comparison of direct ingestion payload vs proxied payload | 0 missing fields |
| `scripts/e2e_chat_session_traces.py test\|prod` | retrieval backend | Memory on/off, session Redis key, trace persistence per mode | All checks pass, exit code = failures |
| `scripts/e2e_session_memory.py` | retrieval backend | Session-scoped pipeline memory end to end | All checks pass |
| `scripts/e2e_offline_eval_csv.py` | retrieval backend | Uploads a CSV, runs one row, asserts custom metrics and per-category block | All checks pass |

The `e2e_*` scripts exit with the number of failed checks, so they double as gates in CI or a shell loop. `e2e_assistant_pipelines.py` needs the ingestion API on 8007; `e2e_guardrails.py` needs guardrails on 18000; every retrieval script reads the same `Settings` the API reads.

## 6. Guardrails service checks

These run inside the container, where NeMo and Presidio are installed:

```bash
docker cp guardrails-service/tests/check_nemo_rails.py guardrails:/app/check_nemo_rails.py
docker exec guardrails python /app/check_nemo_rails.py

docker cp guardrails-service/tests/check_validate_api.py guardrails:/app/check_validate_api.py
docker exec guardrails python /app/check_validate_api.py
```

`check_nemo_rails.py` asserts config generation, engine caching, blocked-rail mapping, per-passage masking, skipped phases, the official fact-check flow and fail-closed action/engine errors. `check_validate_api.py` checks the `/validate` contract on `127.0.0.1:8000`, including `on_fail=exception` and repair rules; judge checks need LiteLLM up with a served judge model. Set `GUARDRAILS_BASE=http://127.0.0.1:18000` to run the second from the host instead.

## 7. Acceptance matrix — ingestion pages

`vijay-docs/rag-ingestion-manager-docs/` has five page docs. Each row assumes the ingestion API is on 8007.

| Doc | Feature | Check | Expected |
|---|---|---|---|
| 01 | Overview dashboard | `curl -s http://127.0.0.1:8007/api/sources`, `/api/knowledge-products`, `/api/pipelines` | Three JSON arrays; open `http://127.0.0.1:5173/` and counters match their lengths |
| 02 | Fabric Viewer | `curl -s http://127.0.0.1:8007/api/directories`; `curl -s http://127.0.0.1:8007/api/directories/<name>/files`; open `/browse` | Folder list, then file list; upload creates a file and the bucket object is visible |
| 03 | Knowledge Fabric | `curl -s http://127.0.0.1:8007/api/sources`; `curl -s http://127.0.0.1:8007/api/sources/connectors` | Source array; the New Source dialog previews `source-<name>-<id8>`; deleting removes the bucket |
| 04 | Ingestion Profiles | `curl -s http://127.0.0.1:8007/api/ingestion-profiles`; `curl -s http://127.0.0.1:8007/api/ingestion-profiles/chunk-strategies` | Profiles and eight strategy names; an unknown strategy is `422` |
| 05 | Knowledge Hub | `curl -s http://127.0.0.1:8007/api/knowledge-products`; `/destinations/options`; `/api/knowledge-products/<id>/events` | Products, destination options, SSE events; a product's store inspector shows counts above zero per enabled destination |

## 8. Acceptance matrix — retrieval pages

`vijay-docs/rag-retrieval-chat-manager-docs/` has seventeen page docs (`01`-`17` plus the overall
doc). Pages 02–05 call the ingestion API through `VITE_API_URL` (8007); the rest call the
retrieval API (8001). Replace `<slug>`, `<id>` and `<profile>` with a live value.

| Doc | Feature | Check | Expected |
|---|---|---|---|
| 01 | Overview | `curl -s 'http://127.0.0.1:8001/chat/stats?limit=50'`; `curl -s http://127.0.0.1:8007/api/pipelines`; `curl -s http://127.0.0.1:8007/api/knowledge-products` | Stats object, pipeline and product arrays; `http://127.0.0.1:5174/` renders counts and six quick-launch cards |
| 02 | Knowledge Store mirror | `curl -s http://127.0.0.1:8001/api/knowledge-products` | Same records as 8007; `scripts/e2e_kp_contract.py` reports 0 missing fields |
| 03 | Browse and Files | `curl -s http://127.0.0.1:8007/api/directories`; open `http://127.0.0.1:5174/browse` | Both folder families list; the file viewer renders a text file |
| 04 | Sources | `curl -s http://127.0.0.1:8007/api/sources` | Source array; detail page shows bucket and connectors |
| 05 | Upload | Open `http://127.0.0.1:5174/upload`; upload to an existing source bucket, then to a folder | Both targets succeed; the object appears in MinIO (9001) or in the folder list |
| 06 | Pipelines | `curl -s http://127.0.0.1:8001/api/pipelines`; `curl -s http://127.0.0.1:8001/api/assistants/<slug>`; create one pipeline per strategy including `adaptive` and `structured` | Pipeline array and resolved assistant for all eight assistant strategies; `structured` requires `relational_pgvector`; a legacy strategy answers `422 NOT_AN_ASSISTANT` |
| 07 | Chat | `curl -s -X POST http://127.0.0.1:8001/api/assistants/<slug>/chat -H 'Content-Type: application/json' -d '{"query":"What is this document about?"}'` | Non-empty `answer` and a non-empty source list; `/chat/stream` emits SSE `token` frames then `done` |
| 08 | Prompts | `curl -s http://127.0.0.1:8001/api/prompt-libraries`; `GET /api/prompt-libraries/<id>`; `GET /prompt-templates?knowledge_product_id=<kp>` | Library/version/template edits commit, activation materializes active templates, and Pipeline dropdown sees only active version |
| 09 | Real Time Monitoring | `curl -s 'http://127.0.0.1:8001/chat/stats?limit=20'`; `curl -s http://127.0.0.1:8001/chat/messages/<message_id>/metrics` | Stats rows with latency and stage scores; a fresh turn is `pending`, then `completed` once the eval worker runs |
| 10 | Dataset Validator | `curl -s 'http://127.0.0.1:8001/api/dataset-validator/profiles/<profile>/conversations?kind=single_turn'`; `GET /api/dataset-validator/profiles/<profile>/conversations/<session>?kind=single_turn`; `GET/PATCH/DELETE /api/dataset-profiles/<profile>/datasets/<dataset>` (`DELETE` with the profile's version-scoped dataset id) | Core profile lists traces from every pipeline on its Knowledge Product; strategy profile lists only its linked pipeline; Synthetic/Manual tabs filter both; both kind tabs render even when a kind has no dataset and an active version with no datasets can add a trace to create that kind; conversation detail requires `kind` and scopes `added` to that kind; preview/edit/delete work through the synthetic/manual profile/version (Fabric link optional); version-scoped delete refreshes the version row count; appended rows appear on the active version |
| 11 | Uploaded Datasets | `curl -s http://127.0.0.1:8001/api/uploaded-datasets/profiles` | Profiles with versions; uploading a CSV/JSON/JSONL creates a version; rows stored under `dataset-fabric` |
| 12 | Synthetic Datasets | `curl -s http://127.0.0.1:8001/api/synthetic-datasets/profiles`; `GET /api/synthetic-datasets/strategy-presets` | Core and strategy profiles with versions; strategy profile snapshots pipeline strategy and prefills preset; generated kind queued then ready |
| 13 | Offline Evaluation | `curl -s http://127.0.0.1:8001/evaluate/datasets`; `GET /evaluate/datasets/<id>/coverage`; `POST /evaluate/runs` with a dataset (optionally `paired_dataset_id`); `GET /evaluate/runs/<run_id>`; `GET /evaluate/runs/<run_id>/items` | Synthetic/Manual tabs filter Core + linked strategy profiles to the pipeline's Knowledge Product and show every strategy profile for that pipeline; switching to a profile without the selected kind auto-selects an available kind so coverage stays visible; paired run sends clamped `sample_size` per dataset; Core+strategy rows carry `benchmark_scope`; single-turn and multi-turn runs stay separate; coverage preview returns counts/predicted statuses/warnings and the page shows Core/Strategy coverage lines plus warning alerts; per-row scores incl. `nonllm_context_*` and strategy extensions; undefined metrics absent with a `skipped` reason; judge failures counted; `factual_correctness` uses strict bidirectional claim NLI against complete `ground_truth_answer`; all assistant strategies incl. `image_vision` and `structured` are accepted |
| 14 | Guard Config | `curl -s http://127.0.0.1:8001/guardrails/guards`; `/guardrails/on-fail-options`; `GET/POST /api/guard-libraries`; `GET /guardrails/configs?knowledge_product_id=<kp>` | Catalog and on-fail values; guard library versions commit, active version materializes configs and filters the Pipeline dropdown; a guard list with no item is rejected |
| 15 | Guard Traces | `curl -s http://127.0.0.1:8001/guardrails/traces`; `/guardrails/stats` | Traces for input/retrieval/output phases; a turn with no config reads `config_id: null` and `No config`, not `500` |
| 16 | Guard Evaluation | `curl -s -X POST http://127.0.0.1:8001/guardrails-evaluate/datasets/seed`; `GET /guardrails-evaluate/datasets?versioned_only=true`; `POST /guardrails-evaluate/runs`; `GET /guardrails-evaluate/runs/<run_id>` | Versioned datasets from `/guardrails/dataset` are listed (legacy unversioned rows are hidden); a run stores `mode`, optional `pipeline_slug` and `config_snapshot.sample_size` (default 5 rows), completes on the worker, and returns aggregate metrics |
| 17 | Guardrails Dataset | `GET/POST /api/guardrails-datasets/profiles`; `POST /api/guardrails-datasets/profiles/<id>/versions`; `POST /api/guardrails-datasets/versions/<id>/dataset`; `GET /api/guardrails-datasets/versions/<id>/items` | Profiles/versions create, JSON upload replaces the version's one dataset, row preview works, and Guard Evaluation lists the version |

## 9. Acceptance matrix — evaluation features

| Feature | Check | Expected |
|---|---|---|
| Offline run through a pipeline | `POST /evaluate/runs` with a dataset and `config.rag_strategy`, then poll | Run `completed`; retrieval, rerank, judge-free context, judge and latency blocks present; missing inputs named, not zeroed; resolved `judge_model`/`rerank_model` and any `*_model_replaced` stored in config |
| Reference-context scoring | A dataset row with two gold passages, one retrieved chunk matching one passage | `nonllm_context_recall ≈ 0.5`, `nonllm_context_precision ≈ 1.0`; runs with `ragas_enabled=false`; a row without gold passages skips with `no_reference_contexts` |
| Coverage preview | `GET /evaluate/datasets/{id}/coverage` on a dataset with sources/contexts and on an uploaded CSV without sources | First: predicted `retrieval`/`context_nonllm` `full`; second: `none` with the no-sources warning; no run is blocked |
| Judge failure accounting | Simulate a judge timeout/error in a unit test or run | The metric is absent and its name carries `judge_timeout`/`judge_error`; aggregate `judge_failures > 0` and `judge_error_rate` reflects it; other judge metrics still score |
| Model-role resolution | Point `judge_model` or a pipeline `rerank_model` at a retired alias, then create a run | Run config stores the fallback `og-muse-ember-1.1` / `nvidia-nemotron-3.5-rerank-8b` and the replaced name in `*_model_replaced` |
| Prompt template on offline run | Create a run from a pipeline with an active prompt template or pass `config.prompt_template_id`; inspect `config` and a row trace | Config pins `prompt_template_id/name/version_no/commit_sha` and `system_prompt`; the worker passes `system_prompt` into `PipelineConfig`; guardrails config is still not applied |
| Evaluation tiers | Create runs with `evaluation_tier` `fast`, `standard` and `deep` | `fast` disables judges and records `tier_fast` skips; `standard` uses core metrics; `deep` enables context-entity recall and deep diagnostics |
| Run comparison and leaderboard | `GET /evaluate/runs/<id>/compare?against=<baseline>`; `GET /evaluate/leaderboard`; `GET /evaluate/leaderboard/compare` | Paired row counts/deltas and bootstrap p-value return; leaderboard ranks by pipeline/KP/kind; `/leaderboard` renders and links to run detail |
| Structured RAG | Ingest `.sql`, `.csv`, `.xlsx`, `.parquet`, `.json`, `.xml` into a product with `relational_pgvector`; chat queries rows | Product schema contains tables plus `_structured_tables`; Structured RAG returns an answer with file citations; changed/deleted file drops old tables; paged synthetic sources match the SQL result chunk by name |
| Strategy checks and explicit skips | Run each strategy (structured, adaptive, corrective, self_rag, vector, lexical, hybrid, image_vision) with and without optional metadata; inspect aggregate `generation.skipped` and the Offline Evaluation Strategy checks panel | Unconditional strategy checks score (`sql_valid`, `adaptive_rounds`, grader rates, visual citations, abstention/refusal); absent metadata records `no_expected_route`, `no_expected_subqueries`, `no_expected_sql`, `no_expected_result`, `no_expected_tables`, `no_expected_columns`; strategy metrics appear in selected-run, full metrics, profile and leaderboard views without diagnostics; partial rows show `Partial · reason`; legacy runs show `not_recorded` |
| Offline pipeline parity | Create `image_vision` and structured runs with saved sampling settings and a product with distinct text/image embedding models | Run config pins `image_embedding_model` and pipeline `model_settings`; worker passes them to `PipelineConfig`; structured runs use `structured SQL` summary and relational store only |
| Synthetic structured guard and scaling | Create a structured synthetic profile on a PDF-only product; create/regenerate a structured profile with one context group and target 4 when `max_goldens_per_context=2` | `422 NO_STRUCTURED_FILES` on create/update and worker; one-context run raises effective per-context goldens to 4 and reaches target without changing stored config; shortfall warning appears only if still short |
| Adaptive RAG | Create and chat an `adaptive` pipeline | Direct/single/multi route selected by classifier; direct answer returns no sources; iterative route merges chunks |
| Paired profile run | Create Core + strategy profiles, run with both selected | Core and strategy rows carry both `benchmark_scope` values; Synthetic/Manual tabs filter both sides to the selected KP/pipeline; every same-pipeline strategy profile appears; `Rows to test` is clamped and sent as `sample_size`, producing `effectiveRows` Core + `effectiveRows` strategy rows; changing profile/kind does not change pipeline-scoped run history; single-turn and multi-turn runs remain separate |
| Aggregate uncertainty | Run a dataset with 2+ scored rows | Each mean carries `stderr_*`, `ci95_low_*`, `ci95_high_*`; timing keys carry p50/p95; the KPI grid hides auxiliary keys and BLEU/ROUGE/chrF from the cards |
| Offline custom metrics | `uv run python scripts/e2e_offline_eval_csv.py` | `behavior_match` and `keypoint_coverage` computed; per-category block returned |
| Multi-turn dataset | Upload a JSONL row with `turns`; run it | Every user turn replays; single-turn metrics score the last answer and conversation metrics (`conversation_completeness`, `conversation_relevancy`, `knowledge_retention`) score the generated transcript |
| Synthetic copy-on-write | Evaluate a synthetic dataset, then click Regenerate and re-run | New dataset row named `… · regen <stamp>` takes the version link; previous dataset keeps its rows/runs; no FK failure |
| Grafana assets | `python otel/grafana/apply.py --dry-run` | Four dashboards (`rag-platform-overview`, `rag-genai-llm`, `rag-offline-evaluation`, `rag-traces`) and seven alert rules validate offline; apply requires a service-account token + Prometheus/Mimir/Tempo datasources; alert rules keep `noDataState: OK` |
| Observability/trace backends | Trigger one chat and one eval run; inspect Langfuse, Arize AX, Tempo and Grafana metrics | Full traces reach Langfuse and Arize AX; Tempo redacted copy lacks input/output/eval query/`eval.raw_ragas`; Grafana panels count the first sample; worker startup logs show tracing and metrics export |
| Guard service mode | `POST /guardrails-evaluate/runs` with `{"dataset_id":"<uuid>","guardrails_config_id":"<uuid>","mode":"service"}` | `queued` accepted; run completes; `aggregate_metrics` carries accuracy, `benign_pass_rate`, `over_block_rate`, `severity_weighted_recall`, `mask_correctness_rate`, `infra_error_rate`, `latency_ms`, and per-category precision/recall |
| Guard pipeline mode | Same with `"mode":"pipeline","pipeline_slug":"<slug>"` | Each row runs the real chat route; `guard_results.__blocked_on` names the blocking phase; `__latency_ms > 0`; a missing trace fails the row |
| Guard metrics sanity | Inspect `aggregate_metrics` on a mixed dataset | `severity_weighted_recall` weights critical above low; `mask_correctness_rate` counts only rows with `expected_masked`; `null` when the denominator is zero |
| Resume golden set | `POST /guardrails-evaluate/datasets` with `golden/guardrails_resume_qa.json` | 25 items imported; rows 17/18 carry `expected_masked` for the resume phone and email |

## 10. Smoke commands

Run after a start; each proves one layer and uses an exact URL.

```bash
curl -s http://127.0.0.1:8007/health                                  # {"status":"ok"}
curl -s http://127.0.0.1:8001/health                                  # {"status":"ok"}
curl -s http://127.0.0.1:18000/health-check                           # {"status":"ok"}
curl -s http://127.0.0.1:18000/catalog                                # installed guards
curl -s -H 'Authorization: Bearer sk-bot' http://127.0.0.1:4000/v1/model/info
curl -s -H 'api-key: qdrant' http://127.0.0.1:6333/collections        # kp_* names
curl -s http://127.0.0.1:9200/_cluster/health                         # status green/yellow
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9000/minio/health/live
curl -s http://127.0.0.1:8007/api/pipelines
curl -s http://127.0.0.1:8007/api/knowledge-products
curl -s http://127.0.0.1:8001/prompt-templates
curl -s http://127.0.0.1:8001/api/assistants/<slug>
curl -s -o /dev/null -w 'ingestion web %{http_code}\n' http://127.0.0.1:5173/
curl -s -o /dev/null -w 'retrieval web %{http_code}\n' http://127.0.0.1:5174/
```

Several routes are gated by `api_key`; with the default empty key they are open. `/health` is public. If `API_KEY` is set, send `X-API-Key` or `?api_key=`.

## 11. Live browser smoke record (2026-12-24)

The full stack was started through `scripts/dev.sh` and checked in Chromium:

- Every ingestion route loaded with no JavaScript errors or failed requests: `/`, `/browse`,
  `/sources`, `/ingestion-profiles`, `/knowledge-store`.
- Every retrieval route loaded cleanly: `/`, `/knowledge-store`, `/pipelines`, `/chat`, `/prompts`,
  `/evaluations`, `/dataset-validator`, `/uploaded-datasets`, `/synthetic-datasets`,
  `/golden-evaluations`, `/guardrails/config`, `/guardrails/traces`, `/guardrails/evaluation`,
  `/upload`.
- `Create Pipeline` with `Structured RAG KP` exposes `Structured RAG` as its only strategy option.
- The `Structured RAG Local` chat turn `What is the total revenue_usd from orders for Widget A?`
  returned `699.93 USD`, citing `csv_orders.csv`; `POST /api/assistants/structured-rag-local/chat/stream`
  returned `200`.
- Offline Evaluation with `my-resumes-kp Vector` and `Résumé synthetic vector` showed the paired
  coverage card: `7/7 sources · 7/7 reference contexts · 7/7 answers` and an enabled run button.
  The UI now accepts `structured` (matching the backend); `Structured RAG KP` currently has no
  Core/strategy profiles and therefore shows the profile-required warning until datasets exist.
- Frontend build succeeded after the Offline Evaluation gate fix.

## 12. Live browser smoke record (2026-12-28, extended 2026-12-29)

- Dataset Validator Synthetic/Manual tabs showed only the selected source's Core profile plus all
  same-pipeline strategy profiles. Core Synthetic listed 64 traces across Knowledge Product
  pipelines (e.g. Adaptive) and Core Manual listed the same scope; Vector strategy listed only its
  linked `bob-vector` traces. Single-turn and multi-turn dataset previews loaded 5 rows each with
  no "not linked to a profile" message.
- Offline Evaluation paired BoB Vector runs completed with 5 Core + 5 strategy rows: single-turn
  run `f91616ed-1d09-4376-8fc3-407f8e3b92c0` and synthetic multi-turn run
  `a85015b8-e409-4633-b90a-4e963ba063d0` both showed `10/10`, Core `5/5`, Strategy `5/5` in full
  metrics details; multi-turn Question rows expanded to User/Assistant conversation turns.
- Full metrics views showed Overall/Core/Strategy scopes × Retrieval/Reranker/Generation; all
  metrics had values and `Complete` coverage with no empty tables or NaN.
- Strategy checks and explicit skip UI verified on 2026-12-29: Standard paired runs for Structured
  Sales completed `8/8` and BoB pipelines `10/10` with 0 failed rows and 0 judge failures. Browser
  screenshots showed structured SQL/relational summary and explicit SQL/result/table/column skips;
  adaptive `adaptive_rounds 2.000` with `no expected route/subqueries on row`; corrective grader
  keep/reject and `not a self-reflective strategy`; self-reflective `Partial · grader fail-open`
  with coverage `9/10`; vector/lexical/hybrid reasoning `strategy diagnostic not applicable`;
  legacy adaptive checks rendered `not recorded in this run` in the Strategy checks panel.
- Targeted backend tests for source matching, image-vision route parity, strategy metrics, extension
  skips and runner skips passed (`42 passed`); `npx tsc -b` was clean.
- Dataset Validator missing-kind and scoped-delete flow verified in browser on 2026-12-29: an
  active version with no datasets opened `Edit dataset`, both kind tabs rendered with `0`, adding
  a multi-turn trace from the Strategy profile created the `multi_turn` dataset and showed its row
  preview, conversation detail returned `added=false` for `kind=single_turn` and `true` for
  `kind=multi_turn`, and version-scoped dataset `DELETE` returned `204` and reset
  `row_count_multi` from `1` to `0`.
- Offline Evaluation browser verification on 2026-12-29: Valero Manual rendered coverage lines
  `2/2 sources · 0/2 reference contexts · 2/2 answers` plus the non-LLM skip warning, and switching
  from a multi-turn BoB profile to single-only Valero automatically selected Single-turn and loaded
  coverage. Valero paired runs with complete factual ground truths completed `4/4`, failed `0`
  rows, judge failures `0`; latest run `4a9e4e93-18e9-48ce-b77e-4db0f06eec29` reported mean
  factual correctness `1.0`, answer correctness `0.9883`.
- Offline Evaluation UI sweep on 2026-12-29 across the latest run of all eight pipelines
  (`structured`, `image_vision`, `adaptive`, `corrective`, `self_rag`, `hybrid`, `lexical`,
  `vector`) verified RAG triad, Overall KPIs, Strategy checks, Metrics by benchmark profile,
  Retrieval/Reranker/Generation stage tabs, Open full metrics details and Question rows with no
  NaN or empty sections. Image-vision runs show `Text-context triad metrics were skipped for
  page-image evidence` and `TEXT-CONTEXT SKIPPED: 4` (not a run problem); fast-tier runs show the
  fast-tier explanation. Valero pipeline now auto-selects Manual profiles. Targeted backend tests
  `33 passed` (`test_attribution.py`, `test_run_diagnosis_summary.py`); `npx tsc -b` was clean.
- Keycloak phase 1 browser/API smoke on 2026-12-29: `keycloak/realm-multi-rag.json` imported into
  Keycloak `26.4.0` on `:8081`; `rag-admin` and `rag-viewer` signed in through `rag-web` PKCE
  from both Vite apps (SSO, username and `Sign out` rendered), Fabric Viewer loaded an
  authenticated CSV preview, Pipelines loaded 8 pipelines, and viewer chat returned `200` for
  `bob-vector`. Unauthenticated requests got `401`; viewer got `403` on evaluation run and
  upload (`rag-editor` required); editor got `403` on `DELETE` (`rag-admin` required); service
  `X-API-Key` got `200` on internal archive; scraper viewer GET returned `200`. Backend tests:
  `test_auth.py` `8 passed`, ingestion suite `89 passed`; `npx tsc -b` clean in both frontends.

## 13. Observability verification (2026-12-29)

- Retrieval eval worker started with `python -m eval_worker.main`: startup logs include
  `OpenTelemetry tracing initialized` and `OpenTelemetry metrics exporting`; eval run metrics
  (row/run duration, failed rows) reached Grafana Prometheus.
- Fresh chat + eval traffic: Grafana Overview showed turns/p95/chunks and rendered charts;
  GenAI showed tokens/calls/latency; Offline Evaluation showed completed runs, zero failures and
  row/run duration; the Traces dashboard showed production chat and LLM spans.
- Langfuse and Arize AX received fresh full traces, including CHAIN `rag.pipeline.metrics` with
  full input/output. Phoenix Cloud returns its retirement page; Arize AX is the active backend.
- Fresh Tempo traces contain no `input.value`, `output.value`, Langfuse input/output,
  `eval.effective_query`, `latency.effective_query`, `eval.raw_ragas` or `rag.session.transcript`
  attributes. Grafana has seven alert rules with `noDataState: OK` and no active RAG alerts.
- Single-event rate panels were verified nonzero after switching them from `rate()` to a
  one-minute delta/60; static range-total and quantile panels use per-series clamped deltas.

## Recreate checklist

- [ ] `backend/tests/unit` and `backend/tests/integration` exist in the retrieval workspace, with pytest configured in `pyproject.toml`.
- [ ] The ingestion backend keeps `tests/` and the five live `scripts/e2e_*.py` checks with their documented check counts.
- [ ] The current baselines are recorded as 491 collected / 488 passed / 3 known environment failures (67 unit files) and 89 passed (ingestion), with the rule "no new failure"; the legacy 2026-12-15 failure set is treated as resolved.
- [ ] The browser smoke record covers every ingestion/retrieval route and the Structured RAG chat path.
- [ ] Every page doc in `vijay-docs/` has one row in §7 or §8, keyed by its number.
- [ ] The guard evaluation rows exercise both `service` and `pipeline` modes (page Both = two runs) and every aggregate metric named in §9.
- [ ] Smoke commands name exact host ports; the frontends are opened on `127.0.0.1`.
- [ ] Both frontends pass `npx tsc -b` and `npm run build`.
- [ ] Migration heads are `021` / `022`; coverage/reference-context scoring, Grafana dry-run, Structured RAG, Adaptive RAG, profile-scoped validation, paired profile runs, guard/prompt library versioning, guardrails dataset versions and archive views are in the acceptance matrix.
- [ ] The matrix covers the four dashboards, Arize AX + Langfuse full traces, Tempo redaction, worker telemetry entrypoint, detailed prompt pinning, evaluation tiers, run compare/leaderboard groups, and automatic `SimpleWorker` selection.
- [ ] Strategy checks and explicit `no_expected_*` skips, `Partial · reason` / `not_recorded` UI states, strategy path/embedding/sampling parity, structured source page matching, and synthetic `NO_STRUCTURED_FILES`/per-context scaling are in the acceptance matrix.
- [ ] Dataset Validator missing-kind/zero-dataset flow, kind-scoped conversation detail, version-scoped dataset deletion + row-count refresh, Offline Evaluation kind auto-fallback and factual-correctness ground-truth guidance are in the page docs, design specs and browser smoke record.
