"""Render a tender as a text PDF in one of three layouts.

Layouts differ in clause numbering, schedule table shape, units and the notes page, so
the Stage 2 parser cannot be fitted to a single template. Rendering is deterministic
(reportlab invariant mode) and records the page on which each clause and note starts.
"""

from collections.abc import Callable
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from procurement.generator.catalog import BUYER_NAME, CATEGORY_LABELS, DISCLAIMER
from procurement.generator.clauses import NOTES, fmt_date
from procurement.generator.schema import ClauseRec, TenderItemRec, TenderRec

SECTION_TITLES = {
    "I": "Instructions to Bidders",
    "II": "Bid Data Sheet",
    "III": "General Conditions of Contract",
    "IV": "Special Conditions of Contract",
    "V": "Bidding Forms",
    "VI": "Schedule of Requirements",
}
MARGIN = 18 * mm


class Anchor(Flowable):
    """Zero-size marker; the document records the page it lands on."""

    def __init__(self, key: str):
        super().__init__()
        self.key = key

    def wrap(self, avail_width, avail_height):
        return (0, 0)

    def draw(self):
        pass


class _TenderDoc(BaseDocTemplate):
    def __init__(self, filename: str, reference: str, **kw):
        super().__init__(filename, pagesize=A4, invariant=1, **kw)
        self.anchors: dict[str, int] = {}
        self.reference = reference
        pw, ph = A4
        lw, lh = landscape(A4)
        self.addPageTemplates(
            [
                PageTemplate(
                    id="portrait",
                    frames=[Frame(MARGIN, MARGIN, pw - 2 * MARGIN, ph - 2 * MARGIN, id="p")],
                    onPage=self._footer,
                    pagesize=A4,
                ),
                PageTemplate(
                    id="landscape",
                    frames=[Frame(MARGIN, MARGIN, lw - 2 * MARGIN, lh - 2 * MARGIN, id="l")],
                    onPage=self._footer,
                    pagesize=landscape(A4),
                ),
            ]
        )

    def _footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        width = canvas._pagesize[0]
        canvas.drawCentredString(width / 2, 9 * mm, f"{self.reference} - Page {doc.page}")
        canvas.drawString(MARGIN, canvas._pagesize[1] - 11 * mm, BUYER_NAME)
        canvas.restoreState()

    def afterFlowable(self, flowable):
        if isinstance(flowable, Anchor):
            self.anchors.setdefault(flowable.key, self.page)


def _styles(variant: str) -> dict[str, ParagraphStyle]:
    font, bold, size = {
        "A": ("Helvetica", "Helvetica-Bold", 9.5),
        "B": ("Times-Roman", "Times-Bold", 10.0),
        "C": ("Helvetica", "Helvetica-Bold", 9.0),
    }[variant]
    body = ParagraphStyle("body", fontName=font, fontSize=size, leading=size * 1.3, spaceAfter=4)
    return {
        "body": body,
        "small": ParagraphStyle("small", parent=body, fontSize=7.2, leading=8.8, spaceAfter=0),
        "group": ParagraphStyle("group", parent=body, fontName=bold, spaceBefore=6, spaceAfter=3),
        "section": ParagraphStyle(
            "section", parent=body, fontName=bold, fontSize=13, leading=16, spaceAfter=10
        ),
        "title": ParagraphStyle(
            "title", parent=body, fontName=bold, fontSize=18, leading=23, alignment=1, spaceAfter=14
        ),
        "center": ParagraphStyle("center", parent=body, alignment=1),
        "bold": ParagraphStyle("bold", parent=body, fontName=bold),
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(text), style)


def _anchored(key: str, *flowables: Flowable) -> KeepTogether:
    return KeepTogether([Anchor(key), *flowables])


def clause_key(section: str, clause_no: str) -> str:
    return f"clause:{section}:{clause_no}"


# ---------------------------------------------------------------- clause sections


def _display_no(variant: str, clause: ClauseRec) -> str:
    if variant == "B" and clause.section == "I":
        return f"ITB {clause.clause_no}"
    if variant == "B" and clause.section == "III":
        return f"GCC {clause.clause_no}"
    return clause.clause_no


def _clause_flowables(variant: str, clauses: list[ClauseRec], st, width: float) -> list[Flowable]:
    out: list[Flowable] = []
    last_group = None
    for c in clauses:
        key = clause_key(c.section, c.clause_no)
        no = _display_no(variant, c)
        if c.section in ("I", "III"):
            group = c.clause_no.split(".")[0]
            if group != last_group:
                label = {
                    "A": f"{group}. {c.heading}",
                    "B": f"Clause {group} - {c.heading}",
                    "C": c.heading.upper(),
                }[variant]
                out.append(_p(label, st["group"]))
                last_group = group
            if variant == "C":
                table = Table(
                    [[_p(no, st["bold"]), _p(c.text, st["body"])]], colWidths=[20 * mm, width - 20 * mm]
                )
                table.setStyle(
                    TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)])
                )
                out.append(_anchored(key, table))
            else:
                text = f"<b>{escape(no)}</b>&nbsp;&nbsp;{escape(c.text)}"
                out.append(_anchored(key, Paragraph(text, st["body"])))
        else:  # Bid Data Sheet / Special Conditions entries
            if variant == "A":
                out.append(
                    _anchored(
                        key,
                        _p(c.heading, st["group"]),
                        Paragraph(f"<b>{escape(no)}</b> - {escape(c.text)}", st["body"]),
                    )
                )
            else:
                cols = [26 * mm, 45 * mm, width - 71 * mm]
                row = [_p(no, st["bold"]), _p(c.heading, st["body"]), _p(c.text, st["body"])]
                table = Table([row], colWidths=cols)
                style = [("VALIGN", (0, 0), (-1, -1), "TOP")]
                if variant == "B":
                    style.append(("GRID", (0, 0), (-1, -1), 0.4, colors.grey))
                table.setStyle(TableStyle(style))
                out.append(_anchored(key, table))
    return out


# ---------------------------------------------------------------- schedule


def _qty(value, variant: str) -> str:
    whole = int(value)
    return f"{whole}" if variant == "B" else f"{whole:,}"


def _month_label(month: str, variant: str) -> str:
    import calendar

    year, mon = month.split("-")
    if variant == "A":
        return f"{calendar.month_abbr[int(mon)]}-{year}"
    if variant == "B":
        return f"{calendar.month_name[int(mon)]} {year}"
    return month


def _delivery(item: TenderItemRec, variant: str) -> str:
    parts = [f"{_month_label(s.month, variant)}" for s in item.delivery_splits]
    qtys = [_qty(s.quantity_kg, variant) for s in item.delivery_splits]
    if variant == "A":
        return "; ".join(f"{m}: {q}" for m, q in zip(parts, qtys, strict=True))
    if variant == "B":
        return "<br/>".join(f"{m} - {q} kg" for m, q in zip(parts, qtys, strict=True))
    return ", ".join(f"{m} ({q} kg)" for m, q in zip(parts, qtys, strict=True))


def _shelf(item: TenderItemRec, variant: str) -> str:
    y = item.min_shelf_life_years
    return {"A": f"{y} years", "B": f"{y * 12} months", "C": f"{y} yrs"}[variant]


def _transport(item: TenderItemRec, variant: str) -> str:
    air = item.transport_mode == "air_only"
    return {
        "A": "Air only" if air else "-",
        "B": "AIR ONLY" if air else "Not specified",
        "C": "Air Only" if air else "",
    }[variant]


def _specs(item: TenderItemRec, sep: str) -> str:
    return sep.join(f"{escape(k)}: {escape(v)}" for k, v in item.specs.items())


def _schedule(variant: str, items: list[TenderItemRec], st, width: float) -> Flowable:
    s = st["small"]
    hdr_style = [
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.2),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e6e6")),
    ]
    if variant == "A":
        head = [
            "No.",
            "Material and grade",
            "Category",
            "Specification",
            "Pack size",
            "Qty (kg)",
            "Delivery schedule",
            "Transport",
            "Min. shelf life",
            "Sample (g) x 2",
        ]
        fr = [0.04, 0.13, 0.11, 0.25, 0.09, 0.07, 0.11, 0.06, 0.07, 0.07]
        rows = [[Paragraph(h, s) for h in head]]
        for it in items:
            rows.append(
                [
                    Paragraph(str(it.item_no), s),
                    Paragraph(escape(f"{it.material_name}, {it.pharmacopoeia_grade}"), s),
                    Paragraph(escape(CATEGORY_LABELS[it.category]), s),
                    Paragraph(_specs(it, "; "), s),
                    Paragraph(escape(it.pack_size), s),
                    Paragraph(_qty(it.quantity_kg, variant), s),
                    Paragraph(_delivery(it, variant), s),
                    Paragraph(_transport(it, variant), s),
                    Paragraph(_shelf(it, variant), s),
                    Paragraph(str(it.sample_qty_g), s),
                ]
            )
        table = Table(rows, colWidths=[f * width for f in fr], repeatRows=1)
        table.setStyle(TableStyle([*hdr_style, ("GRID", (0, 0), (-1, -1), 0.3, colors.grey)]))
        return table
    if variant == "B":
        head = [
            "Item",
            "Material",
            "Pharmacopoeia",
            "Category",
            "Specification",
            "Packing",
            "Quantity (kg)",
            "Delivery",
            "Mode of transport",
            "Minimum shelf life",
            "Sample size (g), two samples",
        ]
        fr = [0.04, 0.12, 0.07, 0.10, 0.24, 0.08, 0.06, 0.10, 0.06, 0.06, 0.07]
        rows = [[Paragraph(h, s) for h in head]]
        for it in items:
            rows.append(
                [
                    Paragraph(str(it.item_no), s),
                    Paragraph(escape(it.material_name), s),
                    Paragraph(escape(it.pharmacopoeia_grade), s),
                    Paragraph(escape(CATEGORY_LABELS[it.category]), s),
                    Paragraph(_specs(it, "<br/>"), s),
                    Paragraph(escape(it.pack_size), s),
                    Paragraph(_qty(it.quantity_kg, variant), s),
                    Paragraph(_delivery(it, variant), s),
                    Paragraph(_transport(it, variant), s),
                    Paragraph(_shelf(it, variant), s),
                    Paragraph(str(it.sample_qty_g), s),
                ]
            )
        table = Table(rows, colWidths=[f * width for f in fr], repeatRows=1)
        table.setStyle(TableStyle([*hdr_style, ("GRID", (0, 0), (-1, -1), 0.4, colors.black)]))
        return table
    # Variant C: one item row plus a spanning specification row
    head = [
        "Item No",
        "Description",
        "Category",
        "Pack",
        "Qty (kg)",
        "Delivery",
        "Transport",
        "Shelf life (min.)",
        "Samples (g each)",
    ]
    fr = [0.06, 0.19, 0.14, 0.12, 0.08, 0.17, 0.07, 0.08, 0.09]
    rows = [[Paragraph(h, s) for h in head]]
    style = list(hdr_style)
    for it in items:
        rows.append(
            [
                Paragraph(str(it.item_no), s),
                Paragraph(escape(f"{it.material_name} ({it.pharmacopoeia_grade})"), s),
                Paragraph(escape(CATEGORY_LABELS[it.category]), s),
                Paragraph(escape(it.pack_size), s),
                Paragraph(_qty(it.quantity_kg, variant), s),
                Paragraph(_delivery(it, variant), s),
                Paragraph(_transport(it, variant), s),
                Paragraph(_shelf(it, variant), s),
                Paragraph(str(it.sample_qty_g), s),
            ]
        )
        spec_row = len(rows)
        rows.append([Paragraph("Specification - " + _specs(it, "; "), s)] + [""] * 8)
        style += [
            ("SPAN", (0, spec_row), (-1, spec_row)),
            ("LINEBELOW", (0, spec_row), (-1, spec_row), 0.4, colors.grey),
        ]
    table = Table(rows, colWidths=[f * width for f in fr], repeatRows=1)
    table.setStyle(TableStyle(style))
    return table


def _notes(variant: str, st, width: float) -> list[Flowable]:
    out: list[Flowable] = [Anchor("notes"), _p("Notes", st["section"])]
    for ref, heading, text, _rules in NOTES:
        key = f"note:{ref}"
        if variant == "A":
            out.append(
                _anchored(
                    key, Paragraph(f"<b>{escape(ref)} - {escape(heading)}.</b> {escape(text)}", st["body"])
                )
            )
        elif variant == "B":
            table = Table(
                [[_p(f"{ref}: {heading}", st["bold"]), _p(text, st["body"])]],
                colWidths=[0.3 * width, 0.7 * width],
            )
            table.setStyle(
                TableStyle(
                    [("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, colors.grey)]
                )
            )
            out.append(_anchored(key, table))
        else:
            out.append(
                _anchored(key, _p(f"{ref}: {heading}", st["bold"]), Spacer(1, 7 * mm), _p(text, st["body"]))
            )
    return out


# ---------------------------------------------------------------- document


def render_tender(path: Path, tender: TenderRec) -> dict[str, int]:
    """Write the PDF and return the page each anchor (clause, note) landed on."""
    variant = tender.layout_variant
    st = _styles(variant)
    doc = _TenderDoc(
        str(path),
        reference=tender.reference,
        title=f"{tender.reference} - {tender.title}",
        author=BUYER_NAME,
        creator="procurement-agent synthetic data generator",
        subject=DISCLAIMER,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
    )
    pw = A4[0] - 2 * MARGIN
    lw = landscape(A4)[0] - 2 * MARGIN

    story: list[Flowable] = [
        Spacer(1, 40 * mm),
        _p(BUYER_NAME, st["title"]),
        _p("Invitation for Bids", st["center"]),
        _p(tender.title, st["title"]),
        _p(f"Tender reference: {tender.reference}", st["center"]),
        _p(f"Bid closing date: {fmt_date(tender.closing_date)}", st["center"]),
        Spacer(1, 30 * mm),
        _p(DISCLAIMER, st["center"]),
    ]

    def section(code: str, body: Callable[[], list[Flowable]], template: str = "portrait"):
        story.append(NextPageTemplate(template))
        story.append(PageBreak())
        story.append(_p(f"Section {code} - {SECTION_TITLES[code]}", st["section"]))
        story.extend(body())

    for code in ("I", "II", "III", "IV"):
        chosen = [c for c in tender.clauses if c.section == code]
        section(code, lambda chosen=chosen: _clause_flowables(variant, chosen, st, pw))

    def forms() -> list[Flowable]:
        return [
            _p("Form 1 - Bid Submission Form", st["group"]),
            _p(f"To: {BUYER_NAME}", st["body"]),
            _p(
                f"We, the undersigned, offer to supply the items listed in our Price Schedule in "
                f"accordance with tender {tender.reference}. This bid shall remain valid until "
                f"{fmt_date(tender.form_validity_date)}.",
                st["body"],
            ),
            _p("Signed: ____________________   Name of bidder: ____________________", st["body"]),
            _p("Form 2 - Price Schedule", st["group"]),
            _p(
                "For each item offered state: item number, manufacturer, country of origin, C&F "
                "unit price per kg in USD, total price, and mode of transport.",
                st["body"],
            ),
            _p("Form 3 - Manufacturer's Authorization Form", st["group"]),
            _p(
                "We, the manufacturer named below, authorize the bidder to submit a bid for the "
                "items listed and to negotiate and sign the contract on our behalf.",
                st["body"],
            ),
        ]

    section("V", forms)

    sched_template = "landscape" if variant == "B" else "portrait"
    sched_width = lw if variant == "B" else pw

    def schedule() -> list[Flowable]:
        return [
            _schedule(variant, tender.items, st, sched_width),
            NextPageTemplate("portrait"),
            PageBreak(),
            *_notes(variant, st, pw),
        ]

    section("VI", schedule, sched_template)

    doc.build(story)
    doc.anchors["__page_count__"] = doc.page
    return doc.anchors
