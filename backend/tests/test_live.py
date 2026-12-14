"""Opt-in checks against the real model (pytest -m live). They use the response cache, so a
repeat run makes no new calls. The eval-time parse report runs all ten tenders."""

import pytest

from procurement.generator.schema import Parties, TenderRec
from procurement.llm import get_llm
from procurement.parsing.pipeline import parse_tender
from procurement.parsing.report import compare
from procurement.search import index_chunks, search

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def llm():
    return get_llm()


@pytest.mark.parametrize("tender_id", ["T07", "T08"])
def test_live_parse_matches_ground_truth(generated, llm, tender_id):
    parties = Parties.model_validate_json((generated.dir / "parties.json").read_text(encoding="utf-8"))
    truth = TenderRec.model_validate_json(
        (generated.dir / "tenders" / f"{tender_id}.json").read_text("utf-8")
    )
    result = parse_tender(generated.dir / truth.pdf_file, tender_id, parties.materials, llm)
    rep = compare(truth, result.tender, result.issues)
    assert rep.passed
    assert rep.items_wrong_not_flagged == 0  # any model error must be caught by validation
    assert rep.model["spec_pairs"].rate >= 0.9


@pytest.mark.db
@pytest.mark.parametrize(
    ("tender_id", "query", "section", "clause_no"),
    [
        ("T07", "how many days must a bid remain valid", "II", "ITB 18.1"),  # R01: BDS governs
        ("T08", "how many days must a bid remain valid", "I", "18.1"),  # R02: no BDS entry
        ("T08", "can an air only item be shipped by sea", "IV", "GCC 12.1"),  # R02: SCC governs
    ],
)
def test_live_search_puts_the_governing_clause_in_the_top_three(
    db, settings, llm, tender_id, query, section, clause_no
):
    index_chunks(db, llm, tender_id)
    with db.connect() as conn:
        hits = search(conn, llm, tender_id, query, k=3)
    top = {(h.section, h.clause_no) for h in hits}
    governing = {(a["section"], a["clause_no"]) for h in hits for a in h.amended_by}
    assert (section, clause_no) in top | governing


@pytest.mark.db
def test_live_search_returns_nothing_for_an_unrelated_question(db, settings, llm):
    index_chunks(db, llm, "T01")
    with db.connect() as conn:
        assert search(conn, llm, "T01", "what is the capital of France", k=3) == []


@pytest.mark.db
@pytest.mark.usefixtures("clean_workflow")
def test_live_agent_saves_a_draft_for_one_item(db, mcp_engine, api_engine, settings, llm, generated):
    """Stage 5 done-when: Gemini works through the C01 item and saves the bid draft."""
    import asyncio

    from sqlalchemy import text

    from procurement.agent.run import run_items
    from procurement.mcp_server.server import build_server
    from procurement.mcp_server.service import ProcurementService
    from procurement.rules import RuleConfig

    c01 = next(c for c in generated.dataset.planted_cases if c.case_id == "C01")
    index_chunks(db, llm, c01.tender_id)
    server = build_server(ProcurementService(mcp_engine, llm, RuleConfig(), settings.search_min_similarity))
    [r] = asyncio.run(
        run_items(
            c01.tender_id, [c01.item_id], server=server, llm=llm, settings=settings, trace_engine=api_engine
        )
    )
    assert (r.status, r.outcome) == ("succeeded", "draft_saved"), r.error
    assert r.tool_calls <= settings.agent_max_steps
    assert [d["quote_id"] for d in r.staged["bid_drafts"]] == [c01.expected["quote_id"]]
    assert r.staged["rfqs"] == []  # Q0001 has every document; the other quote fails transport
    with api_engine.connect() as conn:
        draft = conn.execute(
            text("SELECT status, content FROM bid_drafts WHERE created_by_run_id = :r"), {"r": r.run_id}
        ).one()
        kinds = conn.execute(
            text("SELECT kind, tool_name FROM agent_steps WHERE run_id = :r ORDER BY step_no"),
            {"r": r.run_id},
        ).all()
    assert draft.status == "pending_approval"
    assert draft.content["price"]["total_usd"] == c01.expected["total_usd"]
    tools = [t for k, t in kinds if k == "tool_call"]
    assert {"check_compliance", "save_bid_draft"} <= set(tools)
    assert kinds[0].kind == "model_call" and kinds[-1].kind == "model_call"
