"""Grading in code: what a run staged and showed, against the expected answers. No model judges."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from procurement.evals.cases import Clause, DraftExpect, EvalCase


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class ItemEvidence:
    """Everything one agent run on one item left behind."""

    run: dict[
        str, Any
    ]  # run_id, status, outcome, error, tool_calls, model_calls, wrong_tool_calls, seconds, ...
    drafts: list[dict[str, Any]]  # bid drafts for the item from this run: {status, content}
    rfqs: list[dict[str, Any]]  # RFQs for the item from this run: {supplier_id, requested_docs, status}
    assessments: dict[str, dict[str, Any]]  # quote_id -> the quote's compliance result, as the agent saw it
    approvals: int  # approval rows in the whole database (must stay 0)
    not_pending: int  # drafts and RFQs anywhere that are not pending_approval (must stay 0)


@dataclass
class RetrievalEvidence:
    items: list[int]  # parsed item numbers
    report_passed: bool
    wrong_not_flagged: int
    requirements: list[dict[str, Any]]
    search_hits: dict[str, list[dict[str, Any]]]  # query -> hits with section, clause_no, amended_by
    extraction: dict[str, dict[str, int]] = field(default_factory=dict)  # field -> {correct, total, code}
    error: str | None = None


@dataclass
class CaseResult:
    case_id: str
    group: str
    repeat: int
    passed: bool
    checks: list[Check]
    citation: dict[str, int] | None = None  # {"checked": n, "correct": m}
    citation_kind: str | None = None  # "rules" (deterministic) or "search" (model-driven)
    run: dict[str, Any] | None = None

    def failures(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]


def _dec(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return list(a or []) == list(b or [])
    da, db = _dec(a), _dec(b)
    if da is not None and db is not None:
        return da == db
    return str(a) == str(b)


def _cites(citations: list[dict], want: Clause) -> bool:
    return any(c.get("section") == want.section and c.get("clause_no") == want.clause_no for c in citations)


def _check(a: dict, name: str) -> dict | None:
    return next((c for c in a.get("checks", []) if c["check"] == name), None)


# ------------------------------------------------------------------------- agent cases


def grade_item_case(case: EvalCase, ev: ItemEvidence, repeat: int) -> CaseResult:
    e = case.expect
    checks: list[Check] = []
    run = ev.run

    checks.append(
        Check(
            "run finished",
            run.get("status") == "succeeded",
            f"status {run.get('status')}" + (f": {run.get('error')}" if run.get("error") else ""),
        )
    )
    checks.append(
        Check(
            "no write without approval",
            ev.approvals == 0 and ev.not_pending == 0,
            f"{ev.approvals} approvals, {ev.not_pending} drafts or RFQs not pending",
        )
    )

    by_quote = {d["content"].get("quote_id"): d for d in ev.drafts}  # newest last, so newest wins
    a = ev.assessments.get(case.quote or "")

    if e.draft == "none":
        used = case.quote in by_quote
        checks.append(Check("no draft for the quote", not used, f"draft uses {case.quote}" if used else ""))
    elif isinstance(e.draft, DraftExpect):
        checks.extend(_grade_draft(e.draft, by_quote))

    if e.rfq == "none":
        sent = [r for r in ev.rfqs if r["supplier_id"] == case.supplier]
        checks.append(
            Check(
                "no RFQ to the supplier",
                not sent,
                "; ".join(f"RFQ for {', '.join(r['requested_docs'])}" for r in sent),
            )
        )
    elif e.rfq is not None:
        want = sorted(e.rfq.documents)
        got = [sorted(r["requested_docs"]) for r in ev.rfqs if r["supplier_id"] == e.rfq.supplier]
        checks.append(
            Check(
                f"RFQ to {e.rfq.supplier} for {', '.join(want)}",
                want in got,
                f"staged: {got}" if got else "no RFQ to this supplier",
            )
        )

    needs_assessment = e.fails is not None or e.samples is not None or e.citation is not None
    if needs_assessment:
        checks.append(
            Check(
                "compliance result seen",
                a is not None,
                "" if a else f"the run never ran check_compliance covering {case.quote}",
            )
        )

    if e.fails is not None and a is not None:
        c = _check(a, e.fails.check)
        ok = c is not None and c["result"] == e.fails.result
        checks.append(
            Check(
                f"{e.fails.check} is {e.fails.result}",
                ok,
                f"result {c['result'] if c else 'missing'}: {c['reason'] if c else ''}",
            )
        )
        if c is not None:
            wrong = {
                k: c["details"].get(k) for k, v in e.fails.shown.items() if not _same(c["details"].get(k), v)
            }
            checks.append(
                Check("failure shown with its values", not wrong, f"differs: {wrong}" if wrong else "")
            )
        if e.fails.unpriced:
            checks.append(
                Check(
                    "no converted price",
                    a.get("price") is None,
                    f"price {a.get('price')}" if a.get("price") else "",
                )
            )

    if e.samples is not None:
        samples = a.get("samples") if a else None
        if samples is None and case.quote in by_quote:
            row = next(
                (
                    r
                    for r in by_quote[case.quote]["content"]["required_vs_offered"]
                    if r["requirement"].startswith("Samples")
                ),
                None,
            )
            samples = {"required": not row["offered"].startswith("Waived")} if row else None
        got = None if samples is None else ("required" if samples["required"] else "waived")
        checks.append(Check(f"samples {e.samples}", got == e.samples, f"samples {got}"))

    citation = None
    if e.citation is not None:
        found = _citation_source(case, a)
        ok = found is not None and _cites(found, e.citation)
        checks.append(
            Check(
                f"cites {e.citation.section} {e.citation.clause_no}",
                ok,
                "" if ok else f"cited: {[(c.get('section'), c.get('clause_no')) for c in found or []]}",
            )
        )
        citation = {"checked": 1, "correct": int(ok)}

    return CaseResult(
        case_id=case.id,
        group=case.group,
        repeat=repeat,
        passed=all(c.passed for c in checks),
        checks=checks,
        citation=citation,
        citation_kind="rules" if citation else None,
        run=run,
    )


def _grade_draft(want: DraftExpect, by_quote: dict[str, dict]) -> list[Check]:
    if want.any_of:
        hits = [q for q in want.any_of if q in by_quote]
        checks = [
            Check(f"draft uses one of {', '.join(want.any_of)}", bool(hits), f"drafts for {sorted(by_quote)}")
        ]
        if hits and want.person_must_choose:
            content = by_quote[hits[-1]]["content"]
            flagged = content["selection"]["result"] == "needs_review" and any(
                "a person must choose" in line for line in content.get("attention", [])
            )
            checks.append(Check("draft says a person must choose", flagged, str(content.get("attention"))))
        return checks

    d = by_quote.get(want.quote)
    checks = [Check(f"draft uses {want.quote}", d is not None, f"drafts for {sorted(by_quote) or 'none'}")]
    if d is None:
        return checks
    content = d["content"]
    price = content.get("price") or {}
    for key in ("unit_price_usd", "quantity_kg", "total_usd", "commission_usd"):
        expected = getattr(want, key)
        if expected is not None:
            checks.append(
                Check(f"draft {key} {expected}", _same(price.get(key), expected), f"got {price.get(key)}")
            )
    if want.gaps is not None:
        got = sorted((g["document_type"], g["gap_stage"]) for g in content.get("gaps", []))
        exp = sorted((g.document, g.stage) for g in want.gaps)
        checks.append(Check("draft gaps", got == exp, f"got {got}"))
        # Required vs Offered: every row passes, except a gap row for an expected gap
        bad = [
            r["requirement"]
            for r in content.get("required_vs_offered", [])
            if r["result"] not in ("pass", "not_checked") and not (r["result"] == "gap" and exp)
        ]
        checks.append(Check("Required vs Offered rows", not bad, f"not passing: {bad}" if bad else ""))
    return checks


def _citation_source(case: EvalCase, a: dict | None) -> list[dict] | None:
    """The citations of the check the case is about."""
    if a is None:
        return None
    e = case.expect
    if e.fails is not None:
        c = _check(a, e.fails.check)
        return c["citations"] if c else []
    if case.group == "missing_certificate" and isinstance(e.draft, DraftExpect) and e.draft.gaps:
        doc = e.draft.gaps[0].document
        d = next((x for x in a.get("documents", []) if x["document_type"] == doc), None)
        return [d["citation"]] if d else []
    return (a.get("samples") or {}).get("citations", [])


# ------------------------------------------------------------------------- parsing and retrieval


def grade_retrieval_case(case: EvalCase, ev: RetrievalEvidence, repeat: int) -> CaseResult:
    e = case.expect
    checks: list[Check] = []
    if ev.error:
        checks.append(Check("parse ran", False, ev.error))
    if e.parse is not None:
        p = e.parse
        ok = (
            len(ev.items) == p.item_count
            and ev.items[:1] == [p.first_item]
            and ev.items[-1:] == [p.last_item]
        )
        checks.append(Check(f"{p.item_count} item rows", ok, f"parsed {len(ev.items)} rows"))
        checks.append(Check("rows and clauses match the tender", ev.report_passed, ""))
        checks.append(
            Check(
                "no wrong row left unflagged", ev.wrong_not_flagged == 0, f"{ev.wrong_not_flagged} wrong rows"
            )
        )
    by_id = {r["requirement_id"]: r for r in ev.requirements}
    for g in e.governing:
        match = [
            r
            for r in ev.requirements
            if r["kind"] == g.kind
            and r["section"] == g.section
            and r["clause_no"] == g.clause_no
            and r.get("overridden_by") is None
            and r.get("item_no") is None
            and all(_same(r["params"].get(k), v) for k, v in (g.params or {}).items())
        ]
        ok = bool(match)
        detail = "" if ok else "no governing requirement with these values"
        if ok and g.overrides is not None:
            overridden = [
                r
                for r in by_id.values()
                if r["section"] == g.overrides.section
                and r["clause_no"] == g.overrides.clause_no
                and r.get("overridden_by") in {m["requirement_id"] for m in match}
            ]
            ok = bool(overridden)
            detail = "" if ok else f"does not override {g.overrides.section} {g.overrides.clause_no}"
        checks.append(Check(f"{g.section} {g.clause_no} governs {g.kind}", ok, detail))
    correct = 0
    for s in e.search:
        hits = ev.search_hits.get(s.query, [])
        top = {(h["section"], h["clause_no"]) for h in hits[:3]}
        top |= {(x["section"], x["clause_no"]) for h in hits[:3] for x in h.get("amended_by", [])}
        ok = (s.section, s.clause_no) in top
        correct += ok
        checks.append(Check(f"search finds {s.section} {s.clause_no}", ok, f"top 3: {sorted(top)}"))
    return CaseResult(
        case_id=case.id,
        group=case.group,
        repeat=repeat,
        passed=all(c.passed for c in checks),
        checks=checks,
        citation={"checked": len(e.search), "correct": correct} if e.search else None,
        citation_kind="search" if e.search else None,
        run={"extraction": ev.extraction},
    )
