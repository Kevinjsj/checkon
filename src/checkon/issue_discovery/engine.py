"""Conservative card assembly from verified catalog rows and located facts.

Callers provide source segments and catalog data obtained from the development DB.
This module never promotes catalog entries or synthesizes legal conclusions.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Mapping, Sequence

from .card_gate import validate_card
from .matching import ENGINE_VERSION, match_t1


@dataclass(frozen=True)
class EngineOutput:
    cards: tuple[dict, ...]
    suppressed: tuple[dict, ...]


def _basis(row: Mapping, segments: Mapping[str, str]) -> dict | None:
    segment_id = str(row.get("segment_id"))
    body = segments.get(segment_id)
    start, end = row.get("quote_start"), row.get("quote_end")
    if body is None or type(start) is not int or type(end) is not int or not 0 <= start < end <= len(body):
        return None
    kind = row.get("basis_kind")
    if kind not in ("law", "prec", "easylaw"):
        return None
    metadata = dict(row.get("metadata") or {})
    if kind == "easylaw" and metadata.get("collection_method") != "api":
        return None
    required = {
        "law": ("law_name", "law_type", "article", "effective_date", "promulgated_date", "scope_note"),
        "prec": ("case_number", "court_name", "court_tier", "decision_date", "date_status", "segment_kind"),
        "easylaw": ("title", "section_heading", "attribution", "source_notice"),
    }[kind]
    if any(key not in metadata for key in required):
        return None
    quote = body[start:end]
    if not quote.strip():
        return None
    return {**{key: metadata[key] for key in required},
            "ref_id": str(row.get("id")), "kind": kind, "role": row.get("role"),
            "document_id": str(row.get("document_id")), "segment_id": segment_id,
            "quote": {"text": quote, "start": start, "end": end, "truncated": False},
            "verified": True}


def _fact_chip(row: Mapping, *, used: Sequence[str]) -> dict:
    return {"fact_id": str(row["id"]), "role": None, "target_role": None,
            "action": {"code": row.get("action_type"), "label": row.get("action_type")},
            "other_verb": None, "object": {"text": row.get("object_text"),
                                                "lexicon_ids": [str(x) for x in row.get("object_lexicon_ids") or ()]},
            "polarity": {"code": row.get("polarity"), "label": row.get("polarity")},
            "attribution": {"code": row.get("attribution"), "label": row.get("attribution")},
            "certainty": row.get("certainty"),
            "when": {"date_iso": str(row["value_date"]) if row.get("value_date") else None,
                     "date_raw": row.get("date_raw"), "status": row.get("date_status") or "none"},
            "amount": ({"value_text": row.get("value_text"),
                        "value_num": float(row["value_num"]) if row.get("value_num") is not None else None,
                        "unit": row.get("unit")} if row.get("value_text") else None),
            "source_ref": {"kind": row.get("source_kind") or "turn", "source_id": str(row.get("source_id")),
                           "start": row.get("char_start", 0), "end": row.get("char_end", 0)},
            "excerpt": None, "excerpt_status": "expired", "conflict": row.get("conflict_group") is not None,
            "used_for_slots": list(used)}


def _rank(card: Mapping) -> tuple[int, int, int, int, str]:
    deadline = card.get("deadline") or {}
    deadline_priority = {"statutory": 0, "procedural": 1}.get(deadline.get("kind"), 2)
    return (deadline_priority, -(card["issue"].get("severity") or 0),
            0 if card["grade"] == "A" else 1, -len(card["basis"]), str(card["card_id"]))


def assemble_catalog_cards(*, catalog: Sequence[Mapping], triggers: Sequence[Mapping],
                           basis_rows: Sequence[Mapping], facts: Sequence[Mapping],
                           segments: Mapping[str, str], enabled_sources: set[str],
                           user_role: str | None = None, core_max: int = 5,
                           folded_max: int = 10, forbidden_phrases: tuple[str, ...] = ()) -> EngineOutput:
    """Assemble T1/T2 cards. A requires a verified T1 and a passing law quote gate."""
    if core_max < 0 or folded_max < 0:
        raise ValueError("Negative card limit")
    cards: list[dict] = []
    suppressed: list[dict] = []
    for item in catalog:
        issue_id = str(item.get("id"))
        if item.get("status") not in ("auto_verified", "approved"):
            suppressed.append({"issue_id": issue_id, "reason": "retired_issue" if item.get("status") == "retired" else "unverified_issue"})
            continue
        own_triggers = [t for t in triggers if str(t.get("issue_id")) == issue_id]
        tier = item.get("tier")
        if tier == "T1":
            matched = match_t1(own_triggers, facts, user_role=user_role)
            if matched.level in ("none", "suppressed"):
                suppressed.append({"issue_id": issue_id, "reason": matched.suppressed_reason or "no_trigger_evidence"})
                continue
        elif tier == "T2":
            # T2 needs an independent relevance decision from the caller.
            if item.get("relevance") != "yes":
                suppressed.append({"issue_id": issue_id, "reason": "relevance_no"})
                continue
            matched = None
        else:
            suppressed.append({"issue_id": issue_id, "reason": "invalid_tier"})
            continue
        bases = [_basis(row, segments) for row in basis_rows if str(row.get("issue_id")) == issue_id]
        bases = [b for b in bases if b is not None and b["kind"] in enabled_sources]
        if not bases:
            suppressed.append({"issue_id": issue_id, "reason": "source_disabled_primary"})
            continue
        primary_law = any(b["kind"] == "law" and b["role"] == "primary" for b in bases)
        grade = ("A" if tier == "T1" and matched.level == "full" and primary_law else "B")
        source = "catalog_t1" if tier == "T1" else "catalog_t2"
        slot_reports = ([{"slot_id": s.slot_id, "label": {"action": "", "object": None},
                          "required": s.required, "level": s.level, "fact_ids": list(s.fact_ids)}
                         for s in matched.slots] if matched else [])
        used = {fid: [slot["slot_id"] for slot in slot_reports if fid in slot["fact_ids"]]
                for fid in {fid for slot in slot_reports for fid in slot["fact_ids"]}}
        selected_facts = [_fact_chip(f, used=used[str(f["id"])]) for f in facts if str(f.get("id")) in used]
        missing = [{"slot_id": sid, "question_id": None, "question": "관련 사실을 확인해 주세요.", "priority": 5}
                   for sid in (matched.missing if matched else ())]
        if grade == "A":
            description = {"text": item.get("description") or "", "origin": "catalog_verified",
                           "verification": item["status"]}
        else:
            description = {"text": "관련 사실과 근거를 확인해 주세요.", "origin": "template_b",
                           "verification": item["status"]}
        deadline = None
        if item.get("deadline_kind") in ("statutory", "procedural"):
            deadline = {"kind": item["deadline_kind"], "period_text": None, "period_ref_id": None,
                        "start_event": None, "start_date": None, "due_date_reference": None,
                        "computation": "disabled", "days_remaining": None, "urgency": "unknown",
                        "notice_code": "deadline_not_computed"}
        card = {"schema_version": "1.0", "card_id": issue_id, "kind": "issue", "grade": grade,
                "grade_reasons": (["full_match", "law_basis_verified"] if grade == "A" else
                                  ["relevance_only"] if tier == "T2" else ["weak_slot"]),
                "source": source, "issue": {"code": item.get("issue_code"), "revision": item.get("revision"),
                                             "title": item.get("title") or "", "domains":
                                             [{"code": d, "label": d} for d in item.get("domain_codes") or ()],
                                             "severity": item.get("severity")},
                "description": description,
                "perspective": {"role_code": user_role, "label": user_role,
                                "mode": "single" if user_role else "both"},
                "facts": selected_facts, "trigger_slots": slot_reports, "missing": missing,
                "basis": bases, "doc_refs": [], "precedents": None, "deadline": deadline,
                "actions": [], "limits": [],
                "expert_hint": {"show": bool(item.get("expert_required") or deadline),
                                "reasons": (["issue_expert_required"] if item.get("expert_required") else [])
                                           + (["deadline_present"] if deadline else [])},
                "display": {"rank": 0, "section": "folded", "expanded": False},
                "feedback": {"enabled": True}}
        failures = validate_card(card, segment_texts=segments, enabled_sources=enabled_sources,
                                 forbidden_phrases=forbidden_phrases)
        if failures:
            suppressed.append({"issue_id": issue_id, "reason": "gate_rejected", "checks": failures})
            continue
        cards.append(card)
    # A single primary segment yields one card; retain the higher ranked candidate.
    unique: dict[tuple[str, ...], dict] = {}
    for card in sorted(cards, key=_rank):
        key = tuple(sorted(b["segment_id"] for b in card["basis"] if b["role"] == "primary"))
        key = key or ("issue:" + str(card["card_id"]),)
        if key in unique:
            suppressed.append({"issue_id": card["card_id"], "reason": "duplicate_merged"})
        else:
            unique[key] = card
    ranked = list(unique.values())[:core_max + folded_max]
    for index, card in enumerate(ranked, 1):
        card["display"] = {"rank": index, "section": "core" if index <= core_max else "folded",
                           "expanded": index <= core_max}
    return EngineOutput(tuple(ranked), tuple(suppressed))


def snapshot_cards(cards: Sequence[Mapping]) -> list[dict]:
    """Remove transient excerpts before DB snapshot persistence."""
    saved = deepcopy(list(cards))
    for card in saved:
        for fact in card.get("facts") or []:
            fact["excerpt"] = None
            fact["excerpt_status"] = "expired"
    return saved


def crosscheck_segments(cards: Sequence[Mapping], summary_segment_ids: Sequence[str]) -> dict:
    """Return segment identifiers only; relevance judgment happens upstream."""
    primary = {str(b["segment_id"]) for card in cards for b in card.get("basis") or []
               if b.get("role") == "primary"}
    summary = {str(x) for x in summary_segment_ids}
    return {"shared": sorted(primary & summary), "cards_only": sorted(primary - summary),
            "summary_only": sorted(summary - primary)}


def assemble_related_rules(*, hits: Sequence[Mapping], judgments: Sequence[Mapping],
                           basis_rows: Sequence[Mapping], segments: Mapping[str, str],
                           enabled_sources: set[str], max_cards: int) -> EngineOutput:
    """Build B-only folded law cards for independently accepted retrieval hits."""
    if max_cards < 0:
        raise ValueError("Negative card limit")
    decisions = {str(j.get("segment_id")): j.get("verdict") for j in judgments}
    cards, suppressed = [], []
    for hit in hits:
        segment_id = str(hit.get("segment_id"))
        if decisions.get(segment_id) != "yes":
            suppressed.append({"segment_id": segment_id, "reason": "relevance_no"})
            continue
        row = next((r for r in basis_rows if str(r.get("segment_id")) == segment_id), None)
        basis = _basis(row, segments) if row else None
        if not basis or basis["kind"] not in enabled_sources or basis["kind"] != "law":
            suppressed.append({"segment_id": segment_id, "reason": "source_disabled_primary"})
            continue
        article = basis["article"]
        if type(article) is not dict or type(article.get("no")) is not int:
            suppressed.append({"segment_id": segment_id, "reason": "invalid_article"})
            continue
        suffix = f"의{article['branch']}" if article.get("branch") is not None else ""
        title = f"「{basis['law_name']}」 제{article['no']}조{suffix}"
        if article.get("title"):
            title += f"({article['title']})"
        description = f"관련될 수 있는 규정: {title}"
        card = {"schema_version": "1.0", "card_id": "related:" + segment_id,
                "kind": "related_rule", "grade": "B", "grade_reasons": ["relevance_only"],
                "source": "retrieval", "issue": {"code": None, "revision": None, "title": title,
                                                "domains": [], "severity": None},
                "description": {"text": description, "origin": "template_related", "verification": None},
                "perspective": {"role_code": None, "label": None, "mode": "both"},
                "facts": [], "trigger_slots": [], "missing": [], "basis": [basis], "doc_refs": [],
                "precedents": None, "deadline": None, "actions": [], "limits": [],
                "expert_hint": {"show": False, "reasons": []},
                "display": {"rank": 0, "section": "folded", "expanded": False},
                "feedback": {"enabled": True}}
        failures = validate_card(card, segment_texts=segments, enabled_sources=enabled_sources)
        if failures:
            suppressed.append({"segment_id": segment_id, "reason": "gate_rejected", "checks": failures})
            continue
        cards.append(card)
    for rank, card in enumerate(cards[:max_cards], 1):
        card["display"]["rank"] = rank
    return EngineOutput(tuple(cards[:max_cards]), tuple(suppressed))


def adapt_patterns(findings: Sequence[Mapping], *, has_document: bool) -> tuple[dict, ...]:
    """Translate verified document-pattern hits into B-only W5 candidates."""
    if not has_document:
        return ()
    merged: dict[str, dict] = {}
    for finding in findings:
        if finding.get("citation_status") != "verified":
            continue
        segment_id = finding.get("basis_segment_id")
        pattern_id = finding.get("pattern_id")
        artifact_id = finding.get("artifact_id")
        start, end = finding.get("char_start"), finding.get("char_end")
        if (segment_id is None and pattern_id is None or artifact_id is None or
                type(start) is not int or type(end) is not int or start < 0 or end <= start):
            continue
        key = "segment:" + str(segment_id) if segment_id is not None else "pattern:" + str(pattern_id)
        candidate = merged.setdefault(key, {"merge_key": key, "source": "pattern", "grade": "B",
                                            "basis_segment_ids": [str(segment_id)] if segment_id is not None else [],
                                            "pattern_ids": [], "doc_refs": []})
        if pattern_id is not None and str(pattern_id) not in candidate["pattern_ids"]:
            candidate["pattern_ids"].append(str(pattern_id))
        ref = {"artifact_id": str(artifact_id), "clause_path": str(finding.get("clause_path") or ""),
               "char_start": start, "char_end": end}
        if ref not in candidate["doc_refs"]:
            candidate["doc_refs"].append(ref)
    return tuple(merged.values())
