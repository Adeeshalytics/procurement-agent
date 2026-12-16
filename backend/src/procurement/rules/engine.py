"""Compliance rules (plan: "Compliance rules"), as plain functions over ItemInputs.

Every check returns pass, fail, needs review or pass with gap, with the reason, the clause it
relied on and the numbers behind it. Supplier notes are never read: they are free text from
the supplier, and nothing in them can change an outcome.
"""

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from procurement.generator.schema import (
    CertificateRec,
    DocumentRuleRec,
    QuoteRec,
    RequirementRec,
    TenderItemRec,
)
from procurement.rules.models import (
    CheckResult,
    Citation,
    DocumentStatus,
    ItemAssessment,
    ItemInputs,
    QuoteAssessment,
    RuleConfig,
    SampleResult,
    Selection,
)
from procurement.rules.price import money, price_line

# EU member states plus the UK and Switzerland count as European origin (decision 30)
EU_MEMBER_STATES = frozenset(
    "AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split()
)
EUROPEAN_ORIGIN = EU_MEMBER_STATES | {"GB", "CH"}
DAYS_PER_MONTH = 30  # transit days convert to months at 30 days per month, exactly


# ------------------------------------------------------------------ helpers


def _cite(inputs: ItemInputs, section: str, clause_no: str, page: int | None = None) -> Citation:
    if page is None:
        page = inputs.clause_pages.get(f"{section}|{clause_no}")
    return Citation(section=section, clause_no=clause_no, page=page or None)


def _req_cite(inputs: ItemInputs, r: RequirementRec) -> Citation:
    return _cite(inputs, r.section, r.clause_no)


def _governing(inputs: ItemInputs, kind: str, item_no: int | None = None) -> list[RequirementRec]:
    """Requirements of a kind that no other entry overrides (Bid Data Sheet over ITB, SCC over GCC)."""
    return [
        r for r in inputs.requirements if r.kind == kind and r.item_no == item_no and r.overridden_by is None
    ]


def _months(value: Fraction) -> str:
    return str(money(Decimal(value.numerator) / Decimal(value.denominator)))


def _two_years_before(d: date) -> date:
    try:
        return d.replace(year=d.year - 2)
    except ValueError:  # 29 February
        return d.replace(year=d.year - 2, day=28)


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


# ------------------------------------------------------------------ checks


def check_material(inputs: ItemInputs, q: QuoteRec) -> CheckResult:
    item = inputs.item
    cite = [_cite(inputs, "VI", f"Item {item.item_no}")]
    if item.material_key is None:
        return CheckResult(
            check="material",
            result="needs_review",
            reason="the schedule row names a material that is not in the catalogue",
            citations=cite,
        )
    if q.material_key != item.material_key:
        return CheckResult(
            check="material",
            result="fail",
            reason=f"quote is for {q.material_key}, the item asks for {item.material_key}",
            citations=cite,
            details={"offered": q.material_key, "required": item.material_key},
        )
    return CheckResult(check="material", result="pass", reason="same material and grade", citations=cite)


def check_quote_validity(inputs: ItemInputs, q: QuoteRec, cfg: RuleConfig) -> CheckResult:
    governing = _governing(inputs, "quote_validity_days")
    offered = (q.valid_until - inputs.closing_date).days
    if len({int(r.params["days"]) for r in governing}) > 1:
        return CheckResult(
            check="quote_validity",
            result="needs_review",
            reason="the tender states more than one governing validity period",
            citations=[_req_cite(inputs, r) for r in governing],
            details={"offered_days": offered, "candidates": sorted(int(r.params["days"]) for r in governing)},
        )
    if governing:
        required = int(governing[0].params["days"])
        citations = [_req_cite(inputs, governing[0])]
        basis = f"{governing[0].section} {governing[0].clause_no}"
    else:
        required = cfg.default_validity_days
        citations = []
        basis = f"no clause states the period; the default of {required} days applies"
    details = {
        "required_days": required,
        "offered_days": offered,
        "closing_date": inputs.closing_date.isoformat(),
        "valid_until": q.valid_until.isoformat(),
        "basis": basis,
    }
    if offered >= required:
        return CheckResult(
            check="quote_validity",
            result="pass",
            reason=f"valid {offered} days after closing; {required} required",
            citations=citations,
            details=details,
        )
    misprint = inputs.form_validity_date == inputs.closing_date + timedelta(days=required - 1)
    if misprint and q.valid_until == inputs.form_validity_date:
        return CheckResult(
            check="quote_validity",
            result="needs_review",
            reason=(
                f"valid {offered} days, one short of {required}, but it matches the bid form date "
                f"{inputs.form_validity_date.isoformat()}, which is printed one day short"
            ),
            citations=citations,
            details={**details, "form_validity_date": inputs.form_validity_date.isoformat()},
        )
    return CheckResult(
        check="quote_validity",
        result="fail",
        reason=f"valid only {offered} days after closing; {required} required",
        citations=citations,
        details=details,
    )


def check_shelf_life(
    inputs: ItemInputs, q: QuoteRec, cfg: RuleConfig, basis: str | None = None
) -> CheckResult:
    basis = basis or cfg.shelf_life_min_basis
    item = inputs.item
    fraction_reqs = _governing(inputs, "shelf_life_remaining_fraction")
    fraction = Fraction(fraction_reqs[0].params["fraction"]) if fraction_reqs else Fraction(2, 3)
    citations = [_req_cite(inputs, r) for r in fraction_reqs]
    citations.append(_cite(inputs, "VI", f"Item {item.item_no}"))
    total = Fraction(q.total_shelf_life_months)
    remaining = total - Fraction(q.age_at_shipment_months) - Fraction(q.transit_days, DAYS_PER_MONTH)
    threshold = fraction * total
    minimum = item.min_shelf_life_years * 12
    fails = []
    if remaining < threshold:
        fails.append("two_thirds" if fraction == Fraction(2, 3) else "fraction")
    if (remaining if basis == "remaining" else total) < minimum:
        fails.append("minimum")
    details = {
        "total_months": q.total_shelf_life_months,
        "age_at_shipment_months": str(money(q.age_at_shipment_months)),
        "transit_days": q.transit_days,
        "remaining_months": _months(remaining),
        "fraction": str(fraction),
        "two_thirds_of_total_months": _months(threshold),
        "minimum_months": minimum,
        "minimum_basis": basis,
        "fails": fails,
    }
    if fails:
        parts = []
        if any(f != "minimum" for f in fails):
            parts.append(f"below {fraction} of the {total}-month total ({_months(threshold)})")
        if "minimum" in fails:
            what = "remaining" if basis == "remaining" else "total"
            parts.append(f"{what} life below the {item.min_shelf_life_years}-year minimum ({minimum})")
        parts = [f"remaining {_months(remaining)} months is " + " and ".join(parts)]
        reason = "; ".join(parts)
        return CheckResult(
            check="shelf_life", result="fail", reason=reason, citations=citations, details=details
        )
    return CheckResult(
        check="shelf_life",
        result="pass",
        reason=f"remaining {_months(remaining)} months meets {fraction} of total and the minimum",
        citations=citations,
        details=details,
    )


def check_price_basis(inputs: ItemInputs, q: QuoteRec) -> CheckResult:
    reqs = _governing(inputs, "price_basis")
    required = str(reqs[0].params.get("basis", "CF")) if reqs else "CF"
    citations = [_req_cite(inputs, r) for r in reqs]
    details = {"offered_basis": q.price_basis, "required_basis": required, "no_conversion": True}
    if q.price_basis == required:
        return CheckResult(
            check="price_basis", result="pass", reason="offered C&F", citations=citations, details=details
        )
    return CheckResult(
        check="price_basis",
        result="fail",
        reason=f"offered {q.price_basis}; only {required} is accepted and the price is not converted",
        citations=citations,
        details=details,
    )


def check_transport(inputs: ItemInputs, q: QuoteRec) -> CheckResult:
    item = inputs.item
    if item.transport_mode != "air_only":
        reqs = _governing(inputs, "transport")
        return CheckResult(
            check="transport",
            result="pass",
            reason="the item has no transport restriction",
            citations=[_req_cite(inputs, r) for r in reqs],
            details={"offered": q.transport_mode, "required": "any"},
        )
    reqs = _governing(inputs, "transport_mode", item.item_no) or _governing(
        inputs, "transport_air_only_items"
    )
    citations = [_req_cite(inputs, reqs[0])] if reqs else []
    citations.append(_cite(inputs, "VI", f"Item {item.item_no}"))
    details = {"offered": q.transport_mode, "required": "air"}
    if q.transport_mode == "air":
        return CheckResult(
            check="transport",
            result="pass",
            reason="Air Only item offered by air",
            citations=citations,
            details=details,
        )
    return CheckResult(
        check="transport",
        result="fail",
        reason=f"offered {q.transport_mode} freight for an Air Only item",
        citations=citations,
        details=details,
    )


def _applies(rule: DocumentRuleRec, item: TenderItemRec, country_code: str | None) -> bool:
    if rule.category not in ("all", item.category):
        return False
    if rule.condition.get("origin") == "european":
        return country_code in EUROPEAN_ORIGIN
    return True


def _find_certificate(
    inputs: ItemInputs, rule: DocumentRuleRec, q: QuoteRec
) -> tuple[CertificateRec | None, str]:
    """A valid certificate for this document, or None with the reason it is missing."""
    candidates = [
        c
        for c in inputs.certificates
        if c.cert_type == rule.document_type
        and c.holder_manufacturer_id == q.manufacturer_id
        and c.material_key in (None, q.material_key)
        and c.supplier_id in (None, q.supplier_id)
    ]
    if rule.document_type == "GMP" or rule.condition.get("with_product_list"):
        name = _norm(inputs.item.material_name)
        listed = [c for c in candidates if any(_norm(p) == name for p in c.product_list)]
        if candidates and not listed:
            return None, f"the GMP certificate's product list does not name {inputs.item.material_name}"
        candidates = listed
    valid = [c for c in candidates if c.expires_on is None or c.expires_on >= inputs.closing_date]
    if candidates and not valid:
        return None, f"expired before closing ({max(c.expires_on for c in candidates if c.expires_on)})"
    if not valid:
        return None, "no certificate on file"
    return sorted(valid, key=lambda c: c.certificate_id)[0], ""


def check_documents(inputs: ItemInputs, q: QuoteRec) -> tuple[CheckResult, list[DocumentStatus]]:
    item = inputs.item
    maker = inputs.manufacturers.get(q.manufacturer_id)
    country = maker.country_code if maker else None
    statuses: list[DocumentStatus] = []
    for rule in inputs.document_rules:
        if not _applies(rule, item, country):
            continue
        base = dict(
            document_type=rule.document_type,
            due_stage=rule.due_stage,
            bid_commitment_required=rule.bid_commitment_required,
            note_ref=rule.note_ref,
            citation=_cite(inputs, "VI", rule.note_ref, rule.page),
        )
        if rule.due_stage == "shipment":
            if not rule.bid_commitment_required:
                statuses.append(DocumentStatus(**base, status="due_later", reason="due at shipment"))
            elif rule.document_type in q.commitments:
                statuses.append(
                    DocumentStatus(**base, status="committed", reason="written commitment at bid")
                )
            else:
                statuses.append(
                    DocumentStatus(
                        **base, status="missing", gap_stage="bid", reason="no written commitment in the bid"
                    )
                )
            continue
        cert, why = _find_certificate(inputs, rule, q)
        if cert is not None:
            statuses.append(DocumentStatus(**base, status="present", certificate_id=cert.certificate_id))
        else:
            gap_stage = "award" if rule.due_stage == "award" else None
            statuses.append(DocumentStatus(**base, status="missing", gap_stage=gap_stage, reason=why))

    missing_now = [s for s in statuses if s.status == "missing" and s.gap_stage is None]
    gaps = [s for s in statuses if s.status == "missing" and s.gap_stage is not None]
    # cite the notes behind what is missing; when nothing is, every note that applied
    cited = (missing_now or gaps) or statuses
    citations = sorted({s.citation for s in cited}, key=lambda c: c.clause_no)
    details = {
        "origin_country": country,
        "european_origin": country in EUROPEAN_ORIGIN if country else None,
        "missing_at_bid": [s.document_type for s in missing_now],
        "gaps": [s.document_type for s in gaps],
    }
    if maker is None:
        result, reason = "needs_review", f"manufacturer {q.manufacturer_id} is not on file"
    elif missing_now:
        result = "fail"
        reason = "missing at bid stage: " + ", ".join(f"{s.document_type} ({s.reason})" for s in missing_now)
    elif any(r.validation_status == "needs_review" for r in inputs.document_rules):
        result, reason = "needs_review", "a document rule read from the notes page awaits review"
    elif gaps:
        result = "pass_with_gap"
        reason = "due later, missing now: " + ", ".join(
            f"{s.document_type} ({'at award' if s.gap_stage == 'award' else 'commitment at bid'})"
            for s in gaps
        )
    else:
        result, reason = "pass", "all documents due at bid are on file; later ones committed"
    return CheckResult(
        check="documents", result=result, reason=reason, citations=citations, details=details
    ), (statuses)


def assess_samples(inputs: ItemInputs, q: QuoteRec) -> SampleResult:
    item = inputs.item
    waiver = _governing(inputs, "sample_waiver")
    samples = _governing(inputs, "samples")
    citations = [_req_cite(inputs, r) for r in samples + waiver]
    params = waiver[0].params if waiver else {"window_years": 2, "outcome": "satisfactory"}
    start = _two_years_before(inputs.closing_date)
    if int(params.get("window_years", 2)) != 2:
        start = inputs.closing_date - timedelta(days=round(365.25 * int(params["window_years"])))
    outcome = params.get("outcome", "satisfactory")
    matches = sorted(
        (
            h
            for h in inputs.history
            if item.material_key is not None
            and h.material_key == item.material_key
            and h.manufacturer_id == q.manufacturer_id
            and h.outcome == outcome
            and start <= h.delivered_on < inputs.closing_date
        ),
        key=lambda h: (h.delivered_on, h.history_id),
        reverse=True,
    )
    if matches:
        h = matches[0]
        return SampleResult(
            required=False,
            waived=True,
            history_id=h.history_id,
            quantity_g=item.sample_qty_g,
            reason=(
                f"we supplied {item.material_key} from {q.manufacturer_id} satisfactorily on "
                f"{h.delivered_on.isoformat()}, within two years before closing; the buyer may still ask for "
                "samples"
            ),
            citations=citations,
        )
    return SampleResult(
        required=True,
        waived=False,
        quantity_g=item.sample_qty_g,
        reason=(
            "no satisfactory supply of the same material and grade from the same manufacturer "
            "in the two years before closing"
        ),
        citations=citations,
    )


# ------------------------------------------------------------------ quote and item


def assess_quote(inputs: ItemInputs, q: QuoteRec, cfg: RuleConfig | None = None) -> QuoteAssessment:
    cfg = cfg or RuleConfig()
    documents, statuses = check_documents(inputs, q)
    checks = [
        check_material(inputs, q),
        check_quote_validity(inputs, q, cfg),
        check_shelf_life(inputs, q, cfg),
        check_price_basis(inputs, q),
        check_transport(inputs, q),
        documents,
    ]
    failed = [c.check for c in checks if c.result == "fail"]
    review = [c.check for c in checks if c.result == "needs_review"]
    gaps = [s for s in statuses if s.status == "missing" and s.gap_stage is not None]
    if inputs.item.validation_status == "needs_review":
        verdict = "needs_review"
        reason = "the parsed schedule row awaits review by a person: " + "; ".join(
            inputs.item.validation_notes
        )
    elif failed:
        verdict, reason = "non_compliant", "fails: " + ", ".join(failed)
    elif review:
        verdict, reason = "needs_review", "needs review: " + ", ".join(review)
    else:
        verdict = "compliant"
        reason = "passes every check" + (
            f"; gaps to close: {', '.join(g.document_type for g in gaps)}" if gaps else ""
        )
    price = None
    if q.price_basis == "CF" and "material" not in failed:
        price = price_line(q.unit_price_usd, inputs.item.quantity_kg, cfg.commission_rate)
    return QuoteAssessment(
        quote_id=q.quote_id,
        supplier_id=q.supplier_id,
        manufacturer_id=q.manufacturer_id,
        verdict=verdict,
        reason=reason,
        checks=checks,
        failed=failed,
        needs_review=review,
        documents=statuses,
        gaps=gaps,
        rfq_documents=[s.document_type for s in statuses if s.status == "missing"],
        samples=assess_samples(inputs, q),
        price=price,
    )


def select_supplier(inputs: ItemInputs, assessments: list[QuoteAssessment]) -> Selection:
    """Lowest supplier C&F total among compliant quotes, commission excluded (decision 32)."""
    compliant = [a for a in assessments if a.verdict == "compliant" and a.price is not None]
    totals = {a.quote_id: a.price.total_usd for a in compliant}
    base = dict(compliant_quote_ids=sorted(totals), supplier_totals_usd=dict(sorted(totals.items())))
    if inputs.item.validation_status == "needs_review":
        return Selection(
            result="needs_review", reason="the parsed schedule row awaits review by a person", **base
        )
    if not compliant:
        review = [a for a in assessments if a.verdict == "needs_review"]
        reason = "no quote passes every check"
        if review:
            # Decision 86: say plainly that a person acts next, so the agent stages nothing
            held = "; ".join(f"{a.quote_id} ({', '.join(a.needs_review)})" for a in review)
            reason += f"; a person must review {held} first: no bid draft and no RFQ until then"
        return Selection(result="no_compliant_quote", reason=reason, **base)
    lowest = min(totals.values())
    winners = sorted(qid for qid, t in totals.items() if t == lowest)
    if len(winners) > 1:
        return Selection(
            result="needs_review",
            reason=f"{len(winners)} compliant quotes tie at {lowest} USD; a person chooses",
            tied_quote_ids=winners,
            **base,
        )
    chosen = next(a for a in compliant if a.quote_id == winners[0])
    others = len(compliant) - 1
    return Selection(
        result="selected",
        reason=f"lowest supplier C&F total ({lowest} USD)"
        + (f" of {len(compliant)} compliant quotes" if others else "; the only compliant quote"),
        selected_quote_id=chosen.quote_id,
        price=chosen.price,
        **base,
    )


def assess_item(inputs: ItemInputs, cfg: RuleConfig | None = None) -> ItemAssessment:
    cfg = cfg or RuleConfig()
    assessments = [assess_quote(inputs, q, cfg) for q in sorted(inputs.quotes, key=lambda q: q.quote_id)]
    item = inputs.item
    return ItemAssessment(
        tender_id=inputs.tender_id,
        item_id=item.item_id,
        item_no=item.item_no,
        material_name=item.material_name,
        pharmacopoeia_grade=item.pharmacopoeia_grade,
        item_validation_status=item.validation_status,
        quotes=assessments,
        selection=select_supplier(inputs, assessments),
    )
