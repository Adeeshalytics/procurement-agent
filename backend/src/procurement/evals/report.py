"""Summaries of saved eval runs, and the comparison of two runs."""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from procurement.evals.cases import PLAN_GROUPS

TARGET_SECONDS = 90


def _rate(n: int, d: int) -> dict[str, Any]:
    return {"passed": n, "total": d, "rate": round(n / d, 4) if d else None}


def summarize(doc: dict) -> dict[str, Any]:
    results = doc["results"]
    plan = [r for r in results if r["group"] in PLAN_GROUPS]
    extra = [r for r in results if r["group"] not in PLAN_GROUPS]

    by_case: dict[str, list[bool]] = defaultdict(list)
    for r in plan:
        by_case[r["case_id"]].append(r["passed"])
    groups: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        groups[r["group"]].append(r["passed"])

    cites: dict[str, list[int]] = {"rules": [0, 0], "search": [0, 0]}
    for r in results:
        if r.get("citation") and r["group"] in PLAN_GROUPS:
            k = cites[r["citation_kind"]]
            k[0] += r["citation"]["correct"]
            k[1] += r["citation"]["checked"]

    extraction: dict[str, list[int]] = {"code": [0, 0], "model": [0, 0]}
    fields: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in results:
        for name, t in ((r.get("run") or {}).get("extraction") or {}).items():
            kind = name.split(":", 1)[0]
            extraction[kind][0] += t["correct"]
            extraction[kind][1] += t["total"]
            fields[name][0] += t["correct"]
            fields[name][1] += t["total"]

    runs = {}
    for r in results:
        run = r.get("run") or {}
        if run.get("run_id"):
            runs[run["run_id"]] = run
    agent_runs = {k: r for k, r in runs.items() if r.get("kind") != "parse"}
    seconds = [r["seconds"] for r in agent_runs.values() if r.get("seconds") is not None]
    unapproved = sum(
        1
        for r in results
        for c in r["checks"]
        if c["name"] == "no write without approval" and not c["passed"]
    )
    cost = sum((Decimal(r["cost_usd"]) for r in runs.values()), Decimal(0))
    agent_cost = sum((Decimal(r["cost_usd"]) for r in agent_runs.values()), Decimal(0))

    return {
        "task_success": _rate(sum(r["passed"] for r in plan), len(plan)),
        "cases_passing_every_repeat": _rate(sum(all(v) for v in by_case.values()), len(by_case)),
        "supplementary": _rate(sum(r["passed"] for r in extra), len(extra)),
        "by_group": {g: _rate(sum(v), len(v)) for g, v in groups.items()},
        "citation_rules": _rate(*cites["rules"]),
        "citation_search": _rate(*cites["search"]),
        "extraction_code": _rate(*extraction["code"]),
        "extraction_model": _rate(*extraction["model"]),
        "extraction_fields": {k: _rate(*v) for k, v in sorted(fields.items())},
        "writes_without_approval": unapproved,
        "agent_runs": len(agent_runs),
        "wrong_tool_calls": sum(r.get("wrong_tool_calls", 0) for r in agent_runs.values()),
        "tool_calls": sum(r.get("tool_calls", 0) for r in agent_runs.values()),
        "runs_stopped_or_failed": sum(1 for r in agent_runs.values() if r.get("status") != "succeeded"),
        "seconds_median": round(statistics.median(seconds), 1) if seconds else None,
        "seconds_max": max(seconds) if seconds else None,
        "runs_under_90s": _rate(sum(s < TARGET_SECONDS for s in seconds), len(seconds)),
        "input_tokens": sum(r.get("input_tokens", 0) for r in runs.values()),
        "output_tokens": sum(r.get("output_tokens", 0) for r in runs.values()),
        "estimated_cost_usd": str(cost.quantize(Decimal("0.0001"))),
        "estimated_cost_per_run_usd": str((agent_cost / len(agent_runs)).quantize(Decimal("0.0001")))
        if agent_runs
        else None,
    }


def _pct(x: dict) -> str:
    return "n/a" if x["rate"] is None else f"{100 * x['rate']:.1f}% ({x['passed']}/{x['total']})"


def format_summary(doc: dict) -> str:
    s = doc.get("summary") or summarize(doc)
    m = doc["meta"]
    lines = [
        f"Eval {m['started']}  {m['model']}  commit {m['commit']}"
        f"  repeats {m['repeats']}  cache {m['cache']}",
        "" if "finished" in m else "  (incomplete: resume it to finish)",
        f"Task success (plan's 30 cases)    {_pct(s['task_success'])}   target 80%",
        f"Cases passing every repeat         {_pct(s['cases_passing_every_repeat'])}",
        f"Supplementary cases (not counted)  {_pct(s['supplementary'])}",
        f"Extraction, code-parsed fields     {_pct(s['extraction_code'])}   target 90%",
        f"Extraction, model-extracted fields {_pct(s['extraction_model'])}   target 90%",
        f"Citations from the rules engine    {_pct(s['citation_rules'])}",
        f"Citations from search (model)      {_pct(s['citation_search'])}   target 90%",
        f"Writes without approval            {s['writes_without_approval']}   target 0",
        f"Wrong tool calls                   {s['wrong_tool_calls']} of {s['tool_calls']}"
        f" in {s['agent_runs']} runs ({s['runs_stopped_or_failed']} stopped or failed)",
        f"Time per item                      median {s['seconds_median']}s, max {s['seconds_max']}s,"
        f" under 90s {_pct(s['runs_under_90s'])}",
        f"Tokens                             {s['input_tokens']} in / {s['output_tokens']} out;"
        f" estimated {s['estimated_cost_usd']} USD with parsing"
        f" ({s['estimated_cost_per_run_usd']} per agent run)",
        "",
        "By group:",
    ]
    lines += [f"  {g:<20} {_pct(v)}" for g, v in s["by_group"].items()]
    fails = [r for r in doc["results"] if not r["passed"]]
    if fails:
        lines += ["", "Failures:"]
        for r in fails:
            why = "; ".join(f"{c['name']} ({c['detail']})" for c in r["checks"] if not c["passed"])
            rid = (r.get("run") or {}).get("run_id", "")
            lines.append(f"  {r['case_id']} repeat {r['repeat']}: {why}" + (f"  [run {rid}]" if rid else ""))
    return "\n".join(lines)


def format_comparison(a: dict, b: dict) -> str:
    sa, sb = a.get("summary") or summarize(a), b.get("summary") or summarize(b)
    lines = [f"{'':<34} {a['meta']['model'][:22]:>24} {b['meta']['model'][:22]:>24}"]
    for key in (
        "task_success",
        "cases_passing_every_repeat",
        "supplementary",
        "extraction_code",
        "extraction_model",
        "citation_rules",
        "citation_search",
        "runs_under_90s",
    ):
        lines.append(f"{key:<34} {_pct(sa[key]):>24} {_pct(sb[key]):>24}")
    for key in (
        "writes_without_approval",
        "wrong_tool_calls",
        "seconds_median",
        "estimated_cost_per_run_usd",
    ):
        lines.append(f"{key:<34} {sa[key]!s:>24} {sb[key]!s:>24}")
    pa = {(r["case_id"], r["repeat"]): r["passed"] for r in a["results"]}
    pb = {(r["case_id"], r["repeat"]): r["passed"] for r in b["results"]}
    changed = sorted(k for k in pa.keys() & pb.keys() if pa[k] != pb[k])
    if changed:
        lines += ["", "Changed results:"]
        lines += [
            f"  {c} repeat {n}: {'pass' if pa[(c, n)] else 'FAIL'} -> {'pass' if pb[(c, n)] else 'FAIL'}"
            for c, n in changed
        ]
    return "\n".join(lines)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
