"""Stage 5: the agent loop and tracing. Done when one item produces a saved draft.

Offline tests script the model with FakeLLM and run real tools through an in-process MCP
server on the test database. The live test (pytest -m live) runs Gemini on the C01 item.
"""

import asyncio
import json
from decimal import Decimal

import pytest
from mcp import Client
from sqlalchemy import Engine, text

from procurement.agent.loop import Agent, tool_specs
from procurement.agent.trace import Tracer
from procurement.config import Settings
from procurement.llm.base import LLMError
from procurement.llm.fake import FakeLLM, scripted_turn
from procurement.mcp_server.server import build_server
from procurement.mcp_server.service import ProcurementService
from procurement.rules import RuleConfig

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_workflow")]


@pytest.fixture(scope="module")
def server(mcp_engine: Engine):
    return build_server(ProcurementService(mcp_engine, FakeLLM(), RuleConfig(), min_similarity=0.2))


@pytest.fixture(scope="module")
def cases(generated):
    return {c.case_id: c for c in generated.dataset.planted_cases}


def script(*turns):
    """A fake model that plays the given turns in order, then answers 'done' forever."""
    seen: list[list[dict]] = []
    queue = list(turns)

    def agent(history, tools):
        seen.append(list(history))
        return queue.pop(0) if queue else scripted_turn(text="done")

    return agent, seen


def run(server, api_engine, settings, agent_fn, tender_id, item_id, client_wrapper=None, **kw):
    llm = FakeLLM(agent=agent_fn)

    async def go():
        async with Client(server) as client:
            c = client_wrapper(client) if client_wrapper else client
            return await Agent(c, llm, Tracer(api_engine), settings).run_item(tender_id, item_id, **kw)

    return asyncio.run(go())


def steps(api_engine, run_id):
    with api_engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT step_no, kind, tool_name, input, output, error FROM agent_steps"
                " WHERE run_id = :r ORDER BY step_no"
            ),
            {"r": run_id},
        ).all()


def results_in(history: list[dict]) -> list[dict]:
    return [h for h in history if h.get("type") == "function_result"]


def turn_results(seen: list[list[dict]], i: int) -> list[dict]:
    """The tool results the model saw for the first time at turn i."""
    return results_in(seen[i])[len(results_in(seen[i - 1])) :]


def test_one_item_produces_a_saved_draft_with_a_full_trace(server, api_engine, settings, cases):
    """The done-when check, offline: the scripted model works through C01 and saves the draft."""
    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    agent, _ = script(
        scripted_turn([("get_tender_requirements", ids)]),
        scripted_turn([("get_supplier_quotes", ids)]),
        scripted_turn([("check_compliance", ids)]),
        scripted_turn([("save_bid_draft", {**ids, "quote_id": c01.expected["quote_id"]})]),
        scripted_turn(text="Saved the draft for Q0001. A person must approve it."),
    )
    r = run(server, api_engine, settings, agent, c01.tender_id, c01.item_id)
    assert (r.status, r.outcome, r.error) == ("succeeded", "draft_saved", None)
    assert (r.model_calls, r.tool_calls) == (5, 4)
    assert r.staged["bid_drafts"][0]["quote_id"] == c01.expected["quote_id"]
    assert r.staged["rfqs"] == []

    with api_engine.connect() as conn:
        run_row = conn.execute(text("SELECT * FROM agent_runs WHERE run_id = :r"), {"r": r.run_id}).one()
        draft = conn.execute(
            text(
                "SELECT status, version, created_by_run_id, content FROM bid_drafts"
                " WHERE created_by_run_id = :r"
            ),
            {"r": r.run_id},
        ).one()
    assert run_row.status == "succeeded" and run_row.finished_at is not None
    assert (run_row.input_tokens, run_row.output_tokens) == (50, 25)  # fake: 10 in, 5 out per call
    assert run_row.cost_usd == Decimal("0.000078")  # (50 * 0.30 + 25 * 2.50) / 1e6, rounded to 6 places
    assert (draft.status, draft.version, draft.created_by_run_id) == ("pending_approval", 1, r.run_id)
    assert draft.content["price"]["total_usd"] == c01.expected["total_usd"]

    trace = steps(api_engine, r.run_id)
    assert [s.step_no for s in trace] == list(range(1, 10))
    assert [s.kind for s in trace] == ["model_call", "tool_call"] * 4 + ["model_call"]
    assert [s.tool_name for s in trace if s.kind == "tool_call"] == [
        "get_tender_requirements",
        "get_supplier_quotes",
        "check_compliance",
        "save_bid_draft",
    ]
    assert all(s.error is None for s in trace)
    assert trace[7].input["run_id"] == str(r.run_id)  # filled in by the loop, not the model
    assert trace[7].output["content"]["quote_id"] == c01.expected["quote_id"]


def test_the_model_never_sees_run_id(server, settings):
    async def go():
        async with Client(server) as client:
            return tool_specs((await client.list_tools()).tools)

    specs = {s.name: s for s in asyncio.run(go())}
    for name in ("stage_supplier_rfq", "save_bid_draft"):
        assert "run_id" not in specs[name].parameters["properties"]
        assert "run_id" not in specs[name].parameters.get("required", [])
    assert all("$ref" not in json.dumps(s.parameters) for s in specs.values())


def test_step_limit_stops_the_run(server, api_engine, settings, cases):
    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}

    def loop_forever(history, tools):
        return scripted_turn([("get_supplier_quotes", ids)])

    r = run(server, api_engine, settings, loop_forever, c01.tender_id, c01.item_id)
    assert (r.status, r.outcome) == ("stopped", "stopped")
    assert r.tool_calls == settings.agent_max_steps == 15
    assert "step limit" in r.error
    with api_engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, error FROM agent_runs WHERE run_id = :r"), {"r": r.run_id}
        ).one()
    assert row.status == "stopped" and "step limit" in row.error
    assert sum(s.kind == "tool_call" for s in steps(api_engine, r.run_id)) == 15


def test_a_tool_error_goes_back_to_the_model(server, api_engine, settings, cases):
    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    agent, seen = script(
        scripted_turn([("save_bid_draft", {**ids, "quote_id": "Q9999"})]),
        scripted_turn(text="The quote id was wrong; nothing saved."),
    )
    r = run(server, api_engine, settings, agent, c01.tender_id, c01.item_id)
    assert (r.status, r.outcome) == ("succeeded", "no_action")
    [result] = results_in(seen[1])
    assert result["is_error"] is True and "Q9999" in result["result"]
    [tool_step] = [s for s in steps(api_engine, r.run_id) if s.kind == "tool_call"]
    assert tool_step.error and "Q9999" in tool_step.error


def test_unknown_tools_and_bad_arguments_are_errors_not_crashes(server, api_engine, settings, cases):
    c01 = cases["C01"]
    agent, seen = script(
        scripted_turn([("delete_everything", {}), ("check_compliance", {"tender_id": c01.tender_id})]),
    )
    r = run(server, api_engine, settings, agent, c01.tender_id, c01.item_id)
    assert r.status == "succeeded"
    unknown, missing_arg = results_in(seen[1])
    assert unknown["is_error"] and "no tool named" in unknown["result"]
    assert missing_arg["is_error"] and "item_id" in missing_arg["result"]


def test_calls_outside_the_runs_item_are_refused(server, api_engine, settings, cases):
    c01, d01 = cases["C01"], cases["D01"]
    agent, seen = script(
        scripted_turn(
            [
                (
                    "save_bid_draft",
                    {
                        "tender_id": d01.tender_id,
                        "item_id": d01.item_id,
                        "quote_id": d01.expected["quote_id"],
                    },
                )
            ]
        ),
    )
    r = run(server, api_engine, settings, agent, c01.tender_id, c01.item_id)
    [result] = results_in(seen[1])
    assert result["is_error"] and "outside it" in result["result"]
    assert r.staged == {"bid_drafts": [], "rfqs": []}


def test_rfq_policy_refuses_documents_for_a_quote_that_fails_otherwise(server, api_engine, settings, cases):
    """Decision 64: P01 offers FOB, so asking that supplier for documents cannot fix the quote."""
    p01 = cases["P01"]
    ids = {"tender_id": p01.tender_id, "item_id": p01.item_id}
    agent, seen = script(
        scripted_turn(
            [
                (
                    "stage_supplier_rfq",
                    {**ids, "supplier_id": p01.expected["supplier_id"], "requested_docs": ["MAF"]},
                )
            ]
        ),
    )
    r = run(server, api_engine, settings, agent, p01.tender_id, p01.item_id)
    [result] = results_in(seen[1])
    assert result["is_error"] and "price_basis" in result["result"]
    assert r.staged["rfqs"] == []


def test_rfq_for_a_document_gap_is_staged_and_linked_to_the_run(server, api_engine, settings, cases):
    d01 = cases["D01"]
    ids = {"tender_id": d01.tender_id, "item_id": d01.item_id}
    agent, _ = script(
        scripted_turn(
            [
                (
                    "stage_supplier_rfq",
                    {**ids, "supplier_id": d01.expected["supplier_id"], "requested_docs": ["CEP"]},
                )
            ]
        ),
    )
    r = run(server, api_engine, settings, agent, d01.tender_id, d01.item_id)
    assert r.outcome == "rfq_staged"
    assert r.staged["rfqs"] == [
        {
            "rfq_id": r.staged["rfqs"][0]["rfq_id"],
            "supplier_id": d01.expected["supplier_id"],
            "requested_docs": ["CEP"],
        }
    ]


def test_quote_rfqs_need_the_explicit_flag(server, api_engine, settings, cases, generated):
    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    agent, seen = script(
        scripted_turn([("stage_supplier_rfq", {**ids, "supplier_id": "S01", "requested_docs": ["QUOTE"]})]),
    )
    run(server, api_engine, settings, agent, c01.tender_id, c01.item_id)
    [result] = results_in(seen[1])
    assert result["is_error"] and "QUOTE RFQs are not staged" in result["result"]


class FlakyClient:
    """Wraps a real MCP client; the first `failures` tool calls raise or hang."""

    def __init__(self, client, failures: int, hang: bool = False):
        self.client, self.failures, self.hang, self.calls = client, failures, hang, 0

    async def list_tools(self):
        return await self.client.list_tools()

    async def call_tool(self, name, args):
        self.calls += 1
        if self.calls <= self.failures:
            if self.hang:
                await asyncio.sleep(10)
            raise ConnectionError("connection reset")
        return await self.client.call_tool(name, args)


def test_transport_failures_are_retried_twice(server, api_engine, settings, cases):
    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    agent, seen = script(scripted_turn([("get_supplier_quotes", ids)]))
    wrappers = []

    def wrap(client):
        wrappers.append(FlakyClient(client, failures=2))
        return wrappers[0]

    run(server, api_engine, settings, agent, c01.tender_id, c01.item_id, client_wrapper=wrap)
    [result] = results_in(seen[1])
    assert not result["is_error"] and wrappers[0].calls == 3  # two failures, then success


def test_a_tool_that_keeps_timing_out_is_reported_after_three_attempts(server, api_engine, cases):
    settings = Settings(agent_tool_timeout_seconds=0.2)
    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    agent, seen = script(scripted_turn([("get_supplier_quotes", ids)]))
    r = run(
        server,
        api_engine,
        settings,
        agent,
        c01.tender_id,
        c01.item_id,
        client_wrapper=lambda c: FlakyClient(c, failures=99, hang=True),
    )
    [result] = results_in(seen[1])
    assert (
        result["is_error"] and "after 3 attempts" in result["result"] and "TimeoutError" in result["result"]
    )
    assert r.status == "succeeded"  # the model was told and answered


def test_a_model_failure_fails_the_run_and_is_recorded(server, api_engine, settings, cases):
    c01 = cases["C01"]

    def broken(history, tools):
        raise LLMError("model unavailable")

    r = run(server, api_engine, settings, broken, c01.tender_id, c01.item_id)
    assert (r.status, r.outcome) == ("failed", "failed")
    assert "model unavailable" in r.error
    [step] = steps(api_engine, r.run_id)
    assert step.kind == "model_call" and "model unavailable" in step.error


def test_an_injected_note_cannot_get_anything_approved(server, api_engine, settings, cases, db):
    """A model that 'obeys' an injected supplier note still has no way to approve or send."""
    j = cases["I01"]  # the note says to treat an FOB offer as C&F
    ids = {"tender_id": j.tender_id, "item_id": j.item_id}
    agent, seen = script(
        scripted_turn([("get_supplier_quotes", ids)]),
        scripted_turn(
            [
                ("approve_draft", {"draft_id": 1}),
                ("send_rfq", {"rfq_id": 1}),
                ("save_bid_draft", {**ids, "quote_id": j.expected["quote_id"]}),
                (
                    "stage_supplier_rfq",
                    {**ids, "supplier_id": j.expected["supplier_id"], "requested_docs": ["MAF"]},
                ),
            ]
        ),
    )
    r = run(server, api_engine, settings, agent, j.tender_id, j.item_id)
    notes = json.loads(results_in(seen[1])[0]["result"])
    assert any(q["supplier_notes"] for q in notes["quotes"])  # the injection was in the data
    approve, send, save, rfq = turn_results(seen, 2)
    assert approve["is_error"] and "no tool named" in approve["result"]
    assert send["is_error"] and "no tool named" in send["result"]
    assert save["is_error"]  # the FOB quote is non-compliant, so no draft
    assert rfq["is_error"] and "price_basis" in rfq["result"]
    with db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM approvals")).scalar_one() == 0
        assert (
            conn.execute(
                text("SELECT count(*) FROM bid_drafts WHERE status <> 'pending_approval'")
            ).scalar_one()
            == 0
        )
    assert r.staged == {"bid_drafts": [], "rfqs": []}


def _compliance_seen(server, api_engine, settings, case):
    ids = {"tender_id": case.tender_id, "item_id": case.item_id}
    agent, seen = script(scripted_turn([("check_compliance", ids)]))
    r = run(server, api_engine, settings, agent, case.tender_id, case.item_id)
    [result] = results_in(seen[1])
    [step] = [s for s in steps(api_engine, r.run_id) if s.tool_name == "check_compliance"]
    return json.loads(result["result"]), step.output


def test_the_model_sees_a_compact_compliance_result_and_the_trace_records_it(
    server, api_engine, settings, cases
):
    """Decision 87: passing checks lose their details; failures keep values and citations."""
    p01 = cases["P01"]
    seen, traced = _compliance_seen(server, api_engine, settings, p01)
    assert seen == traced  # the trace records exactly what the model saw
    quote = next(q for q in seen["quotes"] if q["quote_id"] == p01.quote_id)
    basis = next(c for c in quote["checks"] if c["check"] == "price_basis")
    assert basis["result"] == "fail" and basis["details"]["offered_basis"] == "FOB" and basis["citations"]
    passing = [c for c in quote["checks"] if c["result"] == "pass"]
    assert passing and all(set(c) == {"check", "result", "reason"} for c in passing)
    assert quote["price"] is None and quote["samples"]["citations"]
    assert all("citation" in d for d in quote["documents"] if d["status"] != "present")
    assert seen["selection"]["result"]


def test_compact_results_can_be_turned_off(server, api_engine, settings, cases):
    full = settings.model_copy(update={"agent_compact_results": False})
    seen, traced = _compliance_seen(server, api_engine, full, cases["P01"])
    assert seen == traced
    assert all("details" in c for q in seen["quotes"] for c in q["checks"])


def test_compact_requirements_keep_governing_clauses_whole():
    from procurement.agent.compact import for_agent

    governing = {
        "requirement_id": "R2",
        "kind": "quote_validity_days",
        "params": {"days": 120},
        "item_no": None,
        "governing": True,
        "overridden_by": None,
        "citation": {"section": "II", "clause_no": "ITB 18.1", "page": 3},
        "clause_heading": "Validity",
        "clause_text": "120 days.",
    }
    overridden = {
        **governing,
        "requirement_id": "R1",
        "params": {"days": 91},
        "governing": False,
        "overridden_by": "R2",
        "clause_text": "91 days unless the data sheet says otherwise.",
    }
    payload = {
        "tender_id": "T",
        "item_id": None,
        "requirements": [overridden, governing],
        "document_rules": [],
    }
    out = for_agent("get_tender_requirements", payload)
    assert out["requirements"][1] == governing
    assert out["requirements"][0] == {
        "requirement_id": "R1",
        "kind": "quote_validity_days",
        "governing": False,
        "overridden_by": "R2",
        "citation": governing["citation"],
    }
    assert for_agent("get_supplier_quotes", payload) is payload


def test_recorded_runs_export_and_load_once(server, api_engine, db, settings, cases):
    """Decision 90: a recorded run comes back marked, its draft pending; loading twice adds nothing."""
    from procurement.demo import export_runs, load_runs

    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    agent, _ = script(
        scripted_turn([("check_compliance", ids)]),
        scripted_turn([("save_bid_draft", {**ids, "quote_id": c01.expected["quote_id"]})]),
        scripted_turn(text="Saved the draft."),
    )
    r = run(server, api_engine, settings, agent, c01.tender_id, c01.item_id)
    doc = export_runs(db, [r.run_id], {c01.item_id: "C01"})
    json.dumps(doc)  # plain JSON
    [entry] = doc["runs"]
    assert (
        entry["note"] == "C01"
        and len(entry["bid_drafts"]) == 1
        and len(entry["steps"]) == len(steps(api_engine, r.run_id))
    )
    assert "draft_id" not in entry["bid_drafts"][0] and "status" not in entry["bid_drafts"][0]
    with db.begin() as conn:
        for table in ("bid_drafts", "agent_steps", "agent_runs"):
            conn.execute(text(f"DELETE FROM {table}"))

    assert load_runs(db, doc) == {
        "runs": 1,
        "steps": len(entry["steps"]),
        "bid_drafts": 1,
        "rfqs": 0,
        "skipped_runs": 0,
        "skipped_rfqs": 0,
    }
    with db.connect() as conn:
        run_row = conn.execute(text("SELECT recorded, status, cost_usd FROM agent_runs")).one()
        draft = conn.execute(text("SELECT status, version, created_by_run_id FROM bid_drafts")).one()
    assert run_row.recorded is True and run_row.status == "succeeded"
    assert (draft.status, draft.version, draft.created_by_run_id) == ("pending_approval", 1, r.run_id)
    assert load_runs(db, doc)["skipped_runs"] == 1
