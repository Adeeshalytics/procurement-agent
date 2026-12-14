"""Stage 2: parsed tender data, amendments, embeddings metadata, validation details.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("tenders", "issued_on", nullable=True)
    op.alter_column("tenders", "layout_variant", nullable=True)
    op.add_column("tenders", sa.Column("data_source", sa.Text(), server_default="truth", nullable=False))
    op.create_check_constraint("ck_tenders_data_source", "tenders", "data_source IN ('truth', 'parsed')")

    op.add_column("tender_chunks", sa.Column("amends_section", sa.Text(), nullable=True))
    op.add_column("tender_chunks", sa.Column("amends_clause_no", sa.Text(), nullable=True))
    op.add_column("tender_chunks", sa.Column("embedding_model", sa.Text(), nullable=True))

    op.add_column(
        "tender_items",
        sa.Column(
            "validation_notes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )

    op.add_column(
        "document_rules", sa.Column("validation_status", sa.Text(), server_default="valid", nullable=False)
    )
    op.add_column("document_rules", sa.Column("evidence", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_doc_rules_validation_status", "document_rules", "validation_status IN ('valid', 'needs_review')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_doc_rules_validation_status", "document_rules", type_="check")
    op.drop_column("document_rules", "evidence")
    op.drop_column("document_rules", "validation_status")
    op.drop_column("tender_items", "validation_notes")
    op.drop_column("tender_chunks", "embedding_model")
    op.drop_column("tender_chunks", "amends_clause_no")
    op.drop_column("tender_chunks", "amends_section")
    op.drop_constraint("ck_tenders_data_source", "tenders", type_="check")
    op.drop_column("tenders", "data_source")
    op.alter_column("tenders", "layout_variant", nullable=False)
    op.alter_column("tenders", "issued_on", nullable=False)
