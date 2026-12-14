"""Parse one tender PDF into the same record shape as the generator's ground truth.

Code reads the structure (cover, clauses, schedule, notes layout). The model reads only the
free-text specifications and the notes. Every parsed item and rule is validated; anything
that fails is kept but marked needs_review with the reasons.
"""

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from procurement.generator.schema import (
    DeliverySplit,
    DocumentRuleRec,
    MaterialRec,
    TenderItemRec,
    TenderRec,
)
from procurement.llm.base import LLMClient, LLMError
from procurement.parsing import schedule as sch
from procurement.parsing.clauses import ParseError, Sections, parse_clauses, split_sections
from procurement.parsing.extract import extract_rules, extract_specs, squash
from procurement.parsing.notes import split_notes
from procurement.parsing.pdftext import Line, normalise_space, read_pdf
from procurement.parsing.requirements import build_requirements

DATE = r"(\d{1,2} [A-Z][a-z]+ \d{4})"


@dataclass
class ParseResult:
    tender: TenderRec
    issues: list[str] = field(default_factory=list)  # tender-level problems
    unreadable_rows: list[int] = field(default_factory=list)


def _date(text: str) -> date:
    return datetime.strptime(text, "%d %B %Y").date()


def _search(pattern: str, lines: list[Line], what: str) -> re.Match:
    text = normalise_space(" ".join(ln.text for ln in lines))
    m = re.search(pattern, text)
    if not m:
        raise ParseError(f"{what} not found")
    return m


def _cover(sections: Sections) -> dict:
    lines = sections.cover
    texts = [ln.text for ln in lines]
    try:
        ifb = texts.index("Invitation for Bids")
    except ValueError as exc:
        raise ParseError("cover page title not found") from exc
    return {
        "buyer_name": texts[ifb - 1] if ifb else "",
        "title": texts[ifb + 1],
        "reference": _search(r"Tender reference:\s*(\S+)", lines, "tender reference").group(1),
        "closing_date": _date(_search(rf"Bid closing date:\s*{DATE}", lines, "closing date").group(1)),
    }


class Catalogue:
    """The buyer-independent material master used to recognise schedule rows."""

    def __init__(self, materials: list[MaterialRec]):
        self.by_squash = {squash(m.name + m.grade): m for m in materials}
        for m in materials:
            for alias in m.synonyms:
                self.by_squash.setdefault(squash(alias + m.grade), m)

    def find(self, name: str, grade: str | None) -> MaterialRec | None:
        if grade is None:
            return None
        return self.by_squash.get(squash(name + grade))


def _item(
    tender_id: str, row: sch.RawRow, catalogue: Catalogue
) -> tuple[TenderItemRec | None, str, list[str]]:
    notes: list[str] = []
    name, grade = sch.split_material(row.cell("material"), row.cell("grade") or None)
    material = catalogue.find(name, grade)
    if material is None:
        notes.append(f"material '{name}' grade '{grade}' is not in the catalogue")
    category = sch.parse_category(row.cell("category"))
    if category is None:
        notes.append(f"category '{row.cell('category')}' not recognised")
    elif material is not None and material.category != category:
        notes.append(f"category {category} differs from catalogue category {material.category}")
    quantity = sch.parse_quantity(row.cell("quantity"))
    splits = sch.parse_delivery(row.cell("delivery"))
    if quantity is None or quantity <= 0:
        notes.append("quantity not readable")
    if not splits:
        notes.append("delivery schedule not readable")
    elif quantity is not None and sum(q for _, q in splits) != quantity:
        notes.append("delivery quantities do not add up to the item quantity")
    shelf = sch.parse_shelf_life_years(row.cell("shelf_life"))
    if shelf not in (3, 4):
        notes.append(f"minimum shelf life '{row.cell('shelf_life')}' not readable as 3 or 4 years")
    sample = sch.parse_quantity(row.cell("sample"))
    pack = row.cell("pack")
    if not pack:
        notes.append("pack size missing")
    spec_text = "\n".join(row.spec_lines) if row.spec_lines else row.cell_lines("specs")

    if category is None or quantity is None or shelf not in (3, 4) or sample is None:
        return None, spec_text, notes  # cannot be stored as an item; reported as unreadable
    item = TenderItemRec(
        item_id=f"{tender_id}-{row.item_no:03d}",
        item_no=row.item_no,
        material_name=material.name if material else name,
        pharmacopoeia_grade=material.grade if material else (grade or ""),
        material_key=material.material_key if material else None,
        category=category,
        specs={},
        pack_size=pack,
        quantity_kg=quantity,
        delivery_splits=[DeliverySplit(month=mo, quantity_kg=q) for mo, q in splits or []],
        transport_mode=sch.parse_transport(row.cell("transport")),
        min_shelf_life_years=shelf,
        sample_qty_g=int(sample),
    )
    return item, spec_text, notes


def parse_tender(
    pdf: Path, tender_id: str, materials: list[MaterialRec], llm: LLMClient, out_dir: Path | None = None
) -> ParseResult:
    pages = read_pdf(pdf)
    sections = split_sections(pages)
    cover = _cover(sections)
    clauses = parse_clauses(sections)
    form_validity = _date(
        _search(rf"remain valid until {DATE}", sections.body["V"], "bid form date").group(1)
    )

    body = sections.body["VI"]
    cut = next((i for i, ln in enumerate(body) if ln.text == "Notes" and all(w.bold for w in ln.words)), None)
    if cut is None:
        raise ParseError("notes heading not found in Section VI")
    rows = sch.read_rows(body[:cut])
    catalogue = Catalogue(materials)
    result_issues: list[str] = []

    items: list[TenderItemRec] = []
    item_notes: dict[int, list[str]] = {}
    spec_raw: dict[int, str] = {}
    unreadable: list[int] = []
    for row in rows:
        item, spec_text, notes = _item(tender_id, row, catalogue)
        if item is None:
            unreadable.append(row.item_no)
            result_issues.append(f"item {row.item_no} unreadable: {'; '.join(notes)}")
            continue
        items.append(item)
        item_notes[item.item_no] = notes
        spec_raw[item.item_no] = spec_text

    numbers = [r.item_no for r in rows]
    if numbers != list(range(1, len(numbers) + 1)):
        result_issues.append("item numbers are not 1..N without gaps")
        for n in numbers:
            item_notes.setdefault(n, []).append("item numbering has gaps or repeats")

    try:
        specs = extract_specs(llm, {n: t for n, t in spec_raw.items() if t.strip()})
    except LLMError as exc:
        result_issues.append(f"specification extraction failed: {exc}")
        specs = {}
    for item in items:
        got, problems = specs.get(item.item_no, ({}, ["specification not extracted"]))
        item.specs = got
        item_notes[item.item_no].extend(problems)
        item.validation_notes = item_notes[item.item_no]
        item.validation_status = "needs_review" if item.validation_notes else "valid"

    notes = split_notes(body[cut + 1 :])
    note_pages = {n.note_ref: n.page for n in notes}
    rules: list[DocumentRuleRec] = []
    for rule, problems in extract_rules(llm, notes):
        condition: dict = {}
        if rule.with_product_list:
            condition["with_product_list"] = True
        if rule.european_origin_only:
            condition["origin"] = "european"
        rules.append(
            DocumentRuleRec(
                rule_id=f"{tender_id}-D{len(rules) + 1:02d}",
                category=rule.category,
                document_type=rule.document_type,
                due_stage=rule.due_stage,
                bid_commitment_required=rule.bid_commitment_required,
                condition=condition,
                note_ref=rule.note_ref,
                page=note_pages.get(rule.note_ref, 0),
                validation_status="needs_review" if problems else "valid",
                evidence=rule.evidence,
            )
        )
        if problems:
            result_issues.append(
                f"rule {rule.note_ref} {rule.category}/{rule.document_type}: {'; '.join(problems)}"
            )

    requirements = build_requirements(tender_id, clauses, items)
    governing = [r for r in requirements if r.kind == "quote_validity_days" and r.overridden_by is None]
    if len(governing) != 1:
        raise ParseError("could not determine the governing quote validity clause")

    pdf_file = os.path.relpath(pdf, out_dir).replace(os.sep, "/") if out_dir else pdf.name
    tender = TenderRec(
        tender_id=tender_id,
        reference=cover["reference"],
        title=cover["title"],
        buyer_name=cover["buyer_name"],
        closing_date=cover["closing_date"],
        form_validity_date=form_validity,
        quote_validity_days=governing[0].params["days"],
        pdf_file=pdf_file,
        data_source="parsed",
        clauses=clauses,
        items=items,
        requirements=requirements,
        document_rules=rules,
        notes_page=notes[0].page,
        page_count=len(pages),
    )
    return ParseResult(tender, result_issues, unreadable)
