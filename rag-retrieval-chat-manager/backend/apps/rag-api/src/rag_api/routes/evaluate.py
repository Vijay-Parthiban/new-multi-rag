from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

import httpx
from eval_core.attribution import (
    STAGE_LABELS,
    Diagnosis,
    diagnose,
    dominant_stage,
    stage_counts,
)
from eval_core.coverage import preview_coverage
from eval_core.statistics import compare_run_blocks
from eval_core.model_catalog import (
    CHAT,
    FALLBACK_CHAT_MODEL,
    FALLBACK_RERANK_MODEL,
    RERANK,
    resolve_model,
)
from eval_core.dataset_schema import (
    GoldenDatasetItemPayload,
    GoldenDatasetPayload,
    parse_golden_dataset_csv,
    parse_golden_dataset_json,
    parse_golden_dataset_jsonl,
)
from eval_core.ragas_client import TRIAD_METRICS
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError
from shared_contracts.pipelines import (
    MAX_RERANK_COUNT,
    MAX_RETRIEVAL_COUNT,
    retrieval_counts_error,
)

from rag_shared.config import Settings, get_settings
from rag_shared.types import KpStrategy, SearchMode

router = APIRouter(prefix="/evaluate", tags=["evaluate"])


# The retrieval mode a live assistant turn uses when the request names none. A run
# takes the same value, so it measures the pipeline rather than a mode the page
# picked.
DEFAULT_RETRIEVAL_MODE = "dense"


def _retrieval_mode_for_pipeline(strategy: str, stores: Any) -> str:
    """The trace/config mode label that matches a knowledge-product strategy."""
    if strategy == KpStrategy.LEXICAL:
        return SearchMode.SPARSE.value
    if strategy in (
        KpStrategy.HYBRID,
        KpStrategy.SELF_RAG,
        KpStrategy.CORRECTIVE,
        KpStrategy.ADAPTIVE,
    ):
        if getattr(stores, "qdrant_collection", None) and getattr(
            stores, "opensearch_index", None
        ):
            return SearchMode.HYBRID.value
        if getattr(stores, "opensearch_index", None):
            return SearchMode.SPARSE.value
        return SearchMode.DENSE.value
    return SearchMode.DENSE.value


class EvalRunConfig(BaseModel):
    """What a run measures, and the stores it reads.

    When ``pipeline_slug`` is present, ``create_eval_run`` resolves the pipeline's
    strategy, stores, retrieval settings, models, session memory and prompt
    server-side, matching a live assistant turn. Explicit fields stay available as
    run-level overrides (for fair cross-strategy comparisons) and as deployment
    fallbacks for callers without a pipeline slug.
    """

    retrieval_mode: str | None = None
    retrieve_limit: int | None = Field(default=None, ge=1, le=MAX_RETRIEVAL_COUNT)
    rerank_enabled: bool | None = None
    rerank_model: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=MAX_RERANK_COUNT)
    generation_model: str | None = None
    k_values: list[int] = Field(default_factory=lambda: [1, 3, 5, 10])
    # The stores to read. Filling these in runs the evaluation on one pipeline's configuration
    # rather than on the service defaults.
    collection: str | None = None
    embedding_model: str | None = None
    sparse_embedding_model: str | None = None
    # An assistant pipeline reads its Knowledge Product's stores, which means the strategy and
    # the store names travel together. Without a strategy the evaluator reads the legacy scrape
    # collection, which is a different corpus entirely.
    rag_strategy: str | None = None
    opensearch_index: str | None = None
    pg_schema: str | None = None
    pg_table: str | None = None
    # Evaluate a random sample rather than the whole dataset. The seed is stored with the run,
    # so a sample can be reproduced exactly.
    sample_size: int | None = Field(default=None, ge=1, le=500)
    seed: int | None = None
    # Rows the worker scores at the same time. Absent means the deployment's setting.
    row_concurrency: int | None = Field(default=None, ge=1, le=16)
    # Evaluation funnel tier. `standard` runs the complete core metric suite;
    # `fast` runs deterministic/retrieval checks and records skipped judge metrics
    # with `tier_fast`; `deep` adds the optional context-entity and deep-judge calls.
    evaluation_tier: Literal["fast", "standard", "deep"] = "standard"
    # RAG execution strategy
    rag_mode: str = "normal"  # "normal" | "self_corrective"
    self_corrective_max_loops: int = 3
    router_enabled: bool = False  # False by default for deterministic offline eval
    # Strategy-specific settings copied from the resolved pipeline
    # (relevance threshold, self-reflection revisions, Adaptive RAG routing).
    strategy_config: dict[str, Any] | None = None
    # Sampling settings saved on the pipeline, so an offline turn matches the
    # live assistant request rather than falling back to service defaults.
    model_settings: dict[str, Any] | None = None
    # The LLM-as-judge for the RAGAS metrics. Empty means the service default
    # (`settings.ragas_judge_model`), so an existing caller keeps today's behaviour.
    judge_model: str | None = None
    # The name a run replaced because the LiteLLM catalog does not serve it for its role
    # (`nvidia-rerank` after its end of life, for example). Stored so the run explains the
    # model it actually used.
    judge_model_replaced: str | None = None
    rerank_model_replaced: str | None = None
    # The deployment switch, pinned into the run: a run with the judge off is not comparable
    # with one that scored judge metrics.
    ragas_enabled: bool | None = None
    # Optional claim-heavy diagnostics (context utilization, noise sensitivity). Absent
    # means the deployment switch; pinned so a run records what actually scored it.
    deep_judge_metrics: bool | None = None
    # The prompt template and rendered system prompt content the run applied. Resolved
    # from the selected pipeline, so a run can be compared only with the prompt that scored it.
    system_prompt: str | None = None
    prompt_template_id: str | None = None
    prompt_template_name: str | None = None
    prompt_version_no: int | None = None
    prompt_commit_sha: str | None = None
    # True when the same model generates the answer and judges it; already stored so the
    # page can warn about self-preference bias without re-resolving the catalog.
    judge_same_as_generator: bool | None = None
    # The pipeline whose session memory this run drives. The page sends the slug; the route
    # resolves the handle, so the Redis namespace never leaves the server.
    pipeline_slug: str | None = None
    session_memory_prefix: str | None = None
    session_memory_ttl_s: int | None = None
    # Optional second dataset scored in the same run (Core + strategy profile pair).
    paired_dataset_id: uuid.UUID | None = None
    paired_dataset_name: str | None = None
    primary_dataset_name: str | None = None
    # Dataset id -> core/strategy label, filled by the server for display and aggregation.
    dataset_scopes: dict[str, str] | None = None


class CreateEvalRunRequest(BaseModel):
    dataset_id: uuid.UUID
    config: EvalRunConfig = Field(default_factory=EvalRunConfig)


class PipelineDefaultsResponse(BaseModel):
    """The retrieval settings a run uses, so the page can show them before a run."""

    retrieval_mode: str
    retrieve_limit: int
    rerank_enabled: bool
    rerank_model: str | None = None
    top_k: int
    judge_model: str | None = None


class CreateEvalRunResponse(BaseModel):
    run_id: uuid.UUID
    status: str


class EvalRunProgress(BaseModel):
    items_total: int = 0
    items_completed: int = 0
    items_failed: int = 0


class EvalRunResponse(BaseModel):
    run_id: uuid.UUID
    dataset_id: uuid.UUID
    status: str
    config: dict
    aggregate_metrics: dict | None = None
    error_message: str | None = None
    progress: EvalRunProgress = Field(default_factory=EvalRunProgress)
    created_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    # The triad means and the stage breakdown, read from the stored per-row metrics when
    # this response is built. Empty while no row has been scored yet.
    diagnosis: dict = Field(default_factory=dict)


class EvaluationRunStatItem(BaseModel):
    run_id: uuid.UUID
    dataset_id: uuid.UUID
    status: str
    config: dict
    aggregate_metrics: dict | None = None
    error_message: str | None = None
    progress: EvalRunProgress = Field(default_factory=EvalRunProgress)
    created_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class EvaluationStatsResponse(BaseModel):
    limit: int
    count: int
    items: list[EvaluationRunStatItem]


class MetricComparison(BaseModel):
    n: int
    baseline_mean: float
    candidate_mean: float
    delta: float
    ci95_low: float
    ci95_high: float
    p_value: float


class RunComparisonResponse(BaseModel):
    run_id: uuid.UUID
    baseline_id: uuid.UUID
    dataset_id: uuid.UUID
    matched_items: int
    baseline_completed_items: int
    candidate_completed_items: int
    stages: dict[str, dict[str, MetricComparison]]


class DatasetSummary(BaseModel):
    dataset_id: uuid.UUID
    name: str
    description: str | None = None
    # "single_turn" or "multi_turn". The page reads it to decide whether the selected
    # pipeline may run this dataset.
    kind: str = "single_turn"
    item_count: int
    created_at: str | None = None


class DatasetCoverageResponse(BaseModel):
    """What a dataset's rows can score, before a run spends minutes on it."""

    dataset_id: uuid.UUID
    items_total: int
    rows_with_ground_truth: int
    rows_with_expected_sources: int
    rows_with_reference_contexts: int
    rows_with_turns: int
    predicted: dict[str, str]
    warnings: list[str]


class CreateDatasetResponse(BaseModel):
    dataset_id: uuid.UUID
    name: str
    kind: str = "single_turn"
    item_count: int
    replaced: bool


class DatasetListResponse(BaseModel):
    limit: int
    count: int
    items: list[DatasetSummary]


def _import_dataset_from_payload(
    payload: GoldenDatasetPayload,
    *,
    settings: Settings,
    replace: bool,
) -> CreateDatasetResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        try:
            dataset = repo.import_dataset(
                name=payload.name,
                description=payload.description,
                kind=payload.kind,
                items=[item.model_dump() for item in payload.items],
                replace=replace,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        item_count = repo.count_dataset_items(dataset.id)
        db.commit()
        dataset_id = dataset.id
        name = dataset.name
        kind = dataset.kind

    return CreateDatasetResponse(
        dataset_id=dataset_id,
        name=name,
        kind=kind,
        item_count=item_count,
        replaced=replace,
    )


@router.post("/datasets", response_model=CreateDatasetResponse)
def create_dataset(
    body: GoldenDatasetPayload,
    replace: bool = False,
    settings: Settings = Depends(get_settings),
) -> CreateDatasetResponse:
    """Create a golden dataset from a JSON body."""
    return _import_dataset_from_payload(body, settings=settings, replace=replace)


@router.post("/datasets/upload", response_model=CreateDatasetResponse)
async def upload_dataset(
    file: UploadFile = File(..., description="Golden dataset .csv, .json or .jsonl file"),
    replace: bool = Query(False),
    name: str | None = Query(
        None,
        description=(
            "Dataset name. A JSON file carries its own name; a CSV file has no place to put "
            "one, so a CSV upload without this falls back to the file's own name."
        ),
    ),
    settings: Settings = Depends(get_settings),
) -> CreateDatasetResponse:
    """Upload a golden dataset as CSV, JSON or JSONL (multipart/form-data)."""
    filename = (file.filename or "").strip()
    lower = filename.lower()
    if not lower.endswith((".json", ".jsonl", ".csv")):
        raise HTTPException(status_code=422, detail="file must be a .csv, .json or .jsonl file")

    raw = await file.read()
    if not raw.strip():
        raise HTTPException(status_code=422, detail="uploaded file is empty")

    if lower.endswith(".csv"):
        # The stem is a usable default: `tcs_policies_golden_dataset.csv` becomes
        # `tcs_policies_golden_dataset`.
        dataset_name = (name or "").strip() or Path(filename).stem or "Uploaded CSV"
        try:
            payload = parse_golden_dataset_csv(raw, name=dataset_name)
        except (ValidationError, ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid dataset CSV: {exc}") from exc
    elif lower.endswith(".jsonl"):
        # One JSON object per line, the shape RAGAS's `to_jsonl` writes. It is the only
        # lossless interchange for a list-valued field, which a CSV cell cannot carry.
        dataset_name = (name or "").strip() or Path(filename).stem or "Uploaded JSONL"
        try:
            payload = parse_golden_dataset_jsonl(raw, name=dataset_name)
        except (ValidationError, ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid dataset JSONL: {exc}") from exc
    else:
        try:
            payload = parse_golden_dataset_json(raw)
        except (ValidationError, ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid dataset JSON: {exc}") from exc
        if name and name.strip():
            payload = payload.model_copy(update={"name": name.strip()})

    return _import_dataset_from_payload(payload, settings=settings, replace=replace)


# The built-in evaluation set: question and answer pairs drawn from the Hugging Face
# documentation. It ships with a companion corpus, and every question is answerable only from
# that corpus. A pipeline whose Knowledge Product does not hold those documents therefore
# retrieves nothing and scores near zero, which is a statement about the corpus and not about
# the pipeline. The page says so beside the control.
HF_DATASET = "m-ric/huggingface_doc_qa_eval"
HF_CORPUS_DATASET = "A-Roucher/huggingface_doc"
HF_DATASET_NAME = "HF Doc QA"
_HF_ROWS_URL = "https://datasets-server.huggingface.co/rows"
_HF_PAGE = 100
_HF_TIMEOUT_S = 60.0


class HuggingFaceDatasetRequest(BaseModel):
    """Options for importing the built-in evaluation set."""

    replace: bool = False


def _fetch_hf_rows(dataset: str) -> list[dict[str, Any]]:
    """Every row of a dataset, read through the Hub rows API.

    The API pages and caps a page at 100 rows, so this walks it. The built-in set is 65 rows,
    which is a single request.
    """
    rows: list[dict[str, Any]] = []
    offset = 0
    with httpx.Client(timeout=_HF_TIMEOUT_S) as client:
        while True:
            response = client.get(
                _HF_ROWS_URL,
                params={
                    "dataset": dataset,
                    "config": "default",
                    "split": "train",
                    "offset": offset,
                    "length": _HF_PAGE,
                },
            )
            if response.status_code != 200:
                raise HTTPException(
                    status_code=502,
                    detail={
                        "code": "DATASET_FETCH_FAILED",
                        "message": (
                            f"Could not read {dataset} from the Hugging Face Hub "
                            f"(HTTP {response.status_code}). This import needs outbound access "
                            "to datasets-server.huggingface.co."
                        ),
                    },
                )
            payload = response.json()
            batch = payload.get("rows") or []
            rows.extend((row.get("row") or {}) for row in batch)
            offset += len(batch)
            if not batch or offset >= int(payload.get("num_rows_total") or 0):
                return rows


def _hf_rows_to_items(
    rows: list[dict[str, Any]], dataset: str
) -> list[GoldenDatasetItemPayload]:
    """Map the dataset's columns onto the golden dataset shape.

    `source_doc` names the file the answer came from. It becomes the expected source, which is
    what retrieval is scored against.
    """
    items: list[GoldenDatasetItemPayload] = []
    for row in rows:
        question = (row.get("question") or "").strip()
        if not question:
            continue
        source = (row.get("source_doc") or "").strip()
        items.append(
            GoldenDatasetItemPayload(
                question=question,
                ground_truth_answer=(row.get("answer") or "").strip() or None,
                expected_sources=[{"name": source}] if source else [],
                metadata={
                    "hf_dataset": dataset,
                    "source_doc": source,
                    "standalone_score": row.get("standalone_score"),
                    "relevance_score": row.get("relevance_score"),
                },
            )
        )
    return items


@router.post("/datasets/huggingface", response_model=CreateDatasetResponse)
def import_huggingface_dataset(
    body: HuggingFaceDatasetRequest | None = None,
    settings: Settings = Depends(get_settings),
) -> CreateDatasetResponse:
    """Import the built-in evaluation set from the Hugging Face Hub.

    The set is stored as an ordinary golden dataset, so a run against it is an ordinary run and
    its rows are visible in the dataset list. Importing it again with `replace` refreshes it.
    """
    rows = _fetch_hf_rows(HF_DATASET)
    items = _hf_rows_to_items(rows, HF_DATASET)
    if not items:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "DATASET_EMPTY",
                "message": f"{HF_DATASET} returned no usable rows.",
            },
        )
    return _import_dataset_from_payload(
        GoldenDatasetPayload(
            name=HF_DATASET_NAME,
            description=(
                f"{len(items)} question and answer pairs from the Hugging Face documentation "
                f"({HF_DATASET}). The companion corpus is {HF_CORPUS_DATASET}: a pipeline can "
                "only answer these questions if its Knowledge Product holds that corpus."
            ),
            items=items,
        ),
        settings=settings,
        replace=body.replace if body else False,
    )


@router.get("/datasets", response_model=DatasetListResponse)
def list_datasets(
    limit: int = 50,
    settings: Settings = Depends(get_settings),
) -> DatasetListResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        datasets = repo.list_datasets(limit=limit)
        items = [
            DatasetSummary(
                dataset_id=dataset.id,
                name=dataset.name,
                description=dataset.description,
                kind=dataset.kind,
                item_count=repo.count_dataset_items(dataset.id),
                created_at=_dt_iso(dataset.created_at),
            )
            for dataset in datasets
        ]

    return DatasetListResponse(limit=limit, count=len(items), items=items)


@router.get("/datasets/{dataset_id}", response_model=DatasetSummary)
def get_dataset(dataset_id: uuid.UUID, settings: Settings = Depends(get_settings)) -> DatasetSummary:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        dataset = repo.get_dataset(dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        return DatasetSummary(
            dataset_id=dataset.id,
            name=dataset.name,
            description=dataset.description,
            kind=dataset.kind,
            item_count=repo.count_dataset_items(dataset.id),
            created_at=_dt_iso(dataset.created_at),
        )


@router.get("/datasets/{dataset_id}/coverage", response_model=DatasetCoverageResponse)
def get_dataset_coverage(
    dataset_id: uuid.UUID, settings: Settings = Depends(get_settings)
) -> DatasetCoverageResponse:
    """What the dataset's rows can score, computed from the rows themselves."""
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        dataset = repo.get_dataset(dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        rows = [
            {
                "ground_truth_answer": item.ground_truth_answer,
                "expected_sources": item.expected_sources,
                "reference_contexts": item.reference_contexts,
                "turns": item.turns,
                "metadata": item.metadata_ or {},
            }
            for item in repo.list_dataset_items(dataset_id)
        ]
    return DatasetCoverageResponse(dataset_id=dataset_id, **preview_coverage(rows))


@router.delete("/datasets/{dataset_id}")
def delete_dataset(dataset_id: uuid.UUID, settings: Settings = Depends(get_settings)) -> Response:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        dataset = repo.get_dataset(dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        repo.delete_dataset(dataset_id)
        db.commit()
    return Response(status_code=204)

class DatasetRunsResponse(BaseModel):
    items: list[EvaluationRunStatItem]
    count: int


class LeaderboardRunItem(BaseModel):
    run_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_name: str
    dataset_kind: str
    paired_dataset_id: uuid.UUID | None = None
    paired_dataset_name: str | None = None
    pipeline_slug: str | None = None
    rag_strategy: str | None = None
    status: str
    config: dict = Field(default_factory=dict)
    aggregate_metrics: dict | None = None
    error_message: str | None = None
    progress: EvalRunProgress = Field(default_factory=EvalRunProgress)
    created_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class LeaderboardResponse(BaseModel):
    kind: str
    count: int
    items: list[LeaderboardRunItem]


class LeaderboardCompareResponse(BaseModel):
    run: LeaderboardRunItem
    baseline: LeaderboardRunItem
    matched_items: int
    baseline_completed_items: int
    candidate_completed_items: int
    stages: dict[str, dict[str, MetricComparison]]


class EvalRunItemResponse(BaseModel):
    item_id: uuid.UUID
    dataset_item_id: uuid.UUID
    dataset_id: uuid.UUID | None = None
    benchmark_scope: str | None = None
    status: str
    question: str | None = None
    expected_sources: list = Field(default_factory=list)
    ground_truth_answer: str | None = None
    generated_answer: str | None = None
    generated_turns: list[dict] = Field(default_factory=list)
    retrieval_metrics: dict | None = None
    rerank_metrics: dict | None = None
    generation_metrics: dict | None = None
    category: str | None = None
    error_message: str | None = None
    # The three triad scores on their own, so a reader does not have to know which key in
    # generation_metrics holds which. Absent keys mean the judge did not answer for that row.
    triad: dict = Field(default_factory=dict)
    # The stage this row's scores point at, with the reason and the numbers behind it.
    # Computed when the report is read, from the metrics above, so the rules can change
    # without re-running the evaluation.
    diagnosis: dict = Field(default_factory=dict)
    # What the retriever returned, and what survived the reranker. The detail page shows
    # both so a reader can see the passage the answer should have used.
    retrieved_chunks: list = Field(default_factory=list)
    reranked_chunks: list = Field(default_factory=list)


class EvalRunItemsResponse(BaseModel):
    run_id: uuid.UUID
    count: int
    items: list[EvalRunItemResponse]


@router.get("/leaderboard", response_model=LeaderboardResponse)
def get_leaderboard(
    kind: Literal["single_turn", "multi_turn"] = Query(...),
    pipeline_slugs: list[str] = Query(...),
    settings: Settings = Depends(get_settings),
) -> LeaderboardResponse:
    """All runs of one dataset kind for the pipelines of one Knowledge Product."""
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    slugs = list(dict.fromkeys(s.strip() for s in pipeline_slugs if s and s.strip()))
    if not slugs:
        raise HTTPException(
            status_code=422,
            detail={"code": "NO_PIPELINES", "message": "Select at least one pipeline."},
        )

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        rows = repo.list_runs_for_leaderboard(slugs, kind)
        items = [
            _leaderboard_item(run, dataset, repo.get_run_progress(run.id))
            for run, dataset in rows
        ]
    return LeaderboardResponse(kind=kind, count=len(items), items=items)


@router.get("/leaderboard/compare", response_model=LeaderboardCompareResponse)
def compare_leaderboard_runs(
    run_id: uuid.UUID,
    against: uuid.UUID = Query(...),
    settings: Settings = Depends(get_settings),
) -> LeaderboardCompareResponse:
    """Compare two runs across strategy pipelines.

    Pairwise statistics use the dataset rows both runs scored; runs with different
    strategy datasets can still compare the shared Core rows and compare their aggregate
    blocks directly.
    """
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    if run_id == against:
        raise HTTPException(
            status_code=422,
            detail={"code": "SAME_RUN", "message": "Pick two different runs to compare."},
        )

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        run = repo.get_run(run_id)
        baseline = repo.get_run(against)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        if not baseline:
            raise HTTPException(status_code=404, detail="Baseline run not found")
        run_dataset = repo.get_dataset(run.dataset_id)
        baseline_dataset = repo.get_dataset(baseline.dataset_id)
        if (
            run_dataset
            and baseline_dataset
            and run_dataset.kind != baseline_dataset.kind
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "DIFFERENT_KIND",
                    "message": "Compare runs from the same single-turn or multi-turn dataset kind.",
                },
            )
        run_progress = repo.get_run_progress(run.id)
        baseline_progress = repo.get_run_progress(baseline.id)
        base_rows = repo.completed_metric_blocks(baseline.id)
        candidate_rows = repo.completed_metric_blocks(run.id)
        candidate_item = _leaderboard_item(run, run_dataset, run_progress)
        baseline_item = _leaderboard_item(baseline, baseline_dataset, baseline_progress)

    seed = (run.config or {}).get("seed")
    result = compare_run_blocks(
        base_rows,
        candidate_rows,
        seed=seed if isinstance(seed, int) else 0,
        # A leaderboard compare spans two full metric tables; 400 resamples keeps the
        # paired CI/p usable while returning in about a second instead of ~9 seconds.
        resamples=400,
    )
    return LeaderboardCompareResponse(
        run=candidate_item,
        baseline=baseline_item,
        matched_items=result["matched_items"],
        baseline_completed_items=result["baseline_items"],
        candidate_completed_items=result["candidate_items"],
        stages=result["stages"],
    )


@router.get("/datasets/{dataset_id}/runs", response_model=DatasetRunsResponse)
def list_dataset_runs(
    dataset_id: uuid.UUID,
    limit: int = Query(20, ge=1, le=100),
    skip: int = Query(0, ge=0),
    settings: Settings = Depends(get_settings),
) -> DatasetRunsResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        dataset = repo.get_dataset(dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        count = repo.count_runs_for_dataset(dataset_id)
        runs = repo.list_runs_for_dataset(dataset_id, skip=skip, limit=limit)
        items = [
            _build_run_stat_item(run, repo.get_run_progress(run.id))
            for run in runs
        ]
    return DatasetRunsResponse(items=items, count=count)


@router.get("/pipelines/{pipeline_slug}/runs", response_model=DatasetRunsResponse)
def list_pipeline_runs(
    pipeline_slug: str,
    limit: int = Query(20, ge=1, le=100),
    skip: int = Query(0, ge=0),
    settings: Settings = Depends(get_settings),
) -> DatasetRunsResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        count = repo.count_runs_for_pipeline(pipeline_slug)
        runs = repo.list_runs_for_pipeline(pipeline_slug, skip=skip, limit=limit)
        items = [
            _build_run_stat_item(run, repo.get_run_progress(run.id))
            for run in runs
        ]
    return DatasetRunsResponse(items=items, count=count)


@router.get("/runs/{run_id}/items", response_model=EvalRunItemsResponse)
def list_eval_run_items(
    run_id: uuid.UUID,
    settings: Settings = Depends(get_settings),
) -> EvalRunItemsResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        run = repo.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        run_items = repo.list_run_items(run_id)
        # The reranker can only be blamed when the run had it on.
        run_rerank_enabled = (run.config or {}).get("rerank_enabled")
        run_scopes = (run.config or {}).get("dataset_scopes") or {}
        items: list[EvalRunItemResponse] = []
        for ri in run_items:
            di = ri.dataset_item
            meta = (di.metadata_ or {}) if di else {}
            dataset_id = di.dataset_id if di else None
            items.append(
                EvalRunItemResponse(
                    item_id=ri.id,
                    dataset_item_id=ri.dataset_item_id,
                    dataset_id=dataset_id,
                    benchmark_scope=run_scopes.get(str(dataset_id)) if dataset_id else None,
                    status=ri.status,
                    question=di.question if di else None,
                    expected_sources=list(di.expected_sources or []) if di else [],
                    ground_truth_answer=di.ground_truth_answer if di else None,
                    generated_answer=ri.generated_answer,
                    generated_turns=ri.generated_turns or [],
                    retrieval_metrics=ri.retrieval_metrics,
                    rerank_metrics=ri.rerank_metrics,
                    generation_metrics=ri.generation_metrics,
                    category=meta.get("category"),
                    error_message=ri.error_message,
                    triad=_item_triad(ri.generation_metrics),
                    diagnosis=_item_diagnosis(
                        ri.retrieval_metrics,
                        ri.rerank_metrics,
                        ri.generation_metrics,
                        rerank_enabled=run_rerank_enabled,
                    ).as_dict(),
                    retrieved_chunks=ri.retrieved_chunks or [],
                    reranked_chunks=ri.reranked_chunks or [],
                )
            )
    return EvalRunItemsResponse(run_id=run_id, count=len(items), items=items)


@router.get("/pipeline-defaults", response_model=PipelineDefaultsResponse)
async def get_pipeline_defaults(request: Request) -> PipelineDefaultsResponse:
    """The retrieval settings an evaluation run uses.

    The page shows them beside the selected pipeline, because a run measures that
    pipeline and offers no retrieval options. They are deployment values and not
    run options: the assistant route resolves the same ones for a live turn, so a
    run of a pipeline and a chat turn through it read the same stores the same way.

    The reranker and judge names are resolved against LiteLLM's own catalog, so a model
    retired from the proxy is replaced before the page offers it.
    """
    settings: Settings = request.app.state.settings
    rerank_model, _ = await resolve_model(
        settings,
        requested=settings.reranker_model,
        mode=RERANK,
        fallback=FALLBACK_RERANK_MODEL,
    )
    judge_model, _ = await resolve_model(
        settings,
        requested=settings.ragas_judge_model,
        mode=CHAT,
        fallback=FALLBACK_CHAT_MODEL,
    )
    return PipelineDefaultsResponse(
        retrieval_mode=DEFAULT_RETRIEVAL_MODE,
        retrieve_limit=settings.retrieve_limit,
        rerank_enabled=settings.reranker_enabled,
        rerank_model=rerank_model,
        top_k=settings.rerank_top_k,
        judge_model=judge_model,
    )


@router.post("/runs", response_model=CreateEvalRunResponse)
async def create_eval_run(request: Request, body: CreateEvalRunRequest) -> CreateEvalRunResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    settings = request.app.state.settings
    queue = request.app.state.queue
    session_factory = get_session_factory(settings)

    # The pipeline's own retrieval settings, resolved once here. Resolving before the
    # store means the saved config names the numbers that actually ran, which is what
    # the run detail, the stage attribution and the rerank verdict all read.
    updates: dict[str, Any] = {
        "retrieval_mode": body.config.retrieval_mode or DEFAULT_RETRIEVAL_MODE,
        "retrieve_limit": (
            body.config.retrieve_limit
            if body.config.retrieve_limit is not None
            else settings.retrieve_limit
        ),
        "rerank_enabled": (
            body.config.rerank_enabled
            if body.config.rerank_enabled is not None
            else settings.reranker_enabled
        ),
        "rerank_model": body.config.rerank_model or settings.reranker_model,
        "top_k": body.config.top_k if body.config.top_k is not None else settings.rerank_top_k,
    }

    pipeline: dict[str, Any] | None = None
    if body.config.pipeline_slug:
        # The pipeline's session memory, resolved here so the Redis namespace never leaves
        # the server. A pipeline whose Knowledge Product has no enabled Redis destination
        # leaves the run stateless, which is all a single-turn dataset needs.
        from rag_api.routes.assistants import _resolve_assistant, _resolved_prompt_for

        pipeline = await _resolve_assistant(request, body.config.pipeline_slug)
        stores = pipeline["_stores"]
        product = pipeline.get("knowledge_product") or {}
        strategy = str(pipeline["rag_strategy"])

        # Pipeline values are the defaults. Explicitly supplied request fields stay as
        # run-level overrides, which lets a caller normalise retrieval depth or the
        # reranker across strategies without editing every pipeline record.
        updates["rag_strategy"] = strategy
        updates["strategy_config"] = pipeline.get("strategy_config") or None
        updates["collection"] = stores.qdrant_collection
        updates["opensearch_index"] = stores.opensearch_index
        updates["pg_schema"] = stores.pg_schema
        updates["pg_table"] = stores.pg_table
        if body.config.retrieval_mode is None:
            updates["retrieval_mode"] = _retrieval_mode_for_pipeline(strategy, stores)
        if body.config.retrieve_limit is None:
            updates["retrieve_limit"] = (
                pipeline.get("retrieve_limit")
                if pipeline.get("retrieve_limit") is not None
                else settings.retrieve_limit
            )
        if body.config.rerank_enabled is None:
            updates["rerank_enabled"] = (
                pipeline.get("rerank_enabled")
                if pipeline.get("rerank_enabled") is not None
                else settings.reranker_enabled
            )
        if body.config.rerank_model is None:
            updates["rerank_model"] = pipeline.get("rerank_model") or settings.reranker_model
        if body.config.top_k is None:
            updates["top_k"] = (
                pipeline.get("rerank_top_k")
                if pipeline.get("rerank_top_k") is not None
                else settings.rerank_top_k
            )
        # The embedding model belongs to the Knowledge Product's indexed vectors, not
        # to the pipeline's display copy; use what a live assistant turn uses.
        image_vision = strategy == KpStrategy.IMAGE_VISION
        updates["embedding_model"] = (
            (
                product.get("image_embedding_model")
                or product.get("text_embedding_model")
                if image_vision
                else product.get("text_embedding_model")
            )
            or pipeline.get("embedding_model")
            or settings.embedding_model
        )
        updates["sparse_embedding_model"] = (
            pipeline.get("sparse_embedding_model")
            or body.config.sparse_embedding_model
        )
        configured_model_settings = (
            body.config.model_settings
            if body.config.model_settings is not None
            else pipeline.get("model_settings")
        )
        updates["model_settings"] = (
            configured_model_settings
            if isinstance(configured_model_settings, dict)
            else None
        )
        memory = pipeline.get("_session_memory")
        if memory:
            updates["session_memory_prefix"], updates["session_memory_ttl_s"] = memory
        # The active prompt version is part of the pipeline a live turn uses, so an
        # evaluation run applies the same system prompt rather than the built-in fallback.
        # A request-level prompt_template_id is an explicit override (for example, using
        # one template for every strategy in a comparison).
        prompt = _resolved_prompt_for(settings, pipeline, body.config.prompt_template_id)
        if prompt:
            updates["prompt_template_id"] = str(prompt.template_id)
            updates["prompt_template_name"] = prompt.name
            updates["prompt_version_no"] = prompt.version_no
            updates["prompt_commit_sha"] = prompt.commit_sha
            updates["system_prompt"] = prompt.content

    counts_error = retrieval_counts_error(
        updates["retrieve_limit"], bool(updates["rerank_enabled"]), updates["top_k"]
    )
    if counts_error:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_RETRIEVAL_COUNTS",
                "message": counts_error,
                "retrieval_count": updates["retrieve_limit"],
                "rerank_count": updates["top_k"],
            },
        )

    # Resolve the two roles the proxy can outlive. A pipeline that still pins `nvidia-rerank`
    # or a deployment whose judge was retired would otherwise fail after retrieval, which
    # reads as an evaluator bug. The replaced name is stored with the run.
    judge_model, judge_replaced = await resolve_model(
        settings,
        requested=body.config.judge_model or settings.ragas_judge_model,
        mode=CHAT,
        fallback=FALLBACK_CHAT_MODEL,
    )
    rerank_model, rerank_replaced = await resolve_model(
        settings,
        requested=updates["rerank_model"],
        mode=RERANK,
        fallback=FALLBACK_RERANK_MODEL,
    )
    updates["judge_model"] = judge_model
    updates["judge_model_replaced"] = judge_replaced
    updates["rerank_model"] = rerank_model
    updates["rerank_model_replaced"] = rerank_replaced
    evaluation_tier = body.config.evaluation_tier or "standard"
    updates["evaluation_tier"] = evaluation_tier
    if evaluation_tier == "fast":
        updates["ragas_enabled"] = False
        updates["deep_judge_metrics"] = False
    elif evaluation_tier == "deep":
        updates["ragas_enabled"] = settings.ragas_enabled
        updates["deep_judge_metrics"] = True
    else:
        updates["ragas_enabled"] = settings.ragas_enabled
        updates["deep_judge_metrics"] = (
            bool(body.config.deep_judge_metrics)
            if body.config.deep_judge_metrics is not None
            else bool(getattr(settings, "ragas_deep_judge_enabled", False))
        )
    updates["generation_model"] = (
        body.config.generation_model
        or (pipeline.get("chat_model") if pipeline else None)
        or settings.chat_model
    )
    updates["judge_same_as_generator"] = judge_model == updates["generation_model"]

    with session_factory() as db:
        repo = EvaluationRepository(db)
        dataset = repo.get_dataset(body.dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Dataset not found")
        updates["primary_dataset_name"] = dataset.name
        dataset_scopes = {
            str(dataset.id): repo.dataset_profile_type(dataset.id) or "primary"
        }
        paired_id = body.config.paired_dataset_id
        if paired_id:
            if paired_id == dataset.id:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "PAIRED_DATASET_SAME",
                        "message": "The paired dataset must be different from the primary dataset.",
                    },
                )
            paired = repo.get_dataset(paired_id)
            if not paired:
                raise HTTPException(status_code=404, detail="Paired dataset not found")
            if paired.kind != dataset.kind:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "DATASET_KIND_MISMATCH",
                        "message": "A paired run needs two datasets of the same kind.",
                    },
                )
            updates["paired_dataset_id"] = str(paired.id)
            updates["paired_dataset_name"] = paired.name
            dataset_scopes[str(paired.id)] = repo.dataset_profile_type(paired.id) or "companion"
        updates["dataset_scopes"] = dataset_scopes
        config = body.config.model_copy(update=updates)
        run = repo.create_run(body.dataset_id, config.model_dump())
        db.commit()
        run_id = run.id

    queue.enqueue("eval_worker.tasks.run_evaluation", str(run_id))
    return CreateEvalRunResponse(run_id=run_id, status="queued")


@router.get("/runs/{run_id}", response_model=EvalRunResponse)
def get_eval_run(run_id: uuid.UUID, request: Request) -> EvalRunResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    settings = request.app.state.settings
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        run = repo.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        progress = repo.get_run_progress(run.id)
        # The stage breakdown needs every row's metrics and nothing else. Reading the whole
        # rows here would pull every chunk's text on a route the page polls every 2.5 s.
        items = repo.list_run_item_metrics(run.id)
        return _build_run_response(run, progress, items)


@router.get("/runs/{run_id}/compare", response_model=RunComparisonResponse)
def compare_eval_runs(
    run_id: uuid.UUID,
    request: Request,
    against: uuid.UUID = Query(...),
) -> RunComparisonResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    settings = request.app.state.settings
    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        run = repo.get_run(run_id)
        baseline = repo.get_run(against)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        if not baseline:
            raise HTTPException(status_code=404, detail="Baseline run not found")
        if run.dataset_id != baseline.dataset_id:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "DIFFERENT_DATASET",
                    "message": "Compare runs only when both scored the same dataset.",
                },
            )
        base_rows = repo.completed_metric_blocks(baseline.id)
        candidate_rows = repo.completed_metric_blocks(run.id)
    seed = (run.config or {}).get("seed")
    result = compare_run_blocks(
        base_rows,
        candidate_rows,
        seed=seed if isinstance(seed, int) else 0,
    )
    return RunComparisonResponse(
        run_id=run.id,
        baseline_id=baseline.id,
        dataset_id=run.dataset_id,
        matched_items=result["matched_items"],
        baseline_completed_items=result["baseline_items"],
        candidate_completed_items=result["candidate_items"],
        stages=result["stages"],
    )


def _dt_iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _item_triad(generation_metrics: dict | None) -> dict[str, float]:
    """The three triad scores from a row's stored metrics.

    A metric the judge did not answer for is absent rather than zero, so the means
    below cover exactly the rows that were scored for it.
    """
    metrics = generation_metrics or {}
    return {
        name: float(metrics[name])
        for name in TRIAD_METRICS
        if isinstance(metrics.get(name), (int, float))
    }


def _item_diagnosis(
    retrieval_metrics: dict | None,
    rerank_metrics: dict | None,
    generation_metrics: dict | None,
    *,
    rerank_enabled: bool | None = True,
) -> Diagnosis:
    rerank = rerank_metrics or {}
    generation = generation_metrics or {}
    return diagnose(
        _item_triad(generation),
        # `mrr_before_at_k` is the retrieved ranking cut to the depth the reranker produced,
        # which is the only pair that isolates the reranker's own effect. It is absent on runs
        # recorded before it existed, so the score over every retrieved chunk is the fallback.
        retrieval_mrr=_as_float(rerank.get("mrr_before_at_k"))
        if _as_float(rerank.get("mrr_before_at_k")) is not None
        else _as_float((retrieval_metrics or {}).get("mrr")),
        rerank_mrr=_as_float(rerank.get("mrr_after")),
        rerank_enabled=rerank_enabled,
        triad_skips=generation.get("skipped")
        if isinstance(generation.get("skipped"), dict)
        else None,
    )


def _as_float(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _mean_triad(triads: list[dict[str, float]]) -> dict[str, float | None]:
    """The mean of each triad metric, over the rows that scored it."""
    return {
        name: (
            round(sum(t[name] for t in triads if name in t) / scored, 4)
            if (scored := sum(1 for t in triads if name in t))
            else None
        )
        for name in TRIAD_METRICS
    }


def _diagnosis_summary(
    counts: dict[str, int], dominant: str | None, skipped_reason: str | None = None
) -> str:
    # `unknown` means the row produced no reading at all, so it can neither pass nor fail.
    # `not_applicable` means an intentional input rule (page-image evidence, no text
    # contexts, refusal) skipped the text-context triad metrics while answer relevance ran.
    scored = sum(n for stage, n in counts.items() if stage not in ("unknown", "not_applicable"))
    unscored = counts.get("unknown", 0)
    skipped_context = counts.get("not_applicable", 0)
    image_skipped = skipped_reason is None or "image-vision" in skipped_reason.lower()
    if not scored:
        if skipped_context and not unscored:
            if image_skipped:
                return (
                    "Text-context triad metrics were skipped for page-image evidence; answer "
                    "relevance is scored. This is expected for image_vision, not a run problem."
                )
            return (
                "Text-context triad metrics were skipped for rows without text-passage "
                "evidence; answer relevance is scored."
            )
        if skipped_context and unscored:
            basis = "page-image evidence" if image_skipped else "missing text-passage evidence"
            return (
                f"{skipped_context} row(s) skipped text-context triad metrics for {basis}; "
                f"{unscored} row(s) produced no readable score. Check the row errors and the "
                "worker log."
            )
        if unscored:
            return (
                f"No row produced a readable score ({unscored} unscored). That is a run problem, "
                "not a pipeline verdict: check the row errors and the worker log."
            )
        return "No row has been scored yet."
    healthy = counts.get("healthy", 0)
    tail = f" {unscored} row(s) produced no score and are not counted." if unscored else ""
    if skipped_context:
        evidence = " for page-image evidence." if image_skipped else "."
        tail += f" {skipped_context} row(s) skipped text-context triad metrics{evidence}"
    if dominant is None:
        return (
            f"All {scored} scored rows pass the triad. The retriever found relevant passages, "
            f"the answers stay inside them, and they address the questions.{tail}"
        )
    label = STAGE_LABELS.get(dominant, dominant)
    return (
        f"{healthy} of {scored} scored rows pass. The weakest stage is {label}, which owns "
        f"{counts.get(dominant, 0)} of the failing rows. Fix that stage first: the others "
        f"cannot compensate for it.{tail}"
    )


def _run_diagnosis(items: list, config: dict | None = None) -> dict:
    """The triad means and the stage breakdown for a whole run.

    Read from the stored per-row metrics rather than from the run's aggregate, so the
    breakdown follows the current rules and also works on runs that predate them.
    """
    # The reranker can only be blamed when it ran, and that is a property of the run, not of a
    # row. `None` keeps the historical reading for a config that does not say.
    rerank_enabled = (config or {}).get("rerank_enabled")
    diagnoses = [
        _item_diagnosis(
            i.retrieval_metrics,
            i.rerank_metrics,
            i.generation_metrics,
            rerank_enabled=rerank_enabled,
        )
        for i in items
    ]
    counts = stage_counts(diagnoses)
    dominant = dominant_stage(counts)
    skipped_diagnoses = [d for d in diagnoses if d.stage == "not_applicable"]
    skipped_reason = skipped_diagnoses[0].reason if skipped_diagnoses else None
    return {
        "triad": _mean_triad([_item_triad(i.generation_metrics) for i in items]),
        "stage_counts": counts,
        "dominant_stage": dominant,
        "dominant_label": STAGE_LABELS.get(dominant) if dominant else None,
        "summary": _diagnosis_summary(counts, dominant, skipped_reason),
        # Rows that produced a full triad reading are counted here; unknown and
        # intentional text-context skips stay in stage_counts separately.
        "scored_items": sum(
            n for stage, n in counts.items() if stage not in ("unknown", "not_applicable")
        ),
        "unscored_items": counts.get("unknown", 0),
    }


def _run_error_message(status: str, aggregate_metrics: dict | None) -> str | None:
    if status != "failed" or not aggregate_metrics:
        return None
    error = aggregate_metrics.get("error")
    return str(error) if error else None


def _build_run_response(run, progress: dict, items: list | None = None) -> EvalRunResponse:
    return EvalRunResponse(
        run_id=run.id,
        dataset_id=run.dataset_id,
        status=run.status,
        config=run.config,
        aggregate_metrics=run.aggregate_metrics,
        error_message=_run_error_message(run.status, run.aggregate_metrics),
        progress=EvalRunProgress(**progress),
        created_at=_dt_iso(run.created_at),
        started_at=_dt_iso(run.started_at),
        completed_at=_dt_iso(run.completed_at),
        diagnosis=_run_diagnosis(items, run.config) if items else {},
    )


_LEADERBOARD_CONFIG_KEYS = (
    "pipeline_slug",
    "rag_strategy",
    "retrieval_mode",
    "retrieve_limit",
    "rerank_enabled",
    "rerank_model",
    "top_k",
    "generation_model",
    "judge_model",
    "judge_model_replaced",
    "rerank_model_replaced",
    "evaluation_tier",
    "sample_size",
    "seed",
    "ragas_enabled",
    "deep_judge_metrics",
    "rag_mode",
    "self_corrective_max_loops",
    "router_enabled",
    "router_mode",
    "paired_dataset_id",
    "paired_dataset_name",
    "primary_dataset_name",
    "dataset_scopes",
    "prompt_template_name",
    "prompt_version_no",
    "judge_same_as_generator",
)


def _leaderboard_config(config: dict | None) -> dict:
    source = config or {}
    return {key: source[key] for key in _LEADERBOARD_CONFIG_KEYS if key in source}


def _leaderboard_paired_id(config: dict | None) -> uuid.UUID | None:
    raw = (config or {}).get("paired_dataset_id")
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _leaderboard_item(run, dataset, progress: dict) -> LeaderboardRunItem:
    config = run.config or {}
    return LeaderboardRunItem(
        run_id=run.id,
        dataset_id=run.dataset_id,
        dataset_name=dataset.name if dataset else str(
            config.get("primary_dataset_name") or f"Dataset {run.dataset_id}"
        ),
        dataset_kind=dataset.kind if dataset else "",
        paired_dataset_id=_leaderboard_paired_id(config),
        paired_dataset_name=config.get("paired_dataset_name"),
        pipeline_slug=config.get("pipeline_slug"),
        rag_strategy=config.get("rag_strategy"),
        status=run.status,
        config=_leaderboard_config(config),
        aggregate_metrics=run.aggregate_metrics,
        error_message=_run_error_message(run.status, run.aggregate_metrics),
        progress=EvalRunProgress(**progress),
        created_at=_dt_iso(run.created_at),
        started_at=_dt_iso(run.started_at),
        completed_at=_dt_iso(run.completed_at),
    )


def _build_run_stat_item(run, progress: dict) -> EvaluationRunStatItem:
    return EvaluationRunStatItem(
        run_id=run.id,
        dataset_id=run.dataset_id,
        status=run.status,
        config=run.config,
        aggregate_metrics=run.aggregate_metrics,
        error_message=_run_error_message(run.status, run.aggregate_metrics),
        progress=EvalRunProgress(**progress),
        created_at=_dt_iso(run.created_at),
        started_at=_dt_iso(run.started_at),
        completed_at=_dt_iso(run.completed_at),
    )


@router.get("/stats", response_model=EvaluationStatsResponse)
def get_evaluation_stats(
    limit: int = 20,
    settings: Settings = Depends(get_settings),
) -> EvaluationStatsResponse:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.services.database import get_session_factory

    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")

    session_factory = get_session_factory(settings)
    with session_factory() as db:
        repo = EvaluationRepository(db)
        runs = repo.list_recent_run_stats(limit=limit)
        items = [
            _build_run_stat_item(run, repo.get_run_progress(run.id))
            for run in runs
        ]

    return EvaluationStatsResponse(limit=limit, count=len(items), items=items)
