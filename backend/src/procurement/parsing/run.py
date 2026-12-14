"""Parse every tender PDF of a generated dataset and score the result against ground truth.

Output (data/parsed/seed-<n>/) has the same layout as a generated dataset, so the seed
loader can load it: tenders/T##.json (parsed), parties.json and quotes.json (copied: quotes
and parties are not read from tender PDFs), manifest.json, plus report.json and report.md.
"""

import json
import logging
import shutil
from pathlib import Path

from procurement.generator.schema import Parties, TenderRec
from procurement.generator.writer import _dump
from procurement.llm.base import LLMClient
from procurement.parsing.pipeline import parse_tender
from procurement.parsing.report import compare, to_json, to_markdown

log = logging.getLogger(__name__)


def _prepare(out_dir: Path) -> None:
    if out_dir.exists() and any(out_dir.iterdir()):
        manifest = out_dir / "manifest.json"
        if (
            not manifest.exists()
            or json.loads(manifest.read_text(encoding="utf-8")).get("source") != "parsed"
        ):
            raise FileExistsError(f"{out_dir} is not a parsed dataset; refusing to overwrite")
        shutil.rmtree(out_dir)
    (out_dir / "tenders").mkdir(parents=True, exist_ok=True)


def parse_dataset(dataset_dir: Path, out_dir: Path, llm: LLMClient, progress=print) -> dict:
    gen_manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    parties = Parties.model_validate_json((dataset_dir / "parties.json").read_text(encoding="utf-8"))
    _prepare(out_dir)

    reports, tenders = [], []
    for path in sorted((dataset_dir / "tenders").glob("*.json")):
        truth = TenderRec.model_validate_json(path.read_text(encoding="utf-8"))
        progress(f"  parsing {truth.tender_id} ({len(truth.items)} items)")
        result = parse_tender(dataset_dir / truth.pdf_file, truth.tender_id, parties.materials, llm, out_dir)
        tenders.append(result.tender)
        reports.append(compare(truth, result.tender, result.issues))
        _dump(out_dir / "tenders" / f"{truth.tender_id}.json", result.tender.model_dump(mode="json"))

    shutil.copyfile(dataset_dir / "parties.json", out_dir / "parties.json")
    shutil.copyfile(dataset_dir / "quotes.json", out_dir / "quotes.json")
    quotes = json.loads((dataset_dir / "quotes.json").read_text(encoding="utf-8"))
    counts = {
        "tenders": len(tenders),
        "tender_items": sum(len(t.items) for t in tenders),
        "tender_chunks": sum(len(t.clauses) for t in tenders),
        "requirements": sum(len(t.requirements) for t in tenders),
        "document_rules": sum(len(t.document_rules) for t in tenders),
        "materials": len(parties.materials),
        "manufacturers": len(parties.manufacturers),
        "suppliers": len(parties.suppliers),
        "certificates": len(parties.certificates),
        "supply_history": len(parties.supply_history),
        "quotes": len(quotes),
    }
    meta = {
        "seed": gen_manifest["seed"],
        "generator_version": gen_manifest["generator_version"],
        "model": f"{llm.provider}/{llm.model}",
        "usage": {
            "model_calls": llm.usage.calls,
            "cached_calls": llm.usage.cached_calls,
            "input_tokens": llm.usage.input_tokens,
            "output_tokens": llm.usage.output_tokens,
        },
    }
    report = to_json(reports, meta)
    _dump(out_dir / "report.json", report)
    (out_dir / "report.md").write_text(to_markdown(report), encoding="utf-8", newline="\n")
    _dump(
        out_dir / "manifest.json",
        {
            "source": "parsed",
            "parsed_from": dataset_dir.name,
            **meta,
            "counts": counts,
            "passed": report["summary"]["passed"],
        },
    )
    return report
