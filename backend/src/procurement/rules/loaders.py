"""Build ItemInputs from a dataset directory (ground truth or parsed) or from the database.

Both paths produce the same records, so the rules see identical inputs either way; the tests
check that.
"""

from decimal import Decimal
from pathlib import Path

from sqlalchemy import Connection, or_, select

from procurement.db import models as m
from procurement.generator.schema import (
    CertificateRec,
    DeliverySplit,
    DocumentRuleRec,
    ManufacturerRec,
    Parties,
    QuoteRec,
    RequirementRec,
    SupplyHistoryRec,
    TenderItemRec,
    TenderRec,
)
from procurement.rules.models import ItemInputs
from procurement.seed.load import read_dataset


def _pages(clauses: list[tuple[str, str, int]]) -> dict[str, int]:
    return {f"{section}|{clause_no}": page for section, clause_no, page in clauses if page}


# ------------------------------------------------------------------ dataset files


def build_inputs(
    tender: TenderRec, item: TenderItemRec, quotes: list[QuoteRec], parties: Parties
) -> ItemInputs:
    makers = {q.manufacturer_id for q in quotes}
    return ItemInputs(
        tender_id=tender.tender_id,
        closing_date=tender.closing_date,
        form_validity_date=tender.form_validity_date,
        item=item,
        requirements=[r for r in tender.requirements if r.item_no in (None, item.item_no)],
        document_rules=tender.document_rules,
        clause_pages=_pages([(c.section, c.clause_no, c.page) for c in tender.clauses]),
        quotes=sorted(quotes, key=lambda q: q.quote_id),
        manufacturers={x.manufacturer_id: x for x in parties.manufacturers},
        certificates=[c for c in parties.certificates if c.holder_manufacturer_id in makers],
        history=[h for h in parties.supply_history if h.material_key == item.material_key],
    )


def dataset_inputs(dataset_dir: Path, tender_id: str | None = None) -> dict[str, ItemInputs]:
    """ItemInputs for every quoted item of a dataset (ground truth or parsed), keyed by item_id."""
    _manifest, parties, tenders, quotes = read_dataset(dataset_dir)
    by_item: dict[str, list[QuoteRec]] = {}
    for q in quotes:
        by_item.setdefault(q.item_id, []).append(q)
    out = {}
    for t in tenders:
        if tender_id and t.tender_id != tender_id:
            continue
        for item in t.items:
            if item.item_id in by_item:
                out[item.item_id] = build_inputs(t, item, by_item[item.item_id], parties)
    return out


# ------------------------------------------------------------------ database


def quoted_item_ids(conn: Connection, tender_id: str | None = None) -> list[str]:
    stmt = select(m.Quote.item_id).distinct().order_by(m.Quote.item_id)
    if tender_id:
        stmt = stmt.where(m.Quote.tender_id == tender_id)
    return list(conn.execute(stmt).scalars())


def _plain(value):
    """Numeric columns come back padded (300.000); give the same value as the dataset files."""
    if isinstance(value, Decimal):
        return Decimal(format(value.normalize(), "f"))
    return value


def _record(model, row, **extra):
    data = {k: _plain(getattr(row, k)) for k in model.model_fields if hasattr(row, k)}
    return model(**{**data, **extra})


def db_inputs(conn: Connection, item_id: str) -> ItemInputs:
    row = conn.execute(select(m.TenderItem.__table__).where(m.TenderItem.item_id == item_id)).one_or_none()
    if row is None:
        raise LookupError(f"no tender item {item_id}")
    tender = conn.execute(select(m.Tender.__table__).where(m.Tender.tender_id == row.tender_id)).one()
    item = _record(
        TenderItemRec,
        row,
        specs=row.specs_json,
        delivery_splits=[DeliverySplit(**d) for d in row.delivery_splits],
    )
    reqs = conn.execute(
        select(m.Requirement.__table__)
        .where(m.Requirement.tender_id == tender.tender_id)
        .where(or_(m.Requirement.item_id.is_(None), m.Requirement.item_id == item_id))
        .order_by(m.Requirement.requirement_id)
    ).all()
    requirements = [_record(RequirementRec, r, item_no=item.item_no if r.item_id else None) for r in reqs]
    rules = [
        _record(DocumentRuleRec, r)
        for r in conn.execute(
            select(m.DocumentRule.__table__)
            .where(m.DocumentRule.tender_id == tender.tender_id)
            .order_by(m.DocumentRule.rule_id)
        ).all()
    ]
    clauses = conn.execute(
        select(m.TenderChunk.section, m.TenderChunk.clause_no, m.TenderChunk.page).where(
            m.TenderChunk.tender_id == tender.tender_id
        )
    ).all()
    quotes = [
        _record(QuoteRec, q)
        for q in conn.execute(
            select(m.Quote.__table__).where(m.Quote.item_id == item_id).order_by(m.Quote.quote_id)
        ).all()
    ]
    makers = sorted({q.manufacturer_id for q in quotes})
    manufacturers = {
        x.manufacturer_id: _record(ManufacturerRec, x)
        for x in conn.execute(select(m.Manufacturer.__table__).order_by(m.Manufacturer.manufacturer_id)).all()
    }
    certificates = [
        _record(CertificateRec, c)
        for c in conn.execute(
            select(m.Certificate.__table__)
            .where(m.Certificate.holder_manufacturer_id.in_(makers))
            .order_by(m.Certificate.certificate_id)
        ).all()
    ]
    history = [
        _record(SupplyHistoryRec, h)
        for h in conn.execute(
            select(m.SupplyHistory.__table__)
            .where(m.SupplyHistory.material_key == item.material_key)
            .order_by(m.SupplyHistory.history_id)
        ).all()
    ]
    return ItemInputs(
        tender_id=tender.tender_id,
        closing_date=tender.closing_date,
        form_validity_date=tender.form_validity_date,
        item=item,
        requirements=requirements,
        document_rules=rules,
        clause_pages=_pages([tuple(c) for c in clauses]),
        quotes=quotes,
        manufacturers=manufacturers,
        certificates=certificates,
        history=history,
    )
