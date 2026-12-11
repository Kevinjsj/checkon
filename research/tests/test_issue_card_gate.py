from copy import deepcopy

from checkon.issue_discovery.card_gate import validate_card


def card():
    return {
        "kind": "issue", "grade": "A", "description": {"origin": "catalog_verified", "verification": "auto_verified", "text": "보증금 100만 원"},
        "basis": [{"ref_id": "b1", "kind": "law", "role": "primary", "segment_id": "1",
                   "quote": {"text": "보증금 100만 원", "start": 0, "end": 10, "truncated": False}}],
        "trigger_slots": [{"required": True, "level": "exact", "fact_ids": ["f1"]}],
        "facts": [{"fact_id": "f1", "certainty": "stated", "attribution": {"code": "self"},
                   "object": {"text": "보증금"}}],
        "issue": {"severity": 2}, "actions": [], "missing": [], "limits": [], "deadline": None,
    }


def check(value):
    return validate_card(value, segment_texts={"1": "보증금 100만 원 지급"}, enabled_sources={"law"})


def test_valid_card_and_quote_tamper():
    value = card()
    assert check(value) == ()
    value["basis"][0]["quote"]["text"] = "보증금 200만 원"
    assert "V-D" in check(value)


def test_a_grade_requires_stated_fact_and_law():
    value = card()
    value["facts"][0]["certainty"] = "inferred"
    assert "V-A" in check(value)
    value = card()
    value["basis"][0]["kind"] = "easylaw"
    assert "V-A" in validate_card(value, segment_texts={"1": "보증금 100만 원 지급"},
                                   enabled_sources={"law", "easylaw"})


def test_deadline_and_unsupported_number_rejected():
    value = card()
    value["description"]["text"] = "보증금 200만 원"
    value["deadline"] = {"computation": "computed_reference", "due_date_reference": "2026-12-01",
                         "days_remaining": 4}
    assert {"V-E", "V-J"} <= set(check(value))
    value = card()
    value["description"]["text"] = "보증금 10만 원"
    assert "V-E" in check(value)


def test_related_rule_and_disabled_source():
    value = card()
    value["kind"] = "related_rule"
    assert "V-C" in check(value)
    assert "V-K" in validate_card(value, segment_texts={"1": "보증금 100만 원 지급"},
                                   enabled_sources=set())
