"""Git storage for prompt libraries.

Each Knowledge Product owns one bare repository. A commit is one whole-library
snapshot: ``manifest.json`` names the templates and ``prompts/<slug>.md`` holds
each system message. Versions are annotated ``v<N>`` tags on a linear ``main``
history; ``prompt_libraries`` in Postgres indexes them and ``prompt_templates``
is the materialized active snapshot the chat path reads.

Dulwich is used directly so the API needs neither a ``git`` executable nor a
native Git library. Objects are written into a bare repository without a
working tree or index.
"""

from __future__ import annotations

import difflib
import json
import re
import shutil
import stat
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Any

from dulwich.objects import Blob, Commit, Tag, Tree
from dulwich.repo import Repo

_MAIN_REF = b"refs/heads/main"
_VERSION_BRANCH_PREFIX = b"refs/heads/version-v"
_TAGS_PREFIX = b"refs/tags/"
_MANIFEST_PATH = "manifest.json"
_PROMPTS_DIR = "prompts"
_META_PREFIX = "Prompt-Meta: "
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_VERSION_TAG_RE = re.compile(r"^v([1-9][0-9]*)$")
_SCHEMA = 1


class PromptGitError(RuntimeError):
    """A Git repository operation failed or the repository is not readable."""


class PromptHeadMoved(PromptGitError):
    """The caller's expected head is no longer the repository head."""


class PromptVersionExists(PromptGitError):
    """The version tag already exists."""


@dataclass(frozen=True)
class PromptSnapshotTemplate:
    id: str
    slug: str
    name: str
    description: str | None
    content: str


@dataclass(frozen=True)
class CommitResult:
    commit_sha: str
    tree_sha: str
    tag: str


@dataclass(frozen=True)
class GitVersionInfo:
    version_no: int
    commit_sha: str
    tag: str
    message: str
    author: str
    template_count: int
    change_summary: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class PromptSnapshotDiff:
    template_id: str | None
    slug: str | None
    change: str
    name: str
    diff: str


def _identity(name: str, email: str) -> bytes:
    clean_name = re.sub(r"[\r\n<>]", " ", name or "").strip() or "RAG Platform"
    clean_email = re.sub(r"[\r\n<> ]", "", email or "") or "rag-platform@local"
    return f"{clean_name} <{clean_email}>".encode("utf-8")


def _decode_author(author: bytes) -> str:
    name, _email = parseaddr(author.decode("utf-8", "replace"))
    return name.strip() or "RAG Platform"


def _encode_message(message: str, meta: dict[str, Any]) -> bytes:
    body = (message or "").strip() or "Update prompt library"
    trailer = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
    return f"{body}\n\n{_META_PREFIX}{trailer}\n".encode("utf-8")


def _decode_message(raw: bytes) -> tuple[str, dict[str, Any]]:
    text = raw.decode("utf-8", "replace").rstrip("\n")
    marker = f"\n{_META_PREFIX}"
    index = text.rfind(marker)
    if index < 0:
        return text.strip(), {}
    body = text[:index].strip()
    try:
        meta = json.loads(text[index + len(marker) :])
    except ValueError:
        meta = {}
    return body, meta if isinstance(meta, dict) else {}


def _validate_snapshot(templates: list[PromptSnapshotTemplate]) -> list[PromptSnapshotTemplate]:
    ids: set[str] = set()
    slugs: set[str] = set()
    for template in templates:
        try:
            parsed = str(uuid.UUID(template.id))
        except (ValueError, AttributeError) as exc:
            raise PromptGitError(f"invalid template id: {template.id!r}") from exc
        if parsed in ids:
            raise PromptGitError(f"duplicate template id: {parsed}")
        if not _SLUG_RE.match(template.slug or ""):
            raise PromptGitError(f"invalid template slug: {template.slug!r}")
        if template.slug in slugs:
            raise PromptGitError(f"duplicate template slug: {template.slug}")
        if not (template.name or "").strip():
            raise PromptGitError("template name must not be empty")
        if not template.content:
            raise PromptGitError("template content must not be empty")
        ids.add(parsed)
        slugs.add(template.slug)
    return sorted(templates, key=lambda item: item.slug)


def _manifest_bytes(templates: list[PromptSnapshotTemplate]) -> bytes:
    manifest = {
        "schema": _SCHEMA,
        "templates": [
            {
                "id": template.id,
                "slug": template.slug,
                "name": template.name,
                "description": template.description,
                "path": f"{_PROMPTS_DIR}/{template.slug}.md",
            }
            for template in templates
        ],
    }
    return (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class PromptGitStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def repo_path(self, library_id: uuid.UUID | str) -> Path:
        parsed = uuid.UUID(str(library_id))
        return self.root / f"kp-{parsed.hex}.git"

    def delete_repo(self, library_id: uuid.UUID | str) -> None:
        shutil.rmtree(self.repo_path(library_id), ignore_errors=True)

    def _open(self, library_id: uuid.UUID | str) -> Repo:
        path = self.repo_path(library_id)
        if not path.is_dir():
            raise PromptGitError(f"prompt repository does not exist: {path.name}")
        try:
            return Repo(str(path))
        except Exception as exc:  # noqa: BLE001 - surface as a prompt store failure
            raise PromptGitError(f"prompt repository is unreadable: {path.name}") from exc

    def init_repo(self, library_id: uuid.UUID | str) -> Path:
        path = self.repo_path(library_id)
        if path.is_dir():
            repo = self._open(library_id)
            repo.refs.set_symbolic_ref(b"HEAD", _MAIN_REF)
            return path
        self.root.mkdir(parents=True, exist_ok=True)
        path.mkdir(parents=False, exist_ok=False)
        repo = Repo.init_bare(str(path))
        repo.refs.set_symbolic_ref(b"HEAD", _MAIN_REF)
        return path

    def head_sha(self, library_id: uuid.UUID | str) -> str | None:
        path = self.repo_path(library_id)
        if not path.is_dir():
            return None
        repo = self._open(library_id)
        value = repo.refs.read_ref(_MAIN_REF)
        return value.decode("ascii") if value else None

    def _build_tree(self, repo: Repo, templates: list[PromptSnapshotTemplate]) -> bytes:
        root = Tree()
        manifest = Blob.from_string(_manifest_bytes(templates))
        repo.object_store.add_object(manifest)
        root.add(_MANIFEST_PATH.encode("utf-8"), 0o100644, manifest.id)

        if templates:
            prompts = Tree()
            for template in templates:
                blob = Blob.from_string(template.content.encode("utf-8"))
                repo.object_store.add_object(blob)
                prompts.add(f"{template.slug}.md".encode("utf-8"), 0o100644, blob.id)
            repo.object_store.add_object(prompts)
            root.add(_PROMPTS_DIR.encode("utf-8"), 0o040000, prompts.id)

        repo.object_store.add_object(root)
        return root.id

    def ensure_version_branch(
        self, library_id: uuid.UUID | str, version_no: int, commit_sha: str
    ) -> None:
        """Point a version branch at its initial commit when the repo predates branches."""
        repo = self._open(library_id)
        ref = _VERSION_BRANCH_PREFIX + str(version_no).encode("ascii")
        if repo.refs.read_ref(ref) is None:
            repo.refs.add_if_new(ref, commit_sha.encode("ascii"))

    def commit_version(
        self,
        library_id: uuid.UUID | str,
        templates: list[PromptSnapshotTemplate],
        *,
        message: str,
        version_no: int,
        author_name: str,
        author_email: str,
        change_summary: dict[str, Any] | None = None,
        expected_parent: str | None,
        create_version: bool = False,
    ) -> CommitResult:
        """Append one immutable commit to a version branch and move its tag to it.

        A version is a branch (``version-v<N>``) plus its annotated tag ``v<N>``. Creating a
        version copies a snapshot from a base commit; later template edits append commits on
        that same branch. The tag always points to the version's current commit, so the DB
        row and the Git tag agree after a refresh.
        """
        normalized = _validate_snapshot(templates)
        if version_no < 1:
            raise PromptGitError("version number must be positive")
        repo = self._open(library_id)
        branch_ref = _VERSION_BRANCH_PREFIX + str(version_no).encode("ascii")
        branch_value = repo.refs.read_ref(branch_ref)
        tag_name = f"v{version_no}"
        tag_ref = _TAGS_PREFIX + tag_name.encode("ascii")
        existing_tag = repo.refs.read_ref(tag_ref)

        if create_version:
            if branch_value is not None or existing_tag is not None:
                raise PromptVersionExists(f"version {tag_name} already exists")
            parent_sha = expected_parent
        else:
            branch_sha = branch_value.decode("ascii") if branch_value else None
            if branch_sha is not None and branch_sha != expected_parent:
                raise PromptHeadMoved(
                    f"version {tag_name} is {branch_sha or 'missing'}, "
                    f"expected {expected_parent or 'missing'}"
                )
            if not expected_parent:
                raise PromptHeadMoved(f"version {tag_name} has no parent commit")
            parent_sha = expected_parent

        if parent_sha:
            try:
                parent_obj = repo[parent_sha.encode("ascii")]
            except (KeyError, ValueError) as exc:
                raise PromptGitError("parent commit does not exist") from exc
            if not isinstance(parent_obj, Commit):
                raise PromptGitError("parent object is not a commit")

        tree_sha = self._build_tree(repo, normalized)
        identity = _identity(author_name, author_email)
        now = int(time.time())
        meta = {
            "version": version_no,
            "author": author_name.strip() or "RAG Platform",
            "templates": len(normalized),
            "changes": change_summary or {},
        }
        commit = Commit()
        commit.tree = tree_sha
        commit.parents = [parent_sha.encode("ascii")] if parent_sha else []
        commit.author = identity
        commit.committer = identity
        commit.author_time = now
        commit.author_timezone = 0
        commit.commit_time = now
        commit.commit_timezone = 0
        commit.message = _encode_message(message, meta)
        repo.object_store.add_object(commit)

        tag = Tag()
        tag.object = (Commit, commit.id)
        tag.name = tag_name.encode("ascii")
        tag.tagger = identity
        tag.tag_time = now
        tag.tag_timezone = 0
        tag.message = f"{tag_name}: {message.strip()}\n".encode("utf-8")
        repo.object_store.add_object(tag)

        if branch_value is None:
            updated = repo.refs.add_if_new(branch_ref, commit.id)
        else:
            updated = repo.refs.set_if_equals(branch_ref, branch_value, commit.id)
        if not updated:
            raise PromptHeadMoved(f"version {tag_name} changed during commit")

        if existing_tag is None:
            repo.refs.add_if_new(tag_ref, tag.id)
        elif not repo.refs.set_if_equals(tag_ref, existing_tag, tag.id):
            raise PromptHeadMoved(f"version {tag_name} tag changed during commit")

        return CommitResult(
            commit_sha=commit.id.decode("ascii"),
            tree_sha=tree_sha.decode("ascii"),
            tag=tag_name,
        )

    def commit(
        self,
        library_id: uuid.UUID | str,
        templates: list[PromptSnapshotTemplate],
        *,
        message: str,
        version_no: int,
        author_name: str,
        author_email: str,
        change_summary: dict[str, Any] | None = None,
        expected_parent: str | None,
    ) -> CommitResult:
        normalized = _validate_snapshot(templates)
        if version_no < 1:
            raise PromptGitError("version number must be positive")
        repo = self._open(library_id)
        current = repo.refs.read_ref(_MAIN_REF)
        current_sha = current.decode("ascii") if current else None
        if current_sha != expected_parent:
            raise PromptHeadMoved(
                f"prompt library head is {current_sha or 'missing'}, expected {expected_parent or 'missing'}"
            )

        tag_name = f"v{version_no}"
        tag_ref = _TAGS_PREFIX + tag_name.encode("ascii")
        if repo.refs.read_ref(tag_ref) is not None:
            raise PromptVersionExists(f"version {tag_name} already exists")

        tree_sha = self._build_tree(repo, normalized)
        identity = _identity(author_name, author_email)
        now = int(time.time())
        meta = {
            "version": version_no,
            "author": author_name.strip() or "RAG Platform",
            "templates": len(normalized),
            "changes": change_summary or {},
        }
        commit = Commit()
        commit.tree = tree_sha
        commit.parents = [current] if current else []
        commit.author = identity
        commit.committer = identity
        commit.author_time = now
        commit.author_timezone = 0
        commit.commit_time = now
        commit.commit_timezone = 0
        commit.message = _encode_message(message, meta)
        repo.object_store.add_object(commit)

        tag = Tag()
        tag.object = (Commit, commit.id)
        tag.name = tag_name.encode("ascii")
        tag.tagger = identity
        tag.tag_time = now
        tag.tag_timezone = 0
        tag.message = f"{tag_name}: {message.strip()}\n".encode("utf-8")
        repo.object_store.add_object(tag)

        if not repo.refs.add_if_new(tag_ref, tag.id):
            raise PromptVersionExists(f"version {tag_name} already exists")

        if current_sha is None:
            updated = repo.refs.add_if_new(_MAIN_REF, commit.id)
        else:
            updated = repo.refs.set_if_equals(_MAIN_REF, current, commit.id)
        if not updated:
            try:
                repo.refs.remove_if_equals(tag_ref, tag.id)
            except Exception:  # noqa: BLE001 - best effort; the caller gets the real error
                pass
            raise PromptHeadMoved("prompt library head changed during commit")

        return CommitResult(
            commit_sha=commit.id.decode("ascii"),
            tree_sha=tree_sha.decode("ascii"),
            tag=tag_name,
        )

    def _read_tree_files(self, repo: Repo, tree_sha: bytes) -> dict[str, bytes]:
        obj = repo[tree_sha]
        if not isinstance(obj, Tree):
            raise PromptGitError("commit tree is not a tree")
        files: dict[str, bytes] = {}
        for entry in obj.items():
            path = entry.path.decode("utf-8")
            if stat.S_ISDIR(entry.mode):
                for nested, data in self._read_tree_files(repo, entry.sha).items():
                    files[f"{path}/{nested}"] = data
            else:
                blob = repo[entry.sha]
                if not isinstance(blob, Blob):
                    raise PromptGitError(f"tree entry is not a blob: {path}")
                files[path] = blob.data
        return files

    def read_snapshot(
        self,
        library_id: uuid.UUID | str,
        commit_sha: str | None = None,
    ) -> list[PromptSnapshotTemplate]:
        repo = self._open(library_id)
        target = commit_sha
        if target is None:
            head = repo.refs.read_ref(_MAIN_REF)
            if not head:
                return []
            target = head.decode("ascii")
        try:
            commit = repo[target.encode("ascii")]
        except (KeyError, ValueError) as exc:
            raise PromptGitError(f"commit {target} does not exist") from exc
        if not isinstance(commit, Commit):
            raise PromptGitError(f"object {target} is not a commit")

        files = self._read_tree_files(repo, commit.tree)
        try:
            manifest = json.loads(files[_MANIFEST_PATH].decode("utf-8"))
        except (KeyError, ValueError, UnicodeDecodeError) as exc:
            raise PromptGitError("prompt manifest is missing or invalid") from exc
        if not isinstance(manifest, dict):
            raise PromptGitError("prompt manifest is invalid")
        raw_templates = manifest.get("templates")
        if not isinstance(raw_templates, list):
            raise PromptGitError("prompt manifest has no template list")
        if manifest.get("schema") != _SCHEMA:
            raise PromptGitError(f"unsupported prompt manifest schema: {manifest.get('schema')!r}")

        templates: list[PromptSnapshotTemplate] = []
        for entry in raw_templates:
            if not isinstance(entry, dict):
                raise PromptGitError("prompt manifest entry is invalid")
            slug = entry.get("slug")
            template_id = entry.get("id")
            name = entry.get("name")
            path = entry.get("path")
            if not isinstance(slug, str) or not isinstance(template_id, str) or not isinstance(name, str):
                raise PromptGitError("prompt manifest entry is incomplete")
            if not isinstance(path, str):
                raise PromptGitError("prompt manifest entry has no path")
            if path not in files:
                raise PromptGitError(f"prompt file is missing: {path}")
            content = files[path].decode("utf-8")
            description = entry.get("description")
            if description is not None and not isinstance(description, str):
                raise PromptGitError("prompt manifest description is invalid")
            templates.append(
                PromptSnapshotTemplate(
                    id=template_id,
                    slug=slug,
                    name=name,
                    description=description,
                    content=content,
                )
            )
        return sorted(templates, key=lambda item: item.slug)

    def list_git_versions(self, library_id: uuid.UUID | str) -> list[GitVersionInfo]:
        path = self.repo_path(library_id)
        if not path.is_dir():
            return []
        repo = self._open(library_id)
        versions: list[GitVersionInfo] = []
        for ref, sha in repo.get_refs().items():
            if not ref.startswith(_TAGS_PREFIX):
                continue
            tag_name = ref[len(_TAGS_PREFIX) :].decode("utf-8", "replace")
            match = _VERSION_TAG_RE.match(tag_name)
            if not match:
                continue
            try:
                tag_obj = repo[sha]
                if isinstance(tag_obj, Tag):
                    commit_sha = tag_obj.object[1]
                else:
                    commit_sha = sha
                commit = repo[commit_sha]
                if not isinstance(commit, Commit):
                    continue
                message, meta = _decode_message(commit.message)
                version_no = int(meta.get("version") or match.group(1))
                author = str(meta.get("author") or _decode_author(commit.author))
                template_count = int(meta.get("templates") or 0)
                changes = meta.get("changes")
                change_summary = changes if isinstance(changes, dict) else {}
                created_at = datetime.fromtimestamp(commit.commit_time, tz=timezone.utc)
            except (KeyError, ValueError, TypeError):
                continue
            versions.append(
                GitVersionInfo(
                    version_no=version_no,
                    commit_sha=commit_sha.decode("ascii"),
                    tag=tag_name,
                    message=message,
                    author=author,
                    template_count=template_count,
                    change_summary=change_summary,
                    created_at=created_at,
                )
            )
        return sorted(versions, key=lambda item: item.version_no)

    def version_info(self, library_id: uuid.UUID | str, version_no: int) -> GitVersionInfo | None:
        return next(
            (item for item in self.list_git_versions(library_id) if item.version_no == version_no),
            None,
        )


def diff_snapshots(
    before: list[PromptSnapshotTemplate],
    after: list[PromptSnapshotTemplate],
) -> list[PromptSnapshotDiff]:
    """Changed templates between two snapshots, in slug order."""
    old = {template.id: template for template in before}
    new = {template.id: template for template in after}
    changes: list[PromptSnapshotDiff] = []

    for template_id in sorted(set(old) | set(new)):
        previous = old.get(template_id)
        current = new.get(template_id)
        if previous is None and current is not None:
            diff = "".join(
                difflib.unified_diff(
                    [],
                    current.content.splitlines(keepends=True),
                    fromfile="/dev/null",
                    tofile=f"b/{_PROMPTS_DIR}/{current.slug}.md",
                )
            )
            changes.append(
                PromptSnapshotDiff(
                    template_id=current.id,
                    slug=current.slug,
                    change="added",
                    name=current.name,
                    diff=diff,
                )
            )
        elif current is None and previous is not None:
            diff = "".join(
                difflib.unified_diff(
                    previous.content.splitlines(keepends=True),
                    [],
                    fromfile=f"a/{_PROMPTS_DIR}/{previous.slug}.md",
                    tofile="/dev/null",
                )
            )
            changes.append(
                PromptSnapshotDiff(
                    template_id=previous.id,
                    slug=previous.slug,
                    change="removed",
                    name=previous.name,
                    diff=diff,
                )
            )
        elif previous is not None and current is not None:
            metadata_lines: list[str] = []
            if previous.name != current.name:
                metadata_lines.append(f"- name: {previous.name}\n+ name: {current.name}\n")
            if previous.description != current.description:
                metadata_lines.append(
                    f"- description: {previous.description or ''}\n"
                    f"+ description: {current.description or ''}\n"
                )
            if previous.slug != current.slug:
                metadata_lines.append(f"- slug: {previous.slug}\n+ slug: {current.slug}\n")
            content_diff = "".join(
                difflib.unified_diff(
                    previous.content.splitlines(keepends=True),
                    current.content.splitlines(keepends=True),
                    fromfile=f"a/{_PROMPTS_DIR}/{previous.slug}.md",
                    tofile=f"b/{_PROMPTS_DIR}/{current.slug}.md",
                )
            )
            if metadata_lines or content_diff:
                changes.append(
                    PromptSnapshotDiff(
                        template_id=current.id,
                        slug=current.slug,
                        change="changed",
                        name=current.name,
                        diff="".join(metadata_lines) + content_diff,
                    )
                )
    return changes
