"""Write a generated dataset to disk: PDFs, ground-truth JSON and the manifest."""

import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

from procurement.generator.build import GENERATOR_VERSION, Dataset
from procurement.generator.pdf import clause_key, render_tender


def _dump(path: Path, obj: Any) -> None:
    # newline="\n": identical bytes on Windows and Linux
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _prepare(out_dir: Path) -> None:
    if out_dir.exists() and any(out_dir.iterdir()):
        if not (out_dir / "manifest.json").exists():
            raise FileExistsError(
                f"{out_dir} is not empty and is not a generated dataset; refusing to overwrite"
            )
        shutil.rmtree(out_dir)
    (out_dir / "tenders").mkdir(parents=True, exist_ok=True)


def write_dataset(ds: Dataset, out_dir: Path) -> dict[str, Any]:
    _prepare(out_dir)
    for t in ds.tenders:
        anchors = render_tender(out_dir / t.pdf_file, t)
        for c in t.clauses:
            c.page = anchors[clause_key(c.section, c.clause_no)]
        for r in t.document_rules:
            r.page = anchors[f"note:{r.note_ref}"]
        t.notes_page = anchors["notes"]
        t.page_count = anchors["__page_count__"]
        _dump(out_dir / "tenders" / f"{t.tender_id}.json", t.model_dump(mode="json"))

    _dump(out_dir / "parties.json", ds.parties.model_dump(mode="json"))
    _dump(out_dir / "quotes.json", [q.model_dump(mode="json") for q in ds.quotes])

    items = [i for t in ds.tenders for i in t.items]
    eval_types = Counter(c.eval_case_type for c in ds.planted_cases if c.eval_case_type)
    counts = {
        "tenders": len(ds.tenders),
        "tender_items": len(items),
        "tender_chunks": sum(len(t.clauses) for t in ds.tenders),
        "requirements": sum(len(t.requirements) for t in ds.tenders),
        "document_rules": sum(len(t.document_rules) for t in ds.tenders),
        "materials": len(ds.parties.materials),
        "manufacturers": len(ds.parties.manufacturers),
        "suppliers": len(ds.parties.suppliers),
        "certificates": len(ds.parties.certificates),
        "supply_history": len(ds.parties.supply_history),
        "quotes": len(ds.quotes),
        "focus_items": len({q.item_id for q in ds.quotes}),
        "planted_cases": len(ds.planted_cases),
        "eval_cases": sum(eval_types.values()),
    }
    files = sorted(p for p in out_dir.rglob("*") if p.is_file())
    manifest = {
        "seed": ds.seed,
        "generator_version": GENERATOR_VERSION,
        "commission_rate": str(ds.commission_rate),
        "counts": counts,
        "eval_case_types": dict(sorted(eval_types.items())),
        "tenders": [
            {
                "tender_id": t.tender_id,
                "reference": t.reference,
                "layout_variant": t.layout_variant,
                "item_count": len(t.items),
                "clause_count": len(t.clauses),
                "quote_validity_days": t.quote_validity_days,
                "page_count": t.page_count,
            }
            for t in ds.tenders
        ],
        "planted_cases": [c.model_dump(mode="json") for c in ds.planted_cases],
        "quote_expectations": [e.model_dump(mode="json") for e in ds.quote_expectations],
        "files": {p.relative_to(out_dir).as_posix(): _sha256(p) for p in files},
    }
    _dump(out_dir / "manifest.json", manifest)
    return manifest
