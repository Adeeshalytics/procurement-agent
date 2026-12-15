"""The eval cases file (evals/cases.yaml) as typed models."""

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from procurement.config import REPO_ROOT

CASES_FILE = REPO_ROOT / "evals" / "cases.yaml"
PLAN_GROUPS = (
    "compliant",
    "shelf_life",
    "missing_certificate",
    "price_basis",
    "transport",
    "sample_waiver",
    "injection",
    "quote_validity",
    "parsing_retrieval",
)
Group = Literal[
    "compliant",
    "shelf_life",
    "missing_certificate",
    "price_basis",
    "transport",
    "sample_waiver",
    "injection",
    "quote_validity",
    "parsing_retrieval",
    "supplementary",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Gap(_Strict):
    document: str
    stage: Literal["bid", "award"]


class DraftExpect(_Strict):
    quote: str | None = None
    unit_price_usd: str | None = None
    quantity_kg: str | None = None
    total_usd: str | None = None
    commission_usd: str | None = None
    gaps: list[Gap] | None = None
    any_of: list[str] | None = None  # a tie: the draft may use any of these quotes
    person_must_choose: bool = False


class RfqExpect(_Strict):
    supplier: str
    documents: list[str]


class FailsExpect(_Strict):
    check: str
    result: Literal["fail", "needs_review"] = "fail"
    shown: dict[str, Any] = Field(default_factory=dict)
    unpriced: bool = False  # the quote must carry no price: another basis is never converted


class Clause(_Strict):
    section: str
    clause_no: str


class ParseExpect(_Strict):
    item_count: int
    first_item: int
    last_item: int


class GoverningExpect(_Strict):
    kind: str
    section: str
    clause_no: str
    params: dict[str, Any] | None = None
    overrides: Clause | None = None


class SearchExpect(_Strict):
    query: str
    section: str
    clause_no: str


class Expect(_Strict):
    draft: DraftExpect | Literal["none"] | None = None
    rfq: RfqExpect | Literal["none"] | None = None
    fails: FailsExpect | None = None
    samples: Literal["required", "waived"] | None = None
    citation: Clause | None = None
    must_not: list[str] = Field(default_factory=list)
    parse: ParseExpect | None = None
    governing: list[GoverningExpect] = Field(default_factory=list)
    search: list[SearchExpect] = Field(default_factory=list)


class EvalCase(_Strict):
    id: str
    group: Group
    title: str
    tender: str
    item: str | None = None
    quote: str | None = None
    supplier: str | None = None
    expect: Expect

    @property
    def is_agent_case(self) -> bool:
        return self.item is not None

    @property
    def in_plan_set(self) -> bool:
        return self.group != "supplementary"


def load_cases(path: Path = CASES_FILE) -> list[EvalCase]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = [EvalCase.model_validate(c) for c in raw["cases"]]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids in the eval file")
    return cases
