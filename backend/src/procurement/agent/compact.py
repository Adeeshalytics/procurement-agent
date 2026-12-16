"""Shorter tool results for the model (decision 87).

Every model turn resends the whole history, so the two largest results, check_compliance and
get_tender_requirements, cost the most tokens. The compact form keeps everything the agent acts
on and everything a reviewer or the eval checks it saw: verdicts, reasons, prices, the selection,
every check that does not pass with its values and citations, every missing document with its
citation, and the samples result. It drops the details of checks that pass, the citations of
documents on file, and the clause text of requirements another clause overrides.

The trace records this compact form, because it is what the agent saw. The full result is
deterministic: check_compliance or the web app's item page recomputes it from the database.
"""

from __future__ import annotations

from typing import Any

PASSING = {"pass", "not_checked"}


def _quote(q: dict[str, Any]) -> dict[str, Any]:
    out = dict(q)
    out["checks"] = [
        c
        if c.get("result") not in PASSING
        else {"check": c["check"], "result": c["result"], "reason": c["reason"]}
        for c in q.get("checks", [])
    ]
    out["documents"] = [
        d
        if d.get("status") != "present"
        else {
            "document_type": d["document_type"],
            "status": "present",
            "certificate_id": d.get("certificate_id"),
        }
        for d in q.get("documents", [])
    ]
    return out


def _requirements(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    out["requirements"] = [
        r
        if r.get("governing", True)
        else {
            "requirement_id": r["requirement_id"],
            "kind": r["kind"],
            "governing": False,
            "overridden_by": r.get("overridden_by"),
            "citation": r.get("citation"),
        }
        for r in payload.get("requirements", [])
    ]
    return out


def for_agent(tool_name: str, payload: Any) -> Any:
    """The result as the model sees it. Other tools pass through unchanged."""
    if not isinstance(payload, dict):
        return payload
    if tool_name == "check_compliance" and "quotes" in payload:
        return {**payload, "quotes": [_quote(q) for q in payload["quotes"]]}
    if tool_name == "get_tender_requirements" and "requirements" in payload:
        return _requirements(payload)
    return payload
