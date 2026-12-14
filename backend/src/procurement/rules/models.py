"""Inputs and results of the compliance rules. Plain records: no database, no model."""

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from procurement.generator.schema import (
    CertificateRec,
    DocumentRuleRec,
    ManufacturerRec,
    QuoteRec,
    RequirementRec,
    SupplyHistoryRec,
    TenderItemRec,
)

Result = Literal["pass", "fail", "needs_review", "pass_with_gap"]
CheckName = Literal["material", "quote_validity", "shelf_life", "price_basis", "transport", "documents"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RuleConfig(_Frozen):
    commission_rate: Decimal = Decimal("0.03")
    shelf_life_min_basis: Literal["remaining", "total"] = "remaining"
    default_validity_days: int = 91  # used only when no clause states the period


class ItemInputs(_Frozen):
    """Everything the rules need for one tender item and its quotes."""

    tender_id: str
    closing_date: date
    form_validity_date: date
    item: TenderItemRec
    requirements: list[RequirementRec]  # tender-wide ones and this item's
    document_rules: list[DocumentRuleRec]
    clause_pages: dict[str, int] = Field(default_factory=dict)  # "section|clause_no" -> page
    quotes: list[QuoteRec]
    manufacturers: dict[str, ManufacturerRec]
    certificates: list[CertificateRec]
    history: list[SupplyHistoryRec]


class Citation(_Frozen):
    section: str
    clause_no: str
    page: int | None = None


class CheckResult(_Frozen):
    check: CheckName
    result: Result
    reason: str
    citations: list[Citation] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class DocumentStatus(_Frozen):
    document_type: str
    due_stage: Literal["bid", "award", "shipment"]
    bid_commitment_required: bool
    note_ref: str
    citation: Citation
    status: Literal["present", "committed", "missing", "due_later"]
    gap_stage: Literal["bid", "award"] | None = None  # for a gap: the stage at which it must be closed
    certificate_id: str | None = None
    reason: str = ""


class SampleResult(_Frozen):
    required: bool
    waived: bool
    history_id: str | None = None
    count: int = 2
    quantity_g: int
    reason: str
    citations: list[Citation] = Field(default_factory=list)


class PriceLine(_Frozen):
    unit_price_usd: Decimal
    quantity_kg: Decimal
    total_usd: Decimal  # unit price x quantity, rounded half up to the cent
    commission_rate: Decimal
    commission_usd: Decimal  # shown separately, never added to the total


class QuoteAssessment(_Frozen):
    quote_id: str
    supplier_id: str
    manufacturer_id: str
    verdict: Literal["compliant", "non_compliant", "needs_review"]
    reason: str
    checks: list[CheckResult]
    failed: list[CheckName]
    needs_review: list[CheckName]
    documents: list[DocumentStatus]
    gaps: list[DocumentStatus]  # later-stage documents missing at bid; the quote still passes
    rfq_documents: list[str]  # every missing document an RFQ should ask the supplier for
    samples: SampleResult
    price: PriceLine | None  # only for C&F offers: another basis is never converted

    def check(self, name: CheckName) -> CheckResult:
        return next(c for c in self.checks if c.check == name)


class Selection(_Frozen):
    result: Literal["selected", "needs_review", "no_compliant_quote"]
    reason: str
    compliant_quote_ids: list[str]
    supplier_totals_usd: dict[str, Decimal]
    selected_quote_id: str | None = None
    tied_quote_ids: list[str] = Field(default_factory=list)
    price: PriceLine | None = None


class ItemAssessment(_Frozen):
    tender_id: str
    item_id: str
    item_no: int
    material_name: str
    pharmacopoeia_grade: str
    item_validation_status: Literal["valid", "needs_review"]
    quotes: list[QuoteAssessment]
    selection: Selection
