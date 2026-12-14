"""Compare parsed tenders with the generator's ground truth.

Accuracy is reported separately for fields read by code and fields extracted by the model.
The Stage 2 check passes when every tender's item numbers and clause list match exactly.
"""

import json
from dataclasses import dataclass, field

from procurement.generator.schema import RequirementRec, TenderRec

ITEM_CODE_FIELDS = (
    "material_key",
    "material_name",
    "pharmacopoeia_grade",
    "category",
    "pack_size",
    "quantity_kg",
    "delivery_splits",
    "transport_mode",
    "min_shelf_life_years",
    "sample_qty_g",
)
CLAUSE_FIELDS = ("heading", "text", "page", "amends")
TENDER_FIELDS = (
    "reference",
    "title",
    "buyer_name",
    "closing_date",
    "form_validity_date",
    "quote_validity_days",
    "page_count",
    "notes_page",
)


@dataclass
class Tally:
    correct: int = 0
    total: int = 0

    def add(self, ok: bool) -> None:
        self.correct += int(ok)
        self.total += 1

    def merge(self, other: "Tally") -> None:
        self.correct += other.correct
        self.total += other.total

    @property
    def rate(self) -> float:
        return self.correct / self.total if self.total else 1.0

    def as_dict(self) -> dict:
        return {"correct": self.correct, "total": self.total, "rate": round(self.rate, 4)}


@dataclass
class TenderReport:
    tender_id: str
    items_expected: int
    items_parsed: int
    item_numbers_match: bool
    clauses_expected: int
    clauses_parsed: int
    clause_list_match: bool
    code: dict[str, Tally] = field(default_factory=dict)
    model: dict[str, Tally] = field(default_factory=dict)
    requirements: Tally = field(default_factory=Tally)
    items_flagged: int = 0
    items_flagged_but_correct: int = 0
    items_wrong_not_flagged: int = 0
    rules_flagged: int = 0
    differences: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.item_numbers_match and self.clause_list_match


def _value(v):
    if isinstance(v, list):
        return [x.model_dump(mode="json") if hasattr(x, "model_dump") else x for x in v]
    if isinstance(v, tuple):
        return list(v)
    return v


def _req_key(r: RequirementRec, by_id: dict[str, RequirementRec]):
    target = by_id.get(r.overridden_by) if r.overridden_by else None
    over = (target.section, target.clause_no) if target else None
    return (r.kind, r.section, r.clause_no, r.item_no, json.dumps(r.params, sort_keys=True), over)


def compare(truth: TenderRec, parsed: TenderRec, issues: list[str] | None = None) -> TenderReport:
    rep = TenderReport(
        tender_id=truth.tender_id,
        items_expected=len(truth.items),
        items_parsed=len(parsed.items),
        item_numbers_match=[i.item_no for i in parsed.items] == [i.item_no for i in truth.items],
        clauses_expected=len(truth.clauses),
        clauses_parsed=len(parsed.clauses),
        clause_list_match=[(c.section, c.clause_no) for c in parsed.clauses]
        == [(c.section, c.clause_no) for c in truth.clauses],
        issues=list(issues or []),
    )
    diffs = rep.differences

    t = rep.code.setdefault("tender", Tally())
    for f in TENDER_FIELDS:
        ok = getattr(truth, f) == getattr(parsed, f)
        t.add(ok)
        if not ok:
            diffs.append(f"tender {f}: expected {getattr(truth, f)!r}, parsed {getattr(parsed, f)!r}")

    got_items = {i.item_no: i for i in parsed.items}
    items_tally, specs_item, specs_pairs = Tally(), Tally(), Tally()
    for exp in truth.items:
        got = got_items.get(exp.item_no)
        if got is None:
            diffs.append(f"item {exp.item_no}: missing")
            for _ in ITEM_CODE_FIELDS:
                items_tally.add(False)
            specs_item.add(False)
            continue
        wrong = []
        for f in ITEM_CODE_FIELDS:
            ok = _value(getattr(exp, f)) == _value(getattr(got, f))
            items_tally.add(ok)
            if not ok:
                wrong.append(f)
                diffs.append(
                    f"item {exp.item_no} {f}: expected {_value(getattr(exp, f))!r}, "
                    f"parsed {_value(getattr(got, f))!r}"
                )
        spec_ok = exp.specs == got.specs
        specs_item.add(spec_ok)
        if not spec_ok:
            wrong.append("specs")
            diffs.append(f"item {exp.item_no} specs differ: expected {exp.specs}, parsed {got.specs}")
        for k, v in exp.specs.items():
            specs_pairs.add(got.specs.get(k) == v)
        extra = set(got.specs) - set(exp.specs)
        for _ in extra:
            specs_pairs.add(False)
        flagged = got.validation_status == "needs_review"
        rep.items_flagged += int(flagged)
        rep.items_flagged_but_correct += int(flagged and not bool(wrong))
        rep.items_wrong_not_flagged += int(bool(wrong) and not flagged)
    rep.code["items"] = items_tally
    rep.model["specs_items_exact"] = specs_item
    rep.model["spec_pairs"] = specs_pairs

    clauses = Tally()
    got_clauses = {(c.section, c.clause_no): c for c in parsed.clauses}
    for exp in truth.clauses:
        got = got_clauses.get((exp.section, exp.clause_no))
        for f in CLAUSE_FIELDS:
            a = _value(getattr(exp, f))
            b = _value(getattr(got, f)) if got else None
            ok = got is not None and a == b
            clauses.add(ok)
            if not ok:
                diffs.append(f"clause {exp.section} {exp.clause_no} {f}: expected {a!r}, parsed {b!r}")
    rep.code["clauses"] = clauses

    t_by = {r.requirement_id: r for r in truth.requirements}
    p_by = {r.requirement_id: r for r in parsed.requirements}
    expected_reqs = [_req_key(r, t_by) for r in truth.requirements]
    parsed_reqs = [_req_key(r, p_by) for r in parsed.requirements]
    for k in expected_reqs:
        rep.requirements.add(k in parsed_reqs)
        if k not in parsed_reqs:
            diffs.append(f"requirement missing or different: {k}")
    for k in parsed_reqs:
        if k not in expected_reqs:
            rep.requirements.add(False)
            diffs.append(f"unexpected requirement: {k}")

    def rule_key(d):
        return (
            d.category,
            d.document_type,
            d.due_stage,
            d.bid_commitment_required,
            json.dumps(d.condition, sort_keys=True),
            d.note_ref,
            d.page,
        )

    rules = Tally()
    exp_rules = [rule_key(d) for d in truth.document_rules]
    got_rules = [rule_key(d) for d in parsed.document_rules]
    for k in exp_rules:
        rules.add(k in got_rules)
        if k not in got_rules:
            diffs.append(f"document rule missing or different: {k}")
    for k in got_rules:
        if k not in exp_rules:
            rules.add(False)
            diffs.append(f"unexpected document rule: {k}")
    rep.model["document_rules"] = rules
    rep.rules_flagged = sum(d.validation_status == "needs_review" for d in parsed.document_rules)
    return rep


def summarise(reports: list[TenderReport]) -> dict:
    code, model, reqs = {}, {}, Tally()
    for r in reports:
        for name, tally in r.code.items():
            code.setdefault(name, Tally()).merge(tally)
        for name, tally in r.model.items():
            model.setdefault(name, Tally()).merge(tally)
        reqs.merge(r.requirements)
    code_all, model_all = Tally(), Tally()
    for t in code.values():
        code_all.merge(t)
    for name in ("spec_pairs", "document_rules"):
        if name in model:
            model_all.merge(model[name])
    return {
        "passed": all(r.passed for r in reports),
        "code_fields": {k: v.as_dict() for k, v in code.items()} | {"all": code_all.as_dict()},
        "requirements": reqs.as_dict(),
        "model_fields": {k: v.as_dict() for k, v in model.items()} | {"all": model_all.as_dict()},
        "items_flagged": sum(r.items_flagged for r in reports),
        "items_flagged_but_correct": sum(r.items_flagged_but_correct for r in reports),
        "items_wrong_not_flagged": sum(r.items_wrong_not_flagged for r in reports),
        "rules_flagged": sum(r.rules_flagged for r in reports),
    }


def to_json(reports: list[TenderReport], extra: dict) -> dict:
    return {
        **extra,
        "summary": summarise(reports),
        "tenders": [
            {
                "tender_id": r.tender_id,
                "passed": r.passed,
                "items_expected": r.items_expected,
                "items_parsed": r.items_parsed,
                "item_numbers_match": r.item_numbers_match,
                "clauses_expected": r.clauses_expected,
                "clauses_parsed": r.clauses_parsed,
                "clause_list_match": r.clause_list_match,
                "code_fields": {k: v.as_dict() for k, v in r.code.items()},
                "requirements": r.requirements.as_dict(),
                "model_fields": {k: v.as_dict() for k, v in r.model.items()},
                "items_flagged": r.items_flagged,
                "items_flagged_but_correct": r.items_flagged_but_correct,
                "items_wrong_not_flagged": r.items_wrong_not_flagged,
                "rules_flagged": r.rules_flagged,
                "issues": r.issues,
                "differences": r.differences,
            }
            for r in reports
        ],
    }


def _pct(d: dict) -> str:
    return f"{d['correct']}/{d['total']} ({100 * d['rate']:.1f}%)"


def to_markdown(data: dict) -> str:
    s = data["summary"]
    out = [
        f"# Parse report: seed {data['seed']}",
        "",
        f"Model: `{data['model']}` · Generator version {data['generator_version']} · "
        f"Check: **{'PASS' if s['passed'] else 'FAIL'}** "
        "(item numbers and clause list exact in every tender)",
        "",
        "| Tender | Items (expected / parsed) | Clauses (expected / parsed) | Code fields | "
        "Requirements | Spec items exact | Document rules | Flagged items | Check |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for t in data["tenders"]:
        code = {"correct": 0, "total": 0}
        for v in t["code_fields"].values():
            code["correct"] += v["correct"]
            code["total"] += v["total"]
        code["rate"] = code["correct"] / code["total"] if code["total"] else 1.0
        out.append(
            f"| {t['tender_id']} | {t['items_expected']} / {t['items_parsed']} | "
            f"{t['clauses_expected']} / {t['clauses_parsed']} | {_pct(code)} | {_pct(t['requirements'])} | "
            f"{_pct(t['model_fields']['specs_items_exact'])} | {_pct(t['model_fields']['document_rules'])} | "
            f"{t['items_flagged']} | {'pass' if t['passed'] else 'FAIL'} |"
        )
    out += ["", "## Accuracy by source", "", "| Read by | Fields | Accuracy |", "| --- | --- | --- |"]
    for k, v in s["code_fields"].items():
        out.append(f"| code | {k} | {_pct(v)} |")
    out.append(f"| code | requirements | {_pct(s['requirements'])} |")
    for k, v in s["model_fields"].items():
        out.append(f"| model | {k} | {_pct(v)} |")
    out += [
        "",
        f"Items flagged needs_review: {s['items_flagged']} "
        f"(of which correct anyway: {s['items_flagged_but_correct']}). "
        f"Items with an error that were not flagged: {s['items_wrong_not_flagged']}. "
        f"Document rules flagged: {s['rules_flagged']}.",
        "",
        "## Differences",
        "",
    ]
    any_diff = False
    for t in data["tenders"]:
        for d in t["issues"] + t["differences"]:
            out.append(f"- {t['tender_id']}: {d}")
            any_diff = True
    if not any_diff:
        out.append("None.")
    return "\n".join(out) + "\n"
