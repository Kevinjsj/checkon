import importlib.util
from pathlib import Path

import pytest


SPEC = importlib.util.spec_from_file_location("issue_score", Path(__file__).resolve().parents[2] / "scripts" / "score_issue_evaluation.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def labels():
    return [
        {"input_sha256": "a", "domain": "labor", "category": "seed", "source_id": "law1", "article_no": 1,
         "facts": [{"action_type": "pay", "object_text": "임금", "polarity": "affirmed"}]},
        {"input_sha256": "b", "domain": "labor", "category": "normal", "expected_articles": []},
    ]


def test_no_response_is_counted_in_normal_denominator():
    result = module.score(labels(), [{"input_sha256": "a", "responded": True, "citation_violations": 0,
                                      "unsupported_numbers": 0, "domain": "labor", "facts": [], "bases": [
                                          {"grade": "A", "source_type": "law", "source_id": "law1", "article_no": 1}]}])
    assert result["labor"]["recall"] == 1
    assert result["labor"]["no_response"] == 1
    assert result["labor"]["normal"] == 1
    assert result["labor"]["normal_alert_rate"] == 0
    assert result["labor"]["fact_recall"] == 0


def test_unknown_output_is_rejected():
    with pytest.raises(ValueError, match="unknown"):
        module.score(labels(), [{"input_sha256": "unknown"}])
