"""Git-backed prompt libraries, one per Knowledge Product.

Each version is an editable snapshot backed by its own Git branch and tag. Adding,
editing, or deleting a template commits to that version; the active pointer is
separate and materializes `prompt_templates`, which is the only table the chat
path reads. A pipeline picker for a Knowledge Product therefore sees only the
templates of that product's active version.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from rag_db.models.prompt import PromptLibrary, PromptLibraryVersion, PromptTemplate
from rag_db.repositories.prompt_library_repository import PromptLibraryRepository
from rag_db.repositories.prompt_repository import PromptRepository
from rag_shared.config import Settings
from rag_shared.ingestion_client import (
    IngestionContractError,
    IngestionHTTPError,
    get_ingestion_client,
)
from rag_shared.prompt_git import (
    PromptGitError,
    PromptHeadMoved,
    PromptSnapshotTemplate,
    PromptSnapshotDiff,
    PromptVersionExists,
    PromptGitStore,
    diff_snapshots,
)

router = APIRouter(prefix="/api/prompt-libraries", tags=["prompt-libraries"])


# ── Request / response models ──────────────────────────────────────────────


class PromptLibraryCreate(BaseModel):
    knowledge_product_id: str = Field(min_length=1, max_length=255)
    import_template_ids: list[uuid.UUID] = Field(default_factory=list)


class PromptLibraryRead(BaseModel):
    id: uuid.UUID
    knowledge_product_id: str
    knowledge_product_name: str | None = None
    version_count: int
    active_version_id: uuid.UUID | None = None
    active_version_no: int | None = None
    active_template_count: int
    head_version_id: uuid.UUID | None = None
    archived_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PromptLibraryVersionRead(BaseModel):
    id: uuid.UUID
    library_id: uuid.UUID
    version_no: int
    commit_sha: str
    tag: str
    message: str
    author: str
    template_count: int
    change_summary: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime | None = None


class PromptLibraryDetailRead(BaseModel):
    library: PromptLibraryRead
    versions: list[PromptLibraryVersionRead]
    head_version_id: uuid.UUID | None = None


class PromptTemplateRead(BaseModel):
    id: uuid.UUID
    name: str
    slug: str | None = None
    description: str | None = None
    content: str
    knowledge_product_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PromptVersionDetailRead(BaseModel):
    version: PromptLibraryVersionRead
    templates: list[PromptTemplateRead]


class PromptLibraryVersionCreate(BaseModel):
    base_version_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=500)


class PromptTemplateCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    content: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=500)
    expected_head: str = Field(min_length=40, max_length=40)


class PromptTemplateUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    content: str | None = Field(default=None, min_length=1)
    message: str = Field(min_length=1, max_length=500)
    expected_head: str = Field(min_length=40, max_length=40)


class PromptTemplateDeleteRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    expected_head: str = Field(min_length=40, max_length=40)


class PromptMutationResultRead(BaseModel):
    version: PromptLibraryVersionRead
    template: PromptTemplateRead | None = None
    deleted_template_id: uuid.UUID | None = None


class PromptTemplateDiffRead(BaseModel):
    template_id: str | None = None
    slug: str | None = None
    change: str
    name: str
    diff: str


class PromptVersionDiffRead(BaseModel):
    from_version: PromptLibraryVersionRead
    to_version: PromptLibraryVersionRead
    changes: list[PromptTemplateDiffRead]


# ── Helpers ────────────────────────────────────────────────────────────────


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _session_factory(settings: Settings):
    from rag_db.services.database import get_session_factory

    return get_session_factory(settings)


def _store(settings: Settings) -> PromptGitStore:
    return PromptGitStore(settings.prompt_git_root_path())


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
    )


def _not_found(message: str = "Prompt library not found.") -> HTTPException:
    return _error(404, "PROMPT_LIBRARY_NOT_FOUND", message)


def _version_not_found() -> HTTPException:
    return _error(404, "PROMPT_VERSION_NOT_FOUND", "Prompt library version not found.")


def _git_error(exc: PromptGitError) -> HTTPException:
    if isinstance(exc, PromptHeadMoved):
        return _error(
            409,
            "HEAD_MOVED",
            "This prompt version changed since you opened it. Refresh and try again.",
        )
    if isinstance(exc, PromptVersionExists):
        return _error(409, "VERSION_EXISTS", "That prompt library version already exists.")
    return _error(500, "PROMPT_GIT_ERROR", str(exc))


def _author(settings: Settings) -> tuple[str, str]:
    return settings.prompt_git_author_name, settings.prompt_git_author_email


def _clean_message(message: str) -> str:
    text = (message or "").strip()
    if not text:
        raise _error(422, "INVALID_MESSAGE", "A commit message is required.")
    return text[:500]


def _check_content(settings: Settings, content: str) -> None:
    if not content.strip():
        raise _error(422, "INVALID_CONTENT", "Prompt content is required.")
    if len(content.encode("utf-8")) > settings.prompt_template_max_bytes:
        raise _error(
            422,
            "PROMPT_TEMPLATE_TOO_LARGE",
            f"Prompt content exceeds {settings.prompt_template_max_bytes} bytes.",
        )


def _slug_base(name: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return (value[:48] or "template").strip("-")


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


def _version_read(row: PromptLibraryVersion) -> PromptLibraryVersionRead:
    return PromptLibraryVersionRead(
        id=row.id,
        library_id=row.library_id,
        version_no=row.version_no,
        commit_sha=row.commit_sha,
        tag=row.tag,
        message=row.message,
        author=row.author,
        template_count=row.template_count,
        change_summary=dict(row.change_summary or {}),
        is_active=bool(row.is_active),
        created_at=row.created_at,
    )


def _template_read_from_row(row) -> PromptTemplateRead:
    return PromptTemplateRead(
        id=row.id,
        name=row.name,
        slug=row.slug,
        description=row.description,
        content=row.content,
        knowledge_product_id=row.knowledge_product_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _template_read_from_snapshot(
    item: PromptSnapshotTemplate, knowledge_product_id: str
) -> PromptTemplateRead:
    return PromptTemplateRead(
        id=uuid.UUID(str(item.id)),
        name=item.name,
        slug=item.slug,
        description=item.description,
        content=item.content,
        knowledge_product_id=knowledge_product_id,
    )


def _library_read(
    repo: PromptLibraryRepository, library: PromptLibrary
) -> PromptLibraryRead:
    versions = repo.list_versions(library.id)
    active = next((v for v in versions if v.is_active), None)
    head = versions[0] if versions else None
    return PromptLibraryRead(
        id=library.id,
        knowledge_product_id=library.knowledge_product_id,
        knowledge_product_name=library.knowledge_product_name,
        version_count=len(versions),
        active_version_id=active.id if active else None,
        active_version_no=active.version_no if active else None,
        active_template_count=active.template_count if active else 0,
        head_version_id=head.id if head else None,
        archived_at=library.archived_at,
        created_at=library.created_at,
        updated_at=library.updated_at,
    )


def _library_detail(
    repo: PromptLibraryRepository, library: PromptLibrary
) -> PromptLibraryDetailRead:
    versions = repo.list_versions(library.id)
    return PromptLibraryDetailRead(
        library=_library_read(repo, library),
        versions=[_version_read(version) for version in versions],
        head_version_id=versions[0].id if versions else None,
    )


def _library_or_404(repo: PromptLibraryRepository, library_id: uuid.UUID) -> PromptLibrary:
    library = repo.get_library(library_id)
    if not library or library.archived_at is not None:
        raise _not_found()
    return library


def _version_or_404(
    repo: PromptLibraryRepository, library: PromptLibrary, version_id: uuid.UUID
) -> PromptLibraryVersion:
    version = repo.get_version(version_id)
    if not version or version.library_id != library.id:
        raise _version_not_found()
    return version


def _reconcile(
    repo: PromptLibraryRepository,
    store: PromptGitStore,
    library: PromptLibrary,
) -> int:
    return repo.reconcile_versions(library.id, store.list_git_versions(library.id))


def _prepare_version_write(
    db,
    repo: PromptLibraryRepository,
    store: PromptGitStore,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    expected_head: str,
) -> tuple[PromptLibrary, PromptLibraryVersion, list[PromptSnapshotTemplate]]:
    library = repo.get_library(library_id)
    if not library or library.archived_at is not None:
        raise _not_found()
    repo.lock_library(library_id)
    # A previous commit may have reached Git before its DB row was lost.
    if _reconcile(repo, store, library):
        db.flush()
    version = repo.get_version(version_id)
    if not version or version.library_id != library.id:
        raise _version_not_found()
    if expected_head.strip().lower() != version.commit_sha.lower():
        raise _error(
            409,
            "HEAD_MOVED",
            "This prompt version changed since you opened it. Refresh and try again.",
        )
    try:
        snapshot = store.read_snapshot(library.id, version.commit_sha)
    except PromptGitError as exc:
        raise _git_error(exc) from exc
    return library, version, snapshot


def _commit_version_edit(
    db,
    repo: PromptLibraryRepository,
    store: PromptGitStore,
    *,
    library: PromptLibrary,
    version: PromptLibraryVersion,
    templates: list[PromptSnapshotTemplate],
    message: str,
    change_summary: dict[str, Any],
    settings: Settings,
) -> PromptLibraryVersion:
    author_name, author_email = _author(settings)
    result = store.commit_version(
        library.id,
        templates,
        message=message,
        version_no=version.version_no,
        author_name=author_name,
        author_email=author_email,
        change_summary=change_summary,
        expected_parent=version.commit_sha,
        create_version=False,
    )
    updated = repo.update_version(
        version.id,
        commit_sha=result.commit_sha,
        tag=result.tag,
        message=message,
        author=author_name,
        template_count=len(templates),
        change_summary=change_summary,
    )
    if not updated:
        raise _version_not_found()
    # If this is the active version, the pipeline cache follows every edit immediately.
    if version.is_active:
        try:
            PromptRepository(db).replace_for_library(
                library.knowledge_product_id, templates
            )
        except ValueError as exc:
            raise _error(409, "PROMPT_TEMPLATE_SCOPE_CONFLICT", str(exc)) from exc
    db.commit()
    return updated


def _all_snapshot_names(templates: list[PromptSnapshotTemplate]) -> list[str]:
    return [template.name for template in templates]


# ── Libraries ──────────────────────────────────────────────────────────────


@router.get("", response_model=list[PromptLibraryRead])
def list_prompt_libraries(
    request: Request,
    knowledge_product_id: str | None = Query(None),
) -> list[PromptLibraryRead]:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        libraries = repo.list_libraries(knowledge_product_id=knowledge_product_id)
        reconciled = False
        reads = []
        for library in libraries:
            try:
                if _reconcile(repo, store, library):
                    reconciled = True
            except PromptGitError as exc:
                # Keep the indexed metadata visible if the repo directory is temporarily
                # unavailable; the version endpoints report the Git error explicitly.
                raise _git_error(exc) from exc
            reads.append(_library_read(repo, library))
        if reconciled:
            db.commit()
        return reads


@router.get("/archived", response_model=list[PromptLibraryDetailRead])
def list_archived_prompt_libraries(request: Request) -> list[PromptLibraryDetailRead]:
    settings = _settings(request)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        return [
            _library_detail(repo, library)
            for library in repo.list_libraries(archived=True)
        ]


@router.get(
    "/archived/{library_id}/versions/{version_id}",
    response_model=PromptVersionDetailRead,
)
def get_archived_prompt_library_version(
    request: Request, library_id: uuid.UUID, version_id: uuid.UUID
) -> PromptVersionDetailRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library = repo.get_library(library_id)
        if not library or library.archived_at is None:
            raise _not_found()
        version = _version_or_404(repo, library, version_id)
        try:
            snapshot = store.read_snapshot(library.id, version.commit_sha)
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        return PromptVersionDetailRead(
            version=_version_read(version),
            templates=[
                _template_read_from_snapshot(item, library.knowledge_product_id)
                for item in snapshot
            ],
        )


@router.post("", response_model=PromptLibraryDetailRead, status_code=201)
def create_prompt_library(request: Request, body: PromptLibraryCreate) -> PromptLibraryDetailRead:
    settings = _settings(request)
    store = _store(settings)
    product = _fetch_knowledge_product(settings, body.knowledge_product_id)

    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        if repo.get_library_by_knowledge_product(body.knowledge_product_id):
            raise _error(
                409,
                "PROMPT_LIBRARY_EXISTS",
                f"Knowledge Product '{body.knowledge_product_id}' already has a prompt library.",
            )

        templates: list[PromptSnapshotTemplate] = []
        if body.import_template_ids:
            prompt_repo = PromptRepository(db)
            seen: set[uuid.UUID] = set()
            used_slugs: set[str] = set()
            for template_id in body.import_template_ids:
                if template_id in seen:
                    continue
                seen.add(template_id)
                row = prompt_repo.get(template_id)
                if not row:
                    raise _error(
                        404,
                        "PROMPT_TEMPLATE_NOT_FOUND",
                        f"Prompt template {template_id} was not found.",
                    )
                if row.knowledge_product_id is not None:
                    raise _error(
                        409,
                        "PROMPT_TEMPLATE_ALREADY_SCOPED",
                        f"Prompt template '{row.name}' already belongs to a Knowledge Product.",
                    )
                slug = _unique_slug(row.name, used_slugs)
                used_slugs.add(slug)
                templates.append(
                    PromptSnapshotTemplate(
                        id=str(row.id),
                        slug=slug,
                        name=row.name,
                        description=row.description,
                        content=row.content,
                    )
                )

        library_id = uuid.uuid4()
        library = repo.create_library(
            id=library_id,
            knowledge_product_id=body.knowledge_product_id,
            knowledge_product_name=(product.get("name") or None),
        )
        message = "Initialize prompt library"
        author_name, author_email = _author(settings)
        try:
            store.init_repo(library.id)
            result = store.commit(
                library.id,
                templates,
                message=message,
                version_no=1,
                author_name=author_name,
                author_email=author_email,
                change_summary={
                    "added": _all_snapshot_names(templates),
                    "updated": [],
                    "deleted": [],
                    "total": len(templates),
                },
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
            template_count=len(templates),
            change_summary={
                "added": _all_snapshot_names(templates),
                "updated": [],
                "deleted": [],
                "total": len(templates),
            },
            is_active=True,
        )
        try:
            PromptRepository(db).replace_for_library(body.knowledge_product_id, templates)
        except ValueError as exc:
            raise _error(409, "PROMPT_TEMPLATE_SCOPE_CONFLICT", str(exc)) from exc
        db.commit()
        return _library_detail(repo, library)


@router.delete("/{library_id}", status_code=204)
def delete_archived_prompt_library(request: Request, library_id: uuid.UUID) -> None:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library = repo.get_library(library_id)
        if not library:
            raise _not_found()
        if library.archived_at is None:
            raise _error(
                409,
                "PROMPT_LIBRARY_NOT_ARCHIVED",
                "Only archived prompt libraries can be permanently deleted.",
            )
        db.query(PromptTemplate).filter(
            PromptTemplate.knowledge_product_id == library.knowledge_product_id
        ).delete(synchronize_session=False)
        db.delete(library)
        db.commit()
    store.delete_repo(library_id)


@router.get("/{library_id}", response_model=PromptLibraryDetailRead)
def get_prompt_library(
    request: Request, library_id: uuid.UUID
) -> PromptLibraryDetailRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        try:
            if _reconcile(repo, store, library):
                db.commit()
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        return _library_detail(repo, library)


# ── Versions ───────────────────────────────────────────────────────────────


@router.post(
    "/{library_id}/versions",
    response_model=PromptLibraryVersionRead,
    status_code=201,
)
def create_prompt_library_version(
    request: Request,
    library_id: uuid.UUID,
    body: PromptLibraryVersionCreate,
) -> PromptLibraryVersionRead:
    settings = _settings(request)
    store = _store(settings)
    message = _clean_message(body.message)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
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
        try:
            snapshot = store.read_snapshot(library.id, base.commit_sha)
        except PromptGitError as exc:
            raise _git_error(exc) from exc

        next_no = repo.next_version_no(library_id)
        author_name, author_email = _author(settings)
        summary = {
            "copied_from": base.version_no,
            "added": [],
            "updated": [],
            "deleted": [],
            "total": len(snapshot),
        }
        try:
            result = store.commit_version(
                library.id,
                snapshot,
                message=message,
                version_no=next_no,
                author_name=author_name,
                author_email=author_email,
                change_summary=summary,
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
            template_count=len(snapshot),
            change_summary=summary,
            is_active=False,
        )
        db.commit()
        return _version_read(version)


@router.get(
    "/{library_id}/versions/{version_id}",
    response_model=PromptVersionDetailRead,
)
def get_prompt_library_version(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
) -> PromptVersionDetailRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        version = _version_or_404(repo, library, version_id)
        try:
            snapshot = store.read_snapshot(library.id, version.commit_sha)
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        return PromptVersionDetailRead(
            version=_version_read(version),
            templates=[
                _template_read_from_snapshot(item, library.knowledge_product_id)
                for item in snapshot
            ],
        )


@router.post(
    "/{library_id}/versions/{version_id}/activate",
    response_model=PromptLibraryVersionRead,
)
def activate_prompt_library_version(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
) -> PromptLibraryVersionRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        repo.lock_library(library_id)
        if _reconcile(repo, store, library):
            db.flush()
        version = _version_or_404(repo, library, version_id)
        try:
            snapshot = store.read_snapshot(library.id, version.commit_sha)
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        try:
            PromptRepository(db).replace_for_library(
                library.knowledge_product_id, snapshot
            )
        except ValueError as exc:
            raise _error(409, "PROMPT_TEMPLATE_SCOPE_CONFLICT", str(exc)) from exc
        activated = repo.activate_version(version.id)
        if not activated:
            raise _version_not_found()
        db.commit()
        return _version_read(activated)


@router.get(
    "/{library_id}/versions/{version_id}/diff",
    response_model=PromptVersionDiffRead,
)
def diff_prompt_library_versions(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    against: uuid.UUID = Query(...),
) -> PromptVersionDiffRead:
    settings = _settings(request)
    store = _store(settings)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library = _library_or_404(repo, library_id)
        before_version = _version_or_404(repo, library, against)
        after_version = _version_or_404(repo, library, version_id)
        try:
            before = store.read_snapshot(library.id, before_version.commit_sha)
            after = store.read_snapshot(library.id, after_version.commit_sha)
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        changes: list[PromptSnapshotDiff] = diff_snapshots(before, after)
        return PromptVersionDiffRead(
            from_version=_version_read(before_version),
            to_version=_version_read(after_version),
            changes=[
                PromptTemplateDiffRead(
                    template_id=item.template_id,
                    slug=item.slug,
                    change=item.change,
                    name=item.name,
                    diff=item.diff,
                )
                for item in changes
            ],
        )


# ── Templates ──────────────────────────────────────────────────────────────


@router.post(
    "/{library_id}/versions/{version_id}/templates",
    response_model=PromptMutationResultRead,
    status_code=201,
)
def create_prompt_library_template(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    body: PromptTemplateCreateRequest,
) -> PromptMutationResultRead:
    settings = _settings(request)
    store = _store(settings)
    name = body.name.strip()
    message = _clean_message(body.message)
    _check_content(settings, body.content)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library, version, snapshot = _prepare_version_write(
            db, repo, store, library_id, version_id, body.expected_head
        )
        if any(item.name == name for item in snapshot):
            raise _error(
                409,
                "PROMPT_TEMPLATE_NAME_TAKEN",
                f"A prompt template named '{name}' already exists in this library.",
            )
        slug = _unique_slug(name, {item.slug for item in snapshot})
        template = PromptSnapshotTemplate(
            id=str(uuid.uuid4()),
            slug=slug,
            name=name,
            description=(body.description or "").strip() or None,
            content=body.content,
        )
        updated = [*snapshot, template]
        summary = {"added": [name], "updated": [], "deleted": [], "total": len(updated)}
        try:
            version = _commit_version_edit(
                db,
                repo,
                store,
                library=library,
                version=version,
                templates=updated,
                message=message,
                change_summary=summary,
                settings=settings,
            )
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        return PromptMutationResultRead(
            version=_version_read(version),
            template=_template_read_from_snapshot(template, library.knowledge_product_id),
        )


@router.put(
    "/{library_id}/versions/{version_id}/templates/{template_id}",
    response_model=PromptMutationResultRead,
)
def update_prompt_library_template(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    template_id: uuid.UUID,
    body: PromptTemplateUpdateRequest,
) -> PromptMutationResultRead:
    settings = _settings(request)
    store = _store(settings)
    message = _clean_message(body.message)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library, version, snapshot = _prepare_version_write(
            db, repo, store, library_id, version_id, body.expected_head
        )
        previous = next((item for item in snapshot if item.id == str(template_id)), None)
        if previous is None:
            raise _error(
                404, "PROMPT_TEMPLATE_NOT_FOUND", "Prompt template not found in this version."
            )

        sent = body.model_dump(exclude_unset=True)
        new_name = (body.name if "name" in sent and body.name is not None else previous.name).strip()
        if not new_name:
            raise _error(422, "INVALID_NAME", "Template name is required.")
        new_description = previous.description
        if "description" in sent:
            new_description = (body.description or "").strip() or None
        new_content = body.content if "content" in sent and body.content is not None else previous.content
        _check_content(settings, new_content)
        if any(item.id != previous.id and item.name == new_name for item in snapshot):
            raise _error(
                409,
                "PROMPT_TEMPLATE_NAME_TAKEN",
                f"A prompt template named '{new_name}' already exists in this library.",
            )
        updated_template = PromptSnapshotTemplate(
            id=previous.id,
            slug=previous.slug,
            name=new_name,
            description=new_description,
            content=new_content,
        )
        if updated_template == previous:
            raise _error(422, "NO_CHANGES", "Nothing changed in this template.")

        updated = [updated_template if item.id == previous.id else item for item in snapshot]
        summary = {
            "added": [],
            "updated": [new_name],
            "deleted": [],
            "total": len(updated),
        }
        try:
            version = _commit_version_edit(
                db,
                repo,
                store,
                library=library,
                version=version,
                templates=updated,
                message=message,
                change_summary=summary,
                settings=settings,
            )
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        return PromptMutationResultRead(
            version=_version_read(version),
            template=_template_read_from_snapshot(updated_template, library.knowledge_product_id),
        )


@router.delete(
    "/{library_id}/versions/{version_id}/templates/{template_id}",
    response_model=PromptMutationResultRead,
)
def delete_prompt_library_template(
    request: Request,
    library_id: uuid.UUID,
    version_id: uuid.UUID,
    template_id: uuid.UUID,
    body: PromptTemplateDeleteRequest,
) -> PromptMutationResultRead:
    settings = _settings(request)
    store = _store(settings)
    message = _clean_message(body.message)
    with _session_factory(settings)() as db:
        repo = PromptLibraryRepository(db)
        library, version, snapshot = _prepare_version_write(
            db, repo, store, library_id, version_id, body.expected_head
        )
        previous = next((item for item in snapshot if item.id == str(template_id)), None)
        if previous is None:
            raise _error(
                404, "PROMPT_TEMPLATE_NOT_FOUND", "Prompt template not found in this version."
            )
        updated = [item for item in snapshot if item.id != previous.id]
        summary = {
            "added": [],
            "updated": [],
            "deleted": [previous.name],
            "total": len(updated),
        }
        try:
            version = _commit_version_edit(
                db,
                repo,
                store,
                library=library,
                version=version,
                templates=updated,
                message=message,
                change_summary=summary,
                settings=settings,
            )
        except PromptGitError as exc:
            raise _git_error(exc) from exc
        return PromptMutationResultRead(
            version=_version_read(version),
            deleted_template_id=uuid.UUID(str(previous.id)),
        )
