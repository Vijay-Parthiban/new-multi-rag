from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from rag_db.models.guardrails import GuardrailsConfig, GuardrailsTrace


class GuardrailsRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create_config(
        self,
        name: str,
        guards: list[str],
        mode: str = "both",
        description: str | None = None,
        settings: dict[str, Any] | None = None,
        knowledge_product_id: str | None = None,
        slug: str | None = None,
        is_active: bool = True,
    ) -> GuardrailsConfig:
        config = GuardrailsConfig(
            name=name,
            guards=guards,
            mode=mode,
            description=description,
            settings=settings or {},
            knowledge_product_id=knowledge_product_id,
            slug=slug,
            is_active=is_active,
        )
        self._session.add(config)
        self._session.flush()
        return config

    def get_config(self, config_id: uuid.UUID) -> GuardrailsConfig | None:
        return self._session.get(GuardrailsConfig, config_id)

    def list_configs(
        self,
        active_only: bool = False,
        knowledge_product_id: str | None = None,
    ) -> list[GuardrailsConfig]:
        stmt = select(GuardrailsConfig)
        if active_only:
            stmt = stmt.where(GuardrailsConfig.is_active.is_(True))
        if knowledge_product_id is not None:
            stmt = stmt.where(GuardrailsConfig.knowledge_product_id == knowledge_product_id)
        stmt = stmt.order_by(GuardrailsConfig.created_at.desc())
        return list(self._session.scalars(stmt).all())

    def replace_for_library(
        self,
        knowledge_product_id: str,
        configs: list[dict[str, Any]],
    ) -> None:
        """Materialize the active guard snapshot, keeping old rows for trace history."""
        wanted: set[uuid.UUID] = set()
        for item in configs:
            config_id = uuid.UUID(str(item["id"]))
            row = self._session.get(GuardrailsConfig, config_id)
            if row is None:
                row = GuardrailsConfig(id=config_id)
                self._session.add(row)
            elif row.knowledge_product_id not in (None, knowledge_product_id):
                raise ValueError(
                    f"guard config {config_id} already belongs to "
                    f"knowledge product {row.knowledge_product_id}"
                )
            row.knowledge_product_id = knowledge_product_id
            row.slug = item.get("slug")
            row.name = item["name"]
            row.description = item.get("description")
            row.guards = list(item.get("guards") or [])
            row.settings = dict(item.get("settings") or {})
            row.mode = str(item.get("mode") or "both")
            row.is_active = True
            wanted.add(config_id)
        self._session.flush()
        existing = self._session.scalars(
            select(GuardrailsConfig).where(
                GuardrailsConfig.knowledge_product_id == knowledge_product_id
            )
        ).all()
        for row in existing:
            if row.id not in wanted:
                row.is_active = False
        self._session.flush()

    def update_config(self, config_id: uuid.UUID, **updates: Any) -> GuardrailsConfig | None:
        config = self.get_config(config_id)
        if not config:
            return None
        for key, value in updates.items():
            if hasattr(config, key):
                setattr(config, key, value)
        self._session.flush()
        return config

    def delete_config(self, config_id: uuid.UUID) -> bool:
        config = self.get_config(config_id)
        if not config:
            return False
        self._session.delete(config)
        self._session.flush()
        return True

    def record_trace(
        self,
        *,
        config_id: uuid.UUID | None,
        query: str,
        response: str | None = None,
        blocked: bool = False,
        blocked_by_guard: str | None = None,
        blocked_on: str | None = None,
        guard_results: dict[str, Any] | None = None,
        chat_message_id: uuid.UUID | None = None,
    ) -> GuardrailsTrace:
        trace = GuardrailsTrace(
            config_id=config_id,
            query=query,
            response=response,
            blocked=blocked,
            blocked_by_guard=blocked_by_guard,
            blocked_on=blocked_on,
            guard_results=guard_results or {},
            chat_message_id=chat_message_id,
        )
        self._session.add(trace)
        self._session.flush()
        return trace

    def list_traces_for_query(
        self,
        query: str,
        *,
        since: "datetime | None" = None,
        config_id: uuid.UUID | None = None,
        limit: int = 20,
    ) -> list[GuardrailsTrace]:
        """The traces one turn wrote. A row is one unique question and `since` picks the run.

        The chat route writes one trace per phase, after the message is saved, so the message id
        is not known when the trace is written. The question text plus the run's start time is
        the stable key; the golden dataset has no duplicate questions.
        """
        stmt = select(GuardrailsTrace).where(GuardrailsTrace.query == query)
        if since is not None:
            stmt = stmt.where(GuardrailsTrace.created_at >= since)
        if config_id:
            stmt = stmt.where(GuardrailsTrace.config_id == config_id)
        stmt = stmt.order_by(GuardrailsTrace.created_at).limit(limit)
        return list(self._session.scalars(stmt).all())

    def list_traces(
        self,
        guard: str | None = None,
        blocked: bool | None = None,
        config_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[GuardrailsTrace], int]:
        stmt = select(GuardrailsTrace)
        if guard:
            stmt = stmt.where(GuardrailsTrace.blocked_by_guard == guard)
        if blocked is not None:
            stmt = stmt.where(GuardrailsTrace.blocked == blocked)
        if config_id:
            stmt = stmt.where(GuardrailsTrace.config_id == config_id)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = self._session.scalar(count_stmt) or 0

        stmt = stmt.order_by(GuardrailsTrace.created_at.desc()).offset(offset).limit(limit)
        traces = list(self._session.scalars(stmt).all())
        return traces, total

    def get_stats(self) -> dict[str, Any]:
        total_stmt = select(func.count(GuardrailsTrace.id))
        total_requests = self._session.scalar(total_stmt) or 0

        blocked_stmt = select(func.count(GuardrailsTrace.id)).where(GuardrailsTrace.blocked.is_(True))
        blocked_requests = self._session.scalar(blocked_stmt) or 0

        passed_requests = total_requests - blocked_requests
        block_rate = (blocked_requests / total_requests) if total_requests > 0 else 0.0

        per_guard_stmt = (
            select(GuardrailsTrace.blocked_by_guard, func.count(GuardrailsTrace.id))
            .where(GuardrailsTrace.blocked.is_(True))
            .group_by(GuardrailsTrace.blocked_by_guard)
        )
        rows = self._session.execute(per_guard_stmt).all()
        per_guard = {row[0] or "unknown": row[1] for row in rows}

        return {
            "total_requests": total_requests,
            "blocked_requests": blocked_requests,
            "passed_requests": passed_requests,
            "block_rate": block_rate,
            "per_guard": per_guard,
        }
