"""Search over the test database with fake (bag-of-words) embeddings: tests the SQL, rank
merging, the similarity floor and amendment links. Live ranking quality is in test_live.py."""

import pytest
from sqlalchemy import func, select

from procurement.db import models as m
from procurement.llm.fake import FakeLLM
from procurement.search import index_chunks, search

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def indexed(db):
    llm = FakeLLM()
    index_chunks(db, llm)
    return llm


def test_every_clause_is_embedded_once(db, indexed):
    with db.connect() as conn:
        missing = conn.execute(
            select(func.count()).select_from(m.TenderChunk).where(m.TenderChunk.embedding.is_(None))
        ).scalar_one()
    assert missing == 0
    assert index_chunks(db, indexed) == 0  # nothing left to embed


def test_bid_data_sheet_entry_is_returned_and_governs(db, indexed):
    with db.connect() as conn:
        hits = search(conn, indexed, "T07", "bid validity period days", k=3, min_similarity=0.1)
    found = {(h.section, h.clause_no): h for h in hits}
    assert ("II", "ITB 18.1") in found
    itb = found.get(("I", "18.1"))
    if itb:
        assert [a["clause_no"] for a in itb.amended_by] == ["ITB 18.1"]
    bds = found[("II", "ITB 18.1")]
    assert bds.amends["section"] == "I" and bds.amends["clause_no"] == "18.1"
    assert "120 days" in bds.text and bds.page > 0


def test_special_conditions_entry_governs_transport(db, indexed):
    with db.connect() as conn:
        hits = search(conn, indexed, "T08", "air only items shipped by sea", k=3, min_similarity=0.1)
    assert ("IV", "GCC 12.1") in {(h.section, h.clause_no) for h in hits[:3]}


def test_nothing_similar_enough_gives_no_result(db, indexed):
    with db.connect() as conn:
        assert search(conn, indexed, "T01", "quantum chromodynamics lattice", k=3, min_similarity=0.3) == []


def test_results_stay_within_the_tender(db, indexed):
    with db.connect() as conn:
        hits = search(conn, indexed, "T03", "shelf life remaining", k=5, min_similarity=0.05)
    assert hits and all(h.tender_id == "T03" for h in hits)
