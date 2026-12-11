"""Input-derived object candidates are bounded and source-located."""

from checkon.issue_discovery.facts import mask
from checkon.issue_discovery.local_extract import source_object_candidates


def test_particles_supply_objects_without_any_reference_labels():
    source = "계약이 끝났는데 집주인이 보증금을 돌려주지 않았습니다."
    candidates = source_object_candidates(mask(source))
    assert {"계약", "집주인", "보증금"} <= candidates
    assert all(term in mask(source) for term in candidates)


def test_masked_identifiers_are_not_object_candidates():
    source = "홍길동: 주민번호 900101-1234567을 보냈습니다."
    candidates = source_object_candidates(mask(source))
    assert "홍길동" not in candidates
    assert all("█" not in term for term in candidates)
