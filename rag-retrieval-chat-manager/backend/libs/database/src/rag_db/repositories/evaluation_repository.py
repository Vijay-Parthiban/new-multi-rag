from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from statistics import mean, stdev
from types import SimpleNamespace

from sqlalchemy import or_
from sqlalchemy.orm import Session

from rag_db.models.evaluation import (
    EvaluationRun,
    EvaluationRunItem,
    GoldenDataset,
    GoldenDatasetItem,
)
from rag_db.sanitize import strip_null_bytes


def _percentile(ordered: list[float], q: float) -> float:
    """Nearest-rank percentile: the value at or just above the q-th rank."""
    rank = max(1, math.ceil(q * len(ordered)))
    return ordered[min(rank - 1, len(ordered) - 1)]


def _mean_coverage_percentiles(values: list[float], key: str) -> dict[str, float]:
    """One key's mean, plus p50/p95 when the key is a timing, and the mean's uncertainty.

    A mean over three rows is not a measurement of the pipeline, it is a measurement of
    three rows. The standard error and the 95 % interval make that visible, which is the
    difference between "0.62" and "0.62, 95 % CI 0.31-0.93".
    """
    block: dict[str, float] = {f"mean_{key}": mean(values)}
    if len(values) > 1:
        error = stdev(values) / math.sqrt(len(values))
        block[f"stderr_{key}"] = error
        block[f"ci95_low_{key}"] = block[f"mean_{key}"] - 1.96 * error
        block[f"ci95_high_{key}"] = block[f"mean_{key}"] + 1.96 * error
    if key.endswith("_ms"):
        ordered = sorted(values)
        block[f"p50_{key}"] = _percentile(ordered, 0.5)
        block[f"p95_{key}"] = _percentile(ordered, 0.95)
    return block


# The keys a judge model produces. They are the only ones whose absence can mean "the
# judge failed" rather than "the row did not carry the input".
JUDGE_METRIC_KEYS = frozenset(
    {
        "context_precision",
        "context_recall",
        "context_entity_recall",
        "faithfulness",
        "answer_correctness",
        "accuracy",
        "semantic_similarity",
        "factual_correctness",
        "bleu",
        "rouge",
        "chrf",
        "answer_relevancy",
        "context_relevance",
        "response_groundedness",
        "context_utilization",
        "noise_sensitivity_relevant",
        "noise_sensitivity_irrelevant",
        "conversation_completeness",
        "conversation_relevancy",
        "knowledge_retention",
    }
)


def judge_health(items: list, coverage: dict[str, dict[str, int]]) -> dict[str, object]:
    """How many judge calls failed, and the share of judge metrics that failed.

    A failed call is stored as `judge_timeout`/`judge_error` in a row's `skipped` map. The
    rate divides them by the judge metrics that did score plus those that failed, so a run
    where half the judge graded silently disappeared reads as 0.5 instead of looking clean.
    """
    failures = 0
    for item in items:
        for attr in ("retrieval_metrics", "rerank_metrics", "generation_metrics"):
            for reason in ((getattr(item, attr) or {}).get("skipped") or {}).values():
                if str(reason).startswith("judge_"):
                    failures += 1
    scored = sum(
        count
        for stage in coverage.values()
        for key, count in stage.items()
        if key in JUDGE_METRIC_KEYS
    )
    total = failures + scored
    return {
        "judge_failures": failures,
        "judge_error_rate": (failures / total) if total else None,
    }


class EvaluationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_dataset(self, dataset_id: uuid.UUID) -> GoldenDataset | None:
        return self._session.get(GoldenDataset, dataset_id)

    def get_dataset_by_name(self, name: str) -> GoldenDataset | None:
        return (
            self._session.query(GoldenDataset)
            .filter(GoldenDataset.name == name)
            .one_or_none()
        )

    def list_datasets(self, limit: int = 50) -> list[GoldenDataset]:
        return (
            self._session.query(GoldenDataset)
            .order_by(GoldenDataset.created_at.desc())
            .limit(limit)
            .all()
        )

    def count_dataset_items(self, dataset_id: uuid.UUID) -> int:
        return (
            self._session.query(GoldenDatasetItem)
            .filter(GoldenDatasetItem.dataset_id == dataset_id)
            .count()
        )

    def delete_dataset(self, dataset_id: uuid.UUID) -> None:
        """Wipe a dataset and cascade-related runs/run-items."""
        run_ids = [
            row[0]
            for row in self._session.query(EvaluationRun.id)
            .filter(EvaluationRun.dataset_id == dataset_id)
            .all()
        ]
        if run_ids:
            self._session.query(EvaluationRunItem).filter(
                EvaluationRunItem.run_id.in_(run_ids)
            ).delete(synchronize_session=False)
            self._session.query(EvaluationRun).filter(
                EvaluationRun.id.in_(run_ids)
            ).delete(synchronize_session=False)

        item_ids = [
            row[0]
            for row in self._session.query(GoldenDatasetItem.id)
            .filter(GoldenDatasetItem.dataset_id == dataset_id)
            .all()
        ]
        if item_ids:
            self._session.query(EvaluationRunItem).filter(
                EvaluationRunItem.dataset_item_id.in_(item_ids)
            ).delete(synchronize_session=False)
            self._session.query(GoldenDatasetItem).filter(
                GoldenDatasetItem.id.in_(item_ids)
            ).delete(synchronize_session=False)

        dataset = self.get_dataset(dataset_id)
        if dataset:
            self._session.delete(dataset)
            self._session.flush()

    def _run_matches_dataset(self, dataset_id: uuid.UUID):
        """Primary dataset match, or a paired run that also scored this dataset."""
        return or_(
            EvaluationRun.dataset_id == dataset_id,
            EvaluationRun.config["paired_dataset_id"].as_string() == str(dataset_id),
        )

    def count_runs_for_dataset(self, dataset_id: uuid.UUID) -> int:
        return (
            self._session.query(EvaluationRun)
            .filter(self._run_matches_dataset(dataset_id))
            .count()
        )

    def list_runs_for_dataset(
        self,
        dataset_id: uuid.UUID,
        *,
        skip: int = 0,
        limit: int = 20,
    ) -> list[EvaluationRun]:
        return (
            self._session.query(EvaluationRun)
            .filter(self._run_matches_dataset(dataset_id))
            .order_by(EvaluationRun.created_at.desc())
            .offset(max(0, skip))
            .limit(limit)
            .all()
        )

    def _run_matches_pipeline(self, pipeline_slug: str):
        """Runs created for one pipeline configuration, across all datasets."""
        return EvaluationRun.config["pipeline_slug"].as_string() == pipeline_slug

    def count_runs_for_pipeline(self, pipeline_slug: str) -> int:
        return (
            self._session.query(EvaluationRun)
            .filter(self._run_matches_pipeline(pipeline_slug))
            .count()
        )

    def list_runs_for_pipeline(
        self,
        pipeline_slug: str,
        *,
        skip: int = 0,
        limit: int = 20,
    ) -> list[EvaluationRun]:
        return (
            self._session.query(EvaluationRun)
            .filter(self._run_matches_pipeline(pipeline_slug))
            .order_by(EvaluationRun.created_at.desc())
            .offset(max(0, skip))
            .limit(limit)
            .all()
        )

    def list_runs_for_leaderboard(
        self,
        pipeline_slugs: list[str],
        kind: str,
    ) -> list[tuple[EvaluationRun, GoldenDataset]]:
        """Runs for a set of pipelines and one dataset kind (single or multi turn)."""
        if not pipeline_slugs:
            return []
        return (
            self._session.query(EvaluationRun, GoldenDataset)
            .join(GoldenDataset, GoldenDataset.id == EvaluationRun.dataset_id)
            .filter(
                GoldenDataset.kind == kind,
                EvaluationRun.config["pipeline_slug"].as_string().in_(pipeline_slugs),
            )
            .order_by(EvaluationRun.created_at.desc())
            .all()
        )

    def run_dataset_ids(self, run: EvaluationRun) -> list[uuid.UUID]:
        """The primary dataset plus an optional paired dataset in the same run."""
        ids = [run.dataset_id]
        paired = (run.config or {}).get("paired_dataset_id")
        if paired:
            try:
                paired_id = uuid.UUID(str(paired))
            except (TypeError, ValueError):
                paired_id = None
            if paired_id and paired_id not in ids:
                ids.append(paired_id)
        return ids

    def dataset_profile_type(self, dataset_id: uuid.UUID) -> str | None:
        """`core` or `strategy` when the dataset belongs to a versioned profile."""
        from rag_db.models.synthetic_dataset import (
            SyntheticDatasetProfile,
            SyntheticDatasetVersion,
        )

        row = (
            self._session.query(SyntheticDatasetProfile.profile_type)
            .join(
                SyntheticDatasetVersion,
                SyntheticDatasetVersion.profile_id == SyntheticDatasetProfile.id,
            )
            .join(GoldenDataset, GoldenDataset.version_id == SyntheticDatasetVersion.id)
            .filter(GoldenDataset.id == dataset_id)
            .first()
        )
        return str(row[0]) if row and row[0] else None

    def list_run_items(self, run_id: uuid.UUID) -> list[EvaluationRunItem]:
        return (
            self._session.query(EvaluationRunItem)
            .filter(EvaluationRunItem.run_id == run_id)
            .order_by(EvaluationRunItem.created_at.asc())
            .all()
        )

    def list_run_item_metrics(self, run_id: uuid.UUID) -> list[SimpleNamespace]:
        """The three metric blocks of every row, without the chunk payloads.

        `list_run_items` returns whole rows, and `retrieved_chunks` / `reranked_chunks` hold
        the full text of every passage the retrieval returned. The stage reading needs three
        metric columns and nothing else, and the run route is polled every few seconds while
        a run works, so reading the chunks there is a large payload per poll for data the
        caller discards.
        """
        rows = (
            self._session.query(
                EvaluationRunItem.retrieval_metrics,
                EvaluationRunItem.rerank_metrics,
                EvaluationRunItem.generation_metrics,
            )
            .filter(EvaluationRunItem.run_id == run_id)
            .order_by(EvaluationRunItem.created_at.asc())
            .all()
        )
        return [
            SimpleNamespace(
                retrieval_metrics=row[0],
                rerank_metrics=row[1],
                generation_metrics=row[2],
            )
            for row in rows
        ]

    def completed_metric_blocks(self, run_id: uuid.UUID) -> dict[str, dict[str, dict]]:
        """Return stored metric blocks for every completed row, keyed by dataset item id."""
        rows = (
            self._session.query(
                EvaluationRunItem.dataset_item_id,
                EvaluationRunItem.retrieval_metrics,
                EvaluationRunItem.rerank_metrics,
                EvaluationRunItem.generation_metrics,
            )
            .filter(EvaluationRunItem.run_id == run_id, EvaluationRunItem.status == "completed")
            .all()
        )
        blocks: dict[str, dict[str, dict]] = {}
        for item_id, retrieval, rerank, generation in rows:
            blocks[str(item_id)] = {
                "retrieval": retrieval or {},
                "reranker": rerank or {},
                "generation": generation or {},
            }
        return blocks

    def import_dataset(
        self,
        *,
        name: str,
        description: str | None,
        items: list[dict],
        kind: str = "single_turn",
        replace: bool = False,
    ) -> GoldenDataset:
        existing = self.get_dataset_by_name(name)
        if existing:
            if not replace:
                raise ValueError(f"Dataset '{name}' already exists")
            self.delete_dataset(existing.id)

        dataset = self.create_dataset(name=name, description=description, kind=kind)
        for item in items:
            self.add_dataset_item(
                dataset.id,
                question=item["question"],
                ground_truth_answer=item.get("ground_truth_answer"),
                expected_sources=item.get("expected_sources") or [],
                reference_contexts=item.get("reference_contexts") or [],
                turns=item.get("turns") or None,
                metadata=item.get("metadata") or {},
            )
        return dataset

    def get_dataset_item(self, item_id: uuid.UUID) -> GoldenDatasetItem | None:
        return self._session.get(GoldenDatasetItem, item_id)

    def list_dataset_items(self, dataset_id: uuid.UUID) -> list[GoldenDatasetItem]:
        return (
            self._session.query(GoldenDatasetItem)
            .filter(GoldenDatasetItem.dataset_id == dataset_id)
            # Insertion order. `created_at` is set per row, so an edit cannot move a row.
            .order_by(GoldenDatasetItem.created_at, GoldenDatasetItem.id)
            .all()
        )

    def source_session_ids(self, dataset_id: uuid.UUID) -> set[str]:
        """The chat sessions already turned into rows of this dataset (Dataset Feedback)."""
        column = GoldenDatasetItem.metadata_["source_session_id"].as_string()
        rows = (
            self._session.query(column)
            .filter(GoldenDatasetItem.dataset_id == dataset_id, column.is_not(None))
            .all()
        )
        return {row[0] for row in rows}

    def create_run(self, dataset_id: uuid.UUID, config: dict) -> EvaluationRun:
        run = EvaluationRun(dataset_id=dataset_id, status="queued", config=config)
        self._session.add(run)
        self._session.flush()
        return run

    def get_run(self, run_id: uuid.UUID) -> EvaluationRun | None:
        return self._session.get(EvaluationRun, run_id)

    def mark_run_running(self, run_id: uuid.UUID) -> None:
        run = self.get_run(run_id)
        if run:
            run.status = "running"
            run.started_at = datetime.now(timezone.utc)
            self._session.flush()

    def mark_run_completed(self, run_id: uuid.UUID, aggregate_metrics: dict) -> None:
        run = self.get_run(run_id)
        if run:
            run.status = "completed"
            run.aggregate_metrics = aggregate_metrics
            run.completed_at = datetime.now(timezone.utc)
            self._session.flush()

    def mark_run_failed(self, run_id: uuid.UUID, error: str) -> None:
        run = self.get_run(run_id)
        if run:
            run.status = "failed"
            run.aggregate_metrics = {"error": error}
            run.completed_at = datetime.now(timezone.utc)
            self._session.flush()

    def get_run_progress(self, run_id: uuid.UUID) -> dict[str, int]:
        run = self.get_run(run_id)
        if not run:
            return {"items_total": 0, "items_completed": 0, "items_failed": 0}

        sample = (run.config or {}).get("sample_size")
        items_total = 0
        for dataset_id in self.run_dataset_ids(run):
            count = self.count_dataset_items(dataset_id)
            # A sampled run scores fewer rows than the set holds. In a paired run the
            # sample applies to each profile, so each dataset contributes its own total.
            if sample:
                count = min(count, int(sample))
            items_total += count
        rows = (
            self._session.query(EvaluationRunItem.status)
            .filter(EvaluationRunItem.run_id == run_id)
            .all()
        )
        completed = sum(1 for (status,) in rows if status == "completed")
        failed = sum(1 for (status,) in rows if status == "failed")
        return {
            "items_total": items_total,
            "items_completed": completed,
            "items_failed": failed,
        }

    def create_run_item(self, run_id: uuid.UUID, dataset_item_id: uuid.UUID) -> EvaluationRunItem:
        item = EvaluationRunItem(
            run_id=run_id,
            dataset_item_id=dataset_item_id,
            status="pending",
        )
        self._session.add(item)
        self._session.flush()
        return item

    def save_run_item_result(
        self,
        item_id: uuid.UUID,
        *,
        retrieved_chunks: list,
        retrieval_metrics: dict,
        reranked_chunks: list,
        rerank_metrics: dict,
        generated_answer: str,
        generation_metrics: dict,
        generated_turns: list | None = None,
    ) -> None:
        item = self._session.get(EvaluationRunItem, item_id)
        if not item:
            return
        item.status = "completed"
        item.retrieved_chunks = strip_null_bytes(retrieved_chunks)
        item.retrieval_metrics = strip_null_bytes(retrieval_metrics)
        item.reranked_chunks = strip_null_bytes(reranked_chunks)
        item.rerank_metrics = strip_null_bytes(rerank_metrics)
        item.generated_answer = strip_null_bytes(generated_answer)
        item.generation_metrics = strip_null_bytes(generation_metrics)
        item.generated_turns = strip_null_bytes(generated_turns or [])
        self._session.flush()

    def fail_run_item(self, item_id: uuid.UUID, error: str) -> None:
        item = self._session.get(EvaluationRunItem, item_id)
        if item:
            item.status = "failed"
            item.error_message = error
            self._session.flush()

    def aggregate_run_metrics(self, run_id: uuid.UUID) -> dict:
        """Average KPIs grouped by stage, with run config alongside."""
        run = self.get_run(run_id)
        items = (
            self._session.query(EvaluationRunItem)
            .filter(EvaluationRunItem.run_id == run_id, EvaluationRunItem.status == "completed")
            .all()
        )
        if not items:
            return {
                "retrieval": {},
                "reranker": {},
                "generation": {},
                "categories": {},
                "scopes": {},
                "item_count": 0,
                "judge_failures": 0,
                "judge_error_rate": None,
                "config": (run.config if run else {}) or {},
            }

        stage_blocks = {
            "retrieval": "retrieval_metrics",
            "reranker": "rerank_metrics",
            "generation": "generation_metrics",
        }
        grouped: dict[str, dict[str, float]] = {
            "retrieval": {},
            "reranker": {},
            "generation": {},
        }

        # How many rows each metric could score. A mean of 2 rows and a mean of 40 read the
        # same without it.
        coverage: dict[str, dict[str, int]] = {"retrieval": {}, "reranker": {}, "generation": {}}

        for stage, attr in stage_blocks.items():
            keys: set[str] = set()
            for item in items:
                block = getattr(item, attr) or {}
                keys.update(k for k, v in block.items() if isinstance(v, (int, float)))
            for key in keys:
                values = [
                    float((getattr(item, attr) or {}).get(key))
                    for item in items
                    if isinstance((getattr(item, attr) or {}).get(key), (int, float))
                ]
                if values:
                    grouped[stage].update(_mean_coverage_percentiles(values, key))
                    coverage[stage][key] = len(values)
            skipped_union: dict[str, str] = {}
            for item in items:
                for key, reason in ((getattr(item, attr) or {}).get("skipped") or {}).items():
                    skipped_union.setdefault(key, reason)
            if skipped_union:
                grouped[stage]["skipped"] = skipped_union

        # A single mean hides the case this breakdown exists for: a strategy that is strong
        # on single-hop lookups and weak on multi-hop reasoning scores the same overall as
        # one that is merely mediocre everywhere. Grouping by the dataset's own question_type
        # shows which kind of question failed. The block shape matches the top-level one, and
        # matches what the page already reads.
        category_of = self._category_by_item_id(items)
        categories: dict[str, dict] = {}
        for category in sorted(set(category_of.values())):
            subset = [i for i in items if category_of.get(i.dataset_item_id) == category]
            block: dict[str, dict] = {"retrieval": {}, "reranker": {}, "generation": {}}
            block_coverage: dict[str, dict[str, int]] = {
                "retrieval": {},
                "reranker": {},
                "generation": {},
            }
            for stage, attr in stage_blocks.items():
                keys: set[str] = set()
                for item in subset:
                    keys.update(
                        k for k, v in (getattr(item, attr) or {}).items()
                        if isinstance(v, (int, float))
                    )
                for key in keys:
                    values = [
                        float((getattr(item, attr) or {}).get(key))
                        for item in subset
                        if isinstance((getattr(item, attr) or {}).get(key), (int, float))
                    ]
                    if values:
                        block[stage].update(_mean_coverage_percentiles(values, key))
                        block_coverage[stage][key] = len(values)
                skipped_union: dict[str, str] = {}
                for item in subset:
                    for key, reason in ((getattr(item, attr) or {}).get("skipped") or {}).items():
                        skipped_union.setdefault(key, reason)
                if skipped_union:
                    block[stage]["skipped"] = skipped_union
            block["coverage"] = block_coverage
            block["item_count"] = len(subset)
            categories[category] = block

        # A paired run scores the Core profile and a strategy profile together. Keep the
        # two cohorts separately readable instead of blending them into one mean.
        scopes: dict[str, dict] = {}
        if (run.config or {}).get("paired_dataset_id"):
            item_ids = [i.dataset_item_id for i in items]
            dataset_of = dict(
                self._session.query(GoldenDatasetItem.id, GoldenDatasetItem.dataset_id)
                .filter(GoldenDatasetItem.id.in_(item_ids))
                .all()
            )
            config_scopes = (run.config or {}).get("dataset_scopes") or {}
            primary_dataset = str((run.config or {}).get("dataset_id") or run.dataset_id)

            def scope_of(item: EvaluationRunItem) -> str:
                dataset_id = dataset_of.get(item.dataset_item_id)
                explicit = config_scopes.get(str(dataset_id)) if dataset_id else None
                if explicit:
                    return str(explicit)
                if dataset_id and str(dataset_id) == primary_dataset:
                    return "strategy"
                return "core"

            for scope in sorted({scope_of(item) for item in items}):
                subset = [item for item in items if scope_of(item) == scope]
                block: dict[str, dict] = {"retrieval": {}, "reranker": {}, "generation": {}}
                block_coverage: dict[str, dict[str, int]] = {
                    "retrieval": {},
                    "reranker": {},
                    "generation": {},
                }
                for stage, attr in stage_blocks.items():
                    keys: set[str] = set()
                    for item in subset:
                        keys.update(
                            k for k, v in (getattr(item, attr) or {}).items()
                            if isinstance(v, (int, float))
                        )
                    for key in keys:
                        values = [
                            float((getattr(item, attr) or {}).get(key))
                            for item in subset
                            if isinstance((getattr(item, attr) or {}).get(key), (int, float))
                        ]
                        if values:
                            block[stage].update(_mean_coverage_percentiles(values, key))
                            block_coverage[stage][key] = len(values)
                    skipped_union: dict[str, str] = {}
                    for item in subset:
                        for key, reason in ((getattr(item, attr) or {}).get("skipped") or {}).items():
                            skipped_union.setdefault(key, reason)
                    if skipped_union:
                        block[stage]["skipped"] = skipped_union
                block["coverage"] = block_coverage
                block["item_count"] = len(subset)
                scopes[scope] = block

        return {
            **grouped,
            "coverage": coverage,
            "categories": categories,
            "scopes": scopes,
            "item_count": len(items),
            **judge_health(items, coverage),
            "config": (run.config if run else {}) or {},
        }

    def _category_by_item_id(self, items: list[EvaluationRunItem]) -> dict[uuid.UUID, str]:
        """The dataset row's `question_type`, falling back to `category`.

        Rows with neither are left out rather than grouped under a made-up label.
        """
        item_ids = [i.dataset_item_id for i in items]
        if not item_ids:
            return {}
        rows = (
            self._session.query(GoldenDatasetItem.id, GoldenDatasetItem.metadata_)
            .filter(GoldenDatasetItem.id.in_(item_ids))
            .all()
        )
        out: dict[uuid.UUID, str] = {}
        for dataset_item_id, metadata in rows:
            meta = metadata or {}
            label = str(meta.get("question_type") or meta.get("category") or "").strip()
            if label:
                out[dataset_item_id] = label
        return out

    def create_dataset(
        self,
        name: str,
        description: str | None = None,
        *,
        kind: str = "single_turn",
        profile_id: uuid.UUID | None = None,
        storage_bucket: str | None = None,
        storage_key: str | None = None,
        original_filename: str | None = None,
        source_format: str | None = None,
        row_count: int | None = None,
    ) -> GoldenDataset:
        dataset = GoldenDataset(
            name=name,
            description=description,
            kind=kind,
            profile_id=profile_id,
            storage_bucket=storage_bucket,
            storage_key=storage_key,
            original_filename=original_filename,
            source_format=source_format,
            row_count=row_count,
        )
        self._session.add(dataset)
        self._session.flush()
        return dataset

    def add_dataset_item(
        self,
        dataset_id: uuid.UUID,
        *,
        question: str,
        ground_truth_answer: str | None,
        expected_sources: list,
        reference_contexts: list | None = None,
        turns: list | None = None,
        metadata: dict | None = None,
    ) -> GoldenDatasetItem:
        item = GoldenDatasetItem(
            dataset_id=dataset_id,
            question=question,
            ground_truth_answer=ground_truth_answer,
            expected_sources=expected_sources,
            reference_contexts=reference_contexts or [],
            turns=turns,
            metadata_=metadata or {},
            # One transaction gives every row the same `now()`, which leaves the order
            # undefined and lets an edited row jump in the file. This fixes it per row.
            created_at=datetime.now(timezone.utc),
        )
        self._session.add(item)
        self._session.flush()
        return item

    def list_recent_run_stats(self, limit: int = 20) -> list[EvaluationRun]:
        return (
            self._session.query(EvaluationRun)
            .order_by(EvaluationRun.created_at.desc())
            .limit(limit)
            .all()
        )
