"""The README and docs stay true: links resolve, and quoted eval results match the results files."""

import re
import statistics
from decimal import Decimal

import pytest

from procurement.config import REPO_ROOT
from procurement.evals.report import load, summarize

DOCS = [REPO_ROOT / "README.md", *sorted((REPO_ROOT / "docs").glob("*.md"))]
RESULTS = REPO_ROOT / "evals" / "results"
BASELINE = RESULTS / "20261214-2000-gemini-3.5-flash-lite.json"
STAGE8 = RESULTS / "20261215-1827-gemini-3.5-flash-lite.json"

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
MERMAID = re.compile(r"```mermaid\n(.*?)```", re.S)


def _text(path):
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_every_relative_link_and_image_resolves(path):
    for target in LINK.findall(_text(path)):
        if re.match(r"[a-z]+:", target) or target.startswith("#"):
            continue
        file = (path.parent / target.split("#", 1)[0]).resolve()
        assert file.exists(), f"{path.name} links to {target}, which does not exist"


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_every_results_file_named_exists(path):
    for name in re.findall(r"evals/results/([\w.-]+\.json)", _text(path)):
        assert (RESULTS / name).exists(), f"{path.name} names {name}, which does not exist"


def test_mermaid_diagrams_have_a_known_type():
    blocks = [b for p in DOCS for b in MERMAID.findall(_text(p))]
    assert len(blocks) >= 4
    for block in blocks:
        assert block.split(None, 1)[0] in {"flowchart", "sequenceDiagram"}


def test_readme_shows_the_screenshots():
    readme = _text(REPO_ROOT / "README.md")
    for name in ("bid-draft", "trace", "item"):
        assert f"docs/img/{name}.png" in readme


def _pct(r):
    pct = "100" if r["passed"] == r["total"] else f"{100 * r['rate']:.1f}"
    return f"{pct}% ({r['passed']}/{r['total']})"


def test_baseline_figures_match_the_results_file():
    s = summarize(load(BASELINE))
    expected = [
        _pct(s["task_success"]),
        f"{s['cases_passing_every_repeat']['passed']} of {s['cases_passing_every_repeat']['total']}",
        f"{s['supplementary']['passed']}/{s['supplementary']['total']}",
        _pct(s["extraction_code"]),
        _pct(s["extraction_model"]),
        _pct(s["citation_rules"]),
        _pct(s["citation_search"]),
        f"{s['wrong_tool_calls']} of {s['tool_calls']}",
        f"median {s['seconds_median']} s",
        f"{s['runs_under_90s']['passed']} of {s['runs_under_90s']['total']} runs under 90 s",
        f"${Decimal(s['estimated_cost_usd']).quantize(Decimal('0.01'))} in all",
        f"${Decimal(s['estimated_cost_per_run_usd']).quantize(Decimal('0.001'))} per agent run",
    ]
    assert s["writes_without_approval"] == 0
    report = _text(REPO_ROOT / "docs" / "eval-report.md")
    for value in expected:
        assert value in report, f"eval-report.md should say {value!r}"

    g = s["by_group"]
    names = {
        "shelf_life": "shelf life",
        "missing_certificate": "missing\ncertificate",
        "price_basis": "price basis",
        "transport": "transport",
        "sample_waiver": "sample waiver",
        "injection": "injection",
        "quote_validity": "quote validity\n",
        "parsing_retrieval": "parsing and retrieval",
        "supplementary": "supplementary",
    }
    flat = " ".join(report.split())
    for group, label in names.items():
        label = " ".join(label.split())
        assert f"{label} {g[group]['passed']}/{g[group]['total']}" in flat, group
    assert f"at {g['compliant']['passed']} of {g['compliant']['total']}" in flat

    readme = _text(REPO_ROOT / "README.md")
    for value in (expected[0], _pct(s["citation_rules"]), f"{s['seconds_median']} s"):
        assert value in readme, f"README should say {value!r}"
    assert f"| {g['injection']['passed']}/{g['injection']['total']} runs |" in readme


def _subset(doc, case_ids):
    rows = [r for r in doc["results"] if r["case_id"] in case_ids]
    runs = [r["run"] for r in rows if (r.get("run") or {}).get("run_id") and r["run"].get("kind") != "parse"]
    n = len(runs)
    wrong = sum(x.get("wrong_tool_calls", 0) for x in runs)
    return {
        "passed": f"{sum(r['passed'] for r in rows)}/{len(rows)}",
        "wrong": f"{wrong} of {sum(x.get('tool_calls', 0) for x in runs)}",
        "input_k": f"{sum(x['input_tokens'] for x in runs) / n / 1000:.1f}k",
        "output": f"{round(sum(x['output_tokens'] for x in runs) / n)}",
        "median": f"{statistics.median(x['seconds'] for x in runs):.1f} s",
        "cost": f"${(sum(Decimal(x['cost_usd']) for x in runs) / n).quantize(Decimal('0.0001'))}",
    }


def test_stage8_figures_match_the_results_files():
    after_doc = load(STAGE8)
    case_ids = {r["case_id"] for r in after_doc["results"]}
    before, after = _subset(load(BASELINE), case_ids), _subset(after_doc, case_ids)
    report = _text(REPO_ROOT / "docs" / "eval-report.md")
    ids = ", ".join(sorted(case_ids, key=lambda c: "CSDPAWIVLX".index(c[0]) * 100 + int(c[1:])))
    assert ids in " ".join(report.split())
    for key, label in (
        ("passed", "Cases passing"),
        ("output", "Output tokens per run"),
        ("median", "Median time per item"),
        ("cost", "Estimated cost per run"),
    ):
        assert f"| {label} | {before[key]} | {after[key]} |" in report, key
    assert f"| Wrong tool calls | {before['wrong']} (all X01) | {after['wrong']} |" in report
    assert f"| Input tokens per run | {before['input_k']} | {after['input_k']} (" in report

    readme = _text(REPO_ROOT / "README.md")
    assert f"{before['wrong']}, then {after['wrong']} after Stage 8" in readme
    assert f"{after['cost']} on the Stage 8 subset" in readme
