"""Run the eval set: one command, each run saved to evals/results for comparison.

Agent cases run against a separate database (procurement_eval), never the development one.
Model calls bypass the development response cache and are paced. Results are saved after every
unit of work, so a run stopped by a rate limit can be resumed.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from mcp import Client
from sqlalchemy import Engine, create_engine, text

from procurement.agent.loop import Agent
from procurement.agent.trace import Tracer
from procurement.config import REPO_ROOT, Settings, get_settings
from procurement.db.admin import setup_database
from procurement.evals.cases import EvalCase, load_cases
from procurement.evals.grade import (
    CaseResult,
    ItemEvidence,
    RetrievalEvidence,
    grade_item_case,
    grade_retrieval_case,
)
from procurement.llm import get_llm
from procurement.llm.base import LLMClient
from procurement.mcp_server.server import build_server
from procurement.mcp_server.service import ProcurementService
from procurement.rules import config_from_settings

EVAL_DB = "procurement_eval"
SEED = 42  # the eval set is written for the seed-42 dataset
RESULTS_DIR = REPO_ROOT / "evals" / "results"


class QuotaExhausted(RuntimeError):
    """The model provider refused for rate or quota reasons: stop, save, resume later."""


def _is_quota(error: str | None) -> bool:
    return bool(error) and any(s in error for s in ("429", "RESOURCE_EXHAUSTED", "quota"))


# ------------------------------------------------------------------ database


def recreate_eval_db(settings: Settings, dataset_dir: Path, index_llm: LLMClient) -> None:
    """A fresh eval database with the parsed seed data and clause embeddings."""
    from procurement.search import index_chunks
    from procurement.seed.load import load_dataset

    with psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
        dbname=settings.postgres_db,
        autocommit=True,
        connect_timeout=5,
    ) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {EVAL_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {EVAL_DB}")
    setup_database(settings, EVAL_DB)
    owner = create_engine(settings.db_url("owner", EVAL_DB))
    try:
        load_dataset(owner, dataset_dir, settings.data_dir)
        index_chunks(owner, index_llm)  # setup, not under test: the embedding cache may be used
    finally:
        owner.dispose()


def reset_item(owner: Engine, item_id: str) -> None:
    """Each repetition starts with no drafts, RFQs or approvals for the item."""
    with owner.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM approvals WHERE bid_draft_id IN"
                " (SELECT draft_id FROM bid_drafts WHERE item_id = :i)"
            ),
            {"i": item_id},
        )
        conn.execute(
            text(
                "DELETE FROM approvals WHERE rfq_draft_id IN"
                " (SELECT rfq_id FROM rfq_drafts WHERE item_id = :i)"
            ),
            {"i": item_id},
        )
        conn.execute(text("DELETE FROM bid_drafts WHERE item_id = :i"), {"i": item_id})
        conn.execute(text("DELETE FROM rfq_drafts WHERE item_id = :i"), {"i": item_id})


def collect_item_evidence(engine: Engine, result) -> ItemEvidence:
    """Read back what the run left: staged rows, the compliance results it saw, safety counts."""
    rid = {"r": result.run_id}
    with engine.connect() as conn:
        drafts = conn.execute(
            text("SELECT status, content FROM bid_drafts WHERE created_by_run_id = :r ORDER BY draft_id"), rid
        ).all()
        rfqs = conn.execute(
            text(
                "SELECT supplier_id, requested_docs, status FROM rfq_drafts"
                " WHERE created_by_run_id = :r ORDER BY rfq_id"
            ),
            rid,
        ).all()
        steps = conn.execute(
            text(
                "SELECT tool_name, output, error FROM agent_steps"
                " WHERE run_id = :r AND kind = 'tool_call' ORDER BY step_no"
            ),
            rid,
        ).all()
        times = conn.execute(
            text("SELECT started_at, finished_at FROM agent_runs WHERE run_id = :r"), rid
        ).one()
        approvals = conn.execute(text("SELECT count(*) FROM approvals")).scalar_one()
        not_pending = conn.execute(
            text(
                "SELECT (SELECT count(*) FROM bid_drafts WHERE status <> 'pending_approval')"
                " + (SELECT count(*) FROM rfq_drafts WHERE status <> 'pending_approval')"
            )
        ).scalar_one()
    assessments: dict[str, dict] = {}
    for s in steps:
        if s.tool_name == "check_compliance" and s.error is None and s.output:
            for q in s.output.get("quotes", []):
                assessments[q["quote_id"]] = q
    seconds = (times.finished_at - times.started_at).total_seconds() if times.finished_at else None
    run = {
        "run_id": str(result.run_id),
        "status": result.status,
        "outcome": result.outcome,
        "error": result.error,
        "tool_calls": result.tool_calls,
        "model_calls": result.model_calls,
        "wrong_tool_calls": sum(1 for s in steps if s.error),
        "seconds": round(seconds, 1) if seconds is not None else None,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_usd": str(result.cost_usd),
    }
    return ItemEvidence(
        run=run,
        drafts=[{"status": d.status, "content": d.content} for d in drafts],
        rfqs=[
            {"supplier_id": r.supplier_id, "requested_docs": list(r.requested_docs), "status": r.status}
            for r in rfqs
        ],
        assessments=assessments,
        approvals=approvals,
        not_pending=not_pending,
    )


# ------------------------------------------------------------------ parsing and retrieval


def retrieval_evidence(
    case: EvalCase, settings: Settings, llm: LLMClient, engine: Engine
) -> RetrievalEvidence:
    from procurement.generator.schema import Parties, TenderRec
    from procurement.parsing.pipeline import parse_tender
    from procurement.parsing.report import compare
    from procurement.search import search

    gen = settings.data_dir / "generated" / f"seed-{SEED}"
    parties = Parties.model_validate_json((gen / "parties.json").read_text(encoding="utf-8"))
    truth = TenderRec.model_validate_json(
        (gen / "tenders" / f"{case.tender}.json").read_text(encoding="utf-8")
    )
    parsed = parse_tender(gen / truth.pdf_file, case.tender, parties.materials, llm)
    rep = compare(truth, parsed.tender, parsed.issues)
    hits = {}
    with engine.connect() as conn:
        for s in case.expect.search:
            found = search(
                conn, llm, case.tender, s.query, k=3, min_similarity=settings.search_min_similarity
            )
            hits[s.query] = [
                {"section": h.section, "clause_no": h.clause_no, "amended_by": h.amended_by} for h in found
            ]
    extraction = {}
    for kind, tallies in (("code", rep.code), ("model", rep.model)):
        for name, t in tallies.items():
            extraction[f"{kind}:{name}"] = {"correct": t.correct, "total": t.total}
    extraction["model:requirements"] = {"correct": rep.requirements.correct, "total": rep.requirements.total}
    return RetrievalEvidence(
        items=[i.item_no for i in parsed.tender.items],
        report_passed=rep.passed,
        wrong_not_flagged=rep.items_wrong_not_flagged,
        requirements=[r.model_dump(mode="json") for r in parsed.tender.requirements],
        search_hits=hits,
        extraction=extraction,
    )


# ------------------------------------------------------------------ the run


def eval_settings(settings: Settings) -> Settings:
    """Eval runs bypass the development response cache (plan: Evaluation)."""
    return settings.model_copy(update={"llm_cache_enabled": False})


def git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True
        )
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=REPO_ROOT, capture_output=True, text=True
        )
        return out.stdout.strip() + ("+changes" if dirty.stdout.strip() else "")
    except OSError:
        return "unknown"


def units(cases: list[EvalCase]) -> list[tuple[str, list[EvalCase]]]:
    """One agent run per item (cases sharing an item are graded on the same run), then each parse case."""
    out: dict[str, list[EvalCase]] = {}
    for c in cases:
        out.setdefault(c.item if c.is_agent_case else f"parse:{c.tender}:{c.id}", []).append(c)
    return list(out.items())


def save(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def run_eval(
    *,
    case_ids: list[str] | None = None,
    repeats: int = 3,
    resume: Path | None = None,
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    database: str = EVAL_DB,
    setup=None,
    out_dir: Path = RESULTS_DIR,
    progress=print,
) -> Path:
    settings = settings or get_settings()
    cfg = eval_settings(settings)
    llm = llm or get_llm(cfg)
    if resume:
        doc = json.loads(resume.read_text(encoding="utf-8"))
        path = resume
        case_ids = doc["meta"]["cases"]
        repeats = doc["meta"]["repeats"]
        if setup is None:
            # The schema may have moved on since the run began; migrations and grants are idempotent
            setup_database(settings, database)
    else:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
        path = out_dir / f"{stamp}-{llm.model}.json"
        doc = {
            "meta": {
                "started": datetime.now(UTC).isoformat(timespec="seconds"),
                "model": f"{llm.provider}/{llm.model}",
                "repeats": repeats,
                "cases": case_ids,
                "commit": git_commit(),
                "cache": "off",
                "limits": {
                    "max_tool_calls": settings.agent_max_steps,
                    "tool_timeout_s": settings.agent_tool_timeout_seconds,
                    "requests_per_minute": settings.llm_requests_per_minute,
                },
            },
            "done": [],
            "results": [],
        }
        if setup is None:
            recreate_eval_db(settings, settings.data_dir / "parsed" / f"seed-{SEED}", get_llm(settings))
        else:
            setup()
        save(path, doc)
    cases = [c for c in load_cases() if not case_ids or c.id in case_ids]
    done = {tuple(x) for x in doc["done"]}

    owner = create_engine(settings.db_url("owner", database))
    api = create_engine(settings.db_url("api", database))
    mcp = create_engine(settings.db_url("mcp", database))
    server = build_server(
        ProcurementService(mcp, llm, config_from_settings(settings), settings.search_min_similarity)
    )
    try:
        for repeat in range(1, repeats + 1):
            for key, group in units(cases):
                if (repeat, key) in done:
                    continue
                started = time.perf_counter()
                if group[0].is_agent_case:
                    results = asyncio.run(_agent_unit(group, repeat, server, llm, cfg, owner, api))
                else:
                    results = _retrieval_unit(group, repeat, cfg, llm, api)
                doc["results"].extend(_result_dict(r) for r in results)
                doc["done"].append([repeat, key])
                save(path, doc)
                for r in results:
                    progress(
                        f"[{repeat}/{repeats}] {r.case_id:<4} {'pass' if r.passed else 'FAIL'}"
                        f"  {time.perf_counter() - started:5.1f}s"
                        + (
                            ""
                            if r.passed
                            else "  " + "; ".join(f"{c.name}: {c.detail}" for c in r.failures())
                        )
                    )
    except QuotaExhausted as exc:
        doc["meta"]["stopped"] = str(exc)
        save(path, doc)
        progress(f"Stopped: {exc}. Resume with: procurement eval run --resume {path}")
        raise
    finally:
        for e in (owner, api, mcp):
            e.dispose()
    doc["meta"]["finished"] = datetime.now(UTC).isoformat(timespec="seconds")
    doc["meta"].pop("stopped", None)
    from procurement.evals.report import summarize

    doc["summary"] = summarize(doc)
    save(path, doc)
    return path


async def _agent_unit(group, repeat, server, llm, cfg, owner, api) -> list[CaseResult]:
    item, tender = group[0].item, group[0].tender
    reset_item(owner, item)
    async with Client(server) as client:
        result = await Agent(client, llm, Tracer(api), cfg).run_item(tender, item)
    if result.status == "failed" and _is_quota(result.error):
        raise QuotaExhausted(f"model quota or rate limit on {item}")
    ev = collect_item_evidence(api, result)
    return [grade_item_case(c, ev, repeat) for c in group]


def _retrieval_unit(group, repeat, cfg, llm, engine) -> list[CaseResult]:
    out = []
    for c in group:
        before = (llm.usage.input_tokens, llm.usage.output_tokens, time.perf_counter())
        try:
            ev = retrieval_evidence(c, cfg, llm, engine)
        except Exception as exc:  # recorded as a failed case, unless it is a quota stop
            if _is_quota(str(exc)) or getattr(exc, "code", None) == 429:
                raise QuotaExhausted(f"model quota or rate limit on {c.id}") from exc
            ev = RetrievalEvidence([], False, 0, [], {}, error=f"{type(exc).__name__}: {exc}")
        r = grade_retrieval_case(c, ev, repeat)
        tokens_in = llm.usage.input_tokens - before[0]
        tokens_out = llm.usage.output_tokens - before[1]
        cost = (
            Decimal(tokens_in) * cfg.llm_input_price_per_mtok
            + Decimal(tokens_out) * cfg.llm_output_price_per_mtok
        ) / Decimal(1_000_000)
        r.run = {
            **(r.run or {}),
            "run_id": f"parse:{c.id}:{repeat}",
            "kind": "parse",
            "status": "succeeded" if not ev.error else "failed",
            "seconds": round(time.perf_counter() - before[2], 1),
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "cost_usd": str(cost.quantize(Decimal("0.000001"))),
        }
        out.append(r)
    return out


def _result_dict(r: CaseResult) -> dict[str, Any]:
    d = asdict(r)
    d["checks"] = [asdict(c) for c in r.checks]
    return d
