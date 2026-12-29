"""Dataset Fabric: profiles and their uploaded golden datasets.

A profile is the unit the Offline Evaluation page selects. It names a purpose, links to at
most one pipeline, and holds one or more uploaded datasets per kind. The uploaded file is
written to MinIO — into the pipeline's Knowledge Product document bucket when the profile
is linked, and into one shared bucket when it is not — and the parsed rows become a
`golden_datasets` row so the evaluator needs no change.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from eval_core.dataset_schema import (
    UPLOAD_FORMATS,
    GoldenDatasetItemPayload,
    dataset_items_to_jsonl,
    parse_golden_dataset_file,
)
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, ValidationError

from eval_core.dataset_storage import (
    DatasetStorageError,
    delete_dataset as delete_stored_file,
    object_key,
    put_dataset,
    versioned_key,
    resolve_bucket,
)
from rag_shared.config import Settings
from rag_shared.ingestion_client import (
    IngestionContractError,
    IngestionHTTPError,
    get_ingestion_client,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/dataset-profiles", tags=["dataset-profiles"])

KINDS = ("single_turn", "multi_turn")
_KIND_LABELS = {"single_turn": "single-turn", "multi_turn": "multi-turn"}



# ── Response models ────────────────────────────────────────────────────────


class DatasetFileRead(BaseModel):
    dataset_id: uuid.UUID
    kind: str
    filename: str | None = None
    format: str | None = None
    row_count: int | None = None
    bucket: str | None = None
    key: str | None = None
    created_at: datetime | None = None


class DatasetProfileRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    pipeline_slug: str | None = None
    pipeline_name: str | None = None
    knowledge_product_id: str | None = None
    knowledge_product_name: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    datasets: list[DatasetFileRead] = Field(default_factory=list)


class DatasetProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None
    # None means "yet to be linked". A slug is resolved against the ingestion service
    # when the profile is created, so the list can render without that call.
    pipeline_slug: str | None = None


class DatasetProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    pipeline_slug: str | None = None


class DatasetItemPreview(BaseModel):
    id: uuid.UUID
    question: str
    ground_truth_answer: str | None = None
    expected_sources: list[Any] = Field(default_factory=list)
    # The gold passages scored without a judge. The row's metadata mirror is kept in step
    # for older readers, but this column is the value a run uses.
    reference_contexts: list[str] = Field(default_factory=list)
    turns: list[Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DatasetItemUpdate(BaseModel):
    """A partial row edit. Only the keys the caller sends change."""

    question: str | None = None
    ground_truth_answer: str | None = None
    expected_sources: list[Any] | None = None
    reference_contexts: list[str] | None = None
    turns: list[Any] | None = None
    question_type: str | None = None
    expected_behavior: Literal["answer_from_corpus", "refuse_or_abstain"] | None = None
    # The row's other columns: id, keypoints_covered, difficulty, notes, reference_context.
    # A key sent with null or "" is removed from the row.
    metadata: dict[str, Any] | None = None


class DatasetPreviewRead(BaseModel):
    dataset_id: uuid.UUID
    profile_id: uuid.UUID
    filename: str | None = None
    kind: str
    row_count: int | None = None
    bucket: str | None = None
    key: str | None = None
    items: list[DatasetItemPreview] = Field(default_factory=list)


# ── Helpers ────────────────────────────────────────────────────────────────


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _session_factory(settings: Settings):
    from rag_db.services.database import get_session_factory

    return get_session_factory(settings)



async def _pipeline_snapshot(settings: Settings, slug: str) -> tuple[str | None, str | None, str | None]:
    """`(pipeline_name, knowledge_product_id, knowledge_product_name)` for a slug."""
    try:
        pipeline = await get_ingestion_client(settings).get_pipeline_by_slug_async(slug)
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "INGESTION_SERVICE_UNAVAILABLE",
                "message": f"Cannot reach the ingestion service: {exc}",
            },
        ) from exc
    except IngestionContractError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "INGESTION_SERVICE_ERROR", "message": str(exc)[:500]},
        ) from exc
    except IngestionHTTPError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "PIPELINE_NOT_FOUND",
                    "message": f"No pipeline has the slug '{slug}'.",
                },
            ) from exc
        raise HTTPException(
            status_code=exc.status_code if 400 <= exc.status_code < 600 else 502,
            detail={"code": "INGESTION_SERVICE_ERROR", "message": exc.text[:500]},
        ) from exc
    product = pipeline.get("knowledge_product") or {}
    return pipeline.get("name"), product.get("id"), product.get("name")


def _dataset_to_read(dataset) -> DatasetFileRead:
    return DatasetFileRead(
        dataset_id=dataset.id,
        kind=dataset.kind,
        filename=dataset.original_filename,
        format=dataset.source_format,
        row_count=dataset.row_count,
        bucket=dataset.storage_bucket,
        key=dataset.storage_key,
        created_at=dataset.created_at,
    )


def _profile_to_read(profile) -> DatasetProfileRead:
    datasets = sorted(
        profile.datasets or [], key=lambda d: d.created_at or datetime.min, reverse=True
    )
    return DatasetProfileRead(
        id=profile.id,
        name=profile.name,
        description=profile.description,
        pipeline_slug=profile.pipeline_slug,
        pipeline_name=profile.pipeline_name,
        knowledge_product_id=profile.knowledge_product_id,
        knowledge_product_name=profile.knowledge_product_name,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
        datasets=[_dataset_to_read(dataset) for dataset in datasets],
    )


def _sources(values: list[Any]) -> list[dict[str, Any]]:
    """`["a.pdf", {"name": "b.pdf", "page": 3}]` as the stored shape. Blanks are dropped."""
    out: list[dict[str, Any]] = []
    for value in values:
        if isinstance(value, str):
            name, page = value.strip(), None
        elif isinstance(value, dict):
            name = str(value.get("name") or "").strip()
            page = value.get("page")
        else:
            continue
        if not name:
            continue
        if any(existing["name"] == name for existing in out):
            continue
        entry: dict[str, Any] = {"name": name}
        if page not in (None, ""):
            entry["page"] = page
        out.append(entry)
    return out


def _item_preview(item) -> DatasetItemPreview:
    return DatasetItemPreview(
        id=item.id,
        question=item.question,
        ground_truth_answer=item.ground_truth_answer,
        expected_sources=item.expected_sources or [],
        reference_contexts=item.reference_contexts or [],
        turns=item.turns,
        metadata=item.metadata_ or {},
    )


async def store_snapshot(
    settings, db, repo, dataset, *, profile_id, kind, kp_id=None, version_no=None
) -> None:
    """Rewrite the dataset's canonical JSONL object and point the row at it.

    The file is written before the commit, so no row exists without the snapshot it
    belongs to. The previous object is deleted after the commit, which is also what takes
    a file out of a Knowledge Product bucket an older build wrote into. Call this after
    the item rows are written; it commits the row changes itself.
    """
    # `list_dataset_items` returns insertion order, so the file keeps the same row order
    # after an edit.
    rows = repo.list_dataset_items(dataset.id)
    data = dataset_items_to_jsonl(
        {
            "question": i.question,
            "ground_truth_answer": i.ground_truth_answer,
            "expected_sources": i.expected_sources or [],
            "reference_contexts": i.reference_contexts or [],
            "turns": i.turns,
            "metadata": i.metadata_ or {},
        }
        for i in rows
    )
    stem = Path(dataset.original_filename).stem if dataset.original_filename else f"{kind}_feedback"
    filename = f"{stem}.jsonl"
    bucket = resolve_bucket(settings)
    # A dataset already in its version's tree keeps its key, so an edit never moves a file
    # and never takes over another version's object. A dataset outside the tree, or in an
    # old Knowledge Product bucket, moves to the canonical key and the old object goes.
    canonical = (
        versioned_key(str(kp_id), str(profile_id), version_no, kind, filename)
        if kp_id and version_no
        else None
    )
    in_place = bool(
        dataset.storage_key
        and dataset.storage_bucket == bucket
        and (
            canonical is None
            or dataset.storage_key.startswith(canonical.rsplit("/", 1)[0] + "/")
        )
    )
    new_key = (
        dataset.storage_key
        if in_place
        else (canonical or object_key(str(profile_id), kind, filename))
    )
    old_bucket, old_key = dataset.storage_bucket, dataset.storage_key

    try:
        await put_dataset(settings, bucket=bucket, key=new_key, data=data, filename=filename)
    except DatasetStorageError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503, detail={"code": "STORAGE_UNAVAILABLE", "message": str(exc)}
        ) from exc

    dataset.storage_bucket = bucket
    dataset.storage_key = new_key
    dataset.original_filename = filename
    dataset.source_format = "jsonl"
    dataset.row_count = repo.count_dataset_items(dataset.id)
    try:
        db.commit()
    except Exception:
        if new_key != old_key:
            await delete_stored_file(settings, bucket=bucket, key=new_key)
        raise

    if old_key and (old_bucket, old_key) != (bucket, new_key):
        await delete_stored_file(settings, bucket=old_bucket, key=old_key)


# ── Profiles ───────────────────────────────────────────────────────────────


@router.get("", response_model=list[DatasetProfileRead])
def list_profiles(request: Request, pipeline_slug: str | None = None) -> list[DatasetProfileRead]:
    """Profiles, newest first. `pipeline_slug` narrows to the ones linked to that pipeline."""
    from rag_db.repositories.dataset_profile_repository import DatasetProfileRepository

    settings = _settings(request)
    with _session_factory(settings)() as db:
        repo = DatasetProfileRepository(db)
        return [_profile_to_read(p) for p in repo.list_profiles(pipeline_slug=pipeline_slug)]


@router.post("", response_model=DatasetProfileRead, status_code=201)
async def create_profile(request: Request, body: DatasetProfileCreate) -> DatasetProfileRead:
    from rag_db.repositories.dataset_profile_repository import DatasetProfileRepository

    settings = _settings(request)
    name = body.name.strip()
    slug = (body.pipeline_slug or "").strip() or None
    pipeline_name = knowledge_product_id = knowledge_product_name = None
    if slug:
        pipeline_name, knowledge_product_id, knowledge_product_name = await _pipeline_snapshot(
            settings, slug
        )

    with _session_factory(settings)() as db:
        repo = DatasetProfileRepository(db)
        if repo.get_by_name(name):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "PROFILE_EXISTS",
                    "message": f"A dataset profile named '{name}' already exists.",
                },
            )
        profile = repo.create(
            name=name,
            description=(body.description or "").strip() or None,
            pipeline_slug=slug,
            pipeline_name=pipeline_name,
            knowledge_product_id=knowledge_product_id,
            knowledge_product_name=knowledge_product_name,
        )
        db.commit()
        return _profile_to_read(repo.get(profile.id))


@router.patch("/{profile_id}", response_model=DatasetProfileRead)
async def update_profile(
    request: Request, profile_id: uuid.UUID, body: DatasetProfileUpdate
) -> DatasetProfileRead:
    from rag_db.repositories.dataset_profile_repository import DatasetProfileRepository

    settings = _settings(request)
    slug_changed = body.pipeline_slug is not None
    slug = (body.pipeline_slug or "").strip() or None
    pipeline_name = knowledge_product_id = knowledge_product_name = None
    if slug_changed and slug:
        pipeline_name, knowledge_product_id, knowledge_product_name = await _pipeline_snapshot(
            settings, slug
        )

    with _session_factory(settings)() as db:
        repo = DatasetProfileRepository(db)
        profile = repo.get(profile_id)
        if not profile:
            raise HTTPException(status_code=404, detail="Dataset profile not found.")
        if body.name is not None:
            name = body.name.strip()
            other = repo.get_by_name(name)
            if other and other.id != profile.id:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "PROFILE_EXISTS",
                        "message": f"A dataset profile named '{name}' already exists.",
                    },
                )
            profile.name = name
        if body.description is not None:
            profile.description = body.description.strip() or None
        if slug_changed:
            profile.pipeline_slug = slug
            profile.pipeline_name = pipeline_name
            profile.knowledge_product_id = knowledge_product_id
            profile.knowledge_product_name = knowledge_product_name
        db.commit()
        return _profile_to_read(repo.get(profile_id))


@router.delete("/{profile_id}", status_code=204)
async def delete_profile(request: Request, profile_id: uuid.UUID) -> None:
    from rag_db.repositories.dataset_profile_repository import DatasetProfileRepository

    settings = _settings(request)
    with _session_factory(settings)() as db:
        repo = DatasetProfileRepository(db)
        profile = repo.get(profile_id)
        if not profile:
            raise HTTPException(status_code=404, detail="Dataset profile not found.")
        datasets = repo.delete(profile)
        db.commit()

    for dataset in datasets:
        if dataset.storage_bucket and dataset.storage_key:
            await delete_stored_file(
                settings, bucket=dataset.storage_bucket, key=dataset.storage_key
            )


# ── Uploaded datasets ──────────────────────────────────────────────────────


@router.post("/{profile_id}/datasets", response_model=DatasetFileRead, status_code=201)
async def upload_dataset(
    request: Request,
    profile_id: uuid.UUID,
    file: UploadFile = File(...),
    kind: str = Form(...),
) -> DatasetFileRead:
    """Parse an upload, write the file to MinIO, and import its rows.

    A new dataset row is created on every upload instead of replacing the previous one, so
    an evaluation run that points at an older upload stays readable. The page reads the
    newest row for the selected kind.
    """
    from rag_db.repositories.dataset_profile_repository import DatasetProfileRepository
    from rag_db.repositories.evaluation_repository import EvaluationRepository

    settings = _settings(request)
    if kind not in KINDS:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_KIND", "message": f"kind must be one of {', '.join(KINDS)}."},
        )

    filename = (file.filename or "").strip()
    lower = filename.lower()
    if not any(lower.endswith(fmt) for fmt in UPLOAD_FORMATS):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "UNSUPPORTED_FORMAT",
                "message": f"Upload one of {', '.join(UPLOAD_FORMATS)}.",
            },
        )
    raw = await file.read()
    if not raw.strip():
        raise HTTPException(
            status_code=422, detail={"code": "EMPTY_FILE", "message": "The file is empty."}
        )

    try:
        payload = parse_golden_dataset_file(raw, filename)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_DATASET", "message": f"Invalid dataset file: {exc}"},
        ) from exc

    if payload.kind != kind:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "KIND_MISMATCH",
                "message": (
                    f"This file holds {_KIND_LABELS[payload.kind]} rows. "
                    f"Upload it in the {_KIND_LABELS[payload.kind]} section."
                ),
            },
        )

    with _session_factory(settings)() as db:
        profile = DatasetProfileRepository(db).get(profile_id)
        if not profile:
            raise HTTPException(status_code=404, detail="Dataset profile not found.")
        profile_name = profile.name

    bucket = resolve_bucket(settings)

    key = object_key(str(profile_id), kind, filename)
    try:
        await put_dataset(settings, bucket=bucket, key=key, data=raw, filename=filename)
    except DatasetStorageError as exc:
        raise HTTPException(
            status_code=503, detail={"code": "STORAGE_UNAVAILABLE", "message": str(exc)}
        ) from exc

    dataset_name = f"{profile_name}::{kind}::{uuid.uuid4().hex[:6]}"
    try:
        with _session_factory(settings)() as db:
            repo = EvaluationRepository(db)
            dataset = repo.create_dataset(
                dataset_name,
                description=f"{filename} uploaded to {profile_name}",
                kind=kind,
                profile_id=profile_id,
                storage_bucket=bucket,
                storage_key=key,
                original_filename=filename,
                source_format=lower.rsplit(".", 1)[-1],
                row_count=len(payload.items),
            )
            for item in payload.items:
                repo.add_dataset_item(
                    dataset.id,
                    question=item.question,
                    ground_truth_answer=item.ground_truth_answer,
                    expected_sources=item.expected_sources,
                    reference_contexts=item.reference_contexts,
                    turns=item.user_turns() or None,
                    metadata=item.metadata,
                )
            db.commit()
            return DatasetFileRead(
                dataset_id=dataset.id,
                kind=kind,
                filename=filename,
                format=lower.rsplit(".", 1)[-1],
                row_count=len(payload.items),
                bucket=bucket,
                key=key,
                created_at=dataset.created_at,
            )
    except Exception:
        # The file is already in the bucket. Remove it so a failed import does not leave an
        # object no row points at.
        await delete_stored_file(settings, bucket=bucket, key=key)
        raise


def _dataset_in_profile_scope(db, dataset_id: uuid.UUID, profile_id: uuid.UUID):
    """The dataset plus its owning synthetic/manual profile and version, when scoped that way.

    A dataset belongs either to a legacy Dataset Fabric profile (`dataset.profile_id`) or
    to a synthetic/manual profile's version. The Dataset Validator opens the latter, so
    the path may carry either id.
    """
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.repositories.synthetic_dataset_repository import SyntheticDatasetRepository

    dataset = EvaluationRepository(db).get_dataset(dataset_id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found in this profile.")
    if dataset.profile_id == profile_id:
        return dataset, None, None
    if dataset.version_id is None:
        raise HTTPException(status_code=404, detail="Dataset not found in this profile.")
    profiles = SyntheticDatasetRepository(db)
    profile = profiles.get_profile(profile_id)
    if profile is not None:
        version = next(
            (item for item in profiles.list_versions(profile.id) if item.id == dataset.version_id),
            None,
        )
        if version is not None:
            return dataset, profile, version
    raise HTTPException(status_code=404, detail="Dataset not found in this profile.")


@router.get("/{profile_id}/datasets/{dataset_id}", response_model=DatasetPreviewRead)
def preview_dataset(
    request: Request, profile_id: uuid.UUID, dataset_id: uuid.UUID
) -> DatasetPreviewRead:
    """The rows of one uploaded dataset, so clicking it shows what it holds."""
    from rag_db.repositories.evaluation_repository import EvaluationRepository

    settings = _settings(request)
    with _session_factory(settings)() as db:
        dataset, _profile, _version = _dataset_in_profile_scope(db, dataset_id, profile_id)
        items = EvaluationRepository(db).list_dataset_items(dataset_id)
        return DatasetPreviewRead(
            dataset_id=dataset.id,
            profile_id=profile_id,
            filename=dataset.original_filename,
            kind=dataset.kind,
            row_count=dataset.row_count or len(items),
            bucket=dataset.storage_bucket,
            key=dataset.storage_key,
            items=[_item_preview(item) for item in items],
        )


@router.patch(
    "/{profile_id}/datasets/{dataset_id}/items/{item_id}", response_model=DatasetItemPreview
)
async def update_dataset_item(
    request: Request,
    profile_id: uuid.UUID,
    dataset_id: uuid.UUID,
    item_id: uuid.UUID,
    body: DatasetItemUpdate,
) -> DatasetItemPreview:
    """Edit one row of a dataset.

    The canonical JSONL object is rewritten, so the file and the rows always agree.
    """
    from rag_db.repositories.evaluation_repository import EvaluationRepository

    settings = _settings(request)
    sent = body.model_fields_set
    with _session_factory(settings)() as db:
        repo = EvaluationRepository(db)
        dataset, owner_profile, owner_version = _dataset_in_profile_scope(
            db, dataset_id, profile_id
        )
        item = repo.get_dataset_item(item_id)
        if not item or item.dataset_id != dataset_id:
            raise HTTPException(status_code=404, detail="Dataset row not found.")

        question = body.question if "question" in sent else item.question
        answer = (
            body.ground_truth_answer
            if "ground_truth_answer" in sent
            else item.ground_truth_answer
        )
        sources = _sources(
            body.expected_sources if "expected_sources" in sent else (item.expected_sources or [])
        )
        # The validator form sends bare names. A page the trace supplied must survive that
        # round trip: dropping it silently loosens what the row requires.
        known_pages = {
            Path(str(entry.get("name") or "")).name: entry.get("page")
            for entry in (item.expected_sources or [])
            if isinstance(entry, dict) and entry.get("page") is not None
        }
        for entry in sources:
            if entry.get("page") is None:
                page = known_pages.get(Path(entry["name"]).name)
                if page is not None:
                    entry["page"] = page
        turns = body.turns if "turns" in sent else item.turns

        metadata = dict(item.metadata_ or {})
        if "question_type" in sent:
            label = (body.question_type or "").strip()
            if label:
                metadata["question_type"] = label
                metadata["evolutions"] = [label]
            else:
                metadata.pop("question_type", None)
                metadata.pop("evolutions", None)
        if body.expected_behavior:
            metadata["expected_behavior"] = body.expected_behavior
        if "metadata" in sent and body.metadata is not None:
            for key, value in body.metadata.items():
                if value is None or (isinstance(value, str) and not value.strip()):
                    metadata.pop(key, None)
                else:
                    metadata[key] = value
        # The column is the value a run reads. The page still sends a gold passage as
        # `metadata.reference_context`, so an edit there rewrites the column too.
        contexts = list(item.reference_contexts or [])
        if "reference_contexts" in sent:
            contexts = body.reference_contexts or []
        elif "metadata" in sent and body.metadata is not None and (
            "reference_context" in body.metadata or "reference_contexts" in body.metadata
        ):
            contexts = (
                body.metadata.get("reference_contexts")
                or body.metadata.get("reference_context")
                or []
            )
        # An abstain row has no reference to score against, so it holds neither.
        if metadata.get("expected_behavior") == "refuse_or_abstain":
            answer, sources = None, []
            contexts = []
            # An abstain row aims at no answer, so no per-turn answers remain.
            metadata.pop("expected_turns", None)

        if dataset.kind == "single_turn" and turns:
            raise HTTPException(
                status_code=422,
                detail={"code": "KIND_MISMATCH", "message": "A single-turn row cannot hold turns."},
            )
        if dataset.kind == "multi_turn" and not turns:
            raise HTTPException(
                status_code=422,
                detail={"code": "KIND_MISMATCH", "message": "A multi-turn row needs its turns."},
            )
        # The row's question is its last user turn: derived when the turns change without
        # a question, and when the question arrives empty.
        question = (question or "").strip()
        if turns and ("question" not in sent or not question):
            question = next(
                (
                    str(turn.get("content") or "")
                    for turn in reversed(turns)
                    if turn.get("role") == "user"
                ),
                question,
            )

        try:
            payload = GoldenDatasetItemPayload.model_validate(
                {
                    "question": question,
                    "ground_truth_answer": answer,
                    "expected_sources": sources,
                    "reference_contexts": contexts,
                    "turns": turns,
                    "metadata": metadata,
                }
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail={"code": "INVALID_ROW", "message": str(exc)}
            ) from exc

        item.question = payload.question
        item.ground_truth_answer = payload.ground_truth_answer
        item.expected_sources = payload.expected_sources
        item.reference_contexts = payload.reference_contexts
        if payload.reference_contexts:
            payload.metadata["reference_context"] = "\n\n".join(payload.reference_contexts)
        else:
            payload.metadata.pop("reference_context", None)
        # The row keeps the user turns; the answers it aims at live in
        # `metadata.expected_turns`, which the payload filled from the assistant turns.
        item.turns = payload.user_turns() or None
        item.metadata_ = payload.metadata
        db.flush()
        if owner_profile is not None and owner_version is not None:
            await store_snapshot(
                settings,
                db,
                repo,
                dataset,
                profile_id=owner_profile.id,
                kind=dataset.kind,
                kp_id=owner_profile.knowledge_product_id,
                version_no=owner_version.version_no,
            )
        else:
            await store_snapshot(
                settings, db, repo, dataset, profile_id=profile_id, kind=dataset.kind
            )
        return _item_preview(item)


@router.delete("/{profile_id}/datasets/{dataset_id}", status_code=204)
async def delete_dataset(request: Request, profile_id: uuid.UUID, dataset_id: uuid.UUID) -> None:
    from rag_db.repositories.evaluation_repository import EvaluationRepository
    from rag_db.repositories.synthetic_dataset_repository import SyntheticDatasetRepository

    settings = _settings(request)
    with _session_factory(settings)() as db:
        repo = EvaluationRepository(db)
        dataset, _profile, owner_version = _dataset_in_profile_scope(db, dataset_id, profile_id)
        bucket, key = dataset.storage_bucket, dataset.storage_key
        synth_repo = SyntheticDatasetRepository(db) if owner_version is not None else None
        remaining = (
            next(
                (
                    other
                    for other in synth_repo.datasets_for_version(owner_version.id)
                    if other.kind == dataset.kind and other.id != dataset.id
                ),
                None,
            )
            if synth_repo
            else None
        )
        repo.delete_dataset(dataset_id)
        if synth_repo:
            field = "row_count_single" if dataset.kind == "single_turn" else "row_count_multi"
            synth_repo.update_version(
                owner_version.id, **{field: (remaining.row_count or 0) if remaining else 0}
            )
        db.commit()

    if bucket and key:
        await delete_stored_file(settings, bucket=bucket, key=key)
