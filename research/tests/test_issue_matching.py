from checkon.issue_discovery.matching import match_t1


def trigger(**changes):
    return {**{"id": 1, "group_no": 1, "action_type": "pay", "actor_role": "tenant",
               "object_term": "보증금", "polarity": "affirmed", "is_required": True}, **changes}


def fact(**changes):
    return {**{"id": 9, "action_type": "pay", "object_text": "보증금",
               "polarity": "affirmed", "attribution": "self", "certainty": "stated"}, **changes}


def test_full_partial_and_missing():
    assert match_t1([trigger()], [fact()], user_role="tenant").level == "full"
    assert match_t1([trigger()], [fact(certainty="inferred")], user_role="tenant").level == "partial"
    assert match_t1([trigger()], [], user_role="tenant").suppressed_reason == "no_trigger_evidence"


def test_contradiction_suppresses_even_with_positive_observation():
    outcome = match_t1([trigger()], [fact(), fact(id=10, polarity="negated")], user_role="tenant")
    assert outcome.level == "suppressed"
    assert outcome.suppressed_reason == "contradicted"


def test_value_unit_and_role_never_inflate_to_full():
    value_trigger = trigger(value_operator="gte", value_num=100, unit="만 원")
    assert match_t1([value_trigger], [fact(value_text="100원", value_num=100, unit="원")],
                    user_role="tenant").level == "partial"
    assert match_t1([trigger()], [fact(attribution="counterparty")], user_role="landlord").level == "partial"
    assert match_t1([trigger()], [fact(conflict_group=1)], user_role="tenant").level == "partial"


def test_or_groups_choose_full():
    first = trigger(id=1, group_no=1, object_term="월세")
    second = trigger(id=2, group_no=2)
    outcome = match_t1([first, second], [fact()], user_role="tenant")
    assert (outcome.level, outcome.group_no) == ("full", 2)
