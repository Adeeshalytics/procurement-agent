"""Database tests: the seed load, money precision, and the approval guards.

Runs against a throwaway `procurement_test` database in the compose PostgreSQL.
"""

from decimal import Decimal

import pytest
from fakes import dataset_llm
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import DBAPIError, ProgrammingError

from procurement.db import models as m
from procurement.parsing.run import parse_dataset
from procurement.seed.load import WorkflowDataExists, load_dataset, read_dataset, table_counts

pytestmark = pytest.mark.db


def test_table_counts_match_manifest(db, generated):
    with db.connect() as conn:
        counts = table_counts(conn)
    for table, value in counts.items():
        assert value == generated.manifest["counts"][table], table


def test_reload_is_idempotent(db, generated):
    first = load_dataset(db, generated.dir, generated.dir.parent)
    second = load_dataset(db, generated.dir, generated.dir.parent)
    assert first == second
    assert second["quotes"] == generated.manifest["counts"]["quotes"]


def test_money_is_stored_exactly(db, generated):
    cases = {c.case_id: c for c in generated.dataset.planted_cases}
    with db.connect() as conn:
        for case_id in ("C01", "C02"):
            price = conn.execute(
                select(m.Quote.unit_price_usd).where(m.Quote.quote_id == cases[case_id].quote_id)
            ).scalar_one()
            assert isinstance(price, Decimal)
            assert price == Decimal(cases[case_id].expected["unit_price_usd"])


def test_bid_data_sheet_override_is_linked(db):
    with db.connect() as conn:
        rows = conn.execute(
            select(
                m.Requirement.section,
                m.Requirement.clause_no,
                m.Requirement.params,
                m.Requirement.overridden_by,
            )
            .where(m.Requirement.tender_id == "T03", m.Requirement.kind == "quote_validity_days")
            .order_by(m.Requirement.requirement_id)
        ).all()
    itb, bds = rows
    assert (itb.section, itb.clause_no, itb.params["days"]) == ("I", "18.1", 91)
    assert (bds.section, bds.clause_no, bds.params["days"]) == ("II", "ITB 18.1", 120)
    assert itb.overridden_by is not None and bds.overridden_by is None


def test_full_text_search_finds_clauses(db):
    with db.connect() as conn:
        hits = (
            conn.execute(
                select(m.TenderChunk.clause_no).where(
                    m.TenderChunk.tender_id == "T01",
                    m.TenderChunk.tsv.op("@@")(func.plainto_tsquery("english", "shelf life remaining")),
                )
            )
            .scalars()
            .all()
        )
    assert "13.1" in hits


# ------------------------------------------------------------------ approval guards


def _new_bid_draft(conn, **overrides) -> int:
    values = {"tender_id": "T01", "item_id": "T01-001", "content": {"matrix": []}, **overrides}
    return conn.execute(insert(m.BidDraft).values(**values).returning(m.BidDraft.draft_id)).scalar_one()


@pytest.mark.usefixtures("clean_workflow")
def test_mcp_role_reads_data_and_stages_drafts(mcp_engine):
    with mcp_engine.begin() as conn:
        assert conn.execute(select(func.count()).select_from(m.Quote)).scalar_one() > 0
        draft_id = _new_bid_draft(conn)
        rfq_id = conn.execute(
            insert(m.RfqDraft)
            .values(
                tender_id="T01",
                item_id="T01-001",
                supplier_id="S01",
                requested_docs=["COA"],
                subject="RFQ",
                body="Please quote.",
            )
            .returning(m.RfqDraft.rfq_id)
        ).scalar_one()
        status = conn.execute(select(m.BidDraft.status).where(m.BidDraft.draft_id == draft_id)).scalar_one()
    assert status == "pending_approval" and rfq_id


@pytest.mark.usefixtures("clean_workflow")
def test_mcp_role_cannot_stage_an_approved_draft(mcp_engine):
    with pytest.raises(DBAPIError, match="pending_approval"), mcp_engine.begin() as conn:
        _new_bid_draft(conn, status="approved")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE bid_drafts SET status = 'approved'",
        "INSERT INTO approvals (bid_draft_id, draft_version, decision, decided_by) "
        "VALUES (1, 1, 'approved', 'x')",
        "SELECT * FROM approvals",
        "DELETE FROM quotes",
        "UPDATE quotes SET price_basis = 'CF'",
        "INSERT INTO agent_runs (tender_id, model) VALUES ('T01', 'x')",
        "SELECT * FROM users",
        "SELECT * FROM sessions",
        "INSERT INTO sessions (token_hash, username, expires_at) VALUES ('x', 'x', now())",
    ],
)
def test_mcp_role_cannot_approve_or_change_data(mcp_engine, statement):
    with pytest.raises(ProgrammingError, match="permission denied"), mcp_engine.begin() as conn:
        conn.execute(text(statement))


@pytest.mark.usefixtures("clean_workflow")
def test_approval_needs_a_matching_record_and_edits_return_to_pending(mcp_engine, api_engine, reviewer):
    with mcp_engine.begin() as conn:
        draft_id = _new_bid_draft(conn)

    # Approving without an approval record is refused
    with pytest.raises(DBAPIError, match="needs an approval record"), api_engine.begin() as conn:
        conn.execute(update(m.BidDraft).where(m.BidDraft.draft_id == draft_id).values(status="approved"))

    # With a record for the current version it succeeds
    with api_engine.begin() as conn:
        conn.execute(
            insert(m.Approval).values(
                bid_draft_id=draft_id, draft_version=1, decision="approved", decided_by=reviewer
            )
        )
        conn.execute(update(m.BidDraft).where(m.BidDraft.draft_id == draft_id).values(status="approved"))
        row = conn.execute(
            select(m.BidDraft.status, m.BidDraft.version).where(m.BidDraft.draft_id == draft_id)
        ).one()
    assert (row.status, row.version) == ("approved", 1)

    # Editing an approved draft bumps the version and returns it to pending
    with api_engine.begin() as conn:
        conn.execute(
            update(m.BidDraft)
            .where(m.BidDraft.draft_id == draft_id)
            .values(reviewer_note="Checked the totals.", updated_by=reviewer)
        )
        row = conn.execute(
            select(m.BidDraft.status, m.BidDraft.version).where(m.BidDraft.draft_id == draft_id)
        ).one()
    assert (row.status, row.version) == ("pending_approval", 2)

    # The old approval cannot be reused, and a stale-version approval is refused
    with pytest.raises(DBAPIError, match="needs an approval record"), api_engine.begin() as conn:
        conn.execute(update(m.BidDraft).where(m.BidDraft.draft_id == draft_id).values(status="approved"))
    with pytest.raises(DBAPIError, match="current version"), api_engine.begin() as conn:
        conn.execute(
            insert(m.Approval).values(
                bid_draft_id=draft_id, draft_version=1, decision="approved", decided_by=reviewer
            )
        )


@pytest.mark.usefixtures("clean_workflow")
def test_an_approval_must_name_a_real_user(mcp_engine, api_engine):
    with mcp_engine.begin() as conn:
        draft_id = _new_bid_draft(conn)
    with pytest.raises(DBAPIError, match="fk_approvals_decided_by"), api_engine.begin() as conn:
        conn.execute(
            insert(m.Approval).values(
                bid_draft_id=draft_id, draft_version=1, decision="approved", decided_by="nobody"
            )
        )


@pytest.mark.parametrize(
    "statement",
    [
        # Prices, results, citations, documents and supplier stay as code built them (decision 80)
        "UPDATE bid_drafts SET content = '{}'::jsonb",
        "UPDATE bid_drafts SET item_id = 'T01-002'",
        "UPDATE rfq_drafts SET requested_docs = '{COA}'",
        "UPDATE rfq_drafts SET supplier_id = 'S02'",
        "INSERT INTO bid_drafts (tender_id, item_id, content) VALUES ('T01', 'T01-001', '{}')",
        "UPDATE approvals SET decision = 'approved'",
        "DELETE FROM approvals",
        "INSERT INTO users (username, display_name, password_hash) VALUES ('x1', 'x', 'x')",
        "UPDATE users SET password_hash = 'x'",
        "UPDATE quotes SET price_basis = 'CF'",
    ],
)
def test_api_role_edits_only_what_a_person_may_edit(api_engine, statement):
    with pytest.raises(ProgrammingError, match="permission denied"), api_engine.begin() as conn:
        conn.execute(text(statement))


@pytest.mark.usefixtures("clean_workflow")
def test_loader_refuses_to_replace_data_under_drafts(db, mcp_engine, generated):
    with mcp_engine.begin() as conn:
        _new_bid_draft(conn)
    with pytest.raises(WorkflowDataExists):
        load_dataset(db, generated.dir, generated.dir.parent)


def test_parsed_dataset_loads_with_its_provenance(db, generated, tmp_path):
    _manifest, _parties, tenders, _quotes = read_dataset(generated.dir)
    out = tmp_path / "parsed" / "seed-42"
    report = parse_dataset(generated.dir, out, dataset_llm(tenders), progress=lambda _msg: None)
    assert report["summary"]["passed"]
    try:
        counts = load_dataset(db, out, tmp_path)
        assert counts["tender_items"] == generated.manifest["counts"]["tender_items"]
        with db.connect() as conn:
            sources = conn.execute(select(m.Tender.data_source).distinct()).scalars().all()
            amended = conn.execute(
                select(func.count())
                .select_from(m.TenderChunk)
                .where(m.TenderChunk.amends_section.is_not(None))
            ).scalar_one()
        assert sources == ["parsed"]
        assert amended == sum(1 for t in tenders for c in t.clauses if c.amends)
    finally:
        load_dataset(db, generated.dir, generated.dir.parent)  # restore ground truth for other tests


@pytest.mark.usefixtures("clean_workflow")
def test_the_visitor_account_cannot_decide_or_edit_even_through_the_api_role(mcp_engine, api_engine):
    """Decision 89: the reviewer guard refuses the visitor, whatever the application does."""
    with mcp_engine.begin() as conn:
        draft_id = _new_bid_draft(conn)
    with pytest.raises(DBAPIError, match="only an active reviewer"), api_engine.begin() as conn:
        conn.execute(
            insert(m.Approval).values(
                bid_draft_id=draft_id, draft_version=1, decision="approved", decided_by="visitor"
            )
        )
    with pytest.raises(DBAPIError, match="only an active reviewer"), api_engine.begin() as conn:
        conn.execute(
            update(m.BidDraft)
            .where(m.BidDraft.draft_id == draft_id)
            .values(reviewer_note="ok", updated_by="visitor")
        )
