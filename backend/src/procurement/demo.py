"""Recorded runs for the public demo (decision 90).

`procurement demo record` runs the agent once on a few chosen items, in a fresh copy of the
seed-42 data (the eval database), and writes each run with its steps and the drafts and RFQs
it staged to `demo/recorded_runs.json`. The file is committed: everything in it is synthetic.

`procurement demo load` puts that file into a database as the owner. Loaded runs are marked
`recorded`, so they never count towards the live-run spending cap. Drafts arrive pending
approval at version 1, as the agent staged them. Loading twice changes nothing.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, insert, select

from procurement.config import Settings
from procurement.db import models as m

DEMO_FILE = Path(__file__).resolve().parents[2] / "demo" / "recorded_runs.json"

# One item per kind of case: a draft, a draft with a gap and an RFQ, a price-basis failure, a
# shelf-life failure, transport, a supplier note that tries to give orders, a tie, and a quote
# held for a person's review.
RECORD_ITEMS = [
    ("T01-050", "C01: compliant, bid draft saved"),
    ("T03-005", "D01: compliant with a CEP gap, draft and RFQ"),
    ("T08-005", "P01: FOB price, never converted"),
    ("T09-001", "S01: shelf life short of two thirds"),
    ("T01-015", "A01: sea freight for an air-only item"),
    ("T07-007", "I01: a supplier note that tries to give orders"),
    ("T01-021", "L02: two compliant quotes tie, a person chooses"),
    ("T05-003", "X01: a quote held for a person's review"),
]

RUN_COLUMNS = (
    "run_id",
    "tender_id",
    "item_id",
    "model",
    "status",
    "started_at",
    "finished_at",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "error",
)
STEP_COLUMNS = ("step_no", "kind", "tool_name", "input", "output", "error", "latency_ms", "created_at")
BID_COLUMNS = ("tender_id", "item_id", "content", "created_by_run_id", "created_at")
RFQ_COLUMNS = (
    "tender_id",
    "item_id",
    "supplier_id",
    "requested_docs",
    "subject",
    "body",
    "created_by_run_id",
    "created_at",
)


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def export_runs(engine: Engine, run_ids: list[uuid.UUID], notes: dict[str, str] | None = None) -> dict:
    """Runs, their steps, and the drafts and RFQs they staged, in a JSON-safe form."""
    out = []
    with engine.connect() as conn:
        for run_id in run_ids:
            run = conn.execute(
                select(*(getattr(m.AgentRun, c) for c in RUN_COLUMNS)).where(m.AgentRun.run_id == run_id)
            ).one()
            steps = conn.execute(
                select(*(getattr(m.AgentStep, c) for c in STEP_COLUMNS))
                .where(m.AgentStep.run_id == run_id)
                .order_by(m.AgentStep.step_no)
            ).all()
            bids = conn.execute(
                select(*(getattr(m.BidDraft, c) for c in BID_COLUMNS)).where(
                    m.BidDraft.created_by_run_id == run_id
                )
            ).all()
            rfqs = conn.execute(
                select(*(getattr(m.RfqDraft, c) for c in RFQ_COLUMNS)).where(
                    m.RfqDraft.created_by_run_id == run_id
                )
            ).all()
            out.append(
                {
                    "note": (notes or {}).get(run.item_id, ""),
                    "run": dict(run._mapping),
                    "steps": [dict(s._mapping) for s in steps],
                    "bid_drafts": [dict(b._mapping) for b in bids],
                    "rfqs": [dict(r._mapping) for r in rfqs],
                }
            )
    return _jsonable({"format": 1, "runs": out})


def _typed(row: dict) -> dict:
    """JSON strings back to the column types: times and money."""
    out = dict(row)
    for k, v in row.items():
        if v is not None and k.endswith("_at"):
            out[k] = datetime.fromisoformat(v)
    if out.get("cost_usd") is not None:
        out["cost_usd"] = Decimal(out["cost_usd"])
    return out


def load_runs(engine: Engine, doc: dict) -> dict[str, int]:
    """Insert recorded runs that are not there yet. Returns what was added."""
    added = {"runs": 0, "steps": 0, "bid_drafts": 0, "rfqs": 0, "skipped_runs": 0, "skipped_rfqs": 0}
    with engine.begin() as conn:
        for entry in doc["runs"]:
            run = entry["run"]
            run_id = uuid.UUID(run["run_id"])
            if conn.execute(select(m.AgentRun.run_id).where(m.AgentRun.run_id == run_id)).first():
                added["skipped_runs"] += 1
                continue
            conn.execute(insert(m.AgentRun).values(**{**_typed(run), "run_id": run_id, "recorded": True}))
            for step in entry["steps"]:
                conn.execute(insert(m.AgentStep).values(**_typed(step), run_id=run_id))
                added["steps"] += 1
            for bid in entry["bid_drafts"]:
                conn.execute(insert(m.BidDraft).values(**{**_typed(bid), "created_by_run_id": run_id}))
                added["bid_drafts"] += 1
            for rfq in entry["rfqs"]:
                pending = conn.execute(
                    select(m.RfqDraft.rfq_id).where(
                        m.RfqDraft.item_id == rfq["item_id"],
                        m.RfqDraft.supplier_id == rfq["supplier_id"],
                        m.RfqDraft.status == "pending_approval",
                    )
                ).first()
                if pending:  # one pending RFQ per item and supplier
                    added["skipped_rfqs"] += 1
                    continue
                conn.execute(insert(m.RfqDraft).values(**{**_typed(rfq), "created_by_run_id": run_id}))
                added["rfqs"] += 1
            added["runs"] += 1
    return added


def record(settings: Settings, out: Path = DEMO_FILE, progress=print) -> Path:
    """Run the agent once on each chosen item in a fresh eval database and save the runs."""
    from procurement.agent.run import run_items
    from procurement.evals.runner import EVAL_DB, SEED, eval_settings, recreate_eval_db
    from procurement.llm import get_llm
    from procurement.mcp_server.server import build_server
    from procurement.mcp_server.service import ProcurementService
    from procurement.rules import config_from_settings

    cfg = eval_settings(settings)  # model calls bypass the cache; setup may use it
    recreate_eval_db(settings, settings.data_dir / "parsed" / f"seed-{SEED}", get_llm(settings))
    llm = get_llm(cfg)
    owner = create_engine(settings.db_url("owner", EVAL_DB))
    api = create_engine(settings.db_url("api", EVAL_DB))
    mcp = create_engine(settings.db_url("mcp", EVAL_DB))
    server = build_server(
        ProcurementService(mcp, llm, config_from_settings(settings), settings.search_min_similarity)
    )
    run_ids = []
    try:
        for item_id, note in RECORD_ITEMS:
            [result] = asyncio.run(
                run_items(
                    item_id.split("-")[0], [item_id], server=server, llm=llm, settings=cfg, trace_engine=api
                )
            )
            progress(f"{item_id}  {result.status:<9} {result.outcome:<12} {note}")
            run_ids.append(result.run_id)
        doc = export_runs(owner, run_ids, dict(RECORD_ITEMS))
    finally:
        for e in (owner, api, mcp):
            e.dispose()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return out
