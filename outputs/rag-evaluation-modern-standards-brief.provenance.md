# Provenance — rag-evaluation-modern-standards-brief.md

Produced **2026-12-22** for the question: *Which is the best way to evaluate a RAG of any strategy, with faster execution and complete coverage, under 2026–2027 standards?*

## Evidence-gathering steps

| Step | Action | Used for |
|---|---|---|
| Project inventory | `rg` across `rag-retrieval-chat-manager/backend`, `frontend`, `vijay-docs`, `design` for Ragas, DeepEval, Langfuse, Phoenix, OTel, Grafana | establish what the project actually uses |
| Code read | inspected `libs/eval-core/src/eval_core/ragas_client.py`, `runner.py`, `coverage.py`, `synthesis.py`, `statistics.py`, `libs/shared/src/rag_shared/config.py`, `apps/rag-api/src/rag_api/routes/chat.py`, `otlp_turns.py`, `eval_worker/tasks.py`, `GoldenEvaluationsPage.tsx` | map current implementation vs layered/funnel pattern |
| Operational evidence | local Postgres `evaluation_runs`/`evaluation_run_items` query for 10 paired runs; prior logs/API run durations | quantify latency and judge-skips (observational, not controlled) |
| Web search | Google/Parallel fallback queries for Ragas, DeepEval, Langfuse, TruLens, Phoenix, MLflow, Microsoft Foundry, Promptfoo, Google Cloud, OpenTelemetry GenAI, RAGChecker, ARES, GraphRAG-Bench, RAGCap-Bench, MT-Bench judge biases, ML@Scale 2026, ITU/China/ISO/CEN RAG standards | find current guidance and primary sources |
| Primary-page verification | Read official docs/papers listed in `External sources`; read ITU-T F.748.52 summary, SAMR GB/Z 236-2026 and SJ/T 12117-2026 pages, Genorma ISO/IEC NP TS 26200.2 / 27271 / prEN 23282 pages, GOV.UK RAG guidance, OTel raw GitHub specs | verify standards status, dates, scope, and claims |
| Review agents | `BriefReviewer` review (spot-checked 15 sources + repo paths); `StandardVerifier` independent standards sweep | corrected overclaims, added formal standards, fixed project-fit claims and OTel attribute names |
| Synthesis | Compared the proposal, formal standards, practitioner guidance, research papers, and repository reality | revised brief and recommendations |

## Claim → evidence

| Claim in brief | Evidence | Type |
|---|---|---|
| Formal RAG evaluation standards exist: ITU-T F.748.52 (03/2025), SJ/T 12117-2026 (2026-04-28), GB/Z 236-2026 (2026-08-27) | ITU-T summary page title/date/scope [W25]; SAMR GB/Z 236-2026 title/status/date [W26]; SAMR SJ/T 12117-2026 title/status/dates [W27] | web (primary pages read) |
| No published 2027 certification standard or single mandatory global standard identified; RAG-specific international standardization is at initial ballot | ISO/IEC NP TS 26200.2 stage 10.20 NP ballot initiated 2026-10-30 [W28]; ISO/IEC NP TS 27271 stage 10.20 NP ballot initiated 2026-11-16 [W29]; targeted searches found no published 2027 standard. Absence is scoped to reviewed sources, not global proof. | web + synthesis |
| prEN ISO/IEC 23282 is general NLP evaluation methods, close of voting 2026-11-25, related to EU AI Act 2024/1689, not RAG-specific | Genorma prEN page: scope, stage 40.60, related legislation 2024/1689 [W30] | web (primary page read) |
| GOV.UK recommends evaluating retrieval and generation separately and overall; notes synthetic data, precision/recall, security/privacy | GOV.UK AI Insights RAG Systems, updated 2026-08-03, RAG evaluation and Security/privacy sections [W31] | web (primary page read) |
| Detailed metric lists/Appendix A of Chinese standards | **Not independently verified** in this session: official SAMR summary pages show titles/status/dates, not full text; full-text metric clauses are not asserted in the brief. Earlier verifier detail about Appendix A was not used as a verified claim. | limitation |
| Retrieval and generation should be evaluated separately | [W6] DeepEval RAG guide; [W7] Langfuse RAG guide; [W16] MLflow guide; [W17] Microsoft Foundry; [W18] ML@Scale; [W19] Promptfoo; [W31] GOV.UK | web |
| Ragas metrics include context precision/recall/entity recall, faithfulness, response relevancy, noise sensitivity, factual/semantic/traditional metrics, and agent/tool metrics; LLM-based metrics may use one or more LLM calls | [W1] Ragas available metrics | web |
| Faithfulness is supported claims / total claims; HHEM-2.1-Open is documented under legacy API | [W2] Ragas Faithfulness (shows formula and HHEM under Legacy Metrics API) | web |
| Context recall variants: LLM uses reference claim attribution; NonLLM matches reference contexts by string similarity; IDBased uses context IDs; legacy API note | [W3] Ragas Context Recall | web |
| Ragas evaluation rows contain query, retrieved contexts, response, optional reference | [W4] Ragas simple RAG evaluation guide | web |
| DeepEval provides contextual precision/recall/relevancy and generation answer relevancy/faithfulness, custom `GEval`, and pytest/CI integration | [W6] DeepEval RAG guide | web |
| Langfuse recommends recall@k with labels, context relevance judge without labels, faithfulness/answer relevance, answer correctness, and offline experiments + sampled production evaluators | [W7] Langfuse RAG guide; [W10] production traffic | web |
| Langfuse recommends cheapest reliable method per dimension, deterministic screen on everything then judges on flagged+sample, 3–5 dimensions, avoid compound dimensions, CI gate dataset tens to low hundreds, sampling 5–10%, human calibration | [W8] Langfuse evaluation strategy (reviewer confirmed exact phrases) | web |
| Langfuse evaluator definitions are versioned; judges should be calibrated against labeled examples; structured score types; worker retries; sampling controls cost | [W9] Langfuse LLM-as-a-judge | web |
| Google recommends a repeatable testing framework with golden questions/reference dataset, changing one variable at a time, and human evaluation | [W11] Google Cloud blog, published 2024-12-19 | web |
| OTel `gen_ai.evaluation.result` event attributes are `gen_ai.evaluation.name`, `gen_ai.evaluation.score.value`, `gen_ai.evaluation.score.label`, `gen_ai.evaluation.explanation`, plus parent span or `gen_ai.response.id`; status Development | [W12][W13] OTel GenAI raw GitHub specs, accessed 2026-12-22 | web (primary spec read) |
| RAG triad = context relevance, groundedness, answer relevance | [W14] TruLens RAG Triad | web |
| Phoenix provides prebuilt LLM and deterministic code evaluators; templates tested against golden datasets with F1 ≥ 85% | [W15] Arize Phoenix prebuilt metrics | web |
| MLflow evaluates retrieval relevance/sufficiency/groundedness separately, requires retriever traces, supports Ragas/DeepEval integrations, says to validate judges with human feedback | [W16] MLflow RAG Evaluation (last updated 2026-11-26) | web |
| Microsoft Foundry separates process and system evaluation; Document Retrieval with qrels computes Fidelity/NDCG/XDCG/Max Relevance/Holes | [W17] Microsoft Foundry RAG Evaluators (updated 2026-12-16) | web |
| ML@Scale recommends retrieval metrics recall@k/precision@k/MRR/NDCG, separate generation judges, golden dataset of a few hundred well-labeled examples with no-answer/multi-hop cases, judge calibration, pairwise randomized comparisons, CI gates, cost/latency budgets, sampled online judging; synthetic questions tend to paraphrase a single chunk | [W18] ML@Scale RAG evaluation (updated 2026-12-17); reviewer confirmed | web |
| RAGChecker uses claim-level entailment for overall/retriever/generator diagnosis; meta-evaluation reports stronger human correlation | [W20] RAGChecker arXiv:2408.08067 / NeurIPS 2024 | web (paper read) |
| ARES trains synthetic data + lightweight judges and uses prediction-powered inference with a few hundred human annotations | [W21] ARES ACL Anthology NAACL 2024 | web |
| GraphRAG-Bench covers graph construction, retrieval, generation across fact retrieval/complex reasoning/contextual summarization/creative generation; reports prior studies of GraphRAG underperforming vanilla RAG | [W22] GraphRAG-Bench site | web |
| RAGCap-Bench is a 255-question MCQ benchmark for agentic RAG intermediate capabilities: planning, evidence extraction, grounded reasoning, noise robustness | [W23] arXiv:2510.13910v1; reviewer confirmed 255 questions | web (paper read) |
| LLM judges have position, verbosity, and self-enhancement biases | [W24] Zheng et al., MT-Bench/Chatbot Arena (arXiv:2306.05685) | web |
| Project uses Ragas for offline metrics and DeepEval for synthetic data generation, not DeepEval metrics as the offline runner | `rag-retrieval-chat-manager/backend/libs/eval-core/pyproject.toml:19-20`; `libs/eval-core/src/eval_core/synthesis.py:30-32` imports `DeepEvalBaseLLM`, `Synthesizer`, `Evolution`; `runner.py`/`ragas_client.py` implement Ragas/custom metric path | repo code |
| Project uses Langfuse/Phoenix/OTel tracing/deep links | `apps/rag-api/src/rag_api/routes/chat.py:124-125,676-680,729-733`; `apps/rag-api/src/rag_api/otlp_turns.py:3,52,68`; `docker-compose.yaml:91-92` | repo code |
| Project already computes deterministic retrieval/rerank metrics, non-LLM context recall/precision, Ragas metrics, coverage preview, paired Core+strategy scopes, stage attribution | `runner.py:27-28,261,286,297,349-459`; `ragas_client.py:757-809,954-1056`; `coverage.py`; `attribution.py`; `evaluation_repository.py` aggregate/paired scope code | repo code |
| Multi-turn behavior: all user turns replayed with session memory; retrieval/generation metrics score final answer; conversation-level judge scores `conversation_completeness`, `conversation_relevancy`, `knowledge_retention` from generated transcript; no per-turn retrieval/generation scores | `runner.py:205,212-253,293-294,360`; `ragas_client.py:31-46,885-936,1006-1047`; reviewer confirmed | repo code |
| Project default judge/runtime settings: `JUDGE_MAX_TOKENS=35000`; `eval_row_concurrency=2` default; `ragas_context_entity_recall_enabled=False`; `ragas_deep_judge_enabled=False`; `chat_metrics_async`/`ragas_enabled` defaults true | `ragas_client.py:82`; `libs/shared/src/rag_shared/config.py:96,97,103,106,107`; `eval_worker/tasks.py:389-392`; `routes/chat.py:389-395`; reviewer confirmed | repo code |
| Project non-LLM context metrics use normalized Levenshtein similarity with 0.5 threshold (lexical, paraphrase-sensitive) | `ragas_client.py:757-809` | repo code |
| Measured run times: 14-row paired runs took 20–50 min at default concurrency; hybrid multi with `row_concurrency=14` took ~9 min; observational, not controlled | Local Postgres `evaluation_runs` query on 2026-12-22 for 10 runs: 5b5e167e 20.3m, fbaaf62c 26.6m, 51ee4c49 37.9m, 698c5132 32.8m, 13503cdb 25.4m, e9afa404 49.6m, 199c307e 20.5m, c2f8620f 36.0m, 124424e9 29.2m, 1dd2b1a8 9.0m (`row_concurrency=14`) | measured |
| UI shows many metrics because aggregate stores mean/stderr/CI for every numeric key and `StageKpis` for scopes does not filter auxiliary metrics | `GoldenEvaluationsPage.tsx` `OverallKpis` filters `AUXILIARY`/`NOISE`; `StageKpis` filters only duplicate `mean_accuracy`; `evaluation_repository.py` calls `_mean_coverage_percentiles` for each numeric key. Local keyword-single run 5b5e167e: retrieval 23 means +69 aux, reranker 11+33, generation 17+51 numeric entries | repo code + measured |
| Repo already has paired bootstrap/sign-flip statistics for candidate-vs-baseline comparison | `libs/eval-core/src/eval_core/statistics.py:39-95`; reviewer confirmed; UI `RunComparisonResponse`/`compareEvaluationRuns` | repo code |

## Review corrections incorporated

| Reviewer finding | Action in revised brief |
|---|---|
| Blanket "no formal standard" framing wrong; ITU-T/China standards exist and ISO/IEC/CEN projects are active | Added formal standards table (W25–W30), revised title/short answer, added formal-standard interpretation in §1/§3/§7 |
| 2027 horizon omitted ISO/IEC NP TS 26200.2/27271, prEN 23282, maturity caveats | Added exact stages/dates and "no 2027 publication date assumed"; removed blanket absence claim |
| One-call multi-criteria judge overstated independence; existing repo uses `asyncio.gather` | Reworded as labeled sub-scores requiring agreement testing; noted concurrency already exists, cost vs latency tradeoff, truncation risk; pilot via existing conversation judge |
| Dataset sizes/500+/"minutes, not hours" not evidence-backed | Removed 500+ and fixed runtime claim; labeled 50–100/few hundred as illustrative starting ranges; added paired power/MDE and slice coverage; distinguished practitioner guidance from controlled studies |
| Missing statistical decision rules and existing paired stats | Added paired delta/CI/practical-effect threshold, pre-registration, multiple comparisons, minimum sample/MDE, repeat seeds; noted repo `statistics.py` paired bootstrap/sign-flip |
| OTel attribute names abbreviated/wrong | Corrected to `gen_ai.evaluation.name`, `gen_ai.evaluation.score.value`, `gen_ai.evaluation.score.label`, `gen_ai.evaluation.explanation`; emphasized Development status in separate repo |
| Multi-turn statement vague/inaccurate; "inner/outer-layer" term wrong | State all turns replayed, final-answer retrieval/generation scoring, separate conversation judge fields, no per-turn scoring; reference `attribution.py` stage diagnosis |
| Missing synthetic-data bias/leakage | Added row-provenance/tagging/held-out slice policy and release restriction on synthetic-only sets |
| Missing cost model/online boundary/PII | Added cost per valid score/cache/retry/budget; online is asynchronous/post-response and cannot block; guardrails for in-flight; PII/redaction/retention; noted chat enqueues async metrics for every saved turn when enabled |
| Missing cross-strategy comparability/safety slice | Added controlled envelope, matched k/evidence, normalized units, micro/macro, latency/cost; added access-control/prompt-injection/PII/tool-misuse cases |
| GraphRAG/agentic process claims overstated; HHEM/non-LLM caveats | Labeled process metrics proposed/adapted; noted RAGCap-Bench is an MCQ benchmark, deterministic span checks first; HHEM under legacy Ragas docs; project non-LLM metric is lexical Levenshtein threshold |
| Latency evidence overinterpreted; black-box term misleading; tooling roles | Added observational-caveat and controlled concurrency recommendation; renamed to "strategy-agnostic, trace-aware envelope"; clarified DeepEval=synthesis, Ragas=scoring, Langfuse/Phoenix=observability |

## Verification notes

- Official documentation pages were read directly where possible; search snippets were used only to locate primary URLs, then the primary page/paper was read for claims cited in the brief.
- Date sensitivity: ML@Scale page states **Updated December 17, 2026**; MLflow states **Last updated November 26, 2026**; Microsoft Foundry metadata states **updated_at 2026-12-16**; Google Cloud blog **published 2024-12-19**; GOV.UK **Updated 3 August 2026**; ITU-T F.748.52 **03/2025**; SAMR GB/Z 236-2026 **published 2026-08-27**; SJ/T 12117-2026 **published/effective 2026-04-28**; Genorma pages show ISO/IEC stage 10.20 dates 2026-10-30 and 2026-11-16, prEN 23282 stage 40.60 2026-11-25; OTel GenAI specs marked **Development** on access 2026-12-22.
- **2027 projection boundary:** no published 2027 standard was found in the reviewed sources; the 2026→2027 horizon is explicitly labeled projection/direction. Formal standards exist in 2025–2026, but no single mandatory global certification scheme was identified.
- **Chinese standard detail limit:** official SAMR pages verified titles/status/dates; full text/Appendix A clauses were not accessed and are not asserted in the brief.
- **Not independently reproduced:** benchmark correlations/results from RAGChecker, ARES, RAGCap-Bench, GraphRAG-Bench are reported as findings of those papers/sites, not rerun here.
- **Observational latency evidence:** run durations come from stored `evaluation_runs`; the 9-minute hybrid multi run used `row_concurrency=14` and differs in dataset/strategy/workload, so it is not a controlled concurrency experiment.

## External sources

| Id | URL | Access / publication | Role |
|---|---|---|---|
| W1 | https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/ | accessed 2026-12-22 | Ragas metric catalog |
| W2 | https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/faithfulness/ | accessed 2026-12-22 | faithfulness formula; HHEM |
| W3 | https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/context_recall/ | accessed 2026-12-22 | context recall variants |
| W4 | https://docs.ragas.io/en/latest/getstarted/rag_eval/ | accessed 2026-12-22 | RAG eval dataset contract |
| W5 | https://docs.ragas.io/en/latest/getstarted/rag_testset_generation/ | accessed 2026-12-22 | synthetic testset generation |
| W6 | https://deepeval.com/guides/guides-rag-evaluation | accessed 2026-12-22 | DeepEval RAG metrics/CI |
| W7 | https://langfuse.com/resources/engineering/rag-evaluation | accessed 2026-12-22 | RAG layer guide/trace workflow |
| W8 | https://langfuse.com/resources/engineering/llm-evaluation-strategy | accessed 2026-12-22 | evaluation strategy, sampling, calibration, CI |
| W9 | https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge | accessed 2026-12-22 | LLM judge mechanics/calibration/versioning |
| W10 | https://langfuse.com/docs/evaluation/get-started/evaluate-production-traffic | accessed 2026-12-22 | production evaluator rules/sampling |
| W11 | https://cloud.google.com/blog/products/ai-machine-learning/optimizing-rag-retrieval | published 2024-12-19 | RAG test framework/human eval |
| W12 | https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/registry/events/gen_ai.evaluation.result.md | accessed 2026-12-22; Development | OTel evaluation result event |
| W13 | https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/evaluation.md | accessed 2026-12-22; Development | OTel evaluation semconv overview |
| W14 | https://www.trulens.org/getting_started/core_concepts/rag_triad | accessed 2026-12-22 | RAG triad |
| W15 | https://arize.com/docs/phoenix/evaluation/pre-built-metrics | accessed 2026-12-22 | Phoenix evaluators |
| W16 | https://www.mlflow.org/rag-evaluation | last updated 2026-11-26 | MLflow RAG evaluation/trace integration |
| W17 | https://learn.microsoft.com/en-us/azure/foundry/concepts/evaluation-evaluators/rag-evaluators | updated 2026-12-16 | Microsoft Foundry process/system evaluators |
| W18 | https://www.machinelearningatscale.com/rag-systems-at-scale/evaluation/ | updated 2026-12-17 | layered evaluation, golden set, judge calibration, CI/online, synthetic bias |
| W19 | https://www.promptfoo.dev/docs/guides/evaluate-rag | accessed 2026-12-22 | RAG retrieval/generation eval |
| W20 | https://arxiv.org/abs/2408.08067 | arXiv 2024; NeurIPS 2024 | RAGChecker fine-grained diagnostics |
| W21 | https://aclanthology.org/2024.naacl-long.20/ | NAACL 2024 | ARES lightweight judges/PPI |
| W22 | https://graphrag-bench.github.io/ | 2025 | GraphRAG-Bench |
| W23 | https://arxiv.org/html/2510.13910v1 | 2025 | RAGCap-Bench |
| W24 | https://arxiv.org/abs/2306.05685 | NeurIPS 2023 | LLM-as-a-judge biases |
| W25 | https://www.itu.int/dms_pubrec/itu-t/rec/f/T-REC-F.748.52-202503-I!!SUM-HTM-E.htm | published 03/2025 | ITU-T RAG requirements/evaluation framework |
| W26 | https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=F3B9DCA050A5A0BD97485FEBC815AF96 | published 2026-08-27 | GB/Z 236-2026 RAG evaluation metrics/methods |
| W27 | https://std.samr.gov.cn/hb/search/stdHBDetailed?id=594CFDC623018BADE06397BE0A0A2CD3 | published/effective 2026-04-28 | SJ/T 12117-2026 RAG evaluation specification |
| W28 | https://genorma.com/en/standards/iso-iec-np-ts-26200-2 | stage 10.20, 2026-10-30 | ISO/IEC NP TS 26200.2 quality model/assessment framework |
| W29 | https://genorma.com/en/standards/iso-iec-np-ts-27271 | stage 10.20, 2026-11-16 | ISO/IEC NP TS 27271 RAG design/development guidance |
| W30 | https://genorma.com/en/standards/pren-iso-iec-23282 | stage 40.60, 2026-11-25 | prEN ISO/IEC 23282 general NLP evaluation methods; EU AI Act related |
| W31 | https://www.gov.uk/government/publications/ai-insights/ai-insights-rag-systems-html | updated 2026-08-03 | UK government RAG guidance (not a standard) |
