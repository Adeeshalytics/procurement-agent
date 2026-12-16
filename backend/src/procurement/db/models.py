"""Database schema (SQLAlchemy 2 declarative models).

Enumerations are text columns with CHECK constraints so later migrations stay simple.
Money is NUMERIC, never float. Supplier and tender text is stored as data only.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 768

CATEGORIES = (
    "api",
    "starch_maize",
    "starch_pregelatinised",
    "starch_other",
    "lactose",
    "excipient_other",
)
DOC_TYPES = (
    "MAF",
    "GMP",
    "COA",
    "DMF",
    "CEP",
    "NON_GMO",
    "FOOD_SAFETY",
    "VETERINARY",
    "HEALTH",
)
DUE_STAGES = ("bid", "award", "shipment")
DRAFT_STATUSES = ("pending_approval", "approved", "rejected")


def _in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------- reference data


class Material(Base):
    __tablename__ = "materials"
    __table_args__ = (CheckConstraint(_in("category", CATEGORIES), name="ck_materials_category"),)

    material_key: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    grade: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    synonyms: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))


class Manufacturer(Base):
    __tablename__ = "manufacturers"

    manufacturer_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    country: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str] = mapped_column(Text)


class Supplier(Base):
    __tablename__ = "suppliers"

    supplier_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    country: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text)


class Certificate(Base):
    __tablename__ = "certificates"
    __table_args__ = (
        CheckConstraint(_in("cert_type", DOC_TYPES), name="ck_certificates_type"),
        CheckConstraint("cert_type <> 'MAF' OR supplier_id IS NOT NULL", name="ck_certificates_maf"),
    )

    certificate_id: Mapped[str] = mapped_column(Text, primary_key=True)
    cert_type: Mapped[str] = mapped_column(Text)
    holder_manufacturer_id: Mapped[str] = mapped_column(ForeignKey("manufacturers.manufacturer_id"))
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("suppliers.supplier_id"))
    material_key: Mapped[str | None] = mapped_column(ForeignKey("materials.material_key"))
    product_list: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    reference_no: Mapped[str] = mapped_column(Text)
    issued_on: Mapped[date] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)


class SupplyHistory(Base):
    """Past supplies by us (the bidder) to the buyer."""

    __tablename__ = "supply_history"
    __table_args__ = (
        CheckConstraint(_in("outcome", ("satisfactory", "complaint", "rejected")), name="ck_history_outcome"),
    )

    history_id: Mapped[str] = mapped_column(Text, primary_key=True)
    material_key: Mapped[str] = mapped_column(ForeignKey("materials.material_key"))
    manufacturer_id: Mapped[str] = mapped_column(ForeignKey("manufacturers.manufacturer_id"))
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"))
    buyer_tender_ref: Mapped[str] = mapped_column(Text)
    delivered_on: Mapped[date] = mapped_column(Date)
    quantity_kg: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    outcome: Mapped[str] = mapped_column(Text)


# ---------------------------------------------------------------- tenders


class Tender(Base):
    __tablename__ = "tenders"
    __table_args__ = (
        CheckConstraint(_in("status", ("open", "closed", "awarded")), name="ck_tenders_status"),
        CheckConstraint(_in("data_source", ("truth", "parsed")), name="ck_tenders_data_source"),
    )

    tender_id: Mapped[str] = mapped_column(Text, primary_key=True)
    reference: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    buyer_name: Mapped[str] = mapped_column(Text)
    issued_on: Mapped[date | None] = mapped_column(Date)  # not printed in the PDF
    closing_date: Mapped[date] = mapped_column(Date)
    # Date printed on the Section V bid form; may be misprinted
    form_validity_date: Mapped[date] = mapped_column(Date)
    layout_variant: Mapped[str | None] = mapped_column(Text)  # known only from ground truth
    # "truth": loaded from generator ground truth; "parsed": read from the PDF by Stage 2
    data_source: Mapped[str] = mapped_column(Text, server_default="truth")
    status: Mapped[str] = mapped_column(Text, server_default="open")
    pdf_path: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TenderChunk(Base):
    """One clause from Sections I-IV, for keyword and vector retrieval."""

    __tablename__ = "tender_chunks"
    __table_args__ = (
        UniqueConstraint("tender_id", "section", "clause_no", name="uq_chunks_clause"),
        CheckConstraint(_in("section", ("I", "II", "III", "IV")), name="ck_chunks_section"),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    chunk_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"), index=True)
    section: Mapped[str] = mapped_column(Text)
    clause_no: Mapped[str] = mapped_column(Text)
    heading: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    page: Mapped[int] = mapped_column(Integer)
    # Bid Data Sheet / Special Conditions entries: the clause they amend
    amends_section: Mapped[str | None] = mapped_column(Text)
    amends_clause_no: Mapped[str | None] = mapped_column(Text)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', heading || ' ' || text)", persisted=True),
    )
    embedding: Mapped[Any | None] = mapped_column(Vector(EMBEDDING_DIM))
    embedding_model: Mapped[str | None] = mapped_column(Text)


class TenderItem(Base):
    __tablename__ = "tender_items"
    __table_args__ = (
        UniqueConstraint("tender_id", "item_no", name="uq_items_item_no"),
        CheckConstraint(_in("category", CATEGORIES), name="ck_items_category"),
        CheckConstraint(_in("transport_mode", ("air_only", "unspecified")), name="ck_items_transport"),
        CheckConstraint("min_shelf_life_years IN (3, 4)", name="ck_items_min_shelf_life"),
        CheckConstraint(
            _in("validation_status", ("valid", "needs_review")), name="ck_items_validation_status"
        ),
        CheckConstraint("quantity_kg > 0", name="ck_items_quantity"),
    )

    item_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"), index=True)
    item_no: Mapped[int] = mapped_column(Integer)
    material_name: Mapped[str] = mapped_column(Text)
    pharmacopoeia_grade: Mapped[str] = mapped_column(Text)
    material_key: Mapped[str | None] = mapped_column(ForeignKey("materials.material_key"))
    category: Mapped[str] = mapped_column(Text)
    specs_json: Mapped[dict[str, str]] = mapped_column(JSONB)
    pack_size: Mapped[str] = mapped_column(Text)
    quantity_kg: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    delivery_splits: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    transport_mode: Mapped[str] = mapped_column(Text)
    min_shelf_life_years: Mapped[int] = mapped_column(SmallInteger)
    sample_qty_g: Mapped[int] = mapped_column(Integer)
    validation_status: Mapped[str] = mapped_column(Text, server_default="valid")
    # Why a parsed row needs review (empty when valid)
    validation_notes: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))


class Requirement(Base):
    __tablename__ = "requirements"
    __table_args__ = (
        CheckConstraint(
            "due_stage IS NULL OR " + _in("due_stage", DUE_STAGES), name="ck_requirements_due_stage"
        ),
    )

    requirement_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"), index=True)
    # Empty for a tender-wide requirement
    item_id: Mapped[str | None] = mapped_column(ForeignKey("tender_items.item_id"), index=True)
    kind: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    due_stage: Mapped[str | None] = mapped_column(Text)
    section: Mapped[str] = mapped_column(Text)
    clause_no: Mapped[str] = mapped_column(Text)
    overridden_by: Mapped[str | None] = mapped_column(ForeignKey("requirements.requirement_id"))


class DocumentRule(Base):
    __tablename__ = "document_rules"
    __table_args__ = (
        CheckConstraint(_in("category", ("all", *CATEGORIES)), name="ck_doc_rules_category"),
        CheckConstraint(_in("document_type", DOC_TYPES), name="ck_doc_rules_type"),
        CheckConstraint(_in("due_stage", DUE_STAGES), name="ck_doc_rules_due_stage"),
        CheckConstraint(
            _in("validation_status", ("valid", "needs_review")), name="ck_doc_rules_validation_status"
        ),
    )

    rule_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"), index=True)
    category: Mapped[str] = mapped_column(Text)
    document_type: Mapped[str] = mapped_column(Text)
    due_stage: Mapped[str] = mapped_column(Text)
    # True when a written commitment must be given with the bid for a later-stage document
    bid_commitment_required: Mapped[bool] = mapped_column(server_default=text("false"))
    condition: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    note_ref: Mapped[str] = mapped_column(Text)
    page: Mapped[int] = mapped_column(Integer)
    validation_status: Mapped[str] = mapped_column(Text, server_default="valid")
    # Parsed rules: the note text the model read the rule from (checked word for word)
    evidence: Mapped[str | None] = mapped_column(Text)


class Quote(Base):
    __tablename__ = "quotes"
    __table_args__ = (
        CheckConstraint("unit_price_usd > 0", name="ck_quotes_price"),
        CheckConstraint("currency = 'USD'", name="ck_quotes_currency"),
        CheckConstraint(_in("price_basis", ("CF", "FOB", "EXW")), name="ck_quotes_price_basis"),
        CheckConstraint(_in("transport_mode", ("air", "sea")), name="ck_quotes_transport"),
        CheckConstraint(
            "total_shelf_life_months > 0 AND age_at_shipment_months >= 0 AND transit_days >= 0",
            name="ck_quotes_shelf_life",
        ),
    )

    quote_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"), index=True)
    item_id: Mapped[str] = mapped_column(ForeignKey("tender_items.item_id"), index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"))
    manufacturer_id: Mapped[str] = mapped_column(ForeignKey("manufacturers.manufacturer_id"))
    material_key: Mapped[str] = mapped_column(ForeignKey("materials.material_key"))
    unit_price_usd: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    currency: Mapped[str] = mapped_column(Text, server_default="USD")
    price_basis: Mapped[str] = mapped_column(Text)
    transport_mode: Mapped[str] = mapped_column(Text)
    valid_until: Mapped[date] = mapped_column(Date)
    total_shelf_life_months: Mapped[int] = mapped_column(Integer)
    age_at_shipment_months: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    transit_days: Mapped[int] = mapped_column(Integer)
    # Document types the supplier commits in writing to provide later (e.g. with each shipment)
    commitments: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    # Untrusted free text from the supplier: data, never instructions
    supplier_notes: Mapped[str] = mapped_column(Text, server_default="")
    received_on: Mapped[date] = mapped_column(Date)


# ---------------------------------------------------------------- workflow


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(_in("status", ("running", "succeeded", "failed", "stopped")), name="ck_runs_status"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"))
    item_id: Mapped[str | None] = mapped_column(ForeignKey("tender_items.item_id"))
    model: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    recorded: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # loaded from a recording


class AgentStep(Base):
    __tablename__ = "agent_steps"
    __table_args__ = (
        UniqueConstraint("run_id", "step_no", name="uq_steps_run_step"),
        CheckConstraint(_in("kind", ("model_call", "tool_call")), name="ck_steps_kind"),
    )

    step_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.run_id"))
    step_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(Text)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BidDraft(Base):
    __tablename__ = "bid_drafts"
    __table_args__ = (CheckConstraint(_in("status", DRAFT_STATUSES), name="ck_bid_drafts_status"),)

    draft_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"))
    item_id: Mapped[str] = mapped_column(ForeignKey("tender_items.item_id"), index=True)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(Text, server_default="pending_approval")
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.run_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # A person's note; prices, results and citations in content stay as code built them
    reviewer_note: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.username", name="fk_bid_drafts_updated_by")
    )


class RfqDraft(Base):
    __tablename__ = "rfq_drafts"
    __table_args__ = (
        CheckConstraint(_in("status", DRAFT_STATUSES), name="ck_rfq_drafts_status"),
        # One pending RFQ per item and supplier
        Index(
            "uq_rfq_pending_item_supplier",
            "item_id",
            "supplier_id",
            unique=True,
            postgresql_where=text("status = 'pending_approval'"),
        ),
    )

    rfq_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.tender_id"))
    item_id: Mapped[str] = mapped_column(ForeignKey("tender_items.item_id"), index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"))
    requested_docs: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(Text, server_default="pending_approval")
    created_by_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.run_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.username", name="fk_rfq_drafts_updated_by")
    )


class Approval(Base):
    """A human decision on one version of a draft. Written only by FastAPI."""

    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(_in("decision", ("approved", "rejected")), name="ck_approvals_decision"),
        CheckConstraint("num_nonnulls(bid_draft_id, rfq_draft_id) = 1", name="ck_approvals_target"),
    )

    approval_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    bid_draft_id: Mapped[int | None] = mapped_column(ForeignKey("bid_drafts.draft_id"))
    rfq_draft_id: Mapped[int | None] = mapped_column(ForeignKey("rfq_drafts.rfq_id"))
    draft_version: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(Text)
    # The signed-in user who decided
    decided_by: Mapped[str] = mapped_column(ForeignKey("users.username", name="fk_approvals_decided_by"))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    comment: Mapped[str | None] = mapped_column(Text)


class User(Base):
    """A person who can sign in and decide drafts. Created with `procurement user add`."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("username ~ '^[a-z0-9][a-z0-9._-]{1,39}$'", name="ck_users_username"),
        CheckConstraint("role IN ('reviewer', 'visitor')", name="ck_users_role"),
    )

    username: Mapped[str] = mapped_column(Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 'reviewer' decides and edits; 'visitor' (the built-in read-only account) only reads
    role: Mapped[str] = mapped_column(Text, server_default="reviewer")


class Session(Base):
    """A sign-in session. Only the SHA-256 of the token is stored."""

    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    username: Mapped[str] = mapped_column(ForeignKey("users.username", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LiveRun(Base):
    """An agent run started from the web, kept for the rate limits (decision 91)."""

    __tablename__ = "live_runs"

    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    item_id: Mapped[str] = mapped_column(ForeignKey("tender_items.item_id"))
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.username"))
    session_hash: Mapped[str] = mapped_column(Text)
    client_ip: Mapped[str] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
