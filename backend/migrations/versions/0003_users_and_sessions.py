"""Stage 7: users, sign-in sessions, who decided and who edited.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("username", sa.Text(), primary_key=True),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("username ~ '^[a-z0-9][a-z0-9._-]{1,39}$'", name="ck_users_username"),
    )
    op.create_table(
        "sessions",
        # SHA-256 of the session token; the token itself is never stored
        sa.Column("token_hash", sa.Text(), primary_key=True),
        sa.Column("username", sa.Text(), sa.ForeignKey("users.username", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sessions_username", "sessions", ["username"])

    op.create_foreign_key("fk_approvals_decided_by", "approvals", "users", ["decided_by"], ["username"])

    op.add_column("bid_drafts", sa.Column("reviewer_note", sa.Text(), nullable=True))
    for table in ("bid_drafts", "rfq_drafts"):
        op.add_column(table, sa.Column("updated_by", sa.Text(), nullable=True))
        op.create_foreign_key(f"fk_{table}_updated_by", table, "users", ["updated_by"], ["username"])


def downgrade() -> None:
    for table in ("bid_drafts", "rfq_drafts"):
        op.drop_constraint(f"fk_{table}_updated_by", table, type_="foreignkey")
        op.drop_column(table, "updated_by")
    op.drop_column("bid_drafts", "reviewer_note")
    op.drop_constraint("fk_approvals_decided_by", "approvals", type_="foreignkey")
    op.drop_index("ix_sessions_username", table_name="sessions")
    op.drop_table("sessions")
    op.drop_table("users")
