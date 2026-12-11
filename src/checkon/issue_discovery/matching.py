"""Deterministic T1 trigger evaluation; no catalog promotion or model inference."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Mapping, Sequence

ENGINE_VERSION = "w5-match-v1"


@dataclass(frozen=True)
class SlotResult:
    slot_id: str
    level: str
    fact_ids: tuple[str, ...]
    required: bool


@dataclass(frozen=True)
class MatchResult:
    level: str
    group_no: int | None
    slots: tuple[SlotResult, ...]
    missing: tuple[str, ...]
    suppressed_reason: str | None = None


def _norm(value: object) -> str:
    return "".join(str(value or "").split())


def _value_level(trigger: Mapping, fact: Mapping) -> str:
    op = trigger.get("value_operator")
    if not op:
        return "exact"
    actual = fact.get("value_text")
    if not actual:
        return "weak"
    if op == "exists":
        return "exact"
    if op == "contains":
        return "exact" if _norm(trigger.get("value_text")) in _norm(actual) else "weak"
    if op == "eq" and trigger.get("value_num") is None:
        return "exact" if _norm(trigger.get("value_text")) == _norm(actual) else "weak"
    if trigger.get("unit") != fact.get("unit") or trigger.get("value_num") is None or fact.get("value_num") is None:
        return "weak"
    try:
        expected, observed = Decimal(str(trigger["value_num"])), Decimal(str(fact["value_num"]))
    except (InvalidOperation, ValueError):
        return "weak"
    matched = {"eq": observed == expected, "gte": observed >= expected,
               "lte": observed <= expected}.get(op, False)
    return "exact" if matched else "weak"


def _role_level(trigger: Mapping, fact: Mapping, user_role: str | None) -> str:
    actor = trigger.get("actor_role")
    if not actor:
        return "exact"
    if not user_role:
        return "weak"
    attribution = fact.get("attribution")
    if attribution == "self" and actor == user_role:
        return "exact"
    if attribution == "counterparty" and actor != user_role:
        return "weak"  # A grade cannot rest on the other party's account.
    if attribution == "document":
        return "weak"  # The document does not identify the actor by itself.
    return "missing"


def evaluate_slot(trigger: Mapping, facts: Sequence[Mapping], *, user_role: str | None = None) -> SlotResult:
    """A contrary assertion suppresses only when its action and object are located."""
    slot_id = str(trigger["id"])
    expected_object = _norm(trigger.get("object_term"))
    expected_lexicon = trigger.get("object_lexicon_id")
    candidates = []
    for fact in facts:
        if fact.get("action_type") != trigger.get("action_type"):
            continue
        lexicons = fact.get("object_lexicon_ids") or ()
        if expected_lexicon is not None and str(expected_lexicon) in {str(x) for x in lexicons}:
            object_level = "exact"
        elif expected_object and expected_object == _norm(fact.get("object_text")):
            object_level = "exact"
        elif expected_object and expected_object in _norm(fact.get("object_text")):
            object_level = "weak"
        elif expected_lexicon is None and not expected_object:
            object_level = "exact"
        else:
            continue
        role_level = _role_level(trigger, fact, user_role)
        if role_level == "missing":
            continue
        if fact.get("polarity") != trigger.get("polarity", "affirmed"):
            level = "contradicted" if fact.get("polarity") in ("affirmed", "negated") else "weak"
        elif (object_level == "weak" or role_level == "weak" or
              fact.get("certainty") != "stated" or fact.get("conflict_group") is not None or
              fact.get("attribution") not in ("self", "document") or
              _value_level(trigger, fact) != "exact"):
            level = "weak"
        else:
            level = "exact"
        candidates.append((level, str(fact["id"])))
    if not candidates:
        return SlotResult(slot_id, "missing", (), bool(trigger.get("is_required", True)))
    # Conflicting assertions need clarification before a card can be shown.
    best = ("contradicted" if any(level == "contradicted" for level, _ in candidates)
            else "exact" if any(level == "exact" for level, _ in candidates) else "weak")
    ids = tuple(fact_id for level, fact_id in candidates if level == best)
    return SlotResult(slot_id, best, ids, bool(trigger.get("is_required", True)))


def match_t1(triggers: Sequence[Mapping], facts: Sequence[Mapping], *, user_role: str | None = None) -> MatchResult:
    groups: dict[int, list[Mapping]] = {}
    for trigger in triggers:
        groups.setdefault(int(trigger["group_no"]), []).append(trigger)
    if not groups:
        return MatchResult("none", None, (), ())
    outcomes = []
    for group_no, group in groups.items():
        slots = tuple(evaluate_slot(trigger, facts, user_role=user_role) for trigger in group)
        required = [slot for slot in slots if slot.required]
        if any(slot.level == "contradicted" for slot in required):
            level, reason = "suppressed", "contradicted"
        elif required and all(slot.level == "exact" for slot in required):
            level, reason = "full", None
        elif not any(slot.level in ("exact", "weak") for slot in required):
            level, reason = "suppressed", "no_trigger_evidence"
        else:
            level, reason = "partial", None
        missing = tuple(slot.slot_id for slot in required if slot.level == "missing")
        outcomes.append(MatchResult(level, group_no, slots, missing, reason))
    return min(outcomes, key=lambda result: (
        {"full": 0, "partial": 1, "suppressed": 2}[result.level],
        len(result.missing), result.group_no))
