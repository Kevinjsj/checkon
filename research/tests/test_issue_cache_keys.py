from checkon.issue_discovery.cache import fact_cache_key, match_cache_key


def test_fact_key_depends_on_input_and_version():
    key = fact_cache_key("보증금을 지급했습니다", "v1")
    assert key == fact_cache_key("보증금을 지급했습니다", "v1")
    assert key != fact_cache_key("보증금을 지급했습니다", "v2")
    assert key != fact_cache_key("보증금을 반환했습니다", "v1")


def test_role_policy_and_catalog_invalidate_only_match_key():
    args = dict(facts=[{"id": 1, "action": "pay"}], user_role="tenant",
                catalog_revisions=[{"issue": 1, "revision": 1}], engine_version="v1",
                source_policy=[{"source": "law", "enabled": True}])
    key = match_cache_key(**args)
    assert key == match_cache_key(**args)
    for changed in ({"user_role": "landlord"}, {"catalog_revisions": [{"issue": 1, "revision": 2}]},
                    {"source_policy": [{"source": "law", "enabled": False}]}, {"engine_version": "v2"}):
        assert key != match_cache_key(**{**args, **changed})
