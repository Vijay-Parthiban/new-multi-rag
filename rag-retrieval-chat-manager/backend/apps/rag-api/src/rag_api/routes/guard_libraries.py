"""Git-backed guard config libraries, one per Knowledge Product.

The Git layout and commit semantics reuse the prompt-library store. Each committed
config is a JSON body in a snapshot file; activating a version materializes that
version into `guardrails_configs`, which is what the chat and pipeline paths read.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from rag_db.models.guard_library import GuardLibrary, GuardLibraryVersion
from rag_db.models.guardrails import GuardrailsConfig
from rag_db.repositories.guard_library_repository import GuardLibraryRepository
from rag_db.repositories.guardrails_repository import GuardrailsRepository
from rag_shared.config import Settings
from rag_shared.ingestion_client import (
    IngestionContractError,
    IngestionHTTPError,
    get_ingestion_client,
)
from rag_shared.guardrails_client import LEGACY_GUARD_IDS, upgrade_settings
from rag_shared.prompt_git import (
    PromptGitError,
    PromptGitStore,
    PromptHeadMoved,
    PromptSnapshotDiff,
    PromptSnapshotTemplate,
    PromptVersionExists,
    diff_snapshots,
)

from rag_api.routes.guardrails import _guard_specs, _normalize_settings

router = APIRouter(prefix="/api/guard-libraries", tags=["guard-libraries"])


@dataclass(frozen=True)
class GuardConfigSnapshot:
    id: str
    slug: str
    name: str
    description: str | None
    guards: tuple[str, ...]
    mode: str
    settings: dict[str, Any]


class GuardLibraryCreate(BaseModel):
    knowledge_product_id: str = Field(min_length=1, max_length=255)
    import_config_ids: list[uuid.UUID] = Field(default_factory=list)


class GuardLibraryRead(BaseModel):
    id: uuid.UUID
    knowledge_product_id: str
    knowledge_product_name: str | None = None
    version_count: int
    active_version_id: uuid.UUID | None = None
    active_version_no: int | None = None
    active_config_count: int
    head_version_id: uuid.UUID | None = None
    archived_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class GuardLibraryVersionRead(BaseModel):
    id: uuid.UUID
    library_id: uuid.UUID
    version_no: int
    commit_sha: str
    tag: str
    message: str
    author: str
    config_count: int
    change_summary: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime | None = None


class GuardLibraryDetailRead(BaseModel):
    library: GuardLibraryRead
    versions: list[GuardLibraryVersionRead]
    head_version_id: uuid.UUID | None = None


class GuardConfigRead(BaseModel):
    id: uuid.UUID
    name: str
    slug: str | None = None
    description: str | None = None
    guards: list[str]
    settings: dict[str, Any] = Field(default_factory=dict)
    mode: str
    is_active: bool = True
    knowledge_product_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class GuardVersionDetailRead(BaseModel):
    version: GuardLibraryVersionRead
    configs: list[GuardConfigRead]


class GuardLibraryVersionCreate(BaseModel):
    base_version_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=500)


class GuardConfigCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    guards: list[str] = Field(min_length=1)
    mode: str = "both"
    settings: dict[str, Any] = Field(default_factory=dict)
    message: str = Field(min_length=1, max_length=500)
    expected_head: str = Field(min_length=40, max_length=40)


class GuardConfigUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    guards: list[str] | None = None
    mode: str | None = None
    settings: dict[str, Any] | None = None
    message: str = Field(min_length=1, max_length=500)
    expected_head: str = Field(min_length=40, max_length=40)


class GuardConfigDeleteRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    expected_head: str = Field(min_length=40, max_length=40)


class GuardMutationResultRead(BaseModel):
    version: GuardLibraryVersionRead
    config: GuardConfigRead | None = None
    deleted_config_id: uuid.UUID | None = None


class GuardConfigDiffRead(BaseModel):
    config_id: str | None = None
    slug: str | None = None
    change: str
    name: str
    diff: str


class GuardVersionDiffRead(BaseModel):
    from_version: GuardLibraryVersionRead
    to_version: GuardLibraryVersionRead
    changes: list[GuardConfigDiffRead]


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _session_factory(settings: Settings):
    from rag_db.services.database import get_session_factory

    return get_session_factory(settings)


def _store(settings: Settings) -> PromptGitStore:
    return PromptGitStore(settings.prompt_git_root_path() / "guard-repos")


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _not_found(message: str = "Guard library not found.") -> HTTPException:
    return _error(404, "GUARD_LIBRARY_NOT_FOUND", message)


def _version_not_found() -> HTTPException:
    return _error(404, "GUARD_VERSION_NOT_FOUND", "Guard library version not found.")


def _git_error(exc: PromptGitError) -> HTTPException:
    if isinstance(exc, PromptHeadMoved):
        return _error(
            409,
            "HEAD_MOVED",
            "This guard config version changed since you opened it. Refresh and try again.",
        )
    if isinstance(exc, PromptVersionExists):
        return _error(409, "VERSION_EXISTS", "That guard library version already exists.")
    return _error(500, "GUARD_GIT_ERROR", str(exc))


def _author(settings: Settings) -> tuple[str, str]:
    return settings.prompt_git_author_name, settings.prompt_git_author_email


def _clean_message(message: str) -> str:
    text = (message or "").strip()
    if not text:
        raise _error(422, "INVALID_MESSAGE", "A commit message is required.")
    return text[:500]


def _slug_base(name: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return (value[:48] or "config").strip("-")


def _unique_slug(name: str, used: set[str]) -> str:
    base = _slug_base(name)
    candidate = base
    suffix = 2
    while candidate in used:
        suffix += 1
        candidate = f"{base[:52]}-{suffix}"
    return candidate


def _fetch_knowledge_product(settings: Settings, knowledge_product_id: str) -> dict[str, Any]:
    try:
        return get_ingestion_client(settings).get_knowledge_product_sync(knowledge_product_id)
    except httpx.RequestError as exc:
        raise _error(
            503,
            "INGESTION_SERVICE_UNAVAILABLE",
            f"Cannot reach the ingestion service to resolve the Knowledge Product: {exc}",
        ) from exc
    except IngestionContractError as exc:
        raise _error(502, "INGESTION_SERVICE_ERROR", str(exc)[:500]) from exc
    except IngestionHTTPError as exc:
        if exc.status_code == 404:
            raise _error(
                404,
                "KNOWLEDGE_PRODUCT_NOT_FOUND",
                f"Knowledge Product '{knowledge_product_id}' was not found.",
            ) from exc
        raise _error(
            exc.status_code if 400 <= exc.status_code < 600 else 502,
            "INGESTION_SERVICE_ERROR",
            exc.text[:500],
        ) from exc


def _validate_config(
    settings: Settings,
    *,
    name: str,
    description: str | None,
    guards: list[str],
    mode: str,
    config_settings: dict[str, Any],
) -> tuple[str, str | None, tuple[str, ...], str, dict[str, Any]]:
    clean_name = name.strip()
    if not clean_name:
        raise _error(422, "INVALID_NAME", "Config name is required.")
    if mode not in ("input", "output", "both"):
        raise _error(422, "INVALID_MODE", "mode must be 'input', 'output', or 'both'.")
    normalized_guards = [LEGACY_GUARD_IDS.get(g, g) for g in guards]
    if not normalized_guards:
        raise _error(422, "INVALID_GUARDS", "Select at least one guard.")
    known = _guard_specs(settings)
    for guard in normalized_guards:
        if guard not in known:
            raise _error(422, "UNKNOWN_GUARD", f"Unknown guard: {guard}")
    normalized_settings = _normalize_settings(config_settings, normalized_guards, settings)
    return (
        clean_name,
        (description or "").strip() or None,
        tuple(normalized_guards),
        mode,
        normalized_settings,
    )


def _config_body(config: GuardConfigSnapshot) -> str:
    return json.dumps(
        {
            "guards": list(config.guards),
            "mode": config.mode,
            "settings": config.settings,
        },
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )


def _encode_config(config: GuardConfigSnapshot) -> PromptSnapshotTemplate:
    return PromptSnapshotTemplate(
        id=config.id,
        slug=config.slug,
        name=config.name,
        description=config.description,
        content=_config_body(config),
    )


def _decode_config(item: PromptSnapshotTemplate) -> GuardConfigSnapshot:
    try:
        data = json.loads(item.content)
    except ValueError as exc:
        raise PromptGitError(f"guard config snapshot is invalid: {item.slug}") from exc
    if not isinstance(data, dict):
        raise PromptGitError(f"guard config snapshot is invalid: {item.slug}")
    guards = data.get("guards")
    mode = data.get("mode")
    settings = data.get("settings")
    if not isinstance(guards, list) or not all(isinstance(g, str) for g in guards):
        raise PromptGitError(f"guard config guards are invalid: {item.slug}")
    if not isinstance(mode, str):
        raise PromptGitError(f"guard config mode is invalid: {item.slug}")
    if not isinstance(settings, dict):
        raise PromptGitError(f"guard config settings are invalid: {item.slug}")
    return GuardConfigSnapshot(
        id=item.id,
        slug=item.slug,
        name=item.name,
        description=item.description,
        guards=tuple(guards),
        mode=mode,
        settings=settings,
    )


def _configs_from_templates(templates: list[PromptSnapshotTemplate]) -> list[GuardConfigSnapshot]:
    return [_decode_config(item) for item in templates]


def _templates_from_configs(configs: list[GuardConfigSnapshot]) -> list[PromptSnapshotTemplate]:
    return [_encode_config(config) for config in configs]


def _configs_to_materialized(configs: list[GuardConfigSnapshot]) -> list[dict[str, Any]]:
    return [
        {
            "id": config.id,
            "slug": config.slug,
            "name": config.name,
            "description": config.description,
            "guards": list(config.guards),
            "mode": config.mode,
            "settings": config.settings,
        }
        for config in configs
    ]


def _version_read(row: GuardLibraryVersion) -> GuardLibraryVersionRead:
    return GuardLibraryVersionRead(
        id=row.id,
        library_id=row.library_id,
        version_no=row.version_no,
        commit_sha=row.commit_sha,
        tag=row.tag,
        message=row.message,
        author=row.author,
        config_count=row.config_count,
        change_summary=dict(row.change_summary or {}),
        is_active=bool(row.is_active),
        created_at=row.created_at,
    )


def _config_read(config: GuardConfigSnapshot, knowledge_product_id: str) -> GuardConfigRead:
    return GuardConfigRead(
        id=uuid.UUID(str(config.id)),
        name=config.name,
        slug=config.slug,
        description=config.description,
        guards=list(config.guards),
        settings=config.settings,
        mode=config.mode,
        is_active=True,
        knowledge_product_id=knowledge_product_id,
    )


def _library_read(repo: GuardLibraryRepository, library: GuardLibrary) -> GuardLibraryRead:
    versions = repo.list_versions(library.id)
    active = next((v for v in versions if v.is_active), None)
    head = versions[0] if versions else None
    return GuardLibraryRead(
        id=library.id,
        knowledge_product_id=library.knowledge_product_id,
        knowledge_product_name=library.knowledge_product_name,
        version_count=len(versions),
        active_version_id=active.id if active else None,
        active_version_no=active.version_no if active else None,
        active_config_count=active.config_count if active else 0,
        head_version_id=head.id if head else None,
        archived_at=library.archived_at,
        created_at=library.created_at,
        updated_at=library.updated_at,
    )


def _library_detail(
    repo: GuardLibraryRepository, library: GuardLibrary
) -> GuardLibraryDetailRead:
    versions = repo.list_versions(library.id)
    return GuardLibraryDetailRead(
        library=_library_read(repo, library),
        versions=[_version_read(version) for version in versions],
        head_version_id=versions[0].id if versions else None,
    )


def _library_or_404(repo: GuardLibraryRepository, library_id: uuid.UUID) -> GuardLibrary:
    library = repo.get_library(library_id)
    if not library or library.archived_at is not None:
        raise _not_found()
    return library


def _version_or_404(
    repo: GuardLibraryRepository, library: GuardLibrary, version_id: uuid.UUID
) -> GuardLibraryVersion:
    version = repo.get_version(version_id)
    if not version or version.library_id != library.id:
        raise _version_not_found()
    return version


def _reconcile(
    repo: GuardLibraryRepository,
    store: PromptGitStore,
    library: GuardLibrary,
) -> int:
    return repo.reconcile_versions(library.id, store.list_git_versions(library.id))


def _snapshot(
    store: PromptGitStore,
    library: GuardLibrary,
    commit_sha: str,
) -> list[GuardConfigSnapshot]:
    try:
        templates = store.read_snapshot(library.id, commit_sha)
    except PromptGitError as exc:
        raise _git_error(exc) from exc
    try:
        return _configs_from_templates(templates)
    except PromptGitError as exc:
        raise _git_error(exc) from exc


def _prepare_version_write(
    db,
    repo: GuardLibraryRepository,
    store: PromptGitStore,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    expected_head: str,
) -> tuple[GuardLibrary, GuardLibraryVersion, list[GuardConfigSnapshot]]:
    library = repo.get_library(library_id)
    if not library or library.archived_at is not None:
        raise _not_found()
    repo.lock_library(library_id)
    if _reconcile(repo, store, library):
        db.flush()
    version = repo.get_version(version_id)
    if not version or version.library_id != library.id:
        raise _version_not_found()
    if expected_head.strip().lower() != version.commit_sha.lower():
        raise _error(
            409,
            "HEAD_MOVED",
            "This guard config version changed since you opened it. Refresh and try again.",
        )
    return library, version, _snapshot(store, library, version.commit_sha)


def _materialize(
    db,
    library: GuardLibrary,
    configs: list[GuardConfigSnapshot],
) -> None:
    try:
        GuardrailsRepository(db).replace_for_library(
            library.knowledge_product_id,
            _configs_to_materialized(configs),
        )
    except ValueError as exc:
        raise _error(409, "GUARD_CONFIG_SCOPE_CONFLICT", str(exc)) from exc


def _commit_version_edit(
    db,
    repo: GuardLibraryRepository,
    store: PromptGitStore,
    *,
    library: GuardLibrary,
    version: GuardLibraryVersion,
    configs: list[GuardConfigSnapshot],
    message: str,
    change_summary: dict[str, Any],
    settings: Settings,
) -> GuardLibraryVersion:
    author_name, author_email = _author(settings)
    try:
        result = store.commit_version(
            library.id,
            _templates_from_configs(configs),
            message=message,
            version_no=version.version_no,
            author_name=author_name,
            author_email=author_email,
            change_summary=change_summary,
            expected_parent=version.commit_sha,
            create_version=False,
        )
    except PromptGitError as exc:
        raise _git_error(exc) from exc
    updated = repo.update_version(
        version.id,
        commit_sha=result.commit_sha,
        tag=result.tag,
        message=message,
        author=author_name,
        config_count=len(configs),
        change_summary=change_summary,
    )
    if not updated:
        raise _version_not_found()
    if version.is_active:
        _materialize(db, library, configs)
    db.commit()
    return updated


def _summary_added(names: list[str], total: int) -> dict[str, Any]:
    return {"added": names, "updated": [], "deleted": [], "total": total}


# ── Libraries ──────────────────────────────────────────────────────────────


@router.get("", response_model=list[GuardLibraryRead])
def list_guard_libraries(
    request: Request,
    knowledge_product_id: str | None = Query(None),
) -> list[GuardLibraryRead]:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        libraries = repo.list_libraries(knowledge_product_id=knowledge_product_id)
        reconciled = False
        reads = []
        for library in libraries:
            if _reconcile(repo, store, library):
                reconciled = True
            reads.append(_library_read(repo, library))
        if reconciled:
            db.commit()
        return reads


@router.get("/archived", response_model=list[GuardLibraryDetailRead])
def list_archived_guard_libraries(request: Request) -> list[GuardLibraryDetailRead]:
    settings = _settings(request)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        return [
            _library_detail(repo, library)
            for library in repo.list_libraries(archived=True)
        ]


@router.get(
    "/archived/{library_id}/versions/{version_id}",
    response_model=GuardVersionDetailRead,
)
def get_archived_guard_library_version(
    request: Request, library_id: uuid.UUID, version_id: uuid.UUID
) -> GuardVersionDetailRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library = repo.get_library(library_id)
        if not library or library.archived_at is None:
            raise _not_found()
        version = _version_or_404(repo, library, version_id)
        configs = _snapshot(store, library, version.commit_sha)
        return GuardVersionDetailRead(
            version=_version_read(version),
            configs=[_config_read(c, library.knowledge_product_id) for c in configs],
        )


@router.post("", response_model=GuardLibraryDetailRead, status_code=201)
def create_guard_library(request: Request, body: GuardLibraryCreate) -> GuardLibraryDetailRead:
    settings = _settings(request)
    store = _store(settings)
    product = _fetch_knowledge_product(settings, body.knowledge_product_id)

    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        if repo.get_library_by_knowledge_product(body.knowledge_product_id):
            raise _error(
                409,
                "GUARD_LIBRARY_EXISTS",
                f"Knowledge Product '{body.knowledge_product_id}' already has a guard library.",
            )

        configs: list[GuardConfigSnapshot] = []
        if body.import_config_ids:
            guard_repo = GuardrailsRepository(db)
            seen: set[uuid.UUID] = set()
            used_slugs: set[str] = set()
            for config_id in body.import_config_ids:
                if config_id in seen:
                    continue
                seen.add(config_id)
                row = guard_repo.get_config(config_id)
                if not row:
                    raise _error(
                        404,
                        "GUARD_CONFIG_NOT_FOUND",
                        f"Guard config {config_id} was not found.",
                    )
                if row.knowledge_product_id is not None:
                    raise _error(
                        409,
                        "GUARD_CONFIG_ALREADY_SCOPED",
                        f"Guard config '{row.name}' already belongs to a Knowledge Product.",
                    )
                guards = list(row.guards or [])
                settings_payload = upgrade_settings(row.settings or {}, guards)
                name, description, normalized_guards, mode, normalized = _validate_config(
                    settings,
                    name=row.name,
                    description=row.description,
                    guards=guards,
                    mode=row.mode or "both",
                    config_settings=settings_payload,
                )
                slug = _unique_slug(name, used_slugs)
                used_slugs.add(slug)
                configs.append(
                    GuardConfigSnapshot(
                        id=str(row.id),
                        slug=slug,
                        name=name,
                        description=description,
                        guards=normalized_guards,
                        mode=mode,
                        settings=normalized,
                    )
                )

        library_id = uuid.uuid4()
        library = repo.create_library(
            id=library_id,
            knowledge_product_id=body.knowledge_product_id,
            knowledge_product_name=(product.get("name") or None),
        )
        message = "Initialize guard library"
        author_name, author_email = _author(settings)
        try:
            store.init_repo(library.id)
            result = store.commit(
                library.id,
                _templates_from_configs(configs),
                message=message,
                version_no=1,
                author_name=author_name,
                author_email=author_email,
                change_summary=_summary_added([c.name for c in configs], len(configs)),
                expected_parent=None,
            )
            store.ensure_version_branch(library.id, 1, result.commit_sha)
        except PromptGitError as exc:
            raise _git_error(exc) from exc

        repo.create_version(
            library_id=library.id,
            version_no=1,
            commit_sha=result.commit_sha,
            tag=result.tag,
            message=message,
            author=author_name,
            config_count=len(configs),
            change_summary=_summary_added([c.name for c in configs], len(configs)),
            is_active=True,
        )
        _materialize(db, library, configs)
        db.commit()
        return _library_detail(repo, library)


@router.delete("/{library_id}", status_code=204)
def delete_archived_guard_library(request: Request, library_id: uuid.UUID) -> None:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library = repo.get_library(library_id)
        if not library:
            raise _not_found()
        if library.archived_at is None:
            raise _error(
                409,
                "GUARD_LIBRARY_NOT_ARCHIVED",
                "Only archived guard libraries can be permanently deleted.",
            )
        db.query(GuardrailsConfig).filter(
            GuardrailsConfig.knowledge_product_id == library.knowledge_product_id
        ).delete(synchronize_session=False)
        db.delete(library)
        db.commit()
    store.delete_repo(library_id)


@router.get("/{library_id}", response_model=GuardLibraryDetailRead)
def get_guard_library(request: Request, library_id: uuid.UUID) -> GuardLibraryDetailRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        if _reconcile(repo, store, library):
            db.commit()
        return _library_detail(repo, library)


@router.post(
    "/{library_id}/versions",
    response_model=GuardLibraryVersionRead,
    status_code=201,
)
def create_guard_library_version(
    request: Request,
    library_id: uuid.UUID,
    body: GuardLibraryVersionCreate,
) -> GuardLibraryVersionRead:
    settings = _settings(request)
    store = _store(settings)
    message = _clean_message(body.message)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        repo.lock_library(library_id)
        if _reconcile(repo, store, library):
            db.flush()
        versions = repo.list_versions(library_id)
        if body.base_version_id is not None:
            base = _version_or_404(repo, library, body.base_version_id)
        else:
            base = next((item for item in versions if item.is_active), None) or (
                versions[0] if versions else None
            )
        if base is None:
            raise _version_not_found()
        configs = _snapshot(store, library, base.commit_sha)
        next_no = repo.next_version_no(library_id)
        author_name, author_email = _author(settings)
        try:
            result = store.commit_version(
                library.id,
                _templates_from_configs(configs),
                message=message,
                version_no=next_no,
                author_name=author_name,
                author_email=author_email,
                change_summary=_summary_added([c.name for c in configs], len(configs)),
                expected_parent=base.commit_sha,
                create_version=True,
            )
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        version = repo.create_version(
            library_id=library.id,
            version_no=next_no,
            commit_sha=result.commit_sha,
            tag=result.tag,
            message=message,
            author=author_name,
            config_count=len(configs),
            change_summary=_summary_added([c.name for c in configs], len(configs)),
            is_active=False,
        )
        db.commit()
        return _version_read(version)


@router.get(
    "/{library_id}/versions/{version_id}",
    response_model=GuardVersionDetailRead,
)
def get_guard_library_version(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
) -> GuardVersionDetailRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        version = _version_or_404(repo, library, version_id)
        configs = _snapshot(store, library, version.commit_sha)
        return GuardVersionDetailRead(
            version=_version_read(version),
            configs=[_config_read(c, library.knowledge_product_id) for c in configs],
        )


@router.post(
    "/{library_id}/versions/{version_id}/activate",
    response_model=GuardLibraryVersionRead,
)
def activate_guard_library_version(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
) -> GuardLibraryVersionRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        repo.lock_library(library_id)
        if _reconcile(repo, store, library):
            db.flush()
        version = _version_or_404(repo, library, version_id)
        configs = _snapshot(store, library, version.commit_sha)
        _materialize(db, library, configs)
        activated = repo.activate_version(version.id)
        if not activated:
            raise _version_not_found()
        db.commit()
        return _version_read(activated)


@router.get(
    "/{library_id}/versions/{version_id}/diff",
    response_model=GuardVersionDiffRead,
)
def diff_guard_library_versions(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    against: uuid.UUID = Query(...),
) -> GuardVersionDiffRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        before_version = _version_or_404(repo, library, against)
        after_version = _version_or_404(repo, library, version_id)
        before = _configs_from_templates(
            store.read_snapshot(library.id, before_version.commit_sha)
        )
        after = _configs_from_templates(
            store.read_snapshot(library.id, after_version.commit_sha)
        )
        changes: list[PromptSnapshotDiff] = diff_snapshots(
            _templates_from_configs(before),
            _templates_from_configs(after),
        )
        return GuardVersionDiffRead(
            from_version=_version_read(before_version),
            to_version=_version_read(after_version),
            changes=[
                GuardConfigDiffRead(
                    config_id=item.template_id,
                    slug=item.slug,
                    change=item.change,
                    name=item.name,
                    diff=item.diff,
                )
                for item in changes
            ],
        )


# ── Configs inside a version ────────────────────────────────────────────────


@router.post(
    "/{library_id}/versions/{version_id}/configs",
    response_model=GuardMutationResultRead,
    status_code=201,
)
def create_guard_library_config(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    body: GuardConfigCreateRequest,
) -> GuardMutationResultRead:
    settings = _settings(request)
    store = _store(settings)
    message = _clean_message(body.message)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library, version, configs = _prepare_version_write(
            db, repo, store, library_id, version_id, body.expected_head
        )
        name, description, guards, mode, normalized = _validate_config(
            settings,
            name=body.name,
            description=body.description,
            guards=body.guards,
            mode=body.mode,
            config_settings=body.settings,
        )
        if any(item.name == name for item in configs):
            raise _error(
                409,
                "GUARD_CONFIG_NAME_TAKEN",
                f"A guard config named '{name}' already exists in this library.",
            )
        slug = _unique_slug(name, {item.slug for item in configs})
        config = GuardConfigSnapshot(
            id=str(uuid.uuid4()),
            slug=slug,
            name=name,
            description=description,
            guards=guards,
            mode=mode,
            settings=normalized,
        )
        updated = [*configs, config]
        version = _commit_version_edit(
            db,
            repo,
            store,
            library=library,
            version=version,
            configs=updated,
            message=message,
            change_summary=_summary_added([name], len(updated)),
            settings=settings,
        )
        return GuardMutationResultRead(
            version=_version_read(version),
            config=_config_read(config, library.knowledge_product_id),
        )


@router.put(
    "/{library_id}/versions/{version_id}/configs/{config_id}",
    response_model=GuardMutationResultRead,
)
def update_guard_library_config(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    config_id: uuid.UUID,
    body: GuardConfigUpdateRequest,
) -> GuardMutationResultRead:
    settings = _settings(request)
    store = _store(settings)
    message = _clean_message(body.message)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library, version, configs = _prepare_version_write(
            db, repo, store, library_id, version_id, body.expected_head
        )
        previous = next((item for item in configs if item.id == str(config_id)), None)
        if previous is None:
            raise _error(404, "GUARD_CONFIG_NOT_FOUND", "Guard config not found in this version.")
        sent = body.model_dump(exclude_unset=True)
        name = (
            body.name
            if "name" in sent and body.name is not None
            else previous.name
        )
        description = previous.description
        if "description" in sent:
            description = (body.description or "").strip() or None
        guards = (
            list(body.guards)
            if "guards" in sent and body.guards is not None
            else list(previous.guards)
        )
        mode = body.mode if "mode" in sent and body.mode is not None else previous.mode
        raw_settings = (
            body.settings
            if "settings" in sent and body.settings is not None
            else previous.settings
        )
        name, description, normalized_guards, mode, normalized = _validate_config(
            settings,
            name=name,
            description=description,
            guards=guards,
            mode=mode,
            config_settings=raw_settings,
        )
        if any(item.id != previous.id and item.name == name for item in configs):
            raise _error(
                409,
                "GUARD_CONFIG_NAME_TAKEN",
                f"A guard config named '{name}' already exists in this library.",
            )
        updated_config = GuardConfigSnapshot(
            id=previous.id,
            slug=previous.slug,
            name=name,
            description=description,
            guards=normalized_guards,
            mode=mode,
            settings=normalized,
        )
        if updated_config == previous:
            raise _error(422, "NO_CHANGES", "Nothing changed in this config.")
        updated = [updated_config if item.id == previous.id else item for item in configs]
        version = _commit_version_edit(
            db,
            repo,
            store,
            library=library,
            version=version,
            configs=updated,
            message=message,
            change_summary={
                "added": [],
                "updated": [name],
                "deleted": [],
                "total": len(updated),
            },
            settings=settings,
        )
        return GuardMutationResultRead(
            version=_version_read(version),
            config=_config_read(updated_config, library.knowledge_product_id),
        )


@router.delete(
    "/{library_id}/versions/{version_id}/configs/{config_id}",
    response_model=GuardMutationResultRead,
)
def delete_guard_library_config(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    config_id: uuid.UUID,
    body: GuardConfigDeleteRequest,
) -> GuardMutationResultRead:
    settings = _settings(request)
    store = _store(settings)
    message = _clean_message(body.message)
    with _session_factory(settings)() as db:
        repo = GuardLibraryRepository(db)
        library, version, configs = _prepare_version_write(
            db, repo, store, library_id, version_id, body.expected_head
        )
        previous = next((item for item in configs if item.id == str(config_id)), None)
        if previous is None:
            raise _error(404, "GUARD_CONFIG_NOT_FOUND", "Guard config not found in this version.")
        updated = [item for item in configs if item.id != previous.id]
        version = _commit_version_edit(
            db,
            repo,
            store,
            library=library,
            version=version,
            configs=updated,
            message=message,
            change_summary={
                "added": [],
                "updated": [],
                "deleted": [previous.name],
                "total": len(updated),
            },
            settings=settings,
        )
        return GuardMutationResultRead(
            version=_version_read(version),
            deleted_config_id=uuid.UUID(str(previous.id)),
        )
