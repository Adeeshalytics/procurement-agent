"""FastAPI: the only component that records approvals (plan: "Architecture").

It runs as the `pa_api` database role. That role can read everything, record approvals,
change a draft's status, and edit only the fields a person may edit (decision 80). Draft
prices, compliance results and citations cannot be changed through it.

Every route but sign-in and health needs a signed-in user. State-changing requests from
another origin are refused, on top of the SameSite=Strict session cookie.

Public demo (Stage 9): the sign-in page can open a read-only visitor session. Visitors read
everything, including recorded runs, but cannot decide or edit (here and in the database,
decision 89). Live runs are limited per visitor, per day and by a monthly spending cap
(decision 91).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints
from sqlalchemy import Engine, create_engine, func, insert, or_, select, text, update
from sqlalchemy.exc import DBAPIError

from procurement.api import auth
from procurement.api.auth import Reviewer, User
from procurement.config import Settings, get_settings
from procurement.db import models as m

log = logging.getLogger(__name__)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


# ---------------------------------------------------------------- request bodies


class LoginBody(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=40)]
    password: Annotated[str, StringConstraints(max_length=200)]


class Decision(BaseModel):
    version: int
    decision: Literal["approved", "rejected"]
    comment: Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=2000)] = None


class BidDraftEdit(BaseModel):
    version: int
    reviewer_note: Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=2000)] = None


class RfqEdit(BaseModel):
    version: int
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    body: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]


# ---------------------------------------------------------------- helpers


def plain(value: Any) -> Any:
    """JSON-safe values. Money stays exact: Decimal becomes a string, never a float."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    return value


def rows(result) -> list[dict]:
    return [plain(dict(r._mapping)) for r in result]


def one(result) -> dict | None:
    r = result.one_or_none()
    return plain(dict(r._mapping)) if r is not None else None


# Draft kinds: URL segment -> (table, id column, approvals column)
KINDS = {
    "bid-drafts": (m.BidDraft, m.BidDraft.draft_id, "bid_draft_id"),
    "rfqs": (m.RfqDraft, m.RfqDraft.rfq_id, "rfq_draft_id"),
}


# ---------------------------------------------------------------- app


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    llm=None,
    mcp_server=None,
) -> FastAPI:
    """`llm` and `mcp_server` replace the real model and MCP server in tests."""
    settings = settings or get_settings()
    owns_engine = engine is None
    engine = engine or create_engine(settings.db_url("api"), pool_pre_ping=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        task = app.state.run_task
        if task is not None and not task.done():
            task.cancel()
        if owns_engine:
            engine.dispose()

    app = FastAPI(title="Procurement agent API", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.engine = engine
    app.state.settings = settings
    app.state.limiter = auth.LoginLimiter(settings.login_max_failures, settings.login_lockout_minutes * 60)
    app.state.visit_limiter = auth.LoginLimiter(settings.visitor_sessions_per_hour, 3600)
    app.state.run_task = None
    app.state.llm = llm
    app.state.mcp_server = mcp_server

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in SAFE_METHODS and origin and origin not in settings.web_origins:
            return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
        return await call_next(request)

    # ------------------------------------------------------------ sign-in

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    def client_ip(request: Request) -> str:
        """The visitor's address: the socket peer, or the entry that trusted proxies appended."""
        peer = request.client.host if request.client else "unknown"
        hops = settings.trusted_proxy_hops
        if hops <= 0:
            return peer
        chain = [a.strip() for a in request.headers.get("x-forwarded-for", "").split(",") if a.strip()]
        return chain[-hops] if len(chain) >= hops else peer

    def set_session_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            auth.COOKIE,
            token,
            max_age=settings.session_hours * 3600,
            httponly=True,
            samesite="strict",
            secure=settings.cookie_secure,
            path="/",
        )

    @app.post("/api/auth/visit")
    def visit(request: Request, response: Response) -> dict:
        """A read-only session for the public demo; no account needed."""
        if not settings.demo_visitors:
            raise HTTPException(404, "Visitor sessions are off.")
        key = f"visit:{client_ip(request)}"
        limiter: auth.LoginLimiter = app.state.visit_limiter
        if limiter.blocked(key):
            raise HTTPException(429, "Too many visitor sessions from this address. Try again later.")
        limiter.failed(key)  # counts every visitor session opened from this address
        token, _expires = auth.open_session(engine, auth.VISITOR, settings.session_hours)
        set_session_cookie(response, token)
        return {"username": auth.VISITOR, "display_name": "Visitor", "role": "visitor"}

    @app.post("/api/auth/login")
    def login(body: LoginBody, response: Response) -> dict:
        limiter: auth.LoginLimiter = app.state.limiter
        if limiter.blocked(body.username):
            raise HTTPException(429, "Too many failed sign-ins. Try again later.")
        user = auth.authenticate(engine, body.username, body.password)
        if user is None:
            limiter.failed(body.username)
            raise HTTPException(401, "Wrong username or password.")
        limiter.succeeded(body.username)
        token, _expires = auth.open_session(engine, user.username, settings.session_hours)
        set_session_cookie(response, token)
        return {"username": user.username, "display_name": user.display_name, "role": user.role}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict:
        auth.close_session(engine, request.cookies.get(auth.COOKIE))
        response.delete_cookie(
            auth.COOKIE, path="/", httponly=True, samesite="strict", secure=settings.cookie_secure
        )
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(user: User) -> dict:
        return {"username": user.username, "display_name": user.display_name, "role": user.role}

    # ------------------------------------------------------------ reading

    @app.get("/api/tenders")
    def tenders(user: User) -> list[dict]:
        with engine.connect() as conn:
            return rows(
                conn.execute(
                    text(
                        """
                        SELECT t.tender_id, t.reference, t.buyer_name, t.closing_date, t.status,
                          (SELECT count(*) FROM tender_items i WHERE i.tender_id = t.tender_id) AS items,
                          (SELECT count(DISTINCT q.item_id) FROM quotes q
                             WHERE q.tender_id = t.tender_id) AS quoted_items,
                          (SELECT count(*) FROM bid_drafts d WHERE d.tender_id = t.tender_id
                             AND d.status = 'pending_approval') AS pending_drafts,
                          (SELECT count(*) FROM rfq_drafts r WHERE r.tender_id = t.tender_id
                             AND r.status = 'pending_approval') AS pending_rfqs
                        FROM tenders t ORDER BY t.tender_id
                        """
                    )
                )
            )

    @app.get("/api/tenders/{tender_id}")
    def tender(tender_id: str, user: User) -> dict:
        with engine.connect() as conn:
            t = one(
                conn.execute(
                    select(
                        m.Tender.tender_id,
                        m.Tender.reference,
                        m.Tender.buyer_name,
                        m.Tender.closing_date,
                        m.Tender.status,
                    ).where(m.Tender.tender_id == tender_id)
                )
            )
            if t is None:
                raise HTTPException(404, f"No tender {tender_id}.")
            t["items"] = rows(
                conn.execute(
                    text(
                        """
                        SELECT i.item_id, i.item_no, i.material_name, i.pharmacopoeia_grade,
                          i.quantity_kg, i.transport_mode, i.validation_status,
                          (SELECT count(*) FROM quotes q WHERE q.item_id = i.item_id) AS quotes,
                          (SELECT d.status FROM bid_drafts d WHERE d.item_id = i.item_id
                             ORDER BY d.draft_id DESC LIMIT 1) AS draft_status,
                          (SELECT count(*) FROM rfq_drafts r WHERE r.item_id = i.item_id
                             AND r.status = 'pending_approval') AS pending_rfqs
                        FROM tender_items i WHERE i.tender_id = :t ORDER BY i.item_no
                        """
                    ),
                    {"t": tender_id},
                )
            )
        return t

    @app.get("/api/items/{item_id}")
    def item(item_id: str, user: User) -> dict:
        from procurement.mcp_server.drafts import party_names
        from procurement.rules import assess_item, config_from_settings
        from procurement.rules.loaders import db_inputs

        with engine.connect() as conn:
            it = one(
                conn.execute(
                    select(
                        m.TenderItem.item_id,
                        m.TenderItem.tender_id,
                        m.TenderItem.item_no,
                        m.TenderItem.material_name,
                        m.TenderItem.pharmacopoeia_grade,
                        m.TenderItem.quantity_kg,
                        m.TenderItem.pack_size,
                        m.TenderItem.transport_mode,
                        m.TenderItem.min_shelf_life_years,
                        m.TenderItem.validation_status,
                    ).where(m.TenderItem.item_id == item_id)
                )
            )
            if it is None:
                raise HTTPException(404, f"No item {item_id}.")
            quotes = rows(
                conn.execute(
                    select(
                        m.Quote.quote_id,
                        m.Quote.supplier_id,
                        m.Quote.manufacturer_id,
                        m.Quote.unit_price_usd,
                        m.Quote.price_basis,
                        m.Quote.transport_mode,
                        m.Quote.valid_until,
                    )
                    .where(m.Quote.item_id == item_id)
                    .order_by(m.Quote.quote_id)
                )
            )
            assessment = None
            if quotes:
                assessment = assess_item(db_inputs(conn, item_id), config_from_settings(settings)).model_dump(
                    mode="json"
                )
            names = party_names(conn)
            drafts = rows(
                conn.execute(
                    select(
                        m.BidDraft.draft_id,
                        m.BidDraft.version,
                        m.BidDraft.status,
                        m.BidDraft.content["quote_id"].astext.label("quote_id"),
                        m.BidDraft.created_at,
                        m.BidDraft.updated_at,
                    )
                    .where(m.BidDraft.item_id == item_id)
                    .order_by(m.BidDraft.draft_id.desc())
                )
            )
            rfqs = rows(
                conn.execute(
                    select(
                        m.RfqDraft.rfq_id,
                        m.RfqDraft.supplier_id,
                        m.RfqDraft.requested_docs,
                        m.RfqDraft.version,
                        m.RfqDraft.status,
                        m.RfqDraft.created_at,
                    )
                    .where(m.RfqDraft.item_id == item_id)
                    .order_by(m.RfqDraft.rfq_id.desc())
                )
            )
            runs = rows(
                conn.execute(
                    select(
                        m.AgentRun.run_id,
                        m.AgentRun.status,
                        m.AgentRun.model,
                        m.AgentRun.started_at,
                        m.AgentRun.finished_at,
                        m.AgentRun.error,
                    )
                    .where(m.AgentRun.item_id == item_id)
                    .order_by(m.AgentRun.started_at.desc())
                    .limit(10)
                )
            )
        for q in quotes:
            q["supplier_name"] = names.get(q["supplier_id"], {}).get("name")
            q["manufacturer_name"] = names.get(q["manufacturer_id"], {}).get("name")
        for r in rfqs:
            r["supplier_name"] = names.get(r["supplier_id"], {}).get("name")
        return {
            "item": it,
            "quotes": quotes,
            "assessment": assessment,
            "bid_drafts": drafts,
            "rfqs": rfqs,
            "runs": runs,
            "run_in_progress": _run_active(app),
        }

    @app.get("/api/queue")
    def queue(user: User) -> dict:
        """Everything waiting for a person's decision."""
        with engine.connect() as conn:
            drafts = rows(
                conn.execute(
                    text(
                        """
                        SELECT d.draft_id, d.tender_id, d.item_id, d.version, d.created_at,
                          i.item_no, i.material_name, d.content->>'quote_id' AS quote_id,
                          d.content->'price'->>'total_usd' AS total_usd,
                          d.content->'supplier'->>'name' AS supplier_name
                        FROM bid_drafts d JOIN tender_items i ON i.item_id = d.item_id
                        WHERE d.status = 'pending_approval' ORDER BY d.created_at
                        """
                    )
                )
            )
            rfqs = rows(
                conn.execute(
                    text(
                        """
                        SELECT r.rfq_id, r.tender_id, r.item_id, r.version, r.created_at,
                          i.item_no, i.material_name, r.supplier_id, s.name AS supplier_name,
                          r.requested_docs
                        FROM rfq_drafts r JOIN tender_items i ON i.item_id = r.item_id
                          JOIN suppliers s ON s.supplier_id = r.supplier_id
                        WHERE r.status = 'pending_approval' ORDER BY r.created_at
                        """
                    )
                )
            )
        return {"bid_drafts": drafts, "rfqs": rfqs}

    def _approvals(conn, column: str, draft_id: int) -> list[dict]:
        return rows(
            conn.execute(
                select(
                    m.Approval.approval_id,
                    m.Approval.draft_version,
                    m.Approval.decision,
                    m.Approval.decided_by,
                    m.User.display_name.label("decided_by_name"),
                    m.Approval.decided_at,
                    m.Approval.comment,
                )
                .join(m.User, m.User.username == m.Approval.decided_by)
                .where(getattr(m.Approval, column) == draft_id)
                .order_by(m.Approval.approval_id)
            )
        )

    @app.get("/api/bid-drafts/{draft_id}")
    def bid_draft(draft_id: int, user: User) -> dict:
        with engine.connect() as conn:
            d = one(conn.execute(select(m.BidDraft.__table__).where(m.BidDraft.draft_id == draft_id)))
            if d is None:
                raise HTTPException(404, f"No bid draft {draft_id}.")
            d["approvals"] = _approvals(conn, "bid_draft_id", draft_id)
        return d

    @app.get("/api/rfqs/{rfq_id}")
    def rfq(rfq_id: int, user: User) -> dict:
        with engine.connect() as conn:
            r = one(
                conn.execute(
                    select(m.RfqDraft.__table__, m.Supplier.name.label("supplier_name"), m.Supplier.email)
                    .join(m.Supplier, m.Supplier.supplier_id == m.RfqDraft.supplier_id)
                    .where(m.RfqDraft.rfq_id == rfq_id)
                )
            )
            if r is None:
                raise HTTPException(404, f"No RFQ {rfq_id}.")
            r["approvals"] = _approvals(conn, "rfq_draft_id", rfq_id)
        return r

    # ------------------------------------------------------------ deciding and editing

    def _locked(conn, kind: str, draft_id: int, version: int):
        table, id_col, _ = KINDS[kind]
        row = conn.execute(
            select(table.version, table.status).where(id_col == draft_id).with_for_update()
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "No such draft.")
        if row.version != version:
            raise HTTPException(
                409,
                f"This draft changed since you opened it (now version {row.version}). "
                "Reload it and check again.",
            )
        return row

    def _decide(kind: str, draft_id: int, body: Decision, user: auth.CurrentUser) -> dict:
        table, id_col, column = KINDS[kind]
        if body.decision == "rejected" and not body.comment:
            raise HTTPException(422, "Say why it is rejected.")
        try:
            with engine.begin() as conn:
                row = _locked(conn, kind, draft_id, body.version)
                if row.status != "pending_approval":
                    raise HTTPException(409, f"This draft is already {row.status.replace('_', ' ')}.")
                conn.execute(
                    insert(m.Approval).values(
                        **{column: draft_id},
                        draft_version=body.version,
                        decision=body.decision,
                        decided_by=user.username,
                        comment=body.comment or None,
                    )
                )
                conn.execute(update(table).where(id_col == draft_id).values(status=body.decision))
        except DBAPIError as exc:  # the database guards are the last line; report, never hide
            log.warning("decision refused by the database: %s", type(exc.orig).__name__)
            raise HTTPException(409, "The database refused this decision.") from None
        return {"id": draft_id, "status": body.decision, "version": body.version}

    def _edit(kind: str, draft_id: int, version: int, values: dict, user: auth.CurrentUser) -> dict:
        table, id_col, _ = KINDS[kind]
        try:
            with engine.begin() as conn:
                _locked(conn, kind, draft_id, version)
                current = conn.execute(
                    select(*(getattr(table, k) for k in values)).where(id_col == draft_id)
                ).one()
                if all(getattr(current, k) == v for k, v in values.items()):
                    raise HTTPException(422, "Nothing changed.")
                new = conn.execute(
                    update(table)
                    .where(id_col == draft_id)
                    .values(**values, updated_by=user.username)
                    .returning(table.version, table.status)
                ).one()
        except DBAPIError as exc:
            log.warning("edit refused by the database: %s", type(exc.orig).__name__)
            raise HTTPException(409, "The database refused this edit.") from None
        return {"id": draft_id, "status": new.status, "version": new.version}

    @app.post("/api/bid-drafts/{draft_id}/decision")
    def decide_bid_draft(draft_id: int, body: Decision, user: Reviewer) -> dict:
        return _decide("bid-drafts", draft_id, body, user)

    @app.post("/api/rfqs/{rfq_id}/decision")
    def decide_rfq(rfq_id: int, body: Decision, user: Reviewer) -> dict:
        return _decide("rfqs", rfq_id, body, user)

    @app.patch("/api/bid-drafts/{draft_id}")
    def edit_bid_draft(draft_id: int, body: BidDraftEdit, user: Reviewer) -> dict:
        return _edit(
            "bid-drafts", draft_id, body.version, {"reviewer_note": body.reviewer_note or None}, user
        )

    @app.patch("/api/rfqs/{rfq_id}")
    def edit_rfq(rfq_id: int, body: RfqEdit, user: Reviewer) -> dict:
        return _edit("rfqs", rfq_id, body.version, {"subject": body.subject, "body": body.body}, user)

    # ------------------------------------------------------------ agent runs

    def allowance(user: auth.CurrentUser, ip: str) -> dict:
        """What live runs are left: per visitor, for the site today, and under the monthly cap."""
        with engine.connect() as conn:
            day = conn.execute(
                select(func.count())
                .select_from(m.LiveRun)
                .where(m.LiveRun.requested_at > func.now() - timedelta(hours=24))
            ).scalar_one()
            mine = conn.execute(
                select(func.count())
                .select_from(m.LiveRun)
                .where(
                    m.LiveRun.requested_at > func.now() - timedelta(hours=24),
                    or_(m.LiveRun.session_hash == user.session_hash, m.LiveRun.client_ip == ip),
                )
            ).scalar_one()
            spent = conn.execute(
                select(func.coalesce(func.sum(m.AgentRun.cost_usd), 0)).where(
                    m.AgentRun.recorded.is_(False),
                    m.AgentRun.started_at >= func.date_trunc("month", func.now()),
                )
            ).scalar_one()
        key_set = app.state.llm is not None or bool(settings.gemini_api_key.get_secret_value())
        cap = settings.live_run_monthly_cap_usd
        out = {
            "enabled": key_set,
            "left_today": max(settings.live_runs_per_day - day, 0),
            "left_for_you": None
            if not user.is_visitor
            else max(settings.live_runs_per_visitor_per_day - mine, 0),
            "spent_this_month_usd": Decimal(spent),
            "monthly_cap_usd": cap,
            "reason": None,
        }
        if not key_set:
            out["reason"] = (
                "No model key is configured, so live runs are off. The recorded runs still show every step."
            )
        elif Decimal(spent) >= cap:
            out["reason"] = (
                f"This month's live runs have reached the {cap} USD spending cap. "
                "The recorded runs still show every step."
            )
        elif out["left_today"] == 0:
            out["reason"] = "The site's live runs for the last 24 hours are used up. Try the recorded runs."
        elif out["left_for_you"] == 0:
            out["reason"] = (
                f"Visitors may start {settings.live_runs_per_visitor_per_day} live runs a day, "
                "and yours are used up. Try the recorded runs."
            )
        return out

    @app.get("/api/live-runs/allowance")
    def live_run_allowance(request: Request, user: User) -> dict:
        return plain(allowance(user, client_ip(request)))

    @app.post("/api/items/{item_id}/runs", status_code=202)
    async def start_run(item_id: str, request: Request, user: User) -> dict:
        if _run_active(app):
            raise HTTPException(409, "Another agent run is in progress. Wait for it to finish.")
        ip = client_ip(request)
        left = allowance(user, ip)
        if left["reason"]:
            raise HTTPException(503 if not left["enabled"] else 429, left["reason"])
        with engine.connect() as conn:
            tender_id = conn.execute(
                select(m.TenderItem.tender_id).where(m.TenderItem.item_id == item_id)
            ).scalar_one_or_none()
        if tender_id is None:
            raise HTTPException(404, f"No item {item_id}.")
        run_id = uuid.uuid4()
        # Counted before the run starts, so a run that fails still counts (no await since the check)
        with engine.begin() as conn:
            conn.execute(
                insert(m.LiveRun).values(
                    run_id=run_id,
                    item_id=item_id,
                    requested_by=user.username,
                    session_hash=user.session_hash,
                    client_ip=ip,
                )
            )
        log.info("agent run %s for %s started by %s", run_id, item_id, user.username)
        app.state.run_task = asyncio.create_task(_run_agent(app, tender_id, item_id, run_id))
        return {"run_id": str(run_id)}

    @app.get("/api/runs")
    def list_runs(user: User) -> list[dict]:
        """Every agent run, newest first; recorded runs are marked."""
        with engine.connect() as conn:
            return rows(
                conn.execute(
                    select(
                        m.AgentRun.run_id,
                        m.AgentRun.tender_id,
                        m.AgentRun.item_id,
                        m.AgentRun.model,
                        m.AgentRun.status,
                        m.AgentRun.started_at,
                        m.AgentRun.finished_at,
                        m.AgentRun.cost_usd,
                        m.AgentRun.recorded,
                        m.TenderItem.material_name,
                    )
                    .join(m.TenderItem, m.TenderItem.item_id == m.AgentRun.item_id, isouter=True)
                    .order_by(m.AgentRun.recorded.desc(), m.AgentRun.started_at.desc())
                    .limit(200)
                )
            )

    @app.get("/api/runs/{run_id}")
    def run(run_id: uuid.UUID, user: User) -> dict:
        with engine.connect() as conn:
            r = one(conn.execute(select(m.AgentRun.__table__).where(m.AgentRun.run_id == run_id)))
            steps = rows(
                conn.execute(
                    select(m.AgentStep.__table__)
                    .where(m.AgentStep.run_id == run_id)
                    .order_by(m.AgentStep.step_no)
                )
            )
            if r is None:
                # The run row appears once the agent has connected; until then it is starting
                return {"run_id": str(run_id), "status": "starting", "steps": []}
            staged = rows(
                conn.execute(
                    select(m.BidDraft.draft_id, m.BidDraft.status).where(
                        m.BidDraft.created_by_run_id == run_id
                    )
                )
            )
            staged_rfqs = rows(
                conn.execute(
                    select(m.RfqDraft.rfq_id, m.RfqDraft.supplier_id, m.RfqDraft.status).where(
                        m.RfqDraft.created_by_run_id == run_id
                    )
                )
            )
        r["steps"] = steps
        r["bid_drafts"] = staged
        r["rfqs"] = staged_rfqs
        return r

    return app


def _run_active(app: FastAPI) -> bool:
    task = app.state.run_task
    return task is not None and not task.done()


async def _run_agent(app: FastAPI, tender_id: str, item_id: str, run_id: uuid.UUID) -> None:
    """One agent run, in the background. Data is reached only through the MCP tools."""
    from mcp import Client

    from procurement.agent.loop import Agent
    from procurement.agent.trace import Tracer
    from procurement.llm import get_llm

    settings: Settings = app.state.settings
    tracer = Tracer(app.state.engine)
    model = f"{settings.llm_provider}/{settings.llm_model}"
    try:
        llm = app.state.llm or get_llm(settings)
        model = f"{llm.provider}/{llm.model}"
        target = app.state.mcp_server
        if target is None and settings.mcp_url:
            target = settings.mcp_url
        if target is None:
            from procurement.mcp_server.server import build_server, service_from_settings

            target = build_server(service_from_settings(settings))
        async with Client(target, read_timeout_seconds=settings.agent_tool_timeout_seconds) as client:
            await Agent(client, llm, tracer, settings).run_item(tender_id, item_id, run_id=run_id)
    except asyncio.CancelledError:
        tracer.fail_unstarted(run_id, tender_id, item_id, model, "cancelled when the API stopped")
        raise
    except Exception as exc:  # recorded on the run, never hidden
        log.warning("agent run %s failed before it began: %s", run_id, type(exc).__name__)
        tracer.fail_unstarted(run_id, tender_id, item_id, model, f"{type(exc).__name__}: {exc}")
