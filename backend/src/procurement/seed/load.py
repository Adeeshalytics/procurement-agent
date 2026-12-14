"""Load a dataset (generator ground truth or parsed tenders) into PostgreSQL in one transaction.

The load replaces all reference and tender data. It refuses to run if any drafts,
approvals or agent runs exist, so it can never silently discard workflow history.
"""

import json
from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import Connection, Engine, func, insert, select, update

from procurement.db import models as m
from procurement.generator.schema import Parties, QuoteRec, TenderRec

LOAD_ORDER = (
    m.Material,
    m.Manufacturer,
    m.Supplier,
    m.Certificate,
    m.SupplyHistory,
    m.Tender,
    m.TenderChunk,
    m.TenderItem,
    m.Requirement,
    m.DocumentRule,
    m.Quote,
)
WORKFLOW = (m.BidDraft, m.RfqDraft, m.Approval, m.AgentStep, m.AgentRun)


class WorkflowDataExists(RuntimeError):
    pass


def read_dataset(dataset_dir: Path) -> tuple[dict, Parties, list[TenderRec], list[QuoteRec]]:
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    parties = Parties.model_validate_json((dataset_dir / "parties.json").read_text(encoding="utf-8"))
    tenders = [
        TenderRec.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted((dataset_dir / "tenders").glob("*.json"))
    ]
    quotes = TypeAdapter(list[QuoteRec]).validate_json(
        (dataset_dir / "quotes.json").read_text(encoding="utf-8")
    )
    return manifest, parties, tenders, quotes


def _clear(conn: Connection) -> None:
    for model in WORKFLOW:
        if conn.execute(select(func.count()).select_from(model)).scalar_one():
            raise WorkflowDataExists(
                f"{model.__tablename__} has rows; the seed loader will not replace data under existing "
                "drafts, approvals or agent runs"
            )
    for model in reversed(LOAD_ORDER):
        conn.execute(model.__table__.delete())


def table_counts(conn: Connection) -> dict[str, int]:
    return {
        model.__tablename__: conn.execute(select(func.count()).select_from(model)).scalar_one()
        for model in LOAD_ORDER
    }


def load_dataset(engine: Engine, dataset_dir: Path, data_root: Path) -> dict[str, int]:
    _manifest, parties, tenders, quotes = read_dataset(dataset_dir)
    rows: dict[type, list[dict]] = {model: [] for model in LOAD_ORDER}

    rows[m.Material] = [r.model_dump() for r in parties.materials]
    rows[m.Manufacturer] = [r.model_dump() for r in parties.manufacturers]
    rows[m.Supplier] = [r.model_dump() for r in parties.suppliers]
    rows[m.Certificate] = [r.model_dump() for r in parties.certificates]
    rows[m.SupplyHistory] = [r.model_dump() for r in parties.supply_history]

    overrides: list[dict] = []
    for t in tenders:
        pdf_path = (dataset_dir / t.pdf_file).resolve()
        try:
            stored_path = pdf_path.relative_to(data_root.resolve()).as_posix()
        except ValueError:
            stored_path = pdf_path.as_posix()
        rows[m.Tender].append(
            {
                "tender_id": t.tender_id,
                "reference": t.reference,
                "title": t.title,
                "buyer_name": t.buyer_name,
                "issued_on": t.issued_on,
                "closing_date": t.closing_date,
                "form_validity_date": t.form_validity_date,
                "layout_variant": t.layout_variant,
                "data_source": t.data_source,
                "pdf_path": stored_path,
            }
        )
        for c in t.clauses:
            rows[m.TenderChunk].append(
                {
                    "tender_id": t.tender_id,
                    "section": c.section,
                    "clause_no": c.clause_no,
                    "heading": c.heading,
                    "text": c.text,
                    "page": c.page,
                    "amends_section": c.amends[0] if c.amends else None,
                    "amends_clause_no": c.amends[1] if c.amends else None,
                }
            )
        item_ids = {i.item_no: i.item_id for i in t.items}
        for i in t.items:
            rows[m.TenderItem].append(
                {
                    "item_id": i.item_id,
                    "tender_id": t.tender_id,
                    "item_no": i.item_no,
                    "material_name": i.material_name,
                    "pharmacopoeia_grade": i.pharmacopoeia_grade,
                    "material_key": i.material_key,
                    "category": i.category,
                    "specs_json": i.specs,
                    "pack_size": i.pack_size,
                    "quantity_kg": i.quantity_kg,
                    "delivery_splits": [s.model_dump(mode="json") for s in i.delivery_splits],
                    "transport_mode": i.transport_mode,
                    "min_shelf_life_years": i.min_shelf_life_years,
                    "sample_qty_g": i.sample_qty_g,
                    "validation_status": i.validation_status,
                    "validation_notes": i.validation_notes,
                }
            )
        for r in t.requirements:
            rows[m.Requirement].append(
                {
                    "requirement_id": r.requirement_id,
                    "tender_id": t.tender_id,
                    "item_id": item_ids[r.item_no] if r.item_no is not None else None,
                    "kind": r.kind,
                    "params": r.params,
                    "due_stage": r.due_stage,
                    "section": r.section,
                    "clause_no": r.clause_no,
                    "overridden_by": None,  # set after all rows exist
                }
            )
            if r.overridden_by:
                overrides.append({"rid": r.requirement_id, "by": r.overridden_by})
        for d in t.document_rules:
            rows[m.DocumentRule].append({"tender_id": t.tender_id, **d.model_dump()})
    rows[m.Quote] = [q.model_dump() for q in quotes]

    with engine.begin() as conn:
        _clear(conn)
        for model in LOAD_ORDER:
            if rows[model]:
                conn.execute(insert(model), rows[model])
        for o in overrides:
            conn.execute(
                update(m.Requirement)
                .where(m.Requirement.requirement_id == o["rid"])
                .values(overridden_by=o["by"])
            )
        return table_counts(conn)
