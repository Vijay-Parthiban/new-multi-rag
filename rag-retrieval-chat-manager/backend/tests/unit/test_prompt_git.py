from __future__ import annotations

import uuid

import pytest
from dulwich.repo import Repo
from rag_shared.prompt_git import (
    PromptGitError,
    PromptGitStore,
    PromptHeadMoved,
    PromptSnapshotTemplate,
    PromptVersionExists,
    diff_snapshots,
)


def _template(name: str, content: str, slug: str | None = None) -> PromptSnapshotTemplate:
    return PromptSnapshotTemplate(
        id=str(uuid.uuid4()),
        slug=slug or name.lower().replace(" ", "-"),
        name=name,
        description=f"{name} description",
        content=content,
    )


def _commit(
    store: PromptGitStore,
    library_id: uuid.UUID,
    templates: list[PromptSnapshotTemplate],
    *,
    message: str,
    version_no: int,
    parent: str | None,
):
    return store.commit(
        library_id,
        templates,
        message=message,
        version_no=version_no,
        author_name="Test Author",
        author_email="test@example.com",
        change_summary={"added": [t.name for t in templates], "total": len(templates)},
        expected_parent=parent,
    )


def test_commit_reads_snapshot_and_versions(tmp_path) -> None:
    store = PromptGitStore(tmp_path)
    library_id = uuid.uuid4()
    store.init_repo(library_id)
    assert store.head_sha(library_id) is None

    first = _template("First", "Answer from the résumé.\n")
    result = _commit(
        store, library_id, [first], message="Initial snapshot", version_no=1, parent=None
    )
    assert result.tag == "v1"
    assert store.head_sha(library_id) == result.commit_sha
    assert store.read_snapshot(library_id) == [first]
    repo = Repo(str(store.repo_path(library_id)))
    commit = repo[result.commit_sha.encode("ascii")]
    prompts_dir = next(
        entry for entry in repo[commit.tree].items() if entry.path == b"prompts"
    )
    assert prompts_dir.mode == 0o040000

    updated = PromptSnapshotTemplate(
        id=first.id,
        slug=first.slug,
        name=first.name,
        description=first.description,
        content="Answer in one paragraph.\n",
    )
    second = _template("Second", "Be concise.\n")
    result2 = _commit(
        store,
        library_id,
        [updated, second],
        message="Tighten the answer",
        version_no=2,
        parent=result.commit_sha,
    )
    assert store.head_sha(library_id) == result2.commit_sha
    assert store.read_snapshot(library_id) == sorted(
        [updated, second], key=lambda item: item.slug
    )
    # The old commit remains immutable and readable.
    assert store.read_snapshot(library_id, result.commit_sha) == [first]

    versions = store.list_git_versions(library_id)
    assert [item.version_no for item in versions] == [1, 2]
    assert versions[1].author == "Test Author"
    assert versions[1].message == "Tighten the answer"
    assert versions[1].template_count == 2
    assert versions[1].commit_sha == result2.commit_sha
    assert versions[0].created_at.tzinfo is not None


def test_versions_are_editable_git_branches_and_move_tags(tmp_path) -> None:
    store = PromptGitStore(tmp_path)
    library_id = uuid.uuid4()
    store.init_repo(library_id)
    first = _template("First", "First content")
    initial = _commit(
        store, library_id, [first], message="Initialize", version_no=1, parent=None
    )
    store.ensure_version_branch(library_id, 1, initial.commit_sha)

    copied = store.read_snapshot(library_id)
    created = store.commit_version(
        library_id,
        copied,
        message="Create v2",
        version_no=2,
        author_name="Test Author",
        author_email="test@example.com",
        change_summary={"copied_from": 1, "total": 1},
        expected_parent=initial.commit_sha,
        create_version=True,
    )
    second = _template("Second", "Second content")
    edited_v2 = store.commit_version(
        library_id,
        [*copied, second],
        message="Add second template",
        version_no=2,
        author_name="Test Author",
        author_email="test@example.com",
        change_summary={"added": ["Second"], "total": 2},
        expected_parent=created.commit_sha,
        create_version=False,
    )
    assert store.read_snapshot(library_id, edited_v2.commit_sha) == sorted(
        [first, second], key=lambda item: item.slug
    )
    assert store.read_snapshot(library_id, initial.commit_sha) == [first]

    updated_first = PromptSnapshotTemplate(
        id=first.id,
        slug=first.slug,
        name=first.name,
        description=first.description,
        content="Edited v1 content",
    )
    edited_v1 = store.commit_version(
        library_id,
        [updated_first],
        message="Edit v1",
        version_no=1,
        author_name="Test Author",
        author_email="test@example.com",
        change_summary={"updated": ["First"], "total": 1},
        expected_parent=initial.commit_sha,
        create_version=False,
    )
    versions = {item.version_no: item for item in store.list_git_versions(library_id)}
    assert versions[1].commit_sha == edited_v1.commit_sha
    assert versions[2].commit_sha == edited_v2.commit_sha
    assert versions[1].message == "Edit v1"

    with pytest.raises(PromptHeadMoved):
        store.commit_version(
            library_id,
            [updated_first],
            message="Stale edit",
            version_no=1,
            author_name="Test Author",
            author_email="test@example.com",
            expected_parent=initial.commit_sha,
            create_version=False,
        )


def test_stale_head_and_duplicate_version_are_rejected(tmp_path) -> None:
    store = PromptGitStore(tmp_path)
    library_id = uuid.uuid4()
    store.init_repo(library_id)
    first = _template("First", "First content")
    result = _commit(
        store, library_id, [first], message="Initial", version_no=1, parent=None
    )

    with pytest.raises(PromptHeadMoved):
        _commit(
            store,
            library_id,
            [first],
            message="Stale write",
            version_no=2,
            parent=None,
        )
    assert store.head_sha(library_id) == result.commit_sha

    with pytest.raises(PromptVersionExists):
        _commit(
            store,
            library_id,
            [first],
            message="Duplicate tag",
            version_no=1,
            parent=result.commit_sha,
        )
    assert store.head_sha(library_id) == result.commit_sha


def test_snapshot_validation_rejects_path_traversal(tmp_path) -> None:
    store = PromptGitStore(tmp_path)
    library_id = uuid.uuid4()
    store.init_repo(library_id)
    bad = PromptSnapshotTemplate(
        id=str(uuid.uuid4()),
        slug="../escape",
        name="Bad",
        description=None,
        content="bad",
    )
    with pytest.raises(PromptGitError):
        _commit(store, library_id, [bad], message="Bad", version_no=1, parent=None)
    assert store.head_sha(library_id) is None


def test_diff_snapshots_reports_added_changed_removed() -> None:
    first = _template("First", "line one\nline two\n")
    removed = _template("Removed", "gone\n")
    changed = PromptSnapshotTemplate(
        id=first.id,
        slug=first.slug,
        name=first.name,
        description="new description",
        content="line one\nline changed\n",
    )
    added = _template("Added", "new\n")

    changes = diff_snapshots([first, removed], [changed, added])
    by_change = {item.change: item for item in changes}
    assert set(by_change) == {"added", "changed", "removed"}
    assert "+line changed" in by_change["changed"].diff
    assert "description" in by_change["changed"].diff
    assert "+new" in by_change["added"].diff
    assert "-gone" in by_change["removed"].diff


def test_missing_repository_lists_no_versions(tmp_path) -> None:
    store = PromptGitStore(tmp_path)
    library_id = uuid.uuid4()
    assert store.head_sha(library_id) is None
    assert store.list_git_versions(library_id) == []
    with pytest.raises(PromptGitError):
        store.read_snapshot(library_id)
