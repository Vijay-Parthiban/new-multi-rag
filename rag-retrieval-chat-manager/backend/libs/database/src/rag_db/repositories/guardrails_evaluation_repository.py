from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from rag_db.models.guardrails import (
    GuardrailsDatasetProfile,
    GuardrailsDatasetVersion,
    GuardrailsEvalRun,
    GuardrailsEvalRunItem,
    GuardrailsGoldenDataset,
    GuardrailsGoldenDatasetItem,
)


class GuardrailsEvaluationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # ── Versioned dataset profiles ────────────────────────────────────────

    def list_profiles(self) -> list[GuardrailsDatasetProfile]:
        stmt = select(GuardrailsDatasetProfile).order_by(
            GuardrailsDatasetProfile.created_at.asc(), GuardrailsDatasetProfile.id.asc()
        )
        return list(self._session.scalars(stmt).all())

    def get_profile(self, profile_id: uuid.UUID) -> GuardrailsDatasetProfile | None:
        return self._session.get(GuardrailsDatasetProfile, profile_id)

    def get_profile_by_name(self, name: str) -> GuardrailsDatasetProfile | None:
        return self._session.scalars(
            select(GuardrailsDatasetProfile).where(GuardrailsDatasetProfile.name == name)
        ).first()

    def count_versions(self, profile_id: uuid.UUID) -> int:
        return (
            self._session.scalar(
                select(func.count())
                .select_from(GuardrailsDatasetVersion)
                .where(GuardrailsDatasetVersion.profile_id == profile_id)
            )
            or 0
        )

    def create_profile(self, **fields: Any) -> GuardrailsDatasetProfile:
        profile = GuardrailsDatasetProfile(**fields)
        self._session.add(profile)
        self._session.flush()
        return profile

    def delete_profile(self, profile_id: uuid.UUID) -> None:
        profile = self.get_profile(profile_id)
        if profile:
            self._session.delete(profile)
            self._session.flush()

    def list_versions(self, profile_id: uuid.UUID) -> list[GuardrailsDatasetVersion]:
        stmt = (
            select(GuardrailsDatasetVersion)
            .where(GuardrailsDatasetVersion.profile_id == profile_id)
            .order_by(GuardrailsDatasetVersion.version_no.desc())
        )
        return list(self._session.scalars(stmt).all())

    def get_version(self, version_id: uuid.UUID) -> GuardrailsDatasetVersion | None:
        return self._session.get(GuardrailsDatasetVersion, version_id)

    def next_version_no(self, profile_id: uuid.UUID) -> int:
        highest = self._session.scalar(
            select(func.max(GuardrailsDatasetVersion.version_no)).where(
                GuardrailsDatasetVersion.profile_id == profile_id
            )
        )
        return (highest or 0) + 1

    def create_version(self, **fields: Any) -> GuardrailsDatasetVersion:
        version = GuardrailsDatasetVersion(**fields)
        self._session.add(version)
        self._session.flush()
        return version

    def activate_version(self, version_id: uuid.UUID) -> GuardrailsDatasetVersion | None:
        version = self.get_version(version_id)
        if version is None:
            return None
        self._session.query(GuardrailsDatasetVersion).filter(
            GuardrailsDatasetVersion.profile_id == version.profile_id,
            GuardrailsDatasetVersion.id != version.id,
        ).update({GuardrailsDatasetVersion.is_active: False}, synchronize_session=False)
        version.is_active = True
        self._session.flush()
        return version

    def delete_version(self, version_id: uuid.UUID) -> None:
        version = self.get_version(version_id)
        if version:
            self._session.delete(version)
            self._session.flush()

    def dataset_for_version(self, version_id: uuid.UUID) -> GuardrailsGoldenDataset | None:
        return self._session.scalars(
            select(GuardrailsGoldenDataset)
            .where(GuardrailsGoldenDataset.version_id == version_id)
            .order_by(GuardrailsGoldenDataset.created_at.desc())
        ).first()

    def replace_version_dataset(
        self,
        *,
        profile_id: uuid.UUID,
        version_id: uuid.UUID,
        name: str,
        description: str | None,
        items: list[dict[str, Any]],
        storage_bucket: str,
        storage_key: str,
        original_filename: str,
        source_format: str,
    ) -> tuple[GuardrailsGoldenDataset, tuple[str, str] | None]:
        previous = self.dataset_for_version(version_id)
        replaced: tuple[str, str] | None = None
        if previous is not None:
            if previous.storage_bucket and previous.storage_key:
                replaced = (previous.storage_bucket, previous.storage_key)
            self._session.delete(previous)
            self._session.flush()

        dataset = GuardrailsGoldenDataset(
            name=name,
            description=description,
            profile_id=profile_id,
            version_id=version_id,
            storage_bucket=storage_bucket,
            storage_key=storage_key,
            original_filename=original_filename,
            source_format=source_format,
            row_count=len(items),
        )
        self._session.add(dataset)
        self._session.flush()
        for item in items:
            self._session.add(
                GuardrailsGoldenDatasetItem(
                    dataset_id=dataset.id,
                    text=item.get("text", ""),
                    phase=item.get("phase", "input"),
                    expected_blocked=item.get("expected_blocked", False),
                    expected_guard=item.get("expected_guard"),
                    category=item.get("category"),
                    metadata_=item.get("metadata", {}),
                )
            )
        self._session.flush()
        return dataset, replaced

    def import_dataset(
        self,
        name: str,
        description: str | None = None,
        items: list[dict[str, Any]] | None = None,
        replace: bool = True,
    ) -> GuardrailsGoldenDataset:
        # A dataset name is unique. `replace` decides whether an existing dataset with the
        # same name is overwritten or reported as a conflict.
        existing = self._session.scalars(
            select(GuardrailsGoldenDataset).where(GuardrailsGoldenDataset.name == name)
        ).first()
        if existing:
            if not replace:
                raise ValueError(f"A dataset named '{name}' already exists")
            self._session.delete(existing)
            self._session.flush()

        dataset = GuardrailsGoldenDataset(name=name, description=description)
        self._session.add(dataset)
        self._session.flush()

        if items:
            for item in items:
                ds_item = GuardrailsGoldenDatasetItem(
                    dataset_id=dataset.id,
                    text=item.get("text", ""),
                    phase=item.get("phase", "input"),
                    expected_blocked=item.get("expected_blocked", False),
                    expected_guard=item.get("expected_guard"),
                    category=item.get("category"),
                    metadata_=item.get("metadata", {}),
                )
                self._session.add(ds_item)
            self._session.flush()

        return dataset

    def list_datasets(self, versioned_only: bool = False) -> list[GuardrailsGoldenDataset]:
        stmt = select(GuardrailsGoldenDataset)
        if versioned_only:
            stmt = stmt.where(GuardrailsGoldenDataset.version_id.is_not(None))
        stmt = stmt.order_by(GuardrailsGoldenDataset.created_at.desc())
        return list(self._session.scalars(stmt).all())

    def get_dataset(self, dataset_id: uuid.UUID) -> GuardrailsGoldenDataset | None:
        return self._session.get(GuardrailsGoldenDataset, dataset_id)

    def delete_dataset(self, dataset_id: uuid.UUID) -> bool:
        ds = self.get_dataset(dataset_id)
        if not ds:
            return False
        self._session.delete(ds)
        self._session.flush()
        return True

    def list_dataset_items(self, dataset_id: uuid.UUID) -> list[GuardrailsGoldenDatasetItem]:
        stmt = (
            select(GuardrailsGoldenDatasetItem)
            .where(GuardrailsGoldenDatasetItem.dataset_id == dataset_id)
            .order_by(GuardrailsGoldenDatasetItem.created_at.asc())
        )
        return list(self._session.scalars(stmt).all())

    def create_run(
        self,
        dataset_id: uuid.UUID,
        config_id: uuid.UUID,
        config_snapshot: dict[str, Any] | None = None,
        mode: str = "service",
        pipeline_slug: str | None = None,
        status: str = "running",
    ) -> GuardrailsEvalRun:
        run = GuardrailsEvalRun(
            dataset_id=dataset_id,
            config_id=config_id,
            config_snapshot=config_snapshot,
            status=status,
            mode=mode,
            pipeline_slug=pipeline_slug,
            # A queued run has not started. The worker stamps the time it picks the run up.
            started_at=datetime.now(timezone.utc) if status == "running" else None,
        )
        self._session.add(run)
        self._session.flush()
        return run

    def mark_running(self, run_id: uuid.UUID) -> GuardrailsEvalRun | None:
        run = self._session.get(GuardrailsEvalRun, run_id)
        if not run:
            return None
        run.status = "running"
        run.started_at = datetime.now(timezone.utc)
        self._session.flush()
        return run

    def save_run_item(
        self,
        run_id: uuid.UUID,
        dataset_item_id: uuid.UUID,
        status: str = "completed",
        skipped: bool = False,
        skip_reason: str | None = None,
        expected_blocked: bool = False,
        expected_guard: str | None = None,
        actual_blocked: bool = False,
        actual_guard: str | None = None,
        correct_block: bool | None = None,
        correct_guard: bool | None = None,
        guard_results: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> GuardrailsEvalRunItem:
        run_item = GuardrailsEvalRunItem(
            run_id=run_id,
            dataset_item_id=dataset_item_id,
            status=status,
            skipped=skipped,
            skip_reason=skip_reason,
            expected_blocked=expected_blocked,
            expected_guard=expected_guard,
            actual_blocked=actual_blocked,
            actual_guard=actual_guard,
            correct_block=correct_block,
            correct_guard=correct_guard,
            guard_results=guard_results or {},
            error_message=error_message,
        )
        self._session.add(run_item)
        self._session.flush()
        return run_item

    def complete_run(
        self,
        run_id: uuid.UUID,
        aggregate_metrics: dict[str, Any] | None = None,
        status: str = "completed",
        error_message: str | None = None,
    ) -> GuardrailsEvalRun | None:
        run = self._session.get(GuardrailsEvalRun, run_id)
        if not run:
            return None
        run.status = status
        run.aggregate_metrics = aggregate_metrics
        run.error_message = error_message
        run.completed_at = datetime.now(timezone.utc)
        self._session.flush()
        return run

    def get_run(self, run_id: uuid.UUID) -> GuardrailsEvalRun | None:
        return self._session.get(GuardrailsEvalRun, run_id)

    def list_runs_for_dataset(
        self,
        dataset_id: uuid.UUID,
        skip: int = 0,
        limit: int = 20,
        *,
        pipeline_slug: str | None = None,
        config_id: uuid.UUID | None = None,
    ) -> tuple[list[GuardrailsEvalRun], int]:
        # The run row carries the dataset id. Filtering on the dataset table instead returned
        # every run in the table, because the dataset row is a single row to join against.
        stmt = select(GuardrailsEvalRun).where(GuardrailsEvalRun.dataset_id == dataset_id)
        if pipeline_slug:
            stmt = stmt.where(GuardrailsEvalRun.pipeline_slug == pipeline_slug)
        if config_id is not None:
            stmt = stmt.where(GuardrailsEvalRun.config_id == config_id)
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = self._session.scalar(count_stmt) or 0

        stmt = stmt.order_by(GuardrailsEvalRun.created_at.desc()).offset(skip).limit(limit)
        runs = list(self._session.scalars(stmt).all())
        return runs, total

    def list_run_items(self, run_id: uuid.UUID) -> list[GuardrailsEvalRunItem]:
        """Every scored row of one run.

        All rows of a run are inserted in a single transaction, so `created_at` is the same
        for each. Ordering by id as well keeps the order stable between calls.
        """
        stmt = (
            select(GuardrailsEvalRunItem)
            .where(GuardrailsEvalRunItem.run_id == run_id)
            .order_by(GuardrailsEvalRunItem.created_at.asc(), GuardrailsEvalRunItem.id.asc())
        )
        return list(self._session.scalars(stmt).all())
