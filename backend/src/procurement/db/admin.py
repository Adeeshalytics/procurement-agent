"""Database administration: migrations, restricted roles and their grants.

Two login roles besides the owner:
- pa_mcp (MCP server): reads data and inserts drafts. It cannot update drafts
  or touch approvals, so no MCP tool can approve anything.
- pa_api (FastAPI): records approvals, decides drafts, edits only the fields a
  person may edit, manages sign-in sessions and writes traces. It cannot change a
  draft's prices, results or citations, or create users.
"""

from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Engine, create_engine

from procurement.config import Settings

BACKEND_DIR = Path(__file__).resolve().parents[3]

DATA_TABLES = (
    "materials",
    "manufacturers",
    "suppliers",
    "certificates",
    "supply_history",
    "tenders",
    "tender_chunks",
    "tender_items",
    "requirements",
    "document_rules",
    "quotes",
)
DRAFT_TABLES = ("bid_drafts", "rfq_drafts")
TRACE_TABLES = ("agent_runs", "agent_steps")
# Columns a signed-in person may change through FastAPI (decision 80). Any other
# column of a draft (content, prices, documents, supplier) stays as code built it.
API_EDITABLE = {
    "bid_drafts": ("status", "reviewer_note", "updated_by", "updated_at"),
    "rfq_drafts": ("status", "subject", "body", "updated_by", "updated_at"),
}


def owner_engine(settings: Settings, database: str | None = None) -> Engine:
    return create_engine(settings.db_url("owner", database))


def run_migrations(settings: Settings, database: str | None = None) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    engine = owner_engine(settings, database)
    with engine.begin() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")
    engine.dispose()


def _connect(settings: Settings, database: str | None = None) -> psycopg.Connection:
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
        dbname=database or settings.postgres_db,
        autocommit=True,
    )


def ensure_roles(settings: Settings) -> None:
    """Create or update the restricted login roles (cluster-wide)."""
    roles = [
        (settings.mcp_db_user, settings.mcp_db_password.get_secret_value()),
        (settings.api_db_user, settings.api_db_password.get_secret_value()),
    ]
    with _connect(settings) as conn:
        for name, password in roles:
            if not password:
                raise RuntimeError(f"No password set for database role {name}; check .env")
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
            if not exists:
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(name)))
            conn.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}").format(
                    sql.Identifier(name), sql.Literal(password)
                )
            )


def apply_grants(settings: Settings, database: str | None = None) -> None:
    """Reset and apply table privileges for the restricted roles. Safe to rerun."""
    mcp = sql.Identifier(settings.mcp_db_user)
    api = sql.Identifier(settings.api_db_user)

    def tables(names: tuple[str, ...]) -> sql.Composed:
        return sql.SQL(", ").join(sql.Identifier(n) for n in names)

    statements = [
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}, {}").format(mcp, api),
        sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}, {}").format(mcp, api),
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}, {}").format(mcp, api),
        # MCP server: read data and drafts, insert drafts only
        sql.SQL("GRANT SELECT ON {} TO {}").format(tables(DATA_TABLES + DRAFT_TABLES), mcp),
        sql.SQL("GRANT INSERT ON {} TO {}").format(tables(DRAFT_TABLES), mcp),
        # FastAPI: read everything, decide drafts, write traces
        sql.SQL("GRANT SELECT ON {} TO {}").format(
            tables(DATA_TABLES + DRAFT_TABLES + TRACE_TABLES + ("approvals",)), api
        ),
        sql.SQL("GRANT INSERT, UPDATE ON {} TO {}").format(tables(TRACE_TABLES), api),
        *(
            sql.SQL("GRANT UPDATE ({}) ON {} TO {}").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in cols), sql.Identifier(table), api
            )
            for table, cols in API_EDITABLE.items()
        ),
        sql.SQL("GRANT INSERT ON approvals TO {}").format(api),
        # Sign-in: read users, manage sessions. Users are created by the owner (CLI).
        sql.SQL("GRANT SELECT ON users TO {}").format(api),
        sql.SQL("GRANT SELECT, INSERT, DELETE ON sessions TO {}").format(api),
        # Live-run requests, counted for the rate limits (decision 91)
        sql.SQL("GRANT SELECT, INSERT ON live_runs TO {}").format(api),
        sql.SQL("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {}, {}").format(mcp, api),
    ]
    with _connect(settings, database) as conn:
        for statement in statements:
            conn.execute(statement)


def setup_database(settings: Settings, database: str | None = None) -> None:
    ensure_roles(settings)
    run_migrations(settings, database)
    apply_grants(settings, database)
