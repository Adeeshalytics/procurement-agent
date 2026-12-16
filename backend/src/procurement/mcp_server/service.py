"""What each MCP tool does, as plain methods over the database (as the restricted pa_mcp role).

Failures the caller can fix raise ToolError, whose message reaches the client. Prices and
compliance come from procurement.rules; drafts are built here in code (decisions 59-62).
"""

from __future__ import annotations

import re
import uuid
from datetime import date

from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import Engine, func, or_, select
from sqlalchemy.exc import IntegrityError

from procurement.db import models as m
from procurement.llm.base import LLMClient, LLMError
from procurement.mcp_server import drafts
from procurement.mcp_server.outputs import (
    CertificateOut,
    ClauseRef,
    DocumentRuleOut,
    DraftSaved,
    HistoryOut,
    ItemList,
    ItemSummary,
    ManufacturerOut,
    MaterialOut,
    PriceResult,
    QualifiedSuppliers,
    QuoteList,
    QuoteOut,
    RequirementOut,
    Requirements,
    RfqStaged,
    SearchHit,
    SearchResult,
    SupplierOut,
    TenderList,
    TenderSummary,
)
from procurement.rules import ItemAssessment, RuleConfig, assess_item
from procurement.rules.engine import EUROPEAN_ORIGIN
from procurement.rules.loaders import db_inputs
from procurement.rules.models import Citation

MAX_TENDERS = 50
MAX_ITEMS = 100
NO_SUPPORT = "No clause supports an answer to this query."


def _squash(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.casefold())


class ProcurementService:
    def __init__(self, engine: Engine, llm: LLMClient | None, cfg: RuleConfig, min_similarity: float):
        self.engine = engine
        self._llm = llm
        self.cfg = cfg
        self.min_similarity = min_similarity

    # ------------------------------------------------------------------ lookups

    def _tender(self, conn, tender_id: str):
        row = conn.execute(select(m.Tender.__table__).where(m.Tender.tender_id == tender_id)).one_or_none()
        if row is None:
            raise ToolError(f"No tender {tender_id!r}. Use search_tenders to find tender ids.")
        return row

    def _item(self, conn, tender_id: str, item_id: str):
        self._tender(conn, tender_id)
        row = conn.execute(
            select(m.TenderItem.__table__).where(m.TenderItem.item_id == item_id)
        ).one_or_none()
        if row is None or row.tender_id != tender_id:
            raise ToolError(
                f"No item {item_id!r} in tender {tender_id}. Use list_tender_items to find item ids."
            )
        return row

    def _assess(self, conn, tender_id: str, item_id: str) -> ItemAssessment:
        self._item(conn, tender_id, item_id)
        return assess_item(db_inputs(conn, item_id), self.cfg)

    # ------------------------------------------------------------------ read tools

    def search_tenders(
        self,
        keyword: str | None = None,
        status: str | None = None,
        closing_after: date | None = None,
        closing_before: date | None = None,
        limit: int = 20,
    ) -> TenderList:
        t = m.Tender
        counts = (
            select(m.TenderItem.tender_id, func.count().label("n"))
            .group_by(m.TenderItem.tender_id)
            .subquery()
        )
        stmt = select(t.__table__, func.coalesce(counts.c.n, 0).label("item_count")).outerjoin(
            counts, counts.c.tender_id == t.tender_id
        )
        if keyword:
            like = f"%{keyword.strip()}%"
            stmt = stmt.where(or_(t.title.ilike(like), t.reference.ilike(like), t.buyer_name.ilike(like)))
        if status:
            stmt = stmt.where(t.status == status)
        if closing_after:
            stmt = stmt.where(t.closing_date >= closing_after)
        if closing_before:
            stmt = stmt.where(t.closing_date <= closing_before)
        limit = max(1, min(limit, MAX_TENDERS))
        with self.engine.connect() as conn:
            rows = conn.execute(stmt.order_by(t.closing_date, t.tender_id).limit(limit + 1)).all()
        return TenderList(
            tenders=[
                TenderSummary(
                    tender_id=r.tender_id,
                    reference=r.reference,
                    title=r.title,
                    buyer_name=r.buyer_name,
                    closing_date=r.closing_date,
                    status=r.status,
                    data_source=r.data_source,
                    item_count=r.item_count,
                )
                for r in rows[:limit]
            ],
            truncated=len(rows) > limit,
        )

    def list_tender_items(self, tender_id: str, offset: int = 0, limit: int = MAX_ITEMS) -> ItemList:
        limit = max(1, min(limit, MAX_ITEMS))
        quotes = select(m.Quote.item_id, func.count().label("n")).group_by(m.Quote.item_id).subquery()
        with self.engine.connect() as conn:
            self._tender(conn, tender_id)
            rows = conn.execute(
                select(m.TenderItem.__table__, func.coalesce(quotes.c.n, 0).label("quote_count"))
                .outerjoin(quotes, quotes.c.item_id == m.TenderItem.item_id)
                .where(m.TenderItem.tender_id == tender_id)
                .order_by(m.TenderItem.item_no)
                .offset(max(0, offset))
                .limit(limit + 1)
            ).all()
        return ItemList(
            tender_id=tender_id,
            items=[
                ItemSummary(
                    item_id=r.item_id,
                    item_no=r.item_no,
                    material_name=r.material_name,
                    pharmacopoeia_grade=r.pharmacopoeia_grade,
                    material_key=r.material_key,
                    category=r.category,
                    specs=r.specs_json,
                    pack_size=r.pack_size,
                    quantity_kg=r.quantity_kg.normalize(),
                    delivery_splits=r.delivery_splits,
                    transport_mode=r.transport_mode,
                    min_shelf_life_years=r.min_shelf_life_years,
                    sample_qty_g=r.sample_qty_g,
                    validation_status=r.validation_status,
                    validation_notes=r.validation_notes,
                    quote_count=r.quote_count,
                )
                for r in rows[:limit]
            ],
            truncated=len(rows) > limit,
        )

    def get_tender_requirements(self, tender_id: str, item_id: str | None = None) -> Requirements:
        with self.engine.connect() as conn:
            self._tender(conn, tender_id)
            item = self._item(conn, tender_id, item_id) if item_id else None
            stmt = select(m.Requirement.__table__).where(m.Requirement.tender_id == tender_id)
            if item is not None:
                stmt = stmt.where(or_(m.Requirement.item_id.is_(None), m.Requirement.item_id == item_id))
            reqs = conn.execute(stmt.order_by(m.Requirement.requirement_id)).all()
            items = dict(
                conn.execute(
                    select(m.TenderItem.item_id, m.TenderItem.item_no).where(
                        m.TenderItem.tender_id == tender_id
                    )
                ).all()
            )
            chunks = {
                (c.section, c.clause_no): c
                for c in conn.execute(
                    select(
                        m.TenderChunk.section,
                        m.TenderChunk.clause_no,
                        m.TenderChunk.heading,
                        m.TenderChunk.text,
                        m.TenderChunk.page,
                    ).where(m.TenderChunk.tender_id == tender_id)
                ).all()
            }
            rules = conn.execute(
                select(m.DocumentRule.__table__)
                .where(m.DocumentRule.tender_id == tender_id)
                .order_by(m.DocumentRule.rule_id)
            ).all()
        out = []
        for r in reqs:
            chunk = chunks.get((r.section, r.clause_no))
            out.append(
                RequirementOut(
                    requirement_id=r.requirement_id,
                    kind=r.kind,
                    params=r.params,
                    item_no=items.get(r.item_id) if r.item_id else None,
                    governing=r.overridden_by is None,
                    overridden_by=r.overridden_by,
                    citation=Citation(
                        section=r.section, clause_no=r.clause_no, page=chunk.page if chunk else None
                    ),
                    clause_heading=chunk.heading if chunk else None,
                    clause_text=chunk.text if chunk else None,
                )
            )
        return Requirements(
            tender_id=tender_id,
            item_id=item_id,
            requirements=out,
            document_rules=[
                DocumentRuleOut(
                    rule_id=r.rule_id,
                    category=r.category,
                    document_type=r.document_type,
                    due_stage=r.due_stage,
                    bid_commitment_required=r.bid_commitment_required,
                    condition=r.condition,
                    note_ref=r.note_ref,
                    page=r.page,
                    validation_status=r.validation_status,
                    applies_to_item=(r.category in ("all", item.category)) if item is not None else None,
                )
                for r in rules
            ],
        )

    def search_tender_text(self, tender_id: str, query: str, k: int = 5) -> SearchResult:
        from procurement.search import search

        if not query.strip():
            raise ToolError("The query is empty.")
        if self._llm is None:
            raise ToolError("Clause search is unavailable: no model is configured to embed the query.")
        k = max(1, min(k, 10))
        with self.engine.connect() as conn:
            self._tender(conn, tender_id)
            try:
                hits = search(conn, self._llm, tender_id, query, k=k, min_similarity=self.min_similarity)
            except LLMError as exc:
                raise ToolError(f"Clause search is unavailable: {exc}") from exc

        def ref(d: dict) -> ClauseRef:
            return ClauseRef(
                section=d["section"], clause_no=d["clause_no"], page=d.get("page"), text=d.get("text")
            )

        return SearchResult(
            tender_id=tender_id,
            query=query,
            hits=[
                SearchHit(
                    section=h.section,
                    clause_no=h.clause_no,
                    heading=h.heading,
                    text=h.text,
                    page=h.page,
                    similarity=h.similarity,
                    amends=ref(h.amends) if h.amends else None,
                    amended_by=[ref(a) for a in h.amended_by],
                )
                for h in hits
            ],
            message=(
                f"{len(hits)} clause(s); where a clause is amended, the amending entry governs."
                if hits
                else NO_SUPPORT
            ),
        )

    def find_qualified_suppliers(self, material_name: str, grade: str) -> QualifiedSuppliers:
        with self.engine.connect() as conn:
            materials = conn.execute(select(m.Material.__table__)).all()
            want_name, want_grade = _squash(material_name), _squash(grade)
            match = [
                x
                for x in materials
                if _squash(x.grade) == want_grade
                and (_squash(x.name) == want_name or want_name in {_squash(s) for s in x.synonyms})
            ]
            if not match:
                same_name = sorted(
                    f"{x.name} ({x.grade})"
                    for x in materials
                    if _squash(x.name) == want_name or want_name in {_squash(s) for s in x.synonyms}
                )
                hint = f" Grades on file: {', '.join(same_name)}." if same_name else ""
                raise ToolError(f"No material {material_name!r} in grade {grade!r} in the catalogue.{hint}")
            mat = match[0]
            certs = conn.execute(
                select(m.Certificate.__table__)
                .where(
                    or_(
                        m.Certificate.material_key == mat.material_key,
                        m.Certificate.cert_type == "GMP",
                    )
                )
                .order_by(m.Certificate.certificate_id)
            ).all()
            history = conn.execute(
                select(m.SupplyHistory.__table__)
                .where(m.SupplyHistory.material_key == mat.material_key)
                .order_by(m.SupplyHistory.delivered_on.desc())
            ).all()
            quoted = conn.execute(
                select(m.Quote.manufacturer_id, m.Quote.supplier_id).where(
                    m.Quote.material_key == mat.material_key
                )
            ).all()
            makers = conn.execute(
                select(m.Manufacturer.__table__).order_by(m.Manufacturer.manufacturer_id)
            ).all()
            suppliers = conn.execute(select(m.Supplier.__table__).order_by(m.Supplier.supplier_id)).all()

        name = _squash(mat.name)
        specific = [c for c in certs if c.material_key == mat.material_key]
        gmp = [c for c in certs if c.cert_type == "GMP" and any(_squash(p) == name for p in c.product_list)]
        maker_ids = (
            {c.holder_manufacturer_id for c in specific}
            | {c.holder_manufacturer_id for c in gmp}
            | {h.manufacturer_id for h in history}
            | {q.manufacturer_id for q in quoted}
        )
        out_makers = []
        supplier_ids: set[str] = set()
        for mk in makers:
            if mk.manufacturer_id not in maker_ids:
                continue
            own = [c for c in specific + gmp if c.holder_manufacturer_id == mk.manufacturer_id]
            authorized = sorted({c.supplier_id for c in own if c.cert_type == "MAF" and c.supplier_id})
            supplier_ids.update(authorized)
            supplier_ids.update(q.supplier_id for q in quoted if q.manufacturer_id == mk.manufacturer_id)
            out_makers.append(
                ManufacturerOut(
                    manufacturer_id=mk.manufacturer_id,
                    name=mk.name,
                    country=mk.country,
                    country_code=mk.country_code,
                    european_origin=mk.country_code in EUROPEAN_ORIGIN,
                    certificates=[
                        CertificateOut(
                            certificate_id=c.certificate_id,
                            cert_type=c.cert_type,
                            reference_no=c.reference_no,
                            supplier_id=c.supplier_id,
                            issued_on=c.issued_on,
                            expires_on=c.expires_on,
                        )
                        for c in sorted(own, key=lambda c: c.certificate_id)
                    ],
                    authorized_supplier_ids=authorized,
                    supply_history=[
                        HistoryOut(
                            history_id=h.history_id,
                            supplier_id=h.supplier_id,
                            buyer_tender_ref=h.buyer_tender_ref,
                            delivered_on=h.delivered_on,
                            quantity_kg=h.quantity_kg.normalize(),
                            outcome=h.outcome,
                        )
                        for h in history
                        if h.manufacturer_id == mk.manufacturer_id
                    ],
                )
            )
        return QualifiedSuppliers(
            material=MaterialOut(
                material_key=mat.material_key, name=mat.name, grade=mat.grade, category=mat.category
            ),
            manufacturers=out_makers,
            suppliers=[
                SupplierOut(supplier_id=s.supplier_id, name=s.name, country=s.country, email=s.email)
                for s in suppliers
                if s.supplier_id in supplier_ids
            ],
        )

    def get_supplier_quotes(self, tender_id: str, item_id: str) -> QuoteList:
        with self.engine.connect() as conn:
            self._item(conn, tender_id, item_id)
            rows = conn.execute(
                select(m.Quote.__table__).where(m.Quote.item_id == item_id).order_by(m.Quote.quote_id)
            ).all()
        return QuoteList(
            tender_id=tender_id,
            item_id=item_id,
            quotes=[
                QuoteOut(
                    **{
                        k: getattr(r, k)
                        for k in QuoteOut.model_fields
                        if k not in ("unit_price_usd", "age_at_shipment_months")
                    },
                    unit_price_usd=r.unit_price_usd.normalize(),
                    age_at_shipment_months=r.age_at_shipment_months,
                )
                for r in rows
            ],
        )

    def check_compliance(self, tender_id: str, item_id: str, quote_id: str | None = None) -> ItemAssessment:
        with self.engine.connect() as conn:
            a = self._assess(conn, tender_id, item_id)
        if quote_id is None:
            return a
        quotes = [q for q in a.quotes if q.quote_id == quote_id]
        if not quotes:
            raise ToolError(f"No quote {quote_id!r} for item {item_id}. Use get_supplier_quotes.")
        return a.model_copy(update={"quotes": quotes})

    def calculate_bid_price(self, tender_id: str, item_id: str, quote_id: str) -> PriceResult:
        a = self.check_compliance(tender_id, item_id, quote_id)
        q = a.quotes[0]
        if q.price is None:
            basis = q.check("price_basis").details.get("offered_basis")
            raise ToolError(
                f"Quote {quote_id} is not priced: it offers {basis}, and only C&F is accepted. "
                "Prices on another basis are never converted."
            )
        return PriceResult(quote_id=quote_id, verdict=q.verdict, price=q.price)

    # ------------------------------------------------------------------ staging tools

    def stage_supplier_rfq(
        self,
        tender_id: str,
        item_id: str,
        supplier_id: str,
        requested_docs: list[str],
        run_id: uuid.UUID | None = None,
    ) -> RfqStaged:
        docs = sorted(set(requested_docs))
        if not docs:
            raise ToolError("requested_docs is empty: name the missing documents, or QUOTE.")
        with self.engine.connect() as conn:
            tender = self._tender(conn, tender_id)
            item = self._item(conn, tender_id, item_id)
            supplier = conn.execute(
                select(m.Supplier.__table__).where(m.Supplier.supplier_id == supplier_id)
            ).one_or_none()
            if supplier is None:
                raise ToolError(f"No supplier {supplier_id!r}.")
            inputs = db_inputs(conn, item_id)
            a = assess_item(inputs, self.cfg)
            existing = conn.execute(
                select(m.RfqDraft.__table__).where(
                    m.RfqDraft.item_id == item_id,
                    m.RfqDraft.supplier_id == supplier_id,
                    m.RfqDraft.status == "pending_approval",
                )
            ).one_or_none()
        own = [q for q in a.quotes if q.supplier_id == supplier_id]
        if not own:
            if docs != ["QUOTE"]:
                raise ToolError(
                    f"{supplier_id} has no quote for {item_id}, so the only thing to request is QUOTE."
                )
        else:
            if "QUOTE" in docs:
                raise ToolError(
                    f"{supplier_id} already quoted for {item_id}; request missing documents instead."
                )
            missing = sorted({d for q in own for d in q.rfq_documents})
            extra = [d for d in docs if d not in missing]
            if extra:
                raise ToolError(
                    f"Not missing for {supplier_id}'s quote(s): {', '.join(extra)}. "
                    f"Missing documents: {', '.join(missing) or 'none'}."
                )
        if existing is not None:
            if sorted(existing.requested_docs) == docs:
                return self._rfq_out(existing, created=False)
            raise ToolError(
                f"An RFQ to {supplier_id} for {item_id} is already pending approval "
                f"(rfq {existing.rfq_id}, asking for {', '.join(existing.requested_docs)}). "
                "A person must decide on it before another is staged."
            )
        stages = {s.document_type: s for q in own for s in q.documents}
        subject, body = drafts.rfq_text(
            tender, item, supplier, docs, stages, inputs, self.cfg.default_validity_days
        )
        try:
            with self.engine.begin() as conn:
                row = conn.execute(
                    m.RfqDraft.__table__.insert()
                    .values(
                        tender_id=tender_id,
                        item_id=item_id,
                        supplier_id=supplier_id,
                        requested_docs=docs,
                        subject=subject,
                        body=body,
                        created_by_run_id=run_id,
                    )
                    .returning(*m.RfqDraft.__table__.c)
                ).one()
        except IntegrityError as exc:
            if run_id is not None and "agent_runs" in str(exc.orig):
                raise ToolError(f"No agent run {run_id}.") from exc
            # staged concurrently by another call: return what is pending now
            with self.engine.connect() as conn:
                row = conn.execute(
                    select(m.RfqDraft.__table__).where(
                        m.RfqDraft.item_id == item_id,
                        m.RfqDraft.supplier_id == supplier_id,
                        m.RfqDraft.status == "pending_approval",
                    )
                ).one()
            if sorted(row.requested_docs) != docs:
                raise ToolError(f"Another RFQ to {supplier_id} for {item_id} is pending approval.") from exc
            return self._rfq_out(row, created=False)
        return self._rfq_out(row, created=True)

    @staticmethod
    def _rfq_out(row, created: bool) -> RfqStaged:
        return RfqStaged(
            rfq_id=row.rfq_id,
            status=row.status,
            created=created,
            tender_id=row.tender_id,
            item_id=row.item_id,
            supplier_id=row.supplier_id,
            requested_docs=list(row.requested_docs),
            subject=row.subject,
            body=row.body,
        )

    def save_bid_draft(
        self, tender_id: str, item_id: str, quote_id: str | None = None, run_id: uuid.UUID | None = None
    ) -> DraftSaved:
        with self.engine.connect() as conn:
            tender = self._tender(conn, tender_id)
            item = self._item(conn, tender_id, item_id)
            a = self._assess(conn, tender_id, item_id)
            names = drafts.party_names(conn)
        sel = a.selection
        if a.item_validation_status == "needs_review":
            raise ToolError(f"Item {item_id}'s parsed row awaits review by a person; no draft can be saved.")
        allowed = [sel.selected_quote_id] if sel.selected_quote_id else sel.tied_quote_ids
        if not allowed:
            held = [q.quote_id for q in a.quotes if q.verdict == "needs_review"]
            next_step = (
                "Stage nothing: say a person must review it."
                if held
                else "Stage RFQs only for quotes whose sole problem is missing documents."
            )
            raise ToolError(f"No compliant quote for {item_id} ({sel.reason}). {next_step}")
        if quote_id is None:
            if len(allowed) > 1:
                raise ToolError(
                    f"Compliant quotes tie on price ({', '.join(allowed)}). Pass one quote_id; "
                    "the draft will say a person must choose."
                )
            quote_id = allowed[0]
        if quote_id not in allowed:
            qa = next((q for q in a.quotes if q.quote_id == quote_id), None)
            if qa is None:
                raise ToolError(f"No quote {quote_id!r} for item {item_id}.")
            why = (
                qa.reason
                if qa.verdict != "compliant"
                else f"it is not the lowest supplier total ({sel.reason})"
            )
            raise ToolError(f"Quote {quote_id} cannot be bid: {why}. Allowed: {', '.join(allowed)}.")
        content = drafts.statement_of_compliance(tender, item, a, quote_id, names)
        try:
            with self.engine.begin() as conn:
                # Each save is a new draft row; the database keeps new rows at version 1
                # (decision 16) and the newest row for an item is the current draft.
                earlier = conn.execute(
                    select(func.count()).select_from(m.BidDraft).where(m.BidDraft.item_id == item_id)
                ).scalar_one()
                content["draft_no"] = earlier + 1
                row = conn.execute(
                    m.BidDraft.__table__.insert()
                    .values(tender_id=tender_id, item_id=item_id, content=content, created_by_run_id=run_id)
                    .returning(*m.BidDraft.__table__.c)
                ).one()
        except IntegrityError as exc:
            if run_id is not None and "agent_runs" in str(exc.orig):
                raise ToolError(f"No agent run {run_id}.") from exc
            raise
        return DraftSaved(
            draft_id=row.draft_id,
            draft_no=content["draft_no"],
            version=row.version,
            status=row.status,
            content=row.content,
        )
