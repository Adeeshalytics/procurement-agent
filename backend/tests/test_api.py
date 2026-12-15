"""Stage 7: FastAPI sign-in and approvals. Done when drafts and RFQs can be approved or rejected.

Runs the real app (TestClient) as the `pa_api` role on the test database. Drafts are staged by
the real MCP service as `pa_mcp`, the way the agent stages them. Agent runs use a scripted
FakeLLM through an in-process MCP server; no model is called.
"""

import time
from types import SimpleNamespace

import pytest
from conftest import REVIEWER_PASSWORD
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text

from procurement.api.app import create_app
from procurement.config import Settings
from procurement.db import models as m
from procurement.llm.fake import FakeLLM, scripted_turn
from procurement.mcp_server.server import build_server
from procurement.mcp_server.service import ProcurementService
from procurement.rules import RuleConfig

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_workflow")]

ORIGIN = "http://localhost:3000"


@pytest.fixture(scope="module")
def service(mcp_engine: Engine) -> ProcurementService:
    return ProcurementService(mcp_engine, FakeLLM(), RuleConfig(), min_similarity=0.2)


@pytest.fixture(scope="module")
def cases(generated):
    return {c.case_id: c for c in generated.dataset.planted_cases}


@pytest.fixture
def make_client(settings: Settings, api_engine: Engine, service, reviewer):
    clients = []

    def make(llm=None) -> TestClient:
        app = create_app(settings, engine=api_engine, llm=llm or FakeLLM(), mcp_server=build_server(service))
        client = TestClient(app, headers={"Origin": ORIGIN})
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client, reviewer) -> TestClient:
    c = make_client()
    r = c.post("/api/auth/login", json={"username": reviewer, "password": REVIEWER_PASSWORD})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def d01(service, cases):
    """The D01 item: a compliant quote with a CEP gap. Stages its bid draft and its RFQ."""
    c = cases["D01"]
    draft = service.save_bid_draft(c.tender_id, c.item_id, c.expected["quote_id"])
    rfq = service.stage_supplier_rfq(c.tender_id, c.item_id, "S08", ["CEP"])
    return SimpleNamespace(case=c, draft_id=draft.draft_id, rfq_id=rfq.rfq_id)


def approvals(api_engine, column, draft_id):
    with api_engine.connect() as conn:
        return conn.execute(
            select(m.Approval.draft_version, m.Approval.decision, m.Approval.decided_by, m.Approval.comment)
            .where(getattr(m.Approval, column) == draft_id)
            .order_by(m.Approval.approval_id)
        ).all()


# ---------------------------------------------------------------- sign-in


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/tenders"),
        ("get", "/api/tenders/T01"),
        ("get", "/api/items/T01-001"),
        ("get", "/api/queue"),
        ("get", "/api/bid-drafts/1"),
        ("get", "/api/rfqs/1"),
        ("post", "/api/bid-drafts/1/decision"),
        ("post", "/api/rfqs/1/decision"),
        ("patch", "/api/bid-drafts/1"),
        ("patch", "/api/rfqs/1"),
        ("post", "/api/items/T01-001/runs"),
        ("get", "/api/runs/00000000-0000-0000-0000-000000000000"),
        ("get", "/api/auth/me"),
    ],
)
def test_every_route_needs_a_signed_in_user(make_client, method, path):
    body = {"version": 1, "decision": "approved", "subject": "s", "body": "b"}
    kwargs = {"json": body} if method in ("post", "patch") else {}
    r = getattr(make_client(), method)(path, **kwargs)
    assert r.status_code == 401
    assert make_client().get("/api/health").status_code == 200


def test_sign_in_sets_a_strict_http_only_cookie_and_sign_out_ends_the_session(
    make_client, api_engine, reviewer
):
    c = make_client()
    r = c.post("/api/auth/login", json={"username": "Reviewer-1 ", "password": REVIEWER_PASSWORD})
    assert r.status_code == 200
    assert r.json() == {"username": reviewer, "display_name": "Reviewer One"}
    cookie = r.headers["set-cookie"].lower()
    assert "pa_session=" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/auth/me").json()["username"] == reviewer
    token = c.cookies.get("pa_session")
    with api_engine.connect() as conn:
        stored = conn.execute(text("SELECT token_hash FROM sessions")).scalars().all()
    assert token not in stored  # only the hash is stored

    assert c.post("/api/auth/logout").status_code == 200
    c.cookies.set("pa_session", token)  # replaying the old token after sign-out fails
    assert c.get("/api/auth/me").status_code == 401


def test_wrong_passwords_are_refused_and_then_locked_out(make_client, settings, reviewer):
    c = make_client()
    for _ in range(settings.login_max_failures):
        r = c.post("/api/auth/login", json={"username": reviewer, "password": "wrong-password-123"})
        assert r.status_code == 401
        assert r.json()["detail"] == "Wrong username or password."
    r = c.post("/api/auth/login", json={"username": reviewer, "password": REVIEWER_PASSWORD})
    assert r.status_code == 429  # even the right password, until the window passes
    unknown = c.post("/api/auth/login", json={"username": "nobody", "password": "whatever-123456"})
    assert unknown.status_code == 401 and unknown.json()["detail"] == "Wrong username or password."


def test_a_cross_site_request_is_refused(client, d01):
    r = client.post(
        f"/api/bid-drafts/{d01.draft_id}/decision",
        json={"version": 1, "decision": "approved"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert client.get(f"/api/bid-drafts/{d01.draft_id}").json()["status"] == "pending_approval"


# ---------------------------------------------------------------- reading


def test_item_view_shows_the_rules_results_with_exact_money(client, cases):
    c01 = cases["C01"]
    data = client.get(f"/api/items/{c01.item_id}").json()
    a = data["assessment"]
    assert a["selection"]["selected_quote_id"] == c01.expected["quote_id"]
    price = a["selection"]["price"]
    assert price["total_usd"] == c01.expected["total_usd"]  # a string, never a float
    assert price["commission_usd"] == c01.expected["commission_usd"]
    assert any(q["quote_id"] == c01.expected["quote_id"] and q["supplier_name"] for q in data["quotes"])


def test_queue_lists_what_waits_for_a_decision(client, d01):
    q = client.get("/api/queue").json()
    assert [d["draft_id"] for d in q["bid_drafts"]] == [d01.draft_id]
    assert q["bid_drafts"][0]["total_usd"] == d01.case.expected["total_usd"]
    assert [(r["rfq_id"], r["requested_docs"]) for r in q["rfqs"]] == [(d01.rfq_id, ["CEP"])]


# ---------------------------------------------------------------- deciding (the done-when check)


def test_a_bid_draft_can_be_approved_by_a_signed_in_user(client, api_engine, d01, reviewer):
    r = client.post(
        f"/api/bid-drafts/{d01.draft_id}/decision",
        json={"version": 1, "decision": "approved", "comment": "Totals checked."},
    )
    assert r.status_code == 200, r.text
    d = client.get(f"/api/bid-drafts/{d01.draft_id}").json()
    assert (d["status"], d["version"]) == ("approved", 1)
    assert [(a["decision"], a["decided_by"], a["draft_version"]) for a in d["approvals"]] == [
        ("approved", reviewer, 1)
    ]
    assert approvals(api_engine, "bid_draft_id", d01.draft_id) == [
        (1, "approved", reviewer, "Totals checked.")
    ]
    again = client.post(
        f"/api/bid-drafts/{d01.draft_id}/decision",
        json={"version": 1, "decision": "rejected", "comment": "x"},
    )
    assert again.status_code == 409 and "already approved" in again.json()["detail"]


def test_an_rfq_can_be_rejected_with_a_reason(client, api_engine, d01, reviewer):
    no_reason = client.post(f"/api/rfqs/{d01.rfq_id}/decision", json={"version": 1, "decision": "rejected"})
    assert no_reason.status_code == 422
    r = client.post(
        f"/api/rfqs/{d01.rfq_id}/decision",
        json={"version": 1, "decision": "rejected", "comment": "Ask the manufacturer directly."},
    )
    assert r.status_code == 200, r.text
    assert client.get(f"/api/rfqs/{d01.rfq_id}").json()["status"] == "rejected"
    assert approvals(api_engine, "rfq_draft_id", d01.rfq_id) == [
        (1, "rejected", reviewer, "Ask the manufacturer directly.")
    ]


def test_an_rfq_can_be_approved_and_a_bid_draft_rejected(client, d01):
    r = client.post(f"/api/rfqs/{d01.rfq_id}/decision", json={"version": 1, "decision": "approved"})
    assert r.status_code == 200
    r = client.post(
        f"/api/bid-drafts/{d01.draft_id}/decision",
        json={"version": 1, "decision": "rejected", "comment": "Wait for the CEP."},
    )
    assert r.status_code == 200
    assert client.get(f"/api/rfqs/{d01.rfq_id}").json()["status"] == "approved"
    assert client.get(f"/api/bid-drafts/{d01.draft_id}").json()["status"] == "rejected"


def test_a_decision_on_a_version_you_did_not_see_is_refused(client, d01):
    original = client.get(f"/api/rfqs/{d01.rfq_id}").json()
    edited = client.patch(
        f"/api/rfqs/{d01.rfq_id}",
        json={"version": 1, "subject": original["subject"], "body": original["body"] + "\nThank you."},
    )
    assert edited.json() == {"id": d01.rfq_id, "status": "pending_approval", "version": 2}
    stale = client.post(f"/api/rfqs/{d01.rfq_id}/decision", json={"version": 1, "decision": "approved"})
    assert stale.status_code == 409 and "changed since you opened it" in stale.json()["detail"]
    ok = client.post(f"/api/rfqs/{d01.rfq_id}/decision", json={"version": 2, "decision": "approved"})
    assert ok.status_code == 200
    r = client.get(f"/api/rfqs/{d01.rfq_id}").json()
    assert (r["status"], r["version"], r["updated_by"]) == ("approved", 2, "reviewer-1")
    assert r["body"].endswith("Thank you.")


def test_editing_an_approved_draft_returns_it_to_pending(client, d01):
    client.post(f"/api/bid-drafts/{d01.draft_id}/decision", json={"version": 1, "decision": "approved"})
    before = client.get(f"/api/bid-drafts/{d01.draft_id}").json()
    r = client.patch(
        f"/api/bid-drafts/{d01.draft_id}", json={"version": 1, "reviewer_note": "Recheck freight."}
    )
    assert r.json() == {"id": d01.draft_id, "status": "pending_approval", "version": 2}
    after = client.get(f"/api/bid-drafts/{d01.draft_id}").json()
    assert after["reviewer_note"] == "Recheck freight."
    assert after["content"] == before["content"]  # prices and results are untouched
    same = client.patch(
        f"/api/bid-drafts/{d01.draft_id}", json={"version": 2, "reviewer_note": "Recheck freight."}
    )
    assert same.status_code == 422


def test_the_api_cannot_change_prices_or_results(client, d01):
    # The edit body has no such fields, and extra fields are ignored rather than applied
    r = client.patch(
        f"/api/bid-drafts/{d01.draft_id}",
        json={"version": 1, "reviewer_note": "n", "content": {"price": {"total_usd": "1.00"}}},
    )
    assert r.status_code == 200
    d = client.get(f"/api/bid-drafts/{d01.draft_id}").json()
    assert d["content"]["price"]["total_usd"] == d01.case.expected["total_usd"]


# ---------------------------------------------------------------- agent runs


def test_an_agent_run_started_from_the_web_saves_a_draft(make_client, reviewer, cases):
    c01 = cases["C01"]
    ids = {"tender_id": c01.tender_id, "item_id": c01.item_id}
    turns = [
        scripted_turn([("get_tender_requirements", ids)]),
        scripted_turn([("check_compliance", ids)]),
        scripted_turn([("save_bid_draft", {**ids, "quote_id": c01.expected["quote_id"]})]),
        scripted_turn(text="Saved the draft. A person must approve it."),
    ]
    c = make_client(
        llm=FakeLLM(agent=lambda history, tools: turns.pop(0) if turns else scripted_turn(text="done"))
    )
    c.post("/api/auth/login", json={"username": reviewer, "password": REVIEWER_PASSWORD})

    r = c.post(f"/api/items/{c01.item_id}/runs")
    assert r.status_code == 202
    run_id = r.json()["run_id"]
    deadline = time.monotonic() + 30
    while True:
        run = c.get(f"/api/runs/{run_id}").json()
        if run["status"] not in ("starting", "running") or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    assert run["status"] == "succeeded", run
    assert [s["tool_name"] for s in run["steps"] if s["kind"] == "tool_call"] == [
        "get_tender_requirements",
        "check_compliance",
        "save_bid_draft",
    ]
    assert len(run["bid_drafts"]) == 1 and run["bid_drafts"][0]["status"] == "pending_approval"


def test_only_one_agent_run_at_a_time(client, cases):
    client.app.state.run_task = SimpleNamespace(done=lambda: False)
    try:
        r = client.post(f"/api/items/{cases['C01'].item_id}/runs")
        assert r.status_code == 409
    finally:
        client.app.state.run_task = None
