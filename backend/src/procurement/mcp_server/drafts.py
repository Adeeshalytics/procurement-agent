"""Draft content built by code from the rules results (decision 59). No model-written text, and
supplier notes never appear here."""

from typing import Any

from sqlalchemy import select

from procurement.db import models as m
from procurement.generator.catalog import BIDDER_EMAIL, BIDDER_NAME
from procurement.rules.models import Citation, DocumentStatus, ItemAssessment, ItemInputs

DOC_NAMES = {
    "MAF": "Manufacturer's authorization form",
    "GMP": "GMP certificate whose product list names this material",
    "COA": "Certificate of analysis",
    "DMF": "Drug Master File (open part) or access letter",
    "CEP": "Certificate of suitability (CEP)",
    "NON_GMO": "Written commitment to supply a non-GMO certificate at shipment",
    "FOOD_SAFETY": "Written commitment to supply a food safety certificate at shipment",
    "VETERINARY": "Written commitment to supply a veterinary certificate at shipment",
    "HEALTH": "Written commitment to supply a health certificate at shipment",
}


def party_names(conn) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in conn.execute(select(m.Supplier.supplier_id, m.Supplier.name)).all():
        out[r.supplier_id] = {"name": r.name}
    for r in conn.execute(
        select(m.Manufacturer.manufacturer_id, m.Manufacturer.name, m.Manufacturer.country)
    ).all():
        out[r.manufacturer_id] = {"name": r.name, "country": r.country}
    return out


def _governing_validity_days(inputs: ItemInputs, default: int) -> int:
    for r in inputs.requirements:
        if r.kind == "quote_validity_days" and r.overridden_by is None and r.item_no is None:
            return int(r.params["days"])
    return default


def _when(doc: str, status: DocumentStatus | None, closing: str) -> str:
    if doc == "QUOTE":
        return f"before bid closing on {closing}"
    if status is not None and status.due_stage == "award":
        return "before award (needed for the award, not for the bid)"
    if status is not None and status.due_stage == "shipment":
        return f"with your quote, before bid closing on {closing}"
    return f"before bid closing on {closing}"


def rfq_text(
    tender,
    item,
    supplier,
    docs: list[str],
    stages: dict[str, DocumentStatus],
    inputs: ItemInputs,
    default_validity: int,
) -> tuple[str, str]:
    closing = tender.closing_date.isoformat()
    qty = format(item.quantity_kg.normalize(), "f")
    subject = (
        f"RFQ: {tender.reference} item {item.item_no}, {item.material_name} ({item.pharmacopoeia_grade})"
    )
    lines = [
        f"Dear {supplier.name},",
        "",
        f"We are preparing a bid for tender {tender.reference} from {tender.buyer_name}, "
        f"closing on {closing}.",
        f"Item {item.item_no}: {item.material_name} ({item.pharmacopoeia_grade}), {qty} kg, "
        f"packed {item.pack_size}.",
        "",
    ]
    if docs == ["QUOTE"]:
        days = _governing_validity_days(inputs, default_validity)
        lines += [
            "Please send your quotation with:",
            "- price per kg in USD on C&F terms (FOB or EXW offers cannot be used)",
            f"- validity of at least {days} days after {closing}",
            f"- remaining shelf life on arrival of at least 2/3 of the total and at least "
            f"{item.min_shelf_life_years} years",
            "- transport by air (this item is Air Only)"
            if item.transport_mode == "air_only"
            else "- transport mode (air or sea) and transit time",
            "- the manufacturer's name and country, and the documents it holds for this material",
        ]
    else:
        lines.append("For your quotation we still need:")
        for d in docs:
            lines.append(f"- {DOC_NAMES.get(d, d)}: {_when(d, stages.get(d), closing)}")
    lines += [
        "",
        "Please reply to this address.",
        "",
        "Regards,",
        BIDDER_NAME,
        BIDDER_EMAIL,
    ]
    return subject, "\n".join(lines)


def _cites(citations: list[Citation]) -> list[dict]:
    return [c.model_dump(mode="json") for c in citations]


def statement_of_compliance(tender, item, a: ItemAssessment, quote_id: str, names: dict) -> dict:
    q = next(x for x in a.quotes if x.quote_id == quote_id)
    rows: list[dict] = []
    v = q.check("quote_validity")
    rows.append(
        {
            "requirement": "Quote validity",
            "required": f"At least {v.details['required_days']} days after closing "
            f"({v.details['closing_date']})",
            "offered": f"Valid until {v.details['valid_until']} ({v.details['offered_days']} days)",
            "result": v.result,
            "citations": _cites(v.citations),
        }
    )
    s = q.check("shelf_life")
    d = s.details
    rows.append(
        {
            "requirement": "Shelf life",
            "required": f"Remaining at least {d['fraction']} of total "
            f"({d['two_thirds_of_total_months']} months) "
            f"and at least {d['minimum_months']} months ({d['minimum_basis']} life)",
            "offered": f"{d['total_months']} months total; "
            f"{d['remaining_months']} months remaining on arrival",
            "result": s.result,
            "citations": _cites(s.citations),
        }
    )
    p = q.check("price_basis")
    rows.append(
        {
            "requirement": "Price basis",
            "required": p.details["required_basis"],
            "offered": p.details["offered_basis"],
            "result": p.result,
            "citations": _cites(p.citations),
        }
    )
    t = q.check("transport")
    rows.append(
        {
            "requirement": "Transport",
            "required": "Air" if t.details["required"] == "air" else "Air or sea",
            "offered": t.details["offered"].capitalize(),
            "result": t.result,
            "citations": _cites(t.citations),
        }
    )
    for doc in q.documents:
        offered = {
            "present": f"On file ({doc.certificate_id})",
            "committed": "Written commitment in the quote",
            "due_later": "Due at shipment",
            "missing": "Missing now; requested from the supplier",
        }[doc.status]
        rows.append(
            {
                "requirement": DOC_NAMES.get(doc.document_type, doc.document_type),
                "required": f"{doc.document_type}, due at {doc.due_stage}"
                + (" (written commitment at bid)" if doc.bid_commitment_required else ""),
                "offered": offered,
                "result": "gap" if doc.status == "missing" else "pass",
                "citations": _cites([doc.citation]),
            }
        )
    rows.append(
        {
            "requirement": "Samples and questionnaire",
            "required": f"{q.samples.count} samples of {q.samples.quantity_g} g each, with the questionnaire",
            "offered": ("Waived: " if q.samples.waived else "Will be supplied: ") + q.samples.reason,
            "result": "pass",
            "citations": _cites(q.samples.citations),
        }
    )
    for name, value in sorted(item.specs_json.items()):
        rows.append(
            {
                "requirement": f"Specification: {name}",
                "required": value,
                "offered": "To be confirmed against the manufacturer's certificate of analysis",
                "result": "not_checked",
                "citations": [{"section": "VI", "clause_no": f"Item {item.item_no}", "page": None}],
            }
        )

    attention = ["A person must approve this draft before it is used."]
    if a.selection.result == "needs_review":
        attention.append(
            f"Quotes {', '.join(a.selection.tied_quote_ids)} tie on price; a person must choose between them."
        )
    if q.gaps:
        attention.append(
            "Gaps to close: " + ", ".join(f"{g.document_type} (due at {g.due_stage})" for g in q.gaps)
        )
    price = q.price.model_dump(mode="json") if q.price else None
    return {
        "kind": "statement_of_compliance",
        "tender": {
            "tender_id": tender.tender_id,
            "reference": tender.reference,
            "buyer_name": tender.buyer_name,
            "closing_date": tender.closing_date.isoformat(),
        },
        "item": {
            "item_id": item.item_id,
            "item_no": item.item_no,
            "material_name": item.material_name,
            "pharmacopoeia_grade": item.pharmacopoeia_grade,
            "quantity_kg": format(item.quantity_kg.normalize(), "f"),
            "pack_size": item.pack_size,
            "delivery_splits": item.delivery_splits,
        },
        "quote_id": quote_id,
        "supplier": {"supplier_id": q.supplier_id, **names.get(q.supplier_id, {})},
        "manufacturer": {"manufacturer_id": q.manufacturer_id, **names.get(q.manufacturer_id, {})},
        "required_vs_offered": rows,
        "price": price,
        "commission_note": "The commission is shown separately and is not part of the C&F total.",
        "gaps": [g.model_dump(mode="json") for g in q.gaps],
        "rfq_documents": q.rfq_documents,
        "selection": {
            "result": a.selection.result,
            "reason": a.selection.reason,
            "tied_quote_ids": a.selection.tied_quote_ids,
        },
        "attention": attention,
        "generated_by": "rules engine and fixed templates; no value in this draft was written by a model",
    }
