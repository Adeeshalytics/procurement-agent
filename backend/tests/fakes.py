"""A fake model that answers from ground truth, so parsing tests run offline and exactly."""

import json

from procurement.generator.schema import TenderRec
from procurement.llm.fake import FakeLLM


def payload(prompt: str) -> dict:
    return json.loads(prompt.split("Tender data (JSON):\n", 1)[1])


def truthful_llm(truth: TenderRec, spec_override=None, rule_override=None) -> FakeLLM:
    """Answers spec and notes requests with the ground-truth values for `truth`."""
    by_no = {i.item_no: i for i in truth.items}

    def specs(_system, prompt, _schema):
        items = []
        for entry in payload(prompt)["items"]:
            n = entry["item_no"]
            pairs = [{"parameter": k, "requirement": v} for k, v in by_no[n].specs.items()]
            if spec_override:
                pairs = spec_override(n, pairs, entry)
            items.append({"item_no": n, "specs": pairs})
        return {"items": items}

    def notes(_system, prompt, _schema):
        texts = {n["note_ref"]: n["text"] for n in payload(prompt)["notes"]}
        rules = []
        for d in truth.document_rules:
            rules.append(
                {
                    "note_ref": d.note_ref,
                    "category": d.category,
                    "document_type": d.document_type,
                    "due_stage": d.due_stage,
                    "bid_commitment_required": d.bid_commitment_required,
                    "european_origin_only": d.condition.get("origin") == "european",
                    "with_product_list": bool(d.condition.get("with_product_list")),
                    "evidence": texts[d.note_ref],
                }
            )
        if rule_override:
            rules = rule_override(rules)
        return {"rules": rules}

    return FakeLLM({"specs": specs, "specs_repair": specs, "notes": notes})


def _alnum(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def dataset_llm(tenders: list[TenderRec]) -> FakeLLM:
    """Answers for any tender of a dataset: specs are looked up by their source text."""
    candidates = [item.specs for t in tenders for item in t.items]

    def lookup(text: str) -> dict[str, str]:
        source = _alnum(text)
        for specs in candidates:
            pieces = [_alnum(k) + _alnum(v) for k, v in specs.items()]
            if sum(map(len, pieces)) == len(source) and all(p in source for p in pieces):
                return specs
        raise KeyError(text)

    notes_answer = truthful_llm(tenders[0]).responders["notes"]

    def specs(_system, prompt, _schema):
        items = []
        for entry in payload(prompt)["items"]:
            found = lookup(entry["specification_text"])
            items.append(
                {
                    "item_no": entry["item_no"],
                    "specs": [{"parameter": k, "requirement": v} for k, v in found.items()],
                }
            )
        return {"items": items}

    return FakeLLM({"specs": specs, "specs_repair": specs, "notes": notes_answer})
