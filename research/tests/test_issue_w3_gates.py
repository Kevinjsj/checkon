from checkon.issue_discovery.w3_gates import exact_e1_claim_in_source, validate_candidate


def test_e1_quote_provenance_rejects_altered_words():
    source = "지원하려는 경우 사전에 신청하여야 한다."
    assert exact_e1_claim_in_source(source, source)
    assert not exact_e1_claim_in_source(source, "지원하려는 경우 신청하여야 한다.")


def inputs(**changes):
    baseline = dict(candidate={"origin": "law_rule", "source_segment_ids": [7], "signal_tags": ["duty"],
                               "domain_codes": ["labor"], "draft": {"tier": "T2", "quote_start": 0,
                                                                    "quote_end": 19}},
                    segment={"id": 7, "text": "사용자는 임금을 지급하여야 한다. 추가 문장", "active": True,
                             "source_type": "law", "collection_method": ""},
                    law_title="근로기준법", article_no=1, enabled_sources={("law", "")},
                    mapped_domains={"labor"}, action_codes={"pay"}, lexicon_ids={1})
    return {**baseline, **changes}


def test_law_rule_fixed_template_and_no_user_approval():
    base = inputs()
    base["candidate"]["draft"]["quote_end"] = len("사용자는 임금을 지급하여야 한다.")
    result = validate_candidate(**base)
    assert result.passed
    assert result.description.startswith("관련될 수 있는 규정: 「근로기준법」 제1조\n")


def test_quote_and_pdf_policy_fail_closed():
    base = inputs()
    base["segment"]["collection_method"] = "pdf"
    base["candidate"]["draft"]["source_quote"] = "다른 문장"
    result = validate_candidate(**base)
    assert {"V1", "V2"} <= set(result.failures)


def test_trigger_domain_duplicate_action_and_phrase_checks():
    base = inputs()
    base["candidate"]["draft"].update(tier="T1", triggers=[{"action_type": "invented",
                                                                 "object_lexicon_id": 999,
                                                                 "is_required": True}],
                                        actions=[{"text": "바로 3일 안에 지급", "basis_segment_id": 99}])
    base["candidate"]["domain_codes"] = ["tax"]
    result = validate_candidate(**{**base, "existing_primary_ids": [7], "banned_phrases": ["관련될 수 있는 규정"]})
    assert {"V3", "V4", "V5", "V6", "V7", "V8"} <= set(result.failures)


def test_free_description_and_l3_conflict_rejected():
    base = inputs()
    base["candidate"]["draft"]["description"] = "모델이 쓴 문장"
    other = {"source_segment_ids": [7], "domain_codes": ["criminal"], "severity": 3}
    result = validate_candidate(**{**base, "other_candidates": [other]})
    assert {"L3", "L4"} <= set(result.failures)


def test_proviso_truncation_blocked():
    base = inputs()
    base["segment"]["text"] = "사용자는 임금을 지급하여야 한다. 다만, 특별한 사정이 있는 경우는 제외한다."
    base["candidate"]["draft"]["quote_end"] = len("사용자는 임금을 지급하여야 한다.")
    result = validate_candidate(**base)
    assert "L4_proviso_truncated" in result.failures


def test_settings_rejects_gemini_model_spaces():
    from checkon.settings import Settings
    s = Settings(gemini_api_key="test-key", gemini_model="Gemini 3.5 Flash Lite")
    assert any("공백" in err for err in s.provider_config_errors("gemini"))
