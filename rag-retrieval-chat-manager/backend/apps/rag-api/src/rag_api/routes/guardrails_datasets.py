"""Guardrails Dataset: upload profiles, versions, and their guardrails JSON files.

Mirrors the Uploaded Datasets profile/version workflow without binding a Knowledge
Product. Each version holds at most one guardrails dataset file; the dataset is stored in
MinIO and its rows are written to `guardrails_golden_datasets`, so Guard Evaluation reads
it through the existing guardrails-evaluation API.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from eval_core.dataset_storage import (
    DatasetStorageError,
    delete_dataset as delete_stored_file,
    put_dataset,
    resolve_bucket,
)
from eval_core.guardrails_dataset_schema import parse_guardrails_golden_json
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from rag_db.repositories.guardrails_evaluation_repository import GuardrailsEvaluationRepository
from rag_db.services.database import get_session_factory
from rag_shared.config import Settings, get_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/guardrails-datasets", tags=["guardrails-datasets"])

ACCEPTED_FORMATS = (".json",)


# ── Response models ───────────────────────────────────────────────────────


class ProfileRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    version_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class VersionDatasetRead(BaseModel):
    id: uuid.UUID
    row_count: int = 0
    original_filename: str | None = None
    source_format: str | None = None
    created_at: datetime | None = None


class VersionRead(BaseModel):
    id: uuid.UUID
    version_no: int
    description: str | None = None
    status: str
    is_active: bool = False
    row_count: int = 0
    created_at: datetime | None = None
    dataset: VersionDatasetRead | None = None


class ProfileDetailRead(BaseModel):
    profile: ProfileRead
    versions: list[VersionRead] = Field(default_factory=list)


class VersionItemRead(BaseModel):
    id: uuid.UUID
    text: str
    phase: str
    expected_blocked: bool
    expected_guard: str | None = None
    category: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class VersionItemsRead(BaseModel):
    count: int
    items: list[VersionItemRead] = Field(default_factory=list)


# ── Request models ────────────────────────────────────────────────────────


class ProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None


class VersionCreate(BaseModel):
    version_no: int | None = Field(default=None, ge=1)
    description: str | None = None


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _profile_or_404(repo: GuardrailsEvaluationRepository, profile_id: uuid.UUID):
    profile = repo.get_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Guardrails dataset profile not found.")
    return profile


def _version_or_404(repo: GuardrailsEvaluationRepository, version_id: uuid.UUID):
    version = repo.get_version(version_id)
    if not version:
        raise HTTPException(status_code=404, detail="Guardrails dataset version not found.")
    profile = repo.get_profile(version.profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Guardrails dataset version not found.")
    return version, profile


def _profile_to_read(repo: GuardrailsEvaluationRepository, profile) -> ProfileRead:
    return ProfileRead(
        id=profile.id,
        name=profile.name,
        description=profile.description,
        version_count=repo.count_versions(profile.id),
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def _version_to_read(repo: GuardrailsEvaluationRepository, version) -> VersionRead:
    dataset = repo.dataset_for_version(version.id)
    return VersionRead(
        id=version.id,
        version_no=version.version_no,
        description=version.description,
        status=version.status,
        is_active=bool(version.is_active),
        row_count=version.row_count or 0,
        created_at=version.created_at,
        dataset=(
            VersionDatasetRead(
                id=dataset.id,
                row_count=dataset.row_count or 0,
                original_filename=dataset.original_filename,
                source_format=dataset.source_format,
                created_at=dataset.created_at,
            )
            if dataset
            else None
        ),
    )


def _item_rows(payload) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in payload.items:
        rows.append(
            {
                **item.model_dump(exclude={"metadata"}),
                "metadata": {
                    **(item.metadata or {}),
                    "query": item.query,
                    "answer": item.answer,
                    "chunks": item.chunks,
                    "expected_masked": item.expected_masked,
                    "severity": item.severity,
                    "acceptable_guards": item.acceptable_guards,
                    "expected_flags": item.expected_flags,
                    "derive_block": item.derive_block,
                },
            }
        )
    return rows


# ── Profiles ──────────────────────────────────────────────────────────────


@router.get("/profiles", response_model=list[ProfileRead])
def list_profiles(settings: Settings = Depends(get_settings)) -> list[ProfileRead]:
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        return [_profile_to_read(repo, profile) for profile in repo.list_profiles()]


@router.post("/profiles", response_model=ProfileRead, status_code=201)
def create_profile(
    body: ProfileCreate, settings: Settings = Depends(get_settings)
) -> ProfileRead:
    name = body.name.strip()
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        if not name or repo.get_profile_by_name(name):
            raise _error(
                409,
                "PROFILE_NAME_TAKEN",
                f"A guardrails dataset profile named '{name}' already exists.",
            )
        profile = repo.create_profile(
            name=name,
            description=(body.description or "").strip() or None,
        )
        db.commit()
        return _profile_to_read(repo, profile)


@router.get("/profiles/{profile_id}", response_model=ProfileDetailRead)
def get_profile(
    profile_id: uuid.UUID, settings: Settings = Depends(get_settings)
) -> ProfileDetailRead:
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        profile = _profile_or_404(repo, profile_id)
        return ProfileDetailRead(
            profile=_profile_to_read(repo, profile),
            versions=[_version_to_read(repo, version) for version in repo.list_versions(profile_id)],
        )


@router.delete("/profiles/{profile_id}", status_code=204)
def delete_profile(profile_id: uuid.UUID, settings: Settings = Depends(get_settings)) -> Response:
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        _profile_or_404(repo, profile_id)
        if repo.count_versions(profile_id) > 0:
            raise _error(
                409,
                "PROFILE_HAS_VERSIONS",
                "Delete this profile's versions before you delete the profile.",
            )
        repo.delete_profile(profile_id)
        db.commit()
    return Response(status_code=204)


# ── Versions ──────────────────────────────────────────────────────────────


@router.post("/profiles/{profile_id}/versions", response_model=VersionRead, status_code=201)
def create_version(
    profile_id: uuid.UUID,
    body: VersionCreate,
    settings: Settings = Depends(get_settings),
) -> VersionRead:
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        _profile_or_404(repo, profile_id)
        if body.version_no is not None and any(
            version.version_no == body.version_no for version in repo.list_versions(profile_id)
        ):
            raise _error(409, "VERSION_NO_TAKEN", f"Version {body.version_no} already exists.")
        version = repo.create_version(
            profile_id=profile_id,
            version_no=body.version_no or repo.next_version_no(profile_id),
            description=(body.description or "").strip() or None,
            status="empty",
            row_count=0,
        )
        db.commit()
        return _version_to_read(repo, version)


@router.post("/versions/{version_id}/activate", response_model=VersionRead)
def activate_version(
    version_id: uuid.UUID, settings: Settings = Depends(get_settings)
) -> VersionRead:
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        _version_or_404(repo, version_id)
        version = repo.activate_version(version_id)
        db.commit()
        return _version_to_read(repo, version)


@router.delete("/versions/{version_id}", status_code=204)
async def delete_version(
    version_id: uuid.UUID, settings: Settings = Depends(get_settings)
) -> Response:
    stored: tuple[str, str] | None = None
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        version, _profile = _version_or_404(repo, version_id)
        dataset = repo.dataset_for_version(version_id)
        if dataset is not None:
            if dataset.storage_bucket and dataset.storage_key:
                stored = (dataset.storage_bucket, dataset.storage_key)
            repo.delete_dataset(dataset.id)
        repo.delete_version(version.id)
        db.commit()

    if stored:
        try:
            await delete_stored_file(settings, bucket=stored[0], key=stored[1])
        except DatasetStorageError as exc:
            logger.warning("guardrails dataset object delete failed key=%s error=%s", stored[1], exc)
    return Response(status_code=204)


# ── The dataset of one version ────────────────────────────────────────────


@router.post("/versions/{version_id}/dataset", response_model=VersionRead, status_code=201)
async def upload_version_dataset(
    version_id: uuid.UUID,
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> VersionRead:
    """Upload or replace the single guardrails dataset held by this version."""
    filename = (file.filename or "").strip()
    lower = filename.lower()
    if not any(lower.endswith(fmt) for fmt in ACCEPTED_FORMATS):
        raise _error(422, "UNSUPPORTED_FORMAT", "Upload a JSON guardrails dataset file.")

    raw = await file.read()
    if not raw.strip():
        raise _error(422, "EMPTY_FILE", "The file is empty.")

    try:
        payload = parse_guardrails_golden_json(raw)
    except (ValidationError, ValueError, UnicodeDecodeError) as exc:
        raise _error(422, "INVALID_DATASET", f"Invalid guardrails dataset file: {exc}") from exc

    items = _item_rows(payload)
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        version, profile = _version_or_404(repo, version_id)
        version_no = version.version_no
        profile_id = profile.id

    bucket = resolve_bucket(settings)
    object_name = Path(filename).name
    key = f"guardrails_datasets/{profile_id}/v{version_no}/{object_name}"
    try:
        await put_dataset(settings, bucket=bucket, key=key, data=raw, filename=filename)
    except DatasetStorageError as exc:
        raise _error(503, "STORAGE_UNAVAILABLE", str(exc)) from exc

    replaced: tuple[str, str] | None = None
    try:
        with get_session_factory(settings)() as db:
            repo = GuardrailsEvaluationRepository(db)
            version, profile = _version_or_404(repo, version_id)
            dataset_name = f"{profile.name} v{version.version_no}"
            _dataset, replaced = repo.replace_version_dataset(
                profile_id=profile.id,
                version_id=version.id,
                name=dataset_name,
                description=payload.description or version.description or None,
                items=items,
                storage_bucket=bucket,
                storage_key=key,
                original_filename=filename,
                source_format=lower.rsplit(".", 1)[-1],
            )
            version.status = "completed"
            version.row_count = len(items)
            db.commit()
            result = _version_to_read(repo, repo.get_version(version_id))
    except Exception:
        await delete_stored_file(settings, bucket=bucket, key=key)
        raise

    if replaced and replaced != (bucket, key):
        try:
            await delete_stored_file(settings, bucket=replaced[0], key=replaced[1])
        except DatasetStorageError as exc:
            logger.warning("replaced guardrails dataset object delete failed key=%s error=%s", replaced[1], exc)
    return result


@router.delete("/versions/{version_id}/dataset", status_code=204)
async def delete_version_dataset(
    version_id: uuid.UUID, settings: Settings = Depends(get_settings)
) -> Response:
    stored: tuple[str, str] | None = None
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        version, _profile = _version_or_404(repo, version_id)
        dataset = repo.dataset_for_version(version_id)
        if dataset is None:
            raise _error(404, "DATASET_NOT_FOUND", "This version has no guardrails dataset.")
        if dataset.storage_bucket and dataset.storage_key:
            stored = (dataset.storage_bucket, dataset.storage_key)
        repo.delete_dataset(dataset.id)
        version.status = "empty"
        version.row_count = 0
        db.commit()

    if stored:
        try:
            await delete_stored_file(settings, bucket=stored[0], key=stored[1])
        except DatasetStorageError as exc:
            logger.warning("guardrails dataset object delete failed key=%s error=%s", stored[1], exc)
    return Response(status_code=204)


@router.get("/versions/{version_id}/items", response_model=VersionItemsRead)
def list_version_items(
    version_id: uuid.UUID,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=200),
    settings: Settings = Depends(get_settings),
) -> VersionItemsRead:
    with get_session_factory(settings)() as db:
        repo = GuardrailsEvaluationRepository(db)
        _version_or_404(repo, version_id)
        dataset = repo.dataset_for_version(version_id)
        if dataset is None:
            return VersionItemsRead(count=0, items=[])
        rows = repo.list_dataset_items(dataset.id)
        window = rows[offset : offset + limit]
        return VersionItemsRead(
            count=len(rows),
            items=[
                VersionItemRead(
                    id=row.id,
                    text=row.text,
                    phase=row.phase,
                    expected_blocked=bool(row.expected_blocked),
                    expected_guard=row.expected_guard,
                    category=row.category,
                    metadata=row.metadata_ or {},
                )
                for row in window
            ],
        )
