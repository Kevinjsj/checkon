"""Deterministic catalog gates. A pass is necessary, never sufficient, for promotion."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Mapping, Sequence


NUMERIC = re.compile(r"(?<!\d)\d+(?:,\d{3})*(?:\.\d+)?\s*(?:원|일|개월|년|%|시간|주|개|회|조|항|호)")


def exact_e1_claim_in_source(source: str, claim: str) -> bool:
    """Fail closed when a purported E1 quote changes or drops source words."""
    return bool(claim and claim.strip() and claim in source)


@dataclass(frozen=True)
class GateResult:
    failures: tuple[str, ...]
    warnings: tuple[str, ...]
    tier: str
    severity: int
    deadline_kind: str
    description: str

    @property
    def passed(self) -> bool:
        return not self.failures


def fixed_law_description(law_title: str, article_no: int, quote: str) -> str:
    """The only accepted automatic E1 description shape."""
    return f"관련될 수 있는 규정: 「{law_title}」 제{article_no}조\n{quote}"


def validate_candidate(*, candidate: Mapping, segment: Mapping | None,
                       law_title: str | None, article_no: int | None,
                       enabled_sources: set[tuple[str, str]], mapped_domains: set[str],
                       action_codes: set[str], lexicon_ids: set[int],
                       existing_primary_ids: Sequence[int] = (),
                       other_candidates: Sequence[Mapping] = (),
                       banned_phrases: Sequence[str] = (),
                       severity_map: Mapping[str, int] | None = None) -> GateResult:
    """Check V1–V8, L3, and L4 using provided DB facts, with no model call."""
    failures: set[str] = set()
    warnings: set[str] = set()
    draft = candidate.get("draft") or {}
    origin = candidate.get("origin")
    tier = draft.get("tier") or "T2"
    domains = set(candidate.get("domain_codes") or ())
    primary_ids = candidate.get("source_segment_ids") or ()
    if (not segment or len(primary_ids) != 1 or int(primary_ids[0]) != int(segment.get("id", -1))
            or not segment.get("active", False)
            or (segment.get("source_type"), segment.get("collection_method", "")) not in enabled_sources):
        failures.add("V1")
    body = str(segment.get("text") or "") if segment else ""
    start, end = draft.get("quote_start"), draft.get("quote_end")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(body):
        failures.add("V2")
        quote = ""
    else:
        quote = body[start:end]
        if (draft.get("source_quote") is not None and draft["source_quote"] != quote) or not exact_e1_claim_in_source(body, quote):
            failures.add("V2")
        elif end < len(body) and re.search(r"^(?:\s|\.)*(?:다만|단\s*,|예외)", body[end:]):
            failures.add("L4_proviso_truncated")
    tags = set(candidate.get("signal_tags") or ())
    severity_values = severity_map or {"duty": 1, "penalty": 3, "time": 2, "remedy": 2}
    severity = max((severity_values[tag] for tag in tags if tag in severity_values), default=1)
    deadline_kind = "statutory" if "time" in tags and re.search(r"이내|까지|날부터|기간", quote) else "none"
    if origin == "law_rule":
        if not law_title or type(article_no) is not int or article_no < 1 or not quote:
            failures.add("L4")
            description = ""
        else:
            description = fixed_law_description(law_title, article_no, quote)
            if draft.get("description") is not None and draft["description"] != description:
                failures.add("L4")
    else:
        description = str(draft.get("description") or "")
        if draft.get("verification_path") != "user" and description:
            failures.add("L4")  # E2/E3 need a separately constructed fixed description.
    actions = draft.get("actions") or ()
    for field in (description, *(str(a.get("text") or "") for a in actions)):
        # E1 numeric text is wholly inside the anchored title or exact quote.
        checked = field.split("\n", 1)[-1] if origin == "law_rule" else field
        if any(match.group().replace(" ", "") not in quote.replace(" ", "")
               for match in NUMERIC.finditer(checked)):
            failures.add("V3")
    triggers = draft.get("triggers") or ()
    if tier == "T1":
        if not triggers or not any(t.get("is_required", True) for t in triggers):
            failures.add("V4")
        if any(t.get("action_type") not in action_codes or
               t.get("object_lexicon_id") not in lexicon_ids or
               t.get("polarity", "affirmed") not in ("affirmed", "negated", "hypothetical", "asked")
               for t in triggers):
            failures.add("V4")
    elif tier != "T2":
        failures.add("V4")
    if not domains or (mapped_domains and not domains <= mapped_domains):
        failures.add("V5")
    if any(phrase and phrase in text for phrase in banned_phrases
           for text in (description, *(str(a.get("text") or "") for a in actions))):
        failures.add("V6")
    primary = int(primary_ids[0]) if len(primary_ids) == 1 else None
    if primary is not None and primary in existing_primary_ids:
        failures.add("V7")
    if any(a.get("basis_segment_id") not in primary_ids and a.get("basis_segment_id") not in
           (candidate.get("supporting_segment_ids") or ()) for a in actions):
        failures.add("V8")
    if primary is not None:
        related = [other for other in other_candidates if primary in (other.get("source_segment_ids") or ())]
        if any(set(other.get("domain_codes") or ()) != domains or
               other.get("severity") not in (None, severity) for other in related):
            failures.add("L3")
        if len(triggers) != len({(t.get("action_type"), t.get("object_lexicon_id"), t.get("polarity"))
                                for t in triggers}):
            warnings.add("L3_duplicate_trigger")
    return GateResult(tuple(sorted(failures)), tuple(sorted(warnings)), tier, severity,
                      deadline_kind, description)
