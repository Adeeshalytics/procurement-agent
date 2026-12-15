"""Run and step records in agent_runs / agent_steps, written with the API database role."""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, func, select, update

from procurement.db import models as m

MAX_TEXT = 200_000  # characters kept per step input or output


def _jsonable(value: Any) -> Any:
    text = json.dumps(value, default=str)
    if len(text) > MAX_TEXT:
        return {"truncated": True, "preview": text[:MAX_TEXT]}
    return json.loads(text)


class Tracer:
    def __init__(self, engine: Engine):
        self.engine = engine

    def start(
        self, tender_id: str, item_id: str | None, model: str, *, run_id: uuid.UUID | None = None
    ) -> uuid.UUID:
        values = {"tender_id": tender_id, "item_id": item_id, "model": model}
        if run_id is not None:
            values["run_id"] = run_id
        with self.engine.begin() as conn:
            return conn.execute(
                m.AgentRun.__table__.insert().values(**values).returning(m.AgentRun.run_id)
            ).scalar_one()

    def fail_unstarted(
        self, run_id: uuid.UUID, tender_id: str, item_id: str | None, model: str, error: str
    ) -> None:
        """Record a run that failed before its loop began (for example, MCP unreachable)."""
        with self.engine.begin() as conn:
            exists = conn.execute(select(m.AgentRun.run_id).where(m.AgentRun.run_id == run_id)).first()
            if exists is None:
                conn.execute(
                    m.AgentRun.__table__.insert().values(
                        run_id=run_id,
                        tender_id=tender_id,
                        item_id=item_id,
                        model=model,
                        status="failed",
                        finished_at=datetime.now(UTC),
                        error=error,
                    )
                )

    def step(
        self,
        run_id: uuid.UUID,
        step_no: int,
        kind: str,
        *,
        tool_name: str | None = None,
        input: Any = None,
        output: Any = None,
        error: str | None = None,
        latency_ms: int | None = None,
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                m.AgentStep.__table__.insert().values(
                    run_id=run_id,
                    step_no=step_no,
                    kind=kind,
                    tool_name=tool_name,
                    input=_jsonable(input) if input is not None else None,
                    output=_jsonable(output) if output is not None else None,
                    error=error,
                    latency_ms=latency_ms,
                )
            )

    def finish(
        self,
        run_id: uuid.UUID,
        status: str,
        *,
        input_tokens: int,
        output_tokens: int,
        cost_usd: Decimal,
        error: str | None = None,
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(m.AgentRun)
                .where(m.AgentRun.run_id == run_id)
                .values(
                    status=status,
                    finished_at=datetime.now(UTC),
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=cost_usd,
                    error=error,
                )
            )

    def staged(self, run_id: uuid.UUID) -> dict[str, list]:
        """What the run actually staged, read back from the database."""
        with self.engine.connect() as conn:
            drafts = conn.execute(
                select(m.BidDraft.draft_id, m.BidDraft.item_id, m.BidDraft.content["quote_id"].astext)
                .where(m.BidDraft.created_by_run_id == run_id)
                .order_by(m.BidDraft.draft_id)
            ).all()
            rfqs = conn.execute(
                select(m.RfqDraft.rfq_id, m.RfqDraft.supplier_id, m.RfqDraft.requested_docs)
                .where(m.RfqDraft.created_by_run_id == run_id)
                .order_by(m.RfqDraft.rfq_id)
            ).all()
        return {
            "bid_drafts": [{"draft_id": d[0], "item_id": d[1], "quote_id": d[2]} for d in drafts],
            "rfqs": [{"rfq_id": r[0], "supplier_id": r[1], "requested_docs": list(r[2])} for r in rfqs],
        }

    def load(self, run_id: uuid.UUID) -> tuple[Any, list[Any]]:
        with self.engine.connect() as conn:
            run = conn.execute(select(m.AgentRun.__table__).where(m.AgentRun.run_id == run_id)).one_or_none()
            steps = conn.execute(
                select(m.AgentStep.__table__)
                .where(m.AgentStep.run_id == run_id)
                .order_by(m.AgentStep.step_no)
            ).all()
        return run, steps

    def count_steps(self, run_id: uuid.UUID) -> int:
        with self.engine.connect() as conn:
            return conn.execute(
                select(func.count()).select_from(m.AgentStep).where(m.AgentStep.run_id == run_id)
            ).scalar_one()
