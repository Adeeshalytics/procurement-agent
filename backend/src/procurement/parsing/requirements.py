"""Build requirement records from parsed clauses and schedule rows, by code.

Each rule is recognised from the wording of its clause. If a rule cannot be found, it is
simply absent and the parse report shows it as missing: nothing is filled in from defaults.
Bid Data Sheet and Special Conditions entries override the clause they amend.
"""

import re

from procurement.generator.schema import ClauseRec, RequirementRec, TenderItemRec

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
VALIDITY = re.compile(r"valid\w*\D{0,40}?(\d+)\s+days after the bid closing date", re.IGNORECASE)
BASIS_TERMS = ("FOB", "EXW", "CIF", "CIP", "CPT", "DAP", "DDP", "FCA")
# requirement kind of a general clause -> kind of the amending entry that overrides it
OVERRIDE_KINDS = {"quote_validity_days": "quote_validity_days", "transport": "transport_air_only_items"}


def _number(token: str) -> int | None:
    token = token.lower()
    return int(token) if token.isdigit() else NUMBER_WORDS.get(token)


def build_requirements(
    tender_id: str, clauses: list[ClauseRec], items: list[TenderItemRec]
) -> list[RequirementRec]:
    reqs: list[RequirementRec] = []
    by_clause: dict[tuple[str, str, str], RequirementRec] = {}

    def add(clause: ClauseRec | None, item_no: int | None = None, **kw) -> RequirementRec:
        rec = RequirementRec(requirement_id=f"{tender_id}-R{len(reqs) + 1:03d}", item_no=item_no, **kw)
        reqs.append(rec)
        if clause is not None and item_no is None:
            by_clause[(clause.section, clause.clause_no, rec.kind)] = rec
        return rec

    def find(section: str, test) -> list[ClauseRec]:
        return [c for c in clauses if c.section == section and test(c.text)]

    for c in find("I", VALIDITY.search) + find("II", VALIDITY.search):
        days = int(VALIDITY.search(c.text).group(1))
        add(c, kind="quote_validity_days", params={"days": days}, section=c.section, clause_no=c.clause_no)
    for c in find("III", lambda t: "C&F" in t or "CFR" in t):
        rejected = [b for b in BASIS_TERMS if re.search(rf"\b{b}\b", c.text)]
        add(
            c,
            kind="price_basis",
            params={"basis": "CF", "rejected": rejected},
            section="III",
            clause_no=c.clause_no,
        )
    for c in find("III", lambda t: re.search(r"shipped by sea or by air", t, re.IGNORECASE)):
        add(c, kind="transport", params={"allowed": ["air", "sea"]}, section="III", clause_no=c.clause_no)
    air_only_clause = None
    for c in find("IV", lambda t: re.search(r"air only", t, re.IGNORECASE) and "by air" in t):
        air_only_clause = c
        add(
            c,
            kind="transport_air_only_items",
            params={"air_only_items": "air"},
            section="IV",
            clause_no=c.clause_no,
        )
    for c in find("III", lambda t: "shelf life" in t and re.search(r"\(\d+/\d+\)", t)):
        frac = re.search(r"\((\d+/\d+)\)", c.text).group(1)
        add(
            c,
            kind="shelf_life_remaining_fraction",
            params={"fraction": frac},
            section="III",
            clause_no=c.clause_no,
        )
    for c in find("I", lambda t: re.search(r"submit (\w+) samples", t)):
        count = _number(re.search(r"submit (\w+) samples", c.text).group(1))
        add(
            c,
            kind="samples",
            params={"count": count, "questionnaire": "questionnaire" in c.text},
            section="I",
            clause_no=c.clause_no,
        )
    for c in find("I", lambda t: "waived" in t and re.search(r"(\w+) years", t)):
        years = _number(re.search(r"(\w+) years", c.text).group(1))
        match = []
        if "same item" in c.text:
            match.append("material_key")
        if "same manufacturer" in c.text:
            match.append("manufacturer_id")
        outcome = "satisfactory" if "satisfactor" in c.text else None
        add(
            c,
            kind="sample_waiver",
            params={"window_years": years, "match": match, "outcome": outcome},
            section="I",
            clause_no=c.clause_no,
        )

    # An amending entry (Section II or IV) overrides the requirement of the clause it amends
    for c in clauses:
        if not c.amends:
            continue
        for (section, clause_no, kind), base in by_clause.items():
            if (section, clause_no) != tuple(c.amends) or kind not in OVERRIDE_KINDS:
                continue
            override = by_clause.get((c.section, c.clause_no, OVERRIDE_KINDS[kind]))
            if override is not None:
                base.overridden_by = override.requirement_id

    samples = next((r for r in reqs if r.kind == "samples"), None)
    sample_count = samples.params["count"] if samples else None
    for item in items:
        ref = f"Item {item.item_no}"
        add(
            None,
            item.item_no,
            kind="min_shelf_life_years",
            params={"years": item.min_shelf_life_years},
            section="VI",
            clause_no=ref,
        )
        add(
            None,
            item.item_no,
            kind="sample_quantity_g",
            params={"grams": item.sample_qty_g, "count": sample_count},
            section="VI",
            clause_no=ref,
        )
        if item.transport_mode == "air_only" and air_only_clause is not None:
            add(
                None,
                item.item_no,
                kind="transport_mode",
                params={"mode": "air"},
                section="IV",
                clause_no=air_only_clause.clause_no,
            )
    return reqs
