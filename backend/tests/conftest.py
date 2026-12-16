from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import Engine, create_engine, text

from procurement.config import Settings, get_settings
from procurement.db.admin import setup_database
from procurement.generator.build import Dataset, generate
from procurement.generator.writer import write_dataset
from procurement.seed.load import load_dataset

SEED = 42
TEST_DB = "procurement_test"
# Test-only sign-in for the throwaway test database; never used elsewhere
REVIEWER = "reviewer-1"
REVIEWER_PASSWORD = "test-password-not-secret"


@dataclass
class Generated:
    dir: Path
    manifest: dict
    dataset: Dataset


@pytest.fixture(scope="session")
def generated(tmp_path_factory) -> Generated:
    out = tmp_path_factory.mktemp("gen") / f"seed-{SEED}"
    ds = generate(SEED)
    manifest = write_dataset(ds, out)
    return Generated(out, manifest, ds)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


def _recreate_test_db(settings: Settings) -> None:
    try:
        conn = psycopg.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.postgres_user,
            password=settings.postgres_password.get_secret_value(),
            dbname=settings.postgres_db,
            autocommit=True,
            connect_timeout=5,
        )
    except psycopg.OperationalError as exc:  # fail loudly, never skip silently
        pytest.fail(f"PostgreSQL is not reachable; start it with `docker compose up -d db` ({exc})")
    with conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DB}")


@pytest.fixture(scope="session")
def db(settings: Settings, generated: Generated) -> Engine:
    _recreate_test_db(settings)
    setup_database(settings, TEST_DB)
    engine = create_engine(settings.db_url("owner", TEST_DB))
    load_dataset(engine, generated.dir, generated.dir.parent)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def mcp_engine(settings: Settings, db: Engine) -> Engine:
    engine = create_engine(settings.db_url("mcp", TEST_DB))
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def api_engine(settings: Settings, db: Engine) -> Engine:
    engine = create_engine(settings.db_url("api", TEST_DB))
    yield engine
    engine.dispose()


@pytest.fixture
def clean_workflow(db: Engine):
    yield
    with db.begin() as conn:
        for table in ("approvals", "bid_drafts", "rfq_drafts", "agent_steps", "live_runs", "agent_runs"):
            conn.execute(text(f"DELETE FROM {table}"))


@pytest.fixture(scope="session")
def reviewer(db: Engine) -> str:
    """A user in the test database, for approvals and sign-in."""
    from procurement.api.auth import password_hash

    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (username, display_name, password_hash) "
                "VALUES (:u, 'Reviewer One', :h) ON CONFLICT (username) DO NOTHING"
            ),
            {"u": REVIEWER, "h": password_hash.hash(REVIEWER_PASSWORD)},
        )
    return REVIEWER
