"""Entry points: run the agent on one item or a tender's quoted items, and print a trace."""

from __future__ import annotations

import asyncio
import uuid

from mcp import Client
from sqlalchemy import Engine, create_engine, select

from procurement.agent.loop import Agent, RunResult
from procurement.agent.trace import Tracer
from procurement.config import Settings, get_settings
from procurement.db import models as m
from procurement.llm import get_llm
from procurement.llm.base import LLMClient


def api_engine(settings: Settings, database: str | None = None) -> Engine:
    return create_engine(settings.db_url("api", database), pool_pre_ping=True)


def quoted_items(engine: Engine, tender_id: str) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(m.Quote.item_id)
                .where(m.Quote.tender_id == tender_id)
                .distinct()
                .order_by(m.Quote.item_id)
            ).scalars()
        )


async def run_items(
    tender_id: str,
    item_ids: list[str],
    *,
    server=None,
    url: str | None = None,
    llm: LLMClient | None = None,
    settings: Settings | None = None,
    trace_engine: Engine | None = None,
    allow_quote_rfq: bool = False,
    on_result=None,
) -> list[RunResult]:
    """Run items one at a time. `server` is an in-process MCPServer; `url` a Streamable HTTP one."""
    settings = settings or get_settings()
    if server is None and url is None:
        from procurement.mcp_server.server import build_server, service_from_settings

        server = build_server(service_from_settings(settings))
    llm = llm or get_llm(settings)
    tracer = Tracer(trace_engine or api_engine(settings))
    results = []
    async with Client(url or server, read_timeout_seconds=settings.agent_tool_timeout_seconds) as client:
        agent = Agent(client, llm, tracer, settings)
        for item_id in item_ids:
            r = await agent.run_item(tender_id, item_id, allow_quote_rfq=allow_quote_rfq)
            results.append(r)
            if on_result:
                on_result(r)
    return results


def print_result(r: RunResult) -> None:
    print(f"\n{r.item_id}  run {r.run_id}")
    print(f"  status {r.status}, outcome {r.outcome}; {r.model_calls} model calls, {r.tool_calls} tool calls")
    print(
        f"  tokens {r.input_tokens} in / {r.output_tokens} out;"
        f" estimated cost {r.cost_usd} USD (free tier: 0)"
    )
    for d in r.staged.get("bid_drafts", []):
        print(f"  bid draft {d['draft_id']} (quote {d['quote_id']}) pending approval")
    for q in r.staged.get("rfqs", []):
        print(
            f"  RFQ {q['rfq_id']} to {q['supplier_id']} for {', '.join(q['requested_docs'])} pending approval"
        )
    if r.error:
        print(f"  error: {r.error}")
    if r.summary:
        print(f"  agent: {r.summary.strip()}")


def cmd_run(args) -> int:
    settings = get_settings()
    items = [args.item] if args.item else quoted_items(api_engine(settings), args.tender)
    if not items:
        print(f"No quoted items in {args.tender}.")
        return 1
    results = asyncio.run(
        run_items(
            args.tender,
            items,
            url=args.url,
            settings=settings,
            allow_quote_rfq=bool(args.item and args.allow_quote_rfq),
            on_result=print_result,
        )
    )
    return 0 if all(r.status == "succeeded" for r in results) else 1


def cmd_trace(args) -> int:
    run, steps = Tracer(api_engine(get_settings())).load(uuid.UUID(args.run_id))
    if run is None:
        print(f"No run {args.run_id}.")
        return 1
    print(f"run {run.run_id}  {run.tender_id}/{run.item_id}  {run.model}  {run.status}")
    print(f"  {run.started_at:%Y-%m-%d %H:%M:%S} to {run.finished_at:%H:%M:%S}" if run.finished_at else "")
    print(f"  tokens {run.input_tokens} in / {run.output_tokens} out; estimated cost {run.cost_usd} USD")
    if run.error:
        print(f"  error: {run.error}")
    for s in steps:
        if s.kind == "model_call":
            out = s.output or {}
            calls = ", ".join(c["name"] for c in out.get("calls", []))
            text = (out.get("text") or "").strip().replace("\n", " ")
            what = f"calls {calls}" if calls else f"answers: {text[:300]}"
            cached = " (cached)" if out.get("cached") else ""
            print(f"{s.step_no:>3}  model  {s.latency_ms or 0:>6} ms{cached}  {what}")
            if s.error:
                print(f"       error: {s.error}")
        else:
            args_text = ", ".join(f"{k}={v}" for k, v in (s.input or {}).items() if k != "run_id")
            result = f"ERROR {s.error}" if s.error else "ok"
            print(
                f"{s.step_no:>3}  tool   {s.latency_ms or 0:>6} ms"
                f"  {s.tool_name}({args_text}) -> {result[:300]}"
            )
    return 0
