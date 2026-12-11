"""Fail-closed checks for issue cards immediately before rendering."""
from __future__ import annotations

import re
from typing import Mapping
from .facts import SENSITIVE

NUMBER = re.compile(r"(?<!\d)\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:만\s*원|개월|시간|년|월|일|원|주|조|%))?")


def validate_card(card: Mapping, *, segment_texts: Mapping[str, str],
                  enabled_sources: set[str], forbidden_phrases: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Return all V-A..V-K failures; the caller must never display a failed card."""
    failures: set[str] = set()
    bases = card.get("basis") or []
    slots = card.get("trigger_slots") or []
    facts = card.get("facts") or []
    grade = card.get("grade")
    kind = card.get("kind")
    origin = (card.get("description") or {}).get("origin")
    if grade == "A":
        primary_law = any(b.get("kind") == "law" and b.get("role") == "primary" for b in bases)
        required = [s for s in slots if s.get("required")]
        fact_by_id = {str(f.get("fact_id")): f for f in facts}
        supported = all(s.get("level") == "exact" and s.get("fact_ids") and
                        all((fact_by_id.get(str(fid)) or {}).get("certainty") == "stated" and
                            ((fact_by_id.get(str(fid)) or {}).get("attribution") or {}).get("code")
                            in ("self", "document") for fid in s["fact_ids"])
                        for s in required)
        if (not primary_law or not required or not supported or
                (card.get("description") or {}).get("verification") not in ("approved", "auto_verified")):
            failures.add("V-A")
    if grade == "B" and origin not in ("catalog_verified", "template_b", "template_related"):
        failures.add("V-B")
    if kind == "related_rule" and (grade != "B" or (card.get("issue") or {}).get("severity") is not None
                                   or card.get("deadline") is not None or card.get("actions")
                                   or origin != "template_related"):
        failures.add("V-C")
    ref_ids = set()
    source_removed = False
    for basis in bases:
        ref_ids.add(str(basis.get("ref_id")))
        quote = basis.get("quote") or {}
        body = segment_texts.get(str(basis.get("segment_id")))
        start, end, value = quote.get("start"), quote.get("end"), quote.get("text")
        if (body is None or type(start) is not int or type(end) is not int or
                not 0 <= start < end <= len(body) or body[start:end] != value):
            failures.add("V-D")
        if quote.get("truncated") and (body is None or type(start) is not int or type(end) is not int
                                      or value != body[start:end]):
            failures.add("V-H")
        if basis.get("kind") not in enabled_sources:
            source_removed = True
    if source_removed:
        failures.add("V-K")
    quoted = " ".join((b.get("quote") or {}).get("text") or "" for b in bases)
    numeric_fields = [(card.get("description") or {}).get("text") or ""]
    numeric_fields += [a.get("text") or "" for a in card.get("actions") or []]
    deadline = card.get("deadline") or {}
    numeric_fields.append(deadline.get("period_text") or "")
    quoted_numbers = {_norm_number(match[0]) for match in NUMBER.finditer(quoted)}
    if any(_norm_number(m[0]) not in quoted_numbers for field in numeric_fields for m in NUMBER.finditer(field)):
        failures.add("V-E")
    voice = numeric_fields[0] + " ".join((x.get("text") or "") for x in card.get("limits") or [])
    voice += " ".join((x.get("question") or "") for x in card.get("missing") or [])
    if any(phrase and phrase in voice for phrase in forbidden_phrases):
        failures.add("V-F")
    linked = [a.get("basis_ref_id") for a in card.get("actions") or []]
    linked += [deadline.get("period_ref_id")]
    linked += (card.get("precedents") or {}).get("example_ref_ids") or []
    if any(str(ref) not in ref_ids for ref in linked if ref is not None):
        failures.add("V-G")
    if any(SENSITIVE.search(str((f.get("object") or {}).get("text") or "")) for f in facts):
        failures.add("V-I")
    if deadline and (deadline.get("computation") != "disabled" or deadline.get("due_date_reference") is not None
                     or deadline.get("days_remaining") is not None):
        failures.add("V-J")
    return tuple(sorted(failures))


def _norm_number(value: str) -> str:
    return re.sub(r"[\s,]", "", value)
