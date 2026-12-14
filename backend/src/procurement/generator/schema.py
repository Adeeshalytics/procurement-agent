"""Pydantic models for generator ground truth. Written to JSON and loaded into the database.

Stage 2 parses the PDFs and compares its output with these records.
"""

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Category = Literal[
    "api", "starch_maize", "starch_pregelatinised", "starch_other", "lactose", "excipient_other"
]
DocType = Literal["MAF", "GMP", "COA", "DMF", "CEP", "NON_GMO", "FOOD_SAFETY", "VETERINARY", "HEALTH"]
Section = Literal["I", "II", "III", "IV", "V", "VI"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=False)


class MaterialRec(Record):
    material_key: str
    name: str
    grade: str
    category: Category
    synonyms: list[str] = Field(default_factory=list)


class ManufacturerRec(Record):
    manufacturer_id: str
    name: str
    country: str
    country_code: str


class SupplierRec(Record):
    supplier_id: str
    name: str
    country: str
    email: str


class CertificateRec(Record):
    certificate_id: str
    cert_type: DocType
    holder_manufacturer_id: str
    supplier_id: str | None = None
    material_key: str | None = None
    product_list: list[str] = Field(default_factory=list)
    reference_no: str
    issued_on: date
    expires_on: date | None = None


class SupplyHistoryRec(Record):
    history_id: str
    material_key: str
    manufacturer_id: str
    supplier_id: str
    buyer_tender_ref: str
    delivered_on: date
    quantity_kg: Decimal
    outcome: Literal["satisfactory", "complaint", "rejected"]


class ClauseRec(Record):
    section: Literal["I", "II", "III", "IV"]
    clause_no: str
    heading: str
    text: str
    page: int = 0
    # For Bid Data Sheet / Special Conditions entries: the clause they amend, e.g. ("I", "18.1")
    amends: tuple[str, str] | None = None


class DeliverySplit(Record):
    month: str  # YYYY-MM
    quantity_kg: Decimal


class TenderItemRec(Record):
    item_id: str
    item_no: int
    material_name: str
    pharmacopoeia_grade: str
    material_key: str | None  # None when a parsed row names a material not in the catalogue
    category: Category
    specs: dict[str, str]
    pack_size: str
    quantity_kg: Decimal
    delivery_splits: list[DeliverySplit]
    transport_mode: Literal["air_only", "unspecified"]
    min_shelf_life_years: Literal[3, 4]
    sample_qty_g: int
    validation_status: Literal["valid", "needs_review"] = "valid"
    validation_notes: list[str] = Field(default_factory=list)  # why a parsed row needs review


class RequirementRec(Record):
    requirement_id: str
    item_no: int | None = None
    kind: str
    params: dict[str, Any]
    due_stage: Literal["bid", "award", "shipment"] | None = None
    section: Section
    clause_no: str
    overridden_by: str | None = None


class DocumentRuleRec(Record):
    rule_id: str
    category: Literal["all"] | Category
    document_type: DocType
    due_stage: Literal["bid", "award", "shipment"]
    bid_commitment_required: bool = False
    condition: dict[str, Any] = Field(default_factory=dict)
    note_ref: str
    page: int = 0
    validation_status: Literal["valid", "needs_review"] = "valid"
    evidence: str | None = None  # parsed rules: the note text the rule was read from


class TenderRec(Record):
    tender_id: str
    reference: str
    title: str
    buyer_name: str
    issued_on: date | None = None  # not printed in the PDF; known only from ground truth
    closing_date: date
    form_validity_date: date
    quote_validity_days: int  # governing value
    layout_variant: Literal["A", "B", "C"] | None = None  # ground truth only
    pdf_file: str
    data_source: Literal["truth", "parsed"] = "truth"
    clauses: list[ClauseRec]
    items: list[TenderItemRec]
    requirements: list[RequirementRec]
    document_rules: list[DocumentRuleRec]
    notes_page: int = 0
    page_count: int = 0


class QuoteRec(Record):
    quote_id: str
    tender_id: str
    item_id: str
    supplier_id: str
    manufacturer_id: str
    material_key: str
    unit_price_usd: Decimal
    currency: Literal["USD"] = "USD"
    price_basis: Literal["CF", "FOB", "EXW"]
    transport_mode: Literal["air", "sea"]
    valid_until: date
    total_shelf_life_months: int
    age_at_shipment_months: Decimal
    transit_days: int
    commitments: list[DocType] = Field(default_factory=list)
    supplier_notes: str = ""
    received_on: date


class PlantedCase(Record):
    case_id: str
    case_type: str
    eval_case_type: str | None
    description: str
    tender_id: str
    item_id: str | None
    quote_id: str | None
    other_quote_ids: list[str] = Field(default_factory=list)
    expected: dict[str, Any]


class QuoteExpectation(Record):
    """Primary expected rule outcome for every generated quote."""

    quote_id: str
    item_id: str
    role: Literal["planted", "alternative", "distractor"]  # alternative: a second compliant quote
    defects: list[str]  # empty means compliant
    gaps: list[str] = []  # later-stage documents missing at bid; still compliant (decision 29, 31)
    expected_compliant: bool


class Parties(Record):
    buyer_name: str
    bidder_name: str
    bidder_email: str
    materials: list[MaterialRec]
    manufacturers: list[ManufacturerRec]
    suppliers: list[SupplierRec]
    certificates: list[CertificateRec]
    supply_history: list[SupplyHistoryRec]
