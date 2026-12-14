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
