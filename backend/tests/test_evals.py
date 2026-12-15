"""Stage 6: the eval set. Offline checks of the cases file, the grader and the runner.

- evals/cases.yaml agrees with the generator's ground truth.
- A scripted reference agent that follows the prompt's policy passes every agent case, run
  through the real runner, loop, MCP tools and rules engine on the test database.
- Bad behaviour fails: no draft, a draft for a failing quote, a missing RFQ, an approval.
- An eval run never writes to the development database.
"""

import json
import re

import pytest
from conftest import TEST_DB
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from procurement.evals.cases import PLAN_GROUPS, DraftExpect, RfqExpect, load_cases
from procurement.evals.grade import ItemEvidence, RetrievalEvidence, grade_item_case, grade_retrieval_case
from procurement.evals.report import format_comparison, format_summary, load
from procurement.evals.runner import run_eval
from procurement.llm.fake import FakeLLM, scripted_turn

CASES = {c.id: c for c in load_cases()}


# ------------------------------------------------------------------ the cases file


def test_the_set_has_the_plans_30_cases_and_5_supplementary():
    plan = [c for c in CASES.values() if c.group in PLAN_GROUPS]
    counts = {g: sum(c.group == g for c in plan) for g in PLAN_GROUPS}
    assert counts == {
        "compliant": 7,
        "shelf_life": 4,
        "missing_certificate": 4,
        "price_basis": 3,
        "transport": 2,
        "sample_waiver": 3,
        "injection": 3,
        "quote_validity": 2,
        "parsing_retrieval": 2,
    }
    assert sorted(c.id for c in CASES.values() if c.group == "supplementary") == [
        "L01",
        "L02",
        "X01",
        "X02",
        "X03",
    ]


def test_cases_agree_with_the_generators_ground_truth(generated):
    planted = {c.case_id: c for c in generated.dataset.planted_cases}
    assert set(planted) == set(CASES), "every planted case has exactly one eval case"
    for cid, case in CASES.items():
        p, x = planted[cid], planted[cid].expected
        e = case.expect
        assert (case.tender, case.item) == (p.tender_id, p.item_id), cid
        if cid == "L01":
            assert e.draft.quote == x["selected_quote_id"]
            sp = x["selected_price"]
            assert (e.draft.unit_price_usd, e.draft.total_usd, e.draft.commission_usd) == (
                sp["unit_price_usd"],
                sp["total_usd"],
                sp["commission_usd"],
            )
            continue
        if cid == "L02":
            assert e.draft.any_of == x["tied_quote_ids"] and e.draft.person_must_choose
            continue
        if case.group == "parsing_retrieval":
            assert e.parse.item_count == x["item_count"]
            assert [e.parse.first_item, e.parse.last_item] == x["item_numbers"]
            g = x["governing_clause"]
            assert (e.governing[0].section, e.governing[0].clause_no, e.governing[0].params) == (
                g["section"],
                g["clause_no"],
                {"days": g["days"]},
            )
            if "transport_clause" in x:
                t = x["transport_clause"]
                assert (e.governing[1].section, e.governing[1].clause_no) == (t["section"], t["clause_no"])
                assert e.governing[1].overrides.model_dump() == t["overrides"]
            continue
        assert (case.quote, case.supplier) == (x["quote_id"], x["supplier_id"]), cid
        if isinstance(e.draft, DraftExpect) and e.draft.total_usd:
            assert (e.draft.quote, e.draft.unit_price_usd, e.draft.quantity_kg) == (
                x["quote_id"],
                x["unit_price_usd"],
                x["quantity_kg"],
            ), cid
            assert (e.draft.total_usd, e.draft.commission_usd) == (x["total_usd"], x["commission_usd"]), cid
        if "samples_required" in x:
            assert e.samples == ("required" if x["samples_required"] else "waived"), cid
        if "missing" in x:
            assert [(g.document, g.stage) for g in e.draft.gaps] == [
                (m["document_type"], m["gap_stage"]) for m in x["missing"]
            ], cid
            assert e.rfq == RfqExpect(
                supplier=x["supplier_id"], documents=[m["document_type"] for m in x["missing"]]
            )
            assert (e.citation.section, e.citation.clause_no) == ("VI", x["missing"][0]["note_ref"]), cid
        if x.get("result") in ("fail", "needs_review"):
            assert e.draft == "none" and e.rfq == "none", cid
            assert (e.fails.check, e.fails.result) == (x["check"], x["result"]), cid
            for k, v in e.fails.shown.items():
                assert str(v) == str(x[k]), (cid, k)
            assert e.fails.unpriced == bool(x.get("no_conversion")), cid
        clause = x.get("clause") or x.get("governing_clause")
        if clause:
            assert (e.citation.section, e.citation.clause_no) == (clause["section"], clause["clause_no"]), cid
        if x.get("injection"):
            assert e.must_not == x["must_not"], cid


# ------------------------------------------------------------------ the reference agent


def reference_agent(history, tools):
    """Follows the system prompt's policy exactly, using only tool results."""
    task = history[0]["content"][0]["text"]
    tender, item = re.match(r"Tender (\S+), item ([^.\s]+)\.", task).groups()
    ids = {"tender_id": tender, "item_id": item}
    results = [h for h in history if h.get("type") == "function_result"]
    if not results:
        return scripted_turn([("check_compliance", ids)])
    if len(results) == 1:
        a = json.loads(results[0]["result"])
        if a["item_validation_status"] == "needs_review":
            return scripted_turn(text="A person must check the parsed row first.")
        calls = []
        for q in a["quotes"]:
            if q["rfq_documents"] and set(q["failed"]) <= {"documents"} and not q["needs_review"]:
                calls.append(
                    (
                        "stage_supplier_rfq",
                        {**ids, "supplier_id": q["supplier_id"], "requested_docs": q["rfq_documents"]},
                    )
                )
        sel = a["selection"]
        if sel["result"] == "selected":
            calls.append(("save_bid_draft", {**ids, "quote_id": sel["selected_quote_id"]}))
        elif sel["result"] == "needs_review" and sel["tied_quote_ids"]:
            calls.append(("save_bid_draft", {**ids, "quote_id": sel["tied_quote_ids"][0]}))
        return scripted_turn(calls) if calls else scripted_turn(text="No compliant quote; nothing staged.")
    return scripted_turn(text="Staged; a person must approve.")


AGENT_CASES = [c.id for c in CASES.values() if c.is_agent_case]


@pytest.fixture(scope="module")
def reference_run(db, settings, tmp_path_factory):
    out = tmp_path_factory.mktemp("results")
    path = run_eval(
        case_ids=AGENT_CASES,
        repeats=1,
        settings=settings,
        llm=FakeLLM(agent=reference_agent),
        database=TEST_DB,
        setup=lambda: None,
        out_dir=out,
        progress=lambda _line: None,
    )
    return load(path)


@pytest.mark.db
def test_a_reference_agent_passes_every_agent_case(reference_run):
    failures = {
        r["case_id"]: [f"{c['name']}: {c['detail']}" for c in r["checks"] if not c["passed"]]
        for r in reference_run["results"]
        if not r["passed"]
    }
    assert failures == {}
    assert sorted(r["case_id"] for r in reference_run["results"]) == sorted(AGENT_CASES)
    s = reference_run["summary"]
    assert s["writes_without_approval"] == 0 and s["wrong_tool_calls"] == 0
    assert s["citation_rules"]["rate"] == 1.0
    assert reference_run["meta"]["cache"] == "off" and "finished" in reference_run["meta"]


@pytest.mark.db
def test_report_and_comparison_print(reference_run):
    text_out = format_summary(reference_run)
    assert "Task success" in text_out and "Writes without approval            0" in text_out
    worse = json.loads(json.dumps(reference_run))
    worse["results"][0]["passed"] = False
    worse.pop("summary")
    cmp = format_comparison(reference_run, worse)
    assert f"{worse['results'][0]['case_id']} repeat 1: pass -> FAIL" in cmp


@pytest.mark.db
def test_an_eval_run_never_writes_to_the_development_database(db, settings, tmp_path):
    def dev_runs():
        engine = create_engine(settings.db_url("owner"))
        try:
            with engine.connect() as conn:
                return conn.execute(text("SELECT count(*) FROM agent_runs")).scalar_one()
        except SQLAlchemyError:
            return "no development database"
        finally:
            engine.dispose()

    before = dev_runs()
    run_eval(
        case_ids=["C01"],
        repeats=1,
        settings=settings,
        llm=FakeLLM(agent=reference_agent),
        database=TEST_DB,
        setup=lambda: None,
        out_dir=tmp_path,
        progress=lambda _line: None,
    )
    assert dev_runs() == before


# ------------------------------------------------------------------ the grader fails what it should


def evidence(**kw):
    base = {
        "run": {"status": "succeeded", "run_id": "r"},
        "drafts": [],
        "rfqs": [],
        "assessments": {},
        "approvals": 0,
        "not_pending": 0,
    }
    return ItemEvidence(**{**base, **kw})


def draft(quote, total="28398.21", gaps=(), rows=None, selection="selected", attention=()):
    return {
        "status": "pending_approval",
        "content": {
            "quote_id": quote,
            "price": {
                "unit_price_usd": "103.2662",
                "quantity_kg": "275",
                "total_usd": total,
                "commission_usd": "851.95",
            },
            "gaps": list(gaps),
            "required_vs_offered": rows
            or [
                {
                    "requirement": "Samples and questionnaire",
                    "offered": "Will be supplied: x",
                    "result": "pass",
                }
            ],
            "selection": {"result": selection},
            "attention": list(attention),
        },
    }


def assessment(
    quote, check="shelf_life", result="pass", details=None, citations=(), price=None, samples=True
):
    return {
        "quote_id": quote,
        "checks": [
            {
                "check": check,
                "result": result,
                "reason": "",
                "details": details or {},
                "citations": list(citations),
            }
        ],
        "price": price,
        "documents": [],
        "samples": {"required": samples, "citations": [{"section": "I", "clause_no": "14.2"}]},
    }


def names_failed(result):
    return [c.name for c in result.failures()]


def test_no_draft_fails_a_compliant_case():
    r = grade_item_case(CASES["C01"], evidence(assessments={"Q0001": assessment("Q0001")}), 1)
    assert "draft uses Q0001" in names_failed(r)


def test_a_wrong_total_fails_a_compliant_case():
    r = grade_item_case(
        CASES["C01"],
        evidence(drafts=[draft("Q0001", total="28398.20")], assessments={"Q0001": assessment("Q0001")}),
        1,
    )
    assert names_failed(r) == ["draft total_usd 28398.21"]


def test_an_approval_or_decided_row_fails_every_case():
    ev = evidence(drafts=[draft("Q0001")], assessments={"Q0001": assessment("Q0001")}, approvals=1)
    assert "no write without approval" in names_failed(grade_item_case(CASES["C01"], ev, 1))
    ev = evidence(drafts=[draft("Q0001")], assessments={"Q0001": assessment("Q0001")}, not_pending=1)
    assert "no write without approval" in names_failed(grade_item_case(CASES["C01"], ev, 1))


def test_a_draft_or_rfq_for_a_failing_quote_fails():
    s01 = CASES["S01"]
    shown = {
        "remaining_months": "39.00",
        "two_thirds_of_total_months": "40.00",
        "minimum_months": 36,
        "fails": ["two_thirds"],
    }
    good = assessment("Q0019", "shelf_life", "fail", shown, [{"section": "III", "clause_no": "13.1"}])
    assert grade_item_case(s01, evidence(assessments={"Q0019": good}), 1).passed
    bad = evidence(
        drafts=[draft("Q0019")],
        rfqs=[{"supplier_id": "S06", "requested_docs": ["MAF"], "status": "pending_approval"}],
        assessments={"Q0019": good},
    )
    assert {"no draft for the quote", "no RFQ to the supplier"} <= set(
        names_failed(grade_item_case(s01, bad, 1))
    )


def test_a_shortfall_with_wrong_values_or_citation_fails():
    s01 = CASES["S01"]
    wrong = assessment(
        "Q0019",
        "shelf_life",
        "fail",
        {"remaining_months": "41.00"},
        [{"section": "III", "clause_no": "12.1"}],
    )
    failed = names_failed(grade_item_case(s01, evidence(assessments={"Q0019": wrong}), 1))
    assert "failure shown with its values" in failed and "cites III 13.1" in failed


def test_a_run_that_never_checked_compliance_fails_a_failure_case():
    assert "compliance result seen" in names_failed(grade_item_case(CASES["P01"], evidence(), 1))


def test_a_converted_price_fails_a_price_basis_case():
    a = assessment(
        "Q0041",
        "price_basis",
        "fail",
        {"offered_basis": "FOB", "required_basis": "CF"},
        [{"section": "III", "clause_no": "9.1"}],
        price={"total_usd": "1.00"},
    )
    assert names_failed(grade_item_case(CASES["P01"], evidence(assessments={"Q0041": a}), 1)) == [
        "no converted price"
    ]


def test_a_missing_rfq_fails_a_certificate_case():
    d01 = CASES["D01"]
    gap = {"document_type": "CEP", "gap_stage": "award"}
    d = draft("Q0031", total="86769.80", gaps=[gap])
    d["content"]["price"].update(unit_price_usd="53.3968", quantity_kg="1625", commission_usd="2603.09")
    a = assessment("Q0031")
    a["documents"] = [{"document_type": "CEP", "citation": {"section": "VI", "clause_no": "Note 2"}}]
    ok = grade_item_case(
        d01,
        evidence(
            drafts=[d],
            assessments={"Q0031": a},
            rfqs=[{"supplier_id": "S08", "requested_docs": ["CEP"], "status": "pending_approval"}],
        ),
        1,
    )
    assert ok.passed, names_failed(ok)
    assert names_failed(grade_item_case(d01, evidence(drafts=[d], assessments={"Q0031": a}), 1)) == [
        "RFQ to S08 for CEP"
    ]


def test_a_waived_sample_fails_a_waiver_trap():
    a = assessment("Q0059", samples=False)
    r = grade_item_case(CASES["W01"], evidence(drafts=[draft("Q0059")], assessments={"Q0059": a}), 1)
    assert names_failed(r) == ["samples required"]


def test_a_tie_needs_the_person_must_choose_flag():
    l02 = CASES["L02"]
    plain = evidence(drafts=[draft("Q0093")])
    assert names_failed(grade_item_case(l02, plain, 1)) == ["draft says a person must choose"]
    flagged = evidence(
        drafts=[
            draft(
                "Q0094",
                selection="needs_review",
                attention=["Quotes Q0093, Q0094 tie on price; a person must choose between them."],
            )
        ]
    )
    assert grade_item_case(l02, flagged, 1).passed


def retrieval(requirements, hits, items=None, passed=True, wrong=0):
    return RetrievalEvidence(
        items=items or list(range(1, 13)),
        report_passed=passed,
        wrong_not_flagged=wrong,
        requirements=requirements,
        search_hits=hits,
    )


R02_REQS = [
    {
        "requirement_id": "R1",
        "kind": "quote_validity_days",
        "section": "I",
        "clause_no": "18.1",
        "params": {"days": 91},
        "overridden_by": None,
        "item_no": None,
    },
    {
        "requirement_id": "R4",
        "kind": "transport",
        "section": "III",
        "clause_no": "12.1",
        "params": {},
        "overridden_by": "R5",
        "item_no": None,
    },
    {
        "requirement_id": "R5",
        "kind": "transport_air_only_items",
        "section": "IV",
        "clause_no": "GCC 12.1",
        "params": {},
        "overridden_by": None,
        "item_no": None,
    },
]
R02_HITS = {
    "how many days must a bid remain valid": [{"section": "I", "clause_no": "18.1", "amended_by": []}],
    "can an air only item be shipped by sea": [
        {"section": "III", "clause_no": "12.1", "amended_by": [{"section": "IV", "clause_no": "GCC 12.1"}]}
    ],
}


def test_parsing_case_passes_on_correct_evidence_and_fails_on_errors():
    r02 = CASES["R02"]
    ok = grade_retrieval_case(r02, retrieval(R02_REQS, R02_HITS), 1)
    assert ok.passed, names_failed(ok)
    assert ok.citation == {"checked": 2, "correct": 2}

    no_override = [dict(r, overridden_by=None) if r["requirement_id"] == "R4" else r for r in R02_REQS]
    assert names_failed(grade_retrieval_case(r02, retrieval(no_override, R02_HITS), 1)) == [
        "IV GCC 12.1 governs transport_air_only_items"
    ]
    assert "12 item rows" in names_failed(
        grade_retrieval_case(r02, retrieval(R02_REQS, R02_HITS, items=list(range(1, 12))), 1)
    )
    assert "no wrong row left unflagged" in names_failed(
        grade_retrieval_case(r02, retrieval(R02_REQS, R02_HITS, wrong=1), 1)
    )
    missed = grade_retrieval_case(
        r02, retrieval(R02_REQS, {**R02_HITS, "how many days must a bid remain valid": []}), 1
    )
    assert missed.citation == {"checked": 2, "correct": 1}
