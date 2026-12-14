"""PDF tests: the ground truth (pages, items, dates) matches what the PDFs actually show."""

import re

import pytest
from pypdf import PdfReader

from procurement.generator.catalog import DISCLAIMER
from procurement.generator.clauses import fmt_date


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


@pytest.fixture(scope="module")
def pdf_pages(generated):
    pages = {}
    for t in generated.dataset.tenders:
        reader = PdfReader(generated.dir / t.pdf_file)
        pages[t.tender_id] = [p.extract_text() or "" for p in reader.pages]
    return pages


def test_page_counts_match_ground_truth(generated, pdf_pages):
    for t in generated.dataset.tenders:
        assert len(pdf_pages[t.tender_id]) == t.page_count


def test_layouts_vary(generated):
    assert {t.layout_variant for t in generated.dataset.tenders} == {"A", "B", "C"}


def test_each_clause_is_on_its_recorded_page(generated, pdf_pages):
    for t in generated.dataset.tenders:
        for c in t.clauses:
            page = _squash(pdf_pages[t.tender_id][c.page - 1])
            assert _squash(c.clause_no) in page, (t.tender_id, c.clause_no, c.page)
            assert _squash(c.text[:60]) in page, (t.tender_id, c.clause_no, c.page)


def test_notes_are_on_the_recorded_page(generated, pdf_pages):
    for t in generated.dataset.tenders:
        for rule in t.document_rules:
            page = pdf_pages[t.tender_id][rule.page - 1]
            assert rule.note_ref in page, (t.tender_id, rule.rule_id)
        assert "Notes" in pdf_pages[t.tender_id][t.notes_page - 1]


def test_every_schedule_row_is_in_the_pdf(generated, pdf_pages):
    for t in generated.dataset.tenders:
        text = _squash(" ".join(pdf_pages[t.tender_id]))
        for item in t.items:
            assert _squash(item.material_name) in text, (t.tender_id, item.item_no)
            assert _squash(item.pack_size) in text, (t.tender_id, item.item_no)


def test_form_date_and_validity_period_are_printed(generated, pdf_pages):
    for t in generated.dataset.tenders:
        text = _norm(" ".join(pdf_pages[t.tender_id]))
        assert f"remain valid until {fmt_date(t.form_validity_date)}" in text
        governing = f"{t.quote_validity_days} days after the bid closing date"
        assert governing in text


def test_cover_page_carries_the_synthetic_disclaimer(generated, pdf_pages):
    for t in generated.dataset.tenders:
        assert _norm(DISCLAIMER) in _norm(pdf_pages[t.tender_id][0])


def test_no_bid_security_text_in_pdfs(pdf_pages):
    for tender_id, pages in pdf_pages.items():
        text = " ".join(pages).lower()
        assert "security" not in text and "lkr" not in text, tender_id
