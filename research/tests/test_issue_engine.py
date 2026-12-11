from checkon.issue_discovery.engine import assemble_catalog_cards, assemble_related_rules, crosscheck_segments, snapshot_cards


def fixture():
    catalog = [{"id": 1, "issue_code": "DEPOSIT", "revision": 1, "tier": "T1", "title": "보증금",
                "description": "보증금 100만 원", "domain_codes": ["real_estate"], "severity": 2,
                "deadline_kind": "none", "status": "auto_verified"}]
    triggers = [{"id": 2, "issue_id": 1, "group_no": 1, "action_type": "pay", "actor_role": "tenant",
                 "object_term": "보증금", "polarity": "affirmed", "is_required": True}]
    basis = [{"id": 3, "issue_id": 1, "basis_kind": "law", "role": "primary", "document_id": 4,
              "segment_id": 5, "quote_start": 0, "quote_end": 10,
              "metadata": {"law_name": "민법", "law_type": "법률",
                           "article": {"no": 1, "branch": None, "paragraph": None, "title": None},
                           "effective_date": None, "promulgated_date": None,
                           "scope_note": "current_version_only"}}]
    facts = [{"id": 6, "action_type": "pay", "object_text": "보증금", "polarity": "affirmed",
              "attribution": "self", "certainty": "stated", "source_id": 7, "char_start": 0,
              "char_end": 4}]
    return catalog, triggers, basis, facts


def run(catalog=None, triggers=None, basis=None, facts=None, **extra):
    defaults = fixture()
    return assemble_catalog_cards(catalog=catalog if catalog is not None else defaults[0],
                                  triggers=triggers if triggers is not None else defaults[1],
                                  basis_rows=basis if basis is not None else defaults[2],
                                  facts=facts if facts is not None else defaults[3],
                                  segments={"5": "보증금 100만 원 지급"}, enabled_sources={"law"},
                                  user_role="tenant", **extra)


def test_verified_full_card_and_snapshot():
    output = run()
    assert len(output.cards) == 1
    assert output.cards[0]["grade"] == "A"
    assert output.cards[0]["basis"][0]["quote"]["text"] == "보증금 100만 원"
    assert output.cards[0]["display"]["section"] == "core"
    output.cards[0]["facts"][0]["excerpt"] = "private"
    assert snapshot_cards(output.cards)[0]["facts"][0]["excerpt"] is None


def test_unverified_and_no_evidence_suppressed():
    catalog, triggers, basis, facts = fixture()
    catalog[0]["status"] = "review"
    assert run(catalog=catalog).suppressed[0]["reason"] == "unverified_issue"
    assert run(facts=[]).suppressed[0]["reason"] == "no_trigger_evidence"


def test_partial_never_upgrades_and_crosscheck_has_ids_only():
    _, _, _, facts = fixture()
    facts[0]["certainty"] = "inferred"
    output = run(facts=facts)
    assert output.cards[0]["grade"] == "B"
    assert crosscheck_segments(output.cards, ["5", "9"]) == {
        "shared": ["5"], "cards_only": [], "summary_only": ["9"]}


def test_disabled_basis_and_t2_relevance():
    catalog, triggers, basis, facts = fixture()
    assert not assemble_catalog_cards(catalog=catalog, triggers=triggers, basis_rows=basis,
                                      facts=facts, segments={"5": "보증금 100만 원 지급"},
                                      enabled_sources=set(), user_role="tenant").cards
    catalog[0].update(tier="T2", relevance="no")
    assert run(catalog=catalog).suppressed[0]["reason"] == "relevance_no"
    catalog[0]["relevance"] = "yes"
    assert run(catalog=catalog).cards[0]["grade"] == "B"


def test_related_rule_is_b_only_and_uses_fixed_template():
    _, _, basis, _ = fixture()
    body = "제1조 보증금 반환 의무"
    basis[0]["quote_end"] = len(body)
    result = assemble_related_rules(hits=[{"segment_id": 5}],
                                    judgments=[{"segment_id": 5, "verdict": "yes"}],
                                    basis_rows=basis, segments={"5": body},
                                    enabled_sources={"law"}, max_cards=1)
    assert result.cards[0]["grade"] == "B"
    assert result.cards[0]["description"]["text"] == "관련될 수 있는 규정: 「민법」 제1조"
    assert result.cards[0]["deadline"] is None
