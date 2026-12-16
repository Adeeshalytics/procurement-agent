"""Stage 9: read-only visitors, live-run requests, recorded runs.

- users.role: 'reviewer' (decides and edits) or 'visitor' (reads only). A built-in
  'visitor' account has no usable password; the "Look around" button opens its sessions.
- live_runs: one row per agent run started from the web, for the rate limits.
- agent_runs.recorded: runs loaded from the committed recording (decision 90).
- reviewer_guard: only a reviewer can be recorded as deciding or editing a draft.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

REVIEWER_GUARD = r"""
CREATE OR REPLACE FUNCTION reviewer_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    who text;
BEGIN
    IF TG_TABLE_NAME = 'approvals' THEN
        who := NEW.decided_by;
    ELSIF NEW.updated_by IS DISTINCT FROM OLD.updated_by
          OR (to_jsonb(NEW) - ARRAY['status', 'version', 'updated_at'])
             IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status', 'version', 'updated_at']) THEN
        who := NEW.updated_by;
        IF who IS NULL THEN
            RETURN NEW;  -- only an edit with no named person; draft_guard still applies
        END IF;
    ELSE
        RETURN NEW;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM users u WHERE u.username = who) THEN
        RETURN NEW;  -- an unknown name is refused by the foreign key to users
    END IF;
    IF NOT EXISTS (SELECT 1 FROM users u WHERE u.username = who AND u.role = 'reviewer' AND u.is_active) THEN
        RAISE EXCEPTION 'only an active reviewer can decide or edit a draft'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.add_column("users", sa.Column("role", sa.Text(), server_default="reviewer", nullable=False))
    op.create_check_constraint("ck_users_role", "users", "role IN ('reviewer', 'visitor')")
    # '!' is not a valid hash, so nobody can sign in as the visitor with a password
    op.execute(
        "INSERT INTO users (username, display_name, password_hash, role) "
        "VALUES ('visitor', 'Visitor', '!', 'visitor') ON CONFLICT (username) DO NOTHING"
    )

    op.create_table(
        "live_runs",
        sa.Column("run_id", sa.UUID(), primary_key=True),
        sa.Column("item_id", sa.Text(), sa.ForeignKey("tender_items.item_id"), nullable=False),
        sa.Column("requested_by", sa.Text(), sa.ForeignKey("users.username"), nullable=False),
        # SHA-256 of the session token and the client address; counted for the per-visitor limit
        sa.Column("session_hash", sa.Text(), nullable=False),
        sa.Column("client_ip", sa.Text(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_live_runs_requested_at", "live_runs", ["requested_at"])

    op.add_column(
        "agent_runs", sa.Column("recorded", sa.Boolean(), server_default=sa.false(), nullable=False)
    )

    op.execute(REVIEWER_GUARD)
    op.execute(
        "CREATE TRIGGER approvals_reviewer_guard BEFORE INSERT ON approvals "
        "FOR EACH ROW EXECUTE FUNCTION reviewer_guard();"
    )
    for table in ("bid_drafts", "rfq_drafts"):
        op.execute(
            f"CREATE TRIGGER {table}_reviewer_guard BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION reviewer_guard();"
        )


def downgrade() -> None:
    for table in ("bid_drafts", "rfq_drafts"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_reviewer_guard ON {table};")
    op.execute("DROP TRIGGER IF EXISTS approvals_reviewer_guard ON approvals;")
    op.execute("DROP FUNCTION IF EXISTS reviewer_guard();")
    op.drop_column("agent_runs", "recorded")
    op.drop_index("ix_live_runs_requested_at", table_name="live_runs")
    op.drop_table("live_runs")
    op.execute("DELETE FROM sessions WHERE username = 'visitor'")
    op.execute("DELETE FROM users WHERE username = 'visitor'")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.drop_column("users", "role")
