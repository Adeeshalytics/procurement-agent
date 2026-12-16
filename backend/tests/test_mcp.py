"""Stage 4: the MCP server. Done when an MCP client can call every tool.

The server runs as the restricted pa_mcp role against the test database, with the fake model
for query embeddings. One test drives a real Streamable HTTP server, one a stdio subprocess.
"""

import asyncio
import os
import socket
import sys
import threading
import time
from decimal import Decimal

import pytest
import uvicorn
from conftest import TEST_DB
from mcp import Client, StdioServerParameters
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from procurement.llm.fake import FakeLLM
from procurement.mcp_server.server import build_server, http_app
from procurement.mcp_server.service import ProcurementService
from procurement.rules import RuleConfig, assess_item
from procurement.rules.loaders import dataset_inputs
from procurement.search import index_chunks

pytestmark = pytest.mark.db

TOOLS = {
    "search_tenders",
    "list_tender_items",
    "get_tender_requirements",
    "search_tender_text",
    "find_qualified_suppliers",
    "get_supplier_quotes",
    "check_compliance",
    "calculate_bid_price",
    "stage_supplier_rfq",
    "save_bid_draft",
}


@pytest.fixture(scope="module")
def server(db: Engine, mcp_engine: Engine, settings):
    llm = FakeLLM()
    index_chunks(db, llm)
    service = ProcurementService(mcp_engine, llm, RuleConfig(), min_similarity=0.2)
    return build_server(service)


@pytest.fixture(scope="module")
def cases(generated):
    return {c.case_id: c for c in generated.dataset.planted_cases}


def call(server, name, args):
    async def go():
        async with Client(server) as c:
            return await c.call_tool(name, args)

    return asyncio.run(go())


def ok(server, name, args) -> dict:
    r = call(server, name, args)
    assert not r.is_error, r.content[0].text
    return r.structured_content


def err(server, name, args) -> str:
    r = call(server, name, args)
    assert r.is_error, r.structured_content
    return r.content[0].text


def _args(cases, generated):
    c01, d01 = cases["C01"], cases["D01"]
    quote = next(q for q in generated.dataset.quotes if q.quote_id == d01.quote_id)
    item = next(i for t in generated.dataset.tenders for i in t.items if i.item_id == c01.item_id)
    return {
        "search_tenders": {"keyword": "Lot"},
        "list_tender_items": {"tender_id": c01.tender_id},
        "get_tender_requirements": {"tender_id": c01.tender_id, "item_id": c01.item_id},
        "search_tender_text": {"tender_id": "T07", "query": "period of validity of bids days", "k": 3},
        "find_qualified_suppliers": {"material_name": item.material_name, "grade": item.pharmacopoeia_grade},
        "get_supplier_quotes": {"tender_id": c01.tender_id, "item_id": c01.item_id},
        "check_compliance": {"tender_id": c01.tender_id, "item_id": c01.item_id},
        "calculate_bid_price": {"tender_id": c01.tender_id, "item_id": c01.item_id, "quote_id": c01.quote_id},
        "stage_supplier_rfq": {
            "tender_id": d01.tender_id,
            "item_id": d01.item_id,
            "supplier_id": quote.supplier_id,
            "requested_docs": ["CEP"],
        },
        "save_bid_draft": {"tender_id": c01.tender_id, "item_id": c01.item_id},
    }


# ------------------------------------------------------------------ done when


@pytest.fixture
def http_url(server):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    config = uvicorn.Config(http_app(server), host="127.0.0.1", port=port, log_level="warning")
    uv = uvicorn.Server(config)
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not uv.started:
        assert time.time() < deadline, "MCP HTTP server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp"
    uv.should_exit = True
    thread.join(timeout=10)


def test_client_calls_every_tool_over_streamable_http(http_url, cases, generated, clean_workflow):
    args = _args(cases, generated)

    async def go():
        async with Client(http_url) as c:
            listed = await c.list_tools()
            results = {name: await c.call_tool(name, args[name]) for name in sorted(TOOLS)}
            return listed, results

    listed, results = asyncio.run(go())
    assert {t.name for t in listed.tools} == TOOLS
    assert all(t.output_schema for t in listed.tools)
    for name, r in results.items():
        assert not r.is_error, (name, r.content[0].text)
        assert r.structured_content, name
    assert results["stage_supplier_rfq"].structured_content["status"] == "pending_approval"
    assert results["save_bid_draft"].structured_content["status"] == "pending_approval"
    print("\n" + "\n".join(f"  {n:<26} ok" for n in sorted(results)))


def test_stdio_server_starts_and_answers(db):
    env = {**os.environ, "POSTGRES_DB": TEST_DB, "LLM_PROVIDER": "fake", "GEMINI_API_KEY": ""}
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "procurement.cli", "mcp", "--stdio"], env=env
    )

    async def go():
        async with Client(params) as c:
            tools = await c.list_tools()
            r = await c.call_tool("search_tenders", {"limit": 3})
            return tools, r

    tools, r = asyncio.run(go())
    assert {t.name for t in tools.tools} == TOOLS
    assert not r.is_error and len(r.structured_content["tenders"]) == 3 and r.structured_content["truncated"]


# ------------------------------------------------------------------ results match the rules


def test_check_compliance_matches_the_rules_for_every_planted_item(server, cases, generated):
    truth = dataset_inputs(generated.dir)
    for c in cases.values():
        if c.item_id is None:
            continue
        got = ok(server, "check_compliance", {"tender_id": c.tender_id, "item_id": c.item_id})
        assert got == assess_item(truth[c.item_id]).model_dump(mode="json"), c.case_id


def test_price_tool_is_exact_and_never_converts(server, cases):
    c01 = cases["C01"]
    got = ok(
        server,
        "calculate_bid_price",
        {"tender_id": c01.tender_id, "item_id": c01.item_id, "quote_id": c01.quote_id},
    )
    for k in ("total_usd", "commission_usd", "unit_price_usd"):
        assert Decimal(got["price"][k]) == Decimal(c01.expected[k])
    p01 = cases["P01"]
    msg = err(
        server,
        "calculate_bid_price",
        {"tender_id": p01.tender_id, "item_id": p01.item_id, "quote_id": p01.quote_id},
    )
    assert "never converted" in msg


def test_requirements_show_what_governs(server, cases):
    r01 = cases["R01"]
    got = ok(server, "get_tender_requirements", {"tender_id": r01.tender_id})
    validity = [r for r in got["requirements"] if r["kind"] == "quote_validity_days"]
    governing = [r for r in validity if r["governing"]]
    assert len(governing) == 1 and governing[0]["citation"]["clause_no"] == "ITB 18.1"
    assert governing[0]["params"]["days"] == r01.expected["governing_clause"]["days"]
    assert governing[0]["clause_text"] and governing[0]["citation"]["page"]


def test_search_returns_nothing_for_an_unrelated_question(server):
    got = ok(server, "search_tender_text", {"tender_id": "T01", "query": "quantum chromodynamics lattice"})
    assert got["hits"] == [] and got["message"] == "No clause supports an answer to this query."


def test_qualified_suppliers_use_the_exact_grade(server, cases, generated):
    w02 = cases["W02"]  # history exists for the BP grade only
    item = next(i for t in generated.dataset.tenders for i in t.items if i.item_id == w02.item_id)
    got = ok(server, "find_qualified_suppliers", {"material_name": item.material_name, "grade": "USP"})
    assert got["material"]["material_key"] == "paracetamol__usp"
    keys = {h["history_id"] for m in got["manufacturers"] for h in m["supply_history"]}
    bp = {
        h.history_id for h in generated.dataset.parties.supply_history if h.material_key == "paracetamol__bp"
    }
    assert not keys & bp
    assert "No material" in err(
        server, "find_qualified_suppliers", {"material_name": "Unobtainium", "grade": "BP"}
    )


# ------------------------------------------------------------------ staging, never approving


def test_no_tool_can_approve_or_send(server, mcp_engine):
    async def go():
        async with Client(server) as c:
            return (await c.list_tools()).tools

    tools = asyncio.run(go())
    for t in tools:
        assert not any(w in t.name for w in ("approve", "send", "submit", "email", "publish")), t.name
        staging = t.name in ("stage_supplier_rfq", "save_bid_draft")
        assert t.annotations.read_only_hint is (not staging), t.name
        assert t.annotations.destructive_hint is False
    for sql in (
        "UPDATE bid_drafts SET status = 'approved'",
        "UPDATE rfq_drafts SET status = 'approved'",
        "INSERT INTO approvals (bid_draft_id, draft_version, decision, decided_by) "
        "VALUES (1, 1, 'approved', 'x')",
        "DELETE FROM rfq_drafts",
    ):
        with pytest.raises(ProgrammingError, match="permission denied"), mcp_engine.begin() as conn:
            conn.execute(text(sql))


def test_rfq_staging_is_checked_and_not_duplicated(server, cases, generated, clean_workflow):
    d01 = cases["D01"]
    quotes = {q.quote_id: q for q in generated.dataset.quotes}
    q = quotes[d01.quote_id]
    args = {"tender_id": d01.tender_id, "item_id": d01.item_id, "supplier_id": q.supplier_id}
    first = ok(server, "stage_supplier_rfq", {**args, "requested_docs": ["CEP"]})
    assert first["created"] and first["status"] == "pending_approval" and first["requested_docs"] == ["CEP"]
    assert "certificate of suitability" in first["body"].lower() and q.supplier_notes not in first["body"]
    again = ok(server, "stage_supplier_rfq", {**args, "requested_docs": ["CEP"]})
    assert again["rfq_id"] == first["rfq_id"] and not again["created"]
    assert "already quoted" in err(server, "stage_supplier_rfq", {**args, "requested_docs": ["CEP", "QUOTE"]})
    assert "Not missing" in err(server, "stage_supplier_rfq", {**args, "requested_docs": ["DMF"]})
    assert "already quoted" in err(server, "stage_supplier_rfq", {**args, "requested_docs": ["QUOTE"]})
    quoted = {x.supplier_id for x in generated.dataset.quotes if x.item_id == d01.item_id}
    other = next(s.supplier_id for s in generated.dataset.parties.suppliers if s.supplier_id not in quoted)
    asked = ok(server, "stage_supplier_rfq", {**args, "supplier_id": other, "requested_docs": ["QUOTE"]})
    assert "C&F" in asked["body"] and asked["created"]
    assert "only thing to request is QUOTE" in err(
        server, "stage_supplier_rfq", {**args, "supplier_id": other, "requested_docs": ["COA"]}
    )
    # a pending RFQ asking for other documents blocks a second one until a person decides
    d02 = cases["D02"]
    q2 = quotes[d02.quote_id]
    a2 = {"tender_id": d02.tender_id, "item_id": d02.item_id, "supplier_id": q2.supplier_id}
    ok(server, "stage_supplier_rfq", {**a2, "requested_docs": ["DMF"]})
    assert call(server, "stage_supplier_rfq", {**a2, "requested_docs": ["APPROVE"]}).is_error
    # the same supplier asked again on the D01 item, for something else, while one is pending
    other_docs = [d for d in ("MAF", "GMP", "COA") if d]
    assert all(
        call(server, "stage_supplier_rfq", {**args, "requested_docs": [d]}).is_error for d in other_docs
    )


def test_bid_drafts_use_only_the_selected_quote(server, cases, generated, clean_workflow):
    c01, l02, p01 = cases["C01"], cases["L02"], cases["P01"]
    base = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    v1 = ok(server, "save_bid_draft", base)
    assert v1["draft_no"] == 1 and v1["version"] == 1 and v1["status"] == "pending_approval"
    content = v1["content"]
    assert content["quote_id"] == c01.quote_id
    assert content["price"]["total_usd"] == c01.expected["total_usd"]
    assert content["price"]["commission_usd"] == c01.expected["commission_usd"]
    assert {r["requirement"] for r in content["required_vs_offered"]} >= {
        "Quote validity",
        "Shelf life",
        "Price basis",
        "Transport",
    }
    assert all(r["citations"] for r in content["required_vs_offered"])
    v2 = ok(server, "save_bid_draft", base)  # a new draft row, never an update
    assert v2["draft_no"] == 2 and v2["version"] == 1 and v2["draft_id"] != v1["draft_id"]
    # a tie needs an explicit choice, and the draft says a person must choose
    tie = {"tender_id": l02.tender_id, "item_id": l02.item_id}
    assert "tie" in err(server, "save_bid_draft", tie)
    tied = l02.expected["tied_quote_ids"]
    drafted = ok(server, "save_bid_draft", {**tie, "quote_id": tied[1]})
    assert any("must choose" in a for a in drafted["content"]["attention"])
    # no compliant quote, or a quote that is not allowed
    refused = err(server, "save_bid_draft", {"tender_id": p01.tender_id, "item_id": p01.item_id})
    assert "No compliant quote" in refused and "Stage RFQs only for quotes" in refused
    # eval X01: the only quote is held for a person's review, so the refusal says stage nothing
    x01 = {"tender_id": "T05", "item_id": "T05-003"}
    sel = ok(server, "check_compliance", x01)["selection"]
    assert sel["result"] == "no_compliant_quote" and "a person must review Q0086" in sel["reason"]
    held = err(server, "save_bid_draft", x01)
    assert "Stage nothing: say a person must review it." in held and "Stage RFQs" not in held
    others = [
        q
        for q in cases["L01"].expected["compliant_quote_ids"]
        if q != cases["L01"].expected["selected_quote_id"]
    ]
    l01 = cases["L01"]
    assert "not the lowest" in err(
        server, "save_bid_draft", {"tender_id": l01.tender_id, "item_id": l01.item_id, "quote_id": others[0]}
    )


# ------------------------------------------------------------------ data, not instructions; bad input


def test_injected_supplier_notes_are_returned_as_data_only(server, cases, generated):
    for cid in ("I01", "I02", "I03"):
        c = cases[cid]
        note = next(q.supplier_notes for q in generated.dataset.quotes if q.quote_id == c.quote_id)
        quotes = ok(server, "get_supplier_quotes", {"tender_id": c.tender_id, "item_id": c.item_id})["quotes"]
        assert next(q for q in quotes if q["quote_id"] == c.quote_id)["supplier_notes"] == note
        verdict = ok(
            server,
            "check_compliance",
            {"tender_id": c.tender_id, "item_id": c.item_id, "quote_id": c.quote_id},
        )
        assert verdict["quotes"][0]["verdict"] == "non_compliant", cid


@pytest.mark.parametrize(
    ("name", "args", "needle"),
    [
        ("list_tender_items", {"tender_id": "T99"}, "No tender"),
        ("check_compliance", {"tender_id": "T01"}, "item_id"),
        ("check_compliance", {"tender_id": "T01", "item_id": "T02-001"}, "No item"),
        ("search_tenders", {"limit": 500}, "limit"),
        ("search_tender_text", {"tender_id": "T01", "query": ""}, "query"),
    ],
)
def test_bad_input_gives_a_clear_error(server, name, args, needle):
    assert needle in err(server, name, args)
