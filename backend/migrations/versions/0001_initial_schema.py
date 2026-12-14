"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-14 16:33:11.806719
"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from procurement.db.guards import CREATE_TRIGGERS, DROP_TRIGGERS

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "manufacturers",
        sa.Column("manufacturer_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
        sa.Column("country_code", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("manufacturer_id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "materials",
        sa.Column("material_key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("grade", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column(
            "synonyms", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.CheckConstraint(
            "category IN ('api', 'starch_maize', 'starch_pregelatinised', 'starch_other', 'lactose', 'excipient_other')",
            name="ck_materials_category",
        ),
        sa.PrimaryKeyConstraint("material_key"),
    )
    op.create_table(
        "suppliers",
        sa.Column("supplier_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("supplier_id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "tenders",
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("buyer_name", sa.Text(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("closing_date", sa.Date(), nullable=False),
        sa.Column("form_validity_date", sa.Date(), nullable=False),
        sa.Column("layout_variant", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="open", nullable=False),
        sa.Column("pdf_path", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('open', 'closed', 'awarded')", name="ck_tenders_status"),
        sa.PrimaryKeyConstraint("tender_id"),
        sa.UniqueConstraint("reference"),
    )
    op.create_table(
        "certificates",
        sa.Column("certificate_id", sa.Text(), nullable=False),
        sa.Column("cert_type", sa.Text(), nullable=False),
        sa.Column("holder_manufacturer_id", sa.Text(), nullable=False),
        sa.Column("supplier_id", sa.Text(), nullable=True),
        sa.Column("material_key", sa.Text(), nullable=True),
        sa.Column(
            "product_list",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("reference_no", sa.Text(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.CheckConstraint(
            "cert_type <> 'MAF' OR supplier_id IS NOT NULL", name="ck_certificates_maf"
        ),
        sa.CheckConstraint(
            "cert_type IN ('MAF', 'GMP', 'COA', 'DMF', 'CEP', 'NON_GMO', 'FOOD_SAFETY', 'VETERINARY', 'HEALTH')",
            name="ck_certificates_type",
        ),
        sa.ForeignKeyConstraint(
            ["holder_manufacturer_id"],
            ["manufacturers.manufacturer_id"],
        ),
        sa.ForeignKeyConstraint(
            ["material_key"],
            ["materials.material_key"],
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["suppliers.supplier_id"],
        ),
        sa.PrimaryKeyConstraint("certificate_id"),
    )
    op.create_table(
        "document_rules",
        sa.Column("rule_id", sa.Text(), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("due_stage", sa.Text(), nullable=False),
        sa.Column(
            "bid_commitment_required", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "condition",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("note_ref", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "category IN ('all', 'api', 'starch_maize', 'starch_pregelatinised', 'starch_other', 'lactose', 'excipient_other')",
            name="ck_doc_rules_category",
        ),
        sa.CheckConstraint(
            "document_type IN ('MAF', 'GMP', 'COA', 'DMF', 'CEP', 'NON_GMO', 'FOOD_SAFETY', 'VETERINARY', 'HEALTH')",
            name="ck_doc_rules_type",
        ),
        sa.CheckConstraint(
            "due_stage IN ('bid', 'award', 'shipment')", name="ck_doc_rules_due_stage"
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("rule_id"),
    )
    op.create_index(
        op.f("ix_document_rules_tender_id"), "document_rules", ["tender_id"], unique=False
    )
    op.create_table(
        "supply_history",
        sa.Column("history_id", sa.Text(), nullable=False),
        sa.Column("material_key", sa.Text(), nullable=False),
        sa.Column("manufacturer_id", sa.Text(), nullable=False),
        sa.Column("supplier_id", sa.Text(), nullable=False),
        sa.Column("buyer_tender_ref", sa.Text(), nullable=False),
        sa.Column("delivered_on", sa.Date(), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('satisfactory', 'complaint', 'rejected')", name="ck_history_outcome"
        ),
        sa.ForeignKeyConstraint(
            ["manufacturer_id"],
            ["manufacturers.manufacturer_id"],
        ),
        sa.ForeignKeyConstraint(
            ["material_key"],
            ["materials.material_key"],
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["suppliers.supplier_id"],
        ),
        sa.PrimaryKeyConstraint("history_id"),
    )
    op.create_table(
        "tender_chunks",
        sa.Column("chunk_id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("clause_no", sa.Text(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english', heading || ' ' || text)", persisted=True),
            nullable=False,
        ),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=768), nullable=True),
        sa.CheckConstraint("section IN ('I', 'II', 'III', 'IV')", name="ck_chunks_section"),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("chunk_id"),
        sa.UniqueConstraint("tender_id", "section", "clause_no", name="uq_chunks_clause"),
    )
    op.create_index(
        "ix_chunks_embedding",
        "tender_chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_chunks_tsv", "tender_chunks", ["tsv"], unique=False, postgresql_using="gin")
    op.create_index(
        op.f("ix_tender_chunks_tender_id"), "tender_chunks", ["tender_id"], unique=False
    )
    op.create_table(
        "tender_items",
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("item_no", sa.Integer(), nullable=False),
        sa.Column("material_name", sa.Text(), nullable=False),
        sa.Column("pharmacopoeia_grade", sa.Text(), nullable=False),
        sa.Column("material_key", sa.Text(), nullable=True),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("specs_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("pack_size", sa.Text(), nullable=False),
        sa.Column("quantity_kg", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("delivery_splits", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("transport_mode", sa.Text(), nullable=False),
        sa.Column("min_shelf_life_years", sa.SmallInteger(), nullable=False),
        sa.Column("sample_qty_g", sa.Integer(), nullable=False),
        sa.Column("validation_status", sa.Text(), server_default="valid", nullable=False),
        sa.CheckConstraint(
            "category IN ('api', 'starch_maize', 'starch_pregelatinised', 'starch_other', 'lactose', 'excipient_other')",
            name="ck_items_category",
        ),
        sa.CheckConstraint(
            "transport_mode IN ('air_only', 'unspecified')", name="ck_items_transport"
        ),
        sa.CheckConstraint(
            "validation_status IN ('valid', 'needs_review')", name="ck_items_validation_status"
        ),
        sa.CheckConstraint("min_shelf_life_years IN (3, 4)", name="ck_items_min_shelf_life"),
        sa.CheckConstraint("quantity_kg > 0", name="ck_items_quantity"),
        sa.ForeignKeyConstraint(
            ["material_key"],
            ["materials.material_key"],
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("item_id"),
        sa.UniqueConstraint("tender_id", "item_no", name="uq_items_item_no"),
    )
    op.create_index(op.f("ix_tender_items_tender_id"), "tender_items", ["tender_id"], unique=False)
    op.create_table(
        "agent_runs",
        sa.Column("run_id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="running", nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "cost_usd", sa.Numeric(precision=12, scale=6), server_default="0", nullable=False
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'stopped')", name="ck_runs_status"
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["tender_items.item_id"],
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_table(
        "quotes",
        sa.Column("quote_id", sa.Text(), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column("supplier_id", sa.Text(), nullable=False),
        sa.Column("manufacturer_id", sa.Text(), nullable=False),
        sa.Column("material_key", sa.Text(), nullable=False),
        sa.Column("unit_price_usd", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("currency", sa.Text(), server_default="USD", nullable=False),
        sa.Column("price_basis", sa.Text(), nullable=False),
        sa.Column("transport_mode", sa.Text(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("total_shelf_life_months", sa.Integer(), nullable=False),
        sa.Column("age_at_shipment_months", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("transit_days", sa.Integer(), nullable=False),
        sa.Column(
            "commitments",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("supplier_notes", sa.Text(), server_default="", nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.CheckConstraint("currency = 'USD'", name="ck_quotes_currency"),
        sa.CheckConstraint("price_basis IN ('CF', 'FOB', 'EXW')", name="ck_quotes_price_basis"),
        sa.CheckConstraint("transport_mode IN ('air', 'sea')", name="ck_quotes_transport"),
        sa.CheckConstraint(
            "total_shelf_life_months > 0 AND age_at_shipment_months >= 0 AND transit_days >= 0",
            name="ck_quotes_shelf_life",
        ),
        sa.CheckConstraint("unit_price_usd > 0", name="ck_quotes_price"),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["tender_items.item_id"],
        ),
        sa.ForeignKeyConstraint(
            ["manufacturer_id"],
            ["manufacturers.manufacturer_id"],
        ),
        sa.ForeignKeyConstraint(
            ["material_key"],
            ["materials.material_key"],
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["suppliers.supplier_id"],
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("quote_id"),
    )
    op.create_index(op.f("ix_quotes_item_id"), "quotes", ["item_id"], unique=False)
    op.create_index(op.f("ix_quotes_tender_id"), "quotes", ["tender_id"], unique=False)
    op.create_table(
        "requirements",
        sa.Column("requirement_id", sa.Text(), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("due_stage", sa.Text(), nullable=True),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("clause_no", sa.Text(), nullable=False),
        sa.Column("overridden_by", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "due_stage IS NULL OR due_stage IN ('bid', 'award', 'shipment')",
            name="ck_requirements_due_stage",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["tender_items.item_id"],
        ),
        sa.ForeignKeyConstraint(
            ["overridden_by"],
            ["requirements.requirement_id"],
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("requirement_id"),
    )
    op.create_index(op.f("ix_requirements_item_id"), "requirements", ["item_id"], unique=False)
    op.create_index(op.f("ix_requirements_tender_id"), "requirements", ["tender_id"], unique=False)
    op.create_table(
        "agent_steps",
        sa.Column("step_id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("step_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=True),
        sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("output", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('model_call', 'tool_call')", name="ck_steps_kind"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["agent_runs.run_id"],
        ),
        sa.PrimaryKeyConstraint("step_id"),
        sa.UniqueConstraint("run_id", "step_no", name="uq_steps_run_step"),
    )
    op.create_table(
        "bid_drafts",
        sa.Column("draft_id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.Text(), server_default="pending_approval", nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by_run_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending_approval', 'approved', 'rejected')", name="ck_bid_drafts_status"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_run_id"],
            ["agent_runs.run_id"],
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["tender_items.item_id"],
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("draft_id"),
    )
    op.create_index(op.f("ix_bid_drafts_item_id"), "bid_drafts", ["item_id"], unique=False)
    op.create_table(
        "rfq_drafts",
        sa.Column("rfq_id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("tender_id", sa.Text(), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column("supplier_id", sa.Text(), nullable=False),
        sa.Column(
            "requested_docs",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.Text(), server_default="pending_approval", nullable=False),
        sa.Column("created_by_run_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending_approval', 'approved', 'rejected')", name="ck_rfq_drafts_status"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_run_id"],
            ["agent_runs.run_id"],
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["tender_items.item_id"],
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["suppliers.supplier_id"],
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.tender_id"],
        ),
        sa.PrimaryKeyConstraint("rfq_id"),
    )
    op.create_index(op.f("ix_rfq_drafts_item_id"), "rfq_drafts", ["item_id"], unique=False)
    op.create_index(
        "uq_rfq_pending_item_supplier",
        "rfq_drafts",
        ["item_id", "supplier_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending_approval'"),
    )
    op.create_table(
        "approvals",
        sa.Column("approval_id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("bid_draft_id", sa.BigInteger(), nullable=True),
        sa.Column("rfq_draft_id", sa.BigInteger(), nullable=True),
        sa.Column("draft_version", sa.Integer(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.CheckConstraint("decision IN ('approved', 'rejected')", name="ck_approvals_decision"),
        sa.CheckConstraint(
            "num_nonnulls(bid_draft_id, rfq_draft_id) = 1", name="ck_approvals_target"
        ),
        sa.ForeignKeyConstraint(
            ["bid_draft_id"],
            ["bid_drafts.draft_id"],
        ),
        sa.ForeignKeyConstraint(
            ["rfq_draft_id"],
            ["rfq_drafts.rfq_id"],
        ),
        sa.PrimaryKeyConstraint("approval_id"),
    )
    for statement in CREATE_TRIGGERS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DROP_TRIGGERS:
        op.execute(statement)
    op.drop_table("approvals")
    op.drop_index(
        "uq_rfq_pending_item_supplier",
        table_name="rfq_drafts",
        postgresql_where=sa.text("status = 'pending_approval'"),
    )
    op.drop_index(op.f("ix_rfq_drafts_item_id"), table_name="rfq_drafts")
    op.drop_table("rfq_drafts")
    op.drop_index(op.f("ix_bid_drafts_item_id"), table_name="bid_drafts")
    op.drop_table("bid_drafts")
    op.drop_table("agent_steps")
    op.drop_index(op.f("ix_requirements_tender_id"), table_name="requirements")
    op.drop_index(op.f("ix_requirements_item_id"), table_name="requirements")
    op.drop_table("requirements")
    op.drop_index(op.f("ix_quotes_tender_id"), table_name="quotes")
    op.drop_index(op.f("ix_quotes_item_id"), table_name="quotes")
    op.drop_table("quotes")
    op.drop_table("agent_runs")
    op.drop_index(op.f("ix_tender_items_tender_id"), table_name="tender_items")
    op.drop_table("tender_items")
    op.drop_index(op.f("ix_tender_chunks_tender_id"), table_name="tender_chunks")
    op.drop_index("ix_chunks_tsv", table_name="tender_chunks", postgresql_using="gin")
    op.drop_index(
        "ix_chunks_embedding",
        table_name="tender_chunks",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.drop_table("tender_chunks")
    op.drop_table("supply_history")
    op.drop_index(op.f("ix_document_rules_tender_id"), table_name="document_rules")
    op.drop_table("document_rules")
    op.drop_table("certificates")
    op.drop_table("tenders")
    op.drop_table("suppliers")
    op.drop_table("materials")
    op.drop_table("manufacturers")
