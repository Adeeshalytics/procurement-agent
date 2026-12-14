"""Invented tender wording: clauses for Sections I-IV, forms, notes, and the derived
requirement and document-rule records."""

from dataclasses import dataclass
from datetime import date

from procurement.generator.catalog import BUYER_NAME, PORT
from procurement.generator.schema import (
    ClauseRec,
    DocumentRuleRec,
    RequirementRec,
    TenderItemRec,
)

ITB_GROUPS = {
    "1": "Scope of Bid",
    "2": "Eligible Bidders",
    "5": "Clarification of Bidding Documents",
    "11": "Documents Comprising the Bid",
    "14": "Samples and Product Questionnaire",
    "16": "Bid Prices",
    "18": "Period of Validity of Bids",
    "22": "Deadline for Submission of Bids",
}
GCC_GROUPS = {
    "1": "Definitions",
    "9": "Contract Price",
    "12": "Transportation",
    "13": "Shelf Life",
    "15": "Inspection and Tests",
    "20": "Delivery",
}
DEFAULT_VALIDITY_DAYS = 91


@dataclass(frozen=True)
class TenderTerms:
    tender_id: str
    reference: str
    closing_date: date
    itb_validity_days: int  # value printed in ITB 18.1 (always the default)
    bds_validity_days: int | None  # Bid Data Sheet entry for ITB 18.1, if any

    @property
    def governing_validity_days(self) -> int:
        return self.bds_validity_days if self.bds_validity_days is not None else self.itb_validity_days


def fmt_date(d: date) -> str:
    return f"{d.day} {d:%B %Y}"


def _group(clause_no: str) -> str:
    return clause_no.split(".")[0]


def build_clauses(t: TenderTerms) -> list[ClauseRec]:
    itb = [
        (
            "1.1",
            f"The Purchaser, {BUYER_NAME}, invites sealed bids for the supply of the "
            "pharmaceutical raw materials listed in Section VI, Schedule of Requirements.",
        ),
        (
            "1.2",
            "Each item in the Schedule of Requirements is evaluated separately and may be "
            "awarded separately.",
        ),
        (
            "2.1",
            "A bidder may be a local agent bidding on behalf of a foreign manufacturer or "
            "supplier, provided that a Manufacturer's Authorization Form is submitted for "
            "each item offered.",
        ),
        (
            "5.1",
            "A prospective bidder requiring any clarification shall contact the Purchaser in "
            "writing not later than fourteen (14) days before the bid closing date.",
        ),
        (
            "11.1",
            "The bid shall comprise the Bid Submission Form, the Price Schedule and the "
            "documents required by the Notes in Section VI.",
        ),
        (
            "14.1",
            "The bidder shall submit two samples of each item offered, of the quantity "
            "stated in Section VI, together with a completed product questionnaire.",
        ),
        (
            "14.2",
            "Samples and the questionnaire may be waived where the bidder has supplied the "
            "same item from the same manufacturer to the Purchaser satisfactorily within the "
            "two years preceding the bid closing date. The Purchaser may nevertheless "
            "request samples.",
        ),
        ("16.1", "Prices shall be quoted per kilogram in United States Dollars."),
        (
            "16.2",
            "A price quoted on any basis other than the basis stated in GCC 9.1 shall be "
            "rejected. Prices shall not be converted by the Purchaser from another basis.",
        ),
        (
            "18.1",
            f"Bids shall remain valid for {t.itb_validity_days} days after the bid closing "
            "date, unless a different period is stated in the Bid Data Sheet. A bid valid "
            "for a shorter period shall be rejected as non-responsive.",
        ),
        (
            "22.1",
            "Bids must be received by the Purchaser not later than the date and time stated "
            "in the Bid Data Sheet.",
        ),
    ]
    bds = [
        ("ITB 1.1", f"The Purchaser is {BUYER_NAME}. The tender reference is {t.reference}.", ("I", "1.1")),
        ("ITB 14.1", "Sample quantities are stated for each item in Section VI.", ("I", "14.1")),
    ]
    if t.bds_validity_days is not None:
        bds.append(
            (
                "ITB 18.1",
                f"The bid validity period shall be {t.bds_validity_days} days after the bid closing date.",
                ("I", "18.1"),
            )
        )
    bds.append(
        (
            "ITB 22.1",
            f"The bid closing date is {fmt_date(t.closing_date)} at 10:00 hours local time.",
            ("I", "22.1"),
        )
    )
    gcc = [
        (
            "1.1",
            "In this Contract, 'Purchaser' means the procuring entity named in the Bid Data "
            "Sheet and 'Supplier' means the bidder whose bid has been accepted.",
        ),
        (
            "9.1",
            "Prices shall be C&F (Cost and Freight) to the port of destination. Prices on an "
            "FOB, EXW or any other basis are not acceptable.",
        ),
        ("9.2", "The port of destination is stated in the Special Conditions of Contract."),
        (
            "12.1",
            "Goods may be shipped by sea or by air at the Supplier's option, unless otherwise "
            "stated in the Special Conditions of Contract.",
        ),
        (
            "13.1",
            "At the time of receipt by the Purchaser, goods shall have not less than two "
            "thirds (2/3) of their total shelf life remaining, and not less than the minimum "
            "shelf life stated for the item in Section VI.",
        ),
        (
            "15.1",
            "Each consignment shall be accompanied by the manufacturer's certificate of "
            "analysis for the batch supplied.",
        ),
        ("20.1", "Delivery shall be made in the quantities and months stated in Section VI."),
    ]
    scc = [
        ("GCC 9.2", f"The port of destination is {PORT}.", ("III", "9.2")),
        (
            "GCC 12.1",
            "Items marked 'Air Only' in Section VI shall be shipped by air freight only. "
            "Sea shipment of such items is not acceptable.",
            ("III", "12.1"),
        ),
        (
            "GCC 20.1",
            "Partial shipments are permitted in accordance with the delivery schedule.",
            ("III", "20.1"),
        ),
    ]

    clauses: list[ClauseRec] = []
    for no, text in itb:
        clauses.append(ClauseRec(section="I", clause_no=no, heading=ITB_GROUPS[_group(no)], text=text))
    for no, text, amends in bds:
        heading = ITB_GROUPS[_group(amends[1])]
        clauses.append(ClauseRec(section="II", clause_no=no, heading=heading, text=text, amends=amends))
    for no, text in gcc:
        clauses.append(ClauseRec(section="III", clause_no=no, heading=GCC_GROUPS[_group(no)], text=text))
    for no, text, amends in scc:
        heading = GCC_GROUPS[_group(amends[1])]
        clauses.append(ClauseRec(section="IV", clause_no=no, heading=heading, text=text, amends=amends))
    return clauses


# Notes page (Section VI): (note_ref, heading, text, [rule specs])
# rule spec: (category, document_type, due_stage, bid_commitment_required, condition)
NOTES = (
    (
        "Note 1",
        "All items",
        "The following shall be submitted with the bid for every item offered: (a) the "
        "Manufacturer's Authorization Form; (b) the GMP certificate of the manufacturing site, "
        "with its product list; and (c) the manufacturer's certificate of analysis.",
        [
            ("all", "MAF", "bid", False, {}),
            ("all", "GMP", "bid", False, {"with_product_list": True}),
            ("all", "COA", "bid", False, {}),
        ],
    ),
    (
        "Note 2",
        "Active pharmaceutical ingredients (APIs)",
        "A Drug Master File shall be submitted, and for products of European origin a "
        "Certificate of Suitability (CEP). These documents are required at award.",
        [
            ("api", "DMF", "award", False, {}),
            ("api", "CEP", "award", False, {"origin": "european"}),
        ],
    ),
    (
        "Note 3",
        "Maize (corn) starch and pre-gelatinised starch",
        "A Non-GMO certificate and a food safety certificate, quoting batch and container "
        "numbers, shall accompany each shipment. A written commitment to provide them shall be "
        "submitted with the bid.",
        [
            ("starch_maize", "NON_GMO", "shipment", True, {}),
            ("starch_maize", "FOOD_SAFETY", "shipment", True, {}),
            ("starch_pregelatinised", "NON_GMO", "shipment", True, {}),
            ("starch_pregelatinised", "FOOD_SAFETY", "shipment", True, {}),
        ],
    ),
    (
        "Note 4",
        "Lactose",
        "A veterinary certificate and a health certificate, quoting batch and container numbers, "
        "shall accompany each shipment. A written commitment to provide them shall be submitted "
        "with the bid.",
        [
            ("lactose", "VETERINARY", "shipment", True, {}),
            ("lactose", "HEALTH", "shipment", True, {}),
        ],
    ),
)


def build_document_rules(tender_id: str) -> list[DocumentRuleRec]:
    rules: list[DocumentRuleRec] = []
    for note_ref, _heading, _text, specs in NOTES:
        for category, doc_type, stage, commitment, condition in specs:
            rules.append(
                DocumentRuleRec(
                    rule_id=f"{tender_id}-D{len(rules) + 1:02d}",
                    category=category,
                    document_type=doc_type,
                    due_stage=stage,
                    bid_commitment_required=commitment,
                    condition=condition,
                    note_ref=note_ref,
                )
            )
    return rules


def build_requirements(t: TenderTerms, items: list[TenderItemRec]) -> list[RequirementRec]:
    reqs: list[RequirementRec] = []

    def add(**kw) -> RequirementRec:
        rec = RequirementRec(requirement_id=f"{t.tender_id}-R{len(reqs) + 1:03d}", **kw)
        reqs.append(rec)
        return rec

    itb_validity = add(
        kind="quote_validity_days", params={"days": t.itb_validity_days}, section="I", clause_no="18.1"
    )
    if t.bds_validity_days is not None:
        bds_validity = add(
            kind="quote_validity_days",
            params={"days": t.bds_validity_days},
            section="II",
            clause_no="ITB 18.1",
        )
        itb_validity.overridden_by = bds_validity.requirement_id
    add(
        kind="price_basis", params={"basis": "CF", "rejected": ["FOB", "EXW"]}, section="III", clause_no="9.1"
    )
    gcc_transport = add(kind="transport", params={"allowed": ["air", "sea"]}, section="III", clause_no="12.1")
    scc_transport = add(
        kind="transport_air_only_items", params={"air_only_items": "air"}, section="IV", clause_no="GCC 12.1"
    )
    gcc_transport.overridden_by = scc_transport.requirement_id
    add(kind="shelf_life_remaining_fraction", params={"fraction": "2/3"}, section="III", clause_no="13.1")
    add(kind="samples", params={"count": 2, "questionnaire": True}, section="I", clause_no="14.1")
    add(
        kind="sample_waiver",
        params={"window_years": 2, "match": ["material_key", "manufacturer_id"], "outcome": "satisfactory"},
        section="I",
        clause_no="14.2",
    )

    for item in items:
        ref = f"Item {item.item_no}"
        add(
            item_no=item.item_no,
            kind="min_shelf_life_years",
            params={"years": item.min_shelf_life_years},
            section="VI",
            clause_no=ref,
        )
        add(
            item_no=item.item_no,
            kind="sample_quantity_g",
            params={"grams": item.sample_qty_g, "count": 2},
            section="VI",
            clause_no=ref,
        )
        if item.transport_mode == "air_only":
            add(
                item_no=item.item_no,
                kind="transport_mode",
                params={"mode": "air"},
                section="IV",
                clause_no="GCC 12.1",
            )
    return reqs
