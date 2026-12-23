from __future__ import annotations

import uuid

from rag_api.routes.guard_libraries import (
    GuardConfigSnapshot,
    _config_body,
    _decode_config,
    _encode_config,
)
from rag_shared.prompt_git import PromptGitStore


def test_guard_snapshot_round_trips_through_git(tmp_path) -> None:
    store = PromptGitStore(tmp_path / "guard-repos")
    library_id = uuid.uuid4()
    config = GuardConfigSnapshot(
        id=str(uuid.uuid4()),
        slug="resume-safety",
        name="Resume Safety",
        description="Guard config",
        guards=("ban_list",),
        mode="both",
        settings={"ban_list": {"on_fail": "noop", "banned_words": ["secret"]}},
    )
    store.init_repo(library_id)
    result = store.commit(
        library_id,
        [_encode_config(config)],
        message="Initialize",
        version_no=1,
        author_name="Tester",
        author_email="tester@example.com",
        change_summary={"added": [config.name], "total": 1},
        expected_parent=None,
    )
    store.ensure_version_branch(library_id, 1, result.commit_sha)
    snapshot = store.read_snapshot(library_id, result.commit_sha)
    assert len(snapshot) == 1
    assert _decode_config(snapshot[0]) == config
    assert _config_body(config) == snapshot[0].content
