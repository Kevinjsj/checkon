import importlib.util
import json
from pathlib import Path

import pytest


SPEC = importlib.util.spec_from_file_location("issue_freeze", Path(__file__).resolve().parents[2] / "scripts" / "freeze_issue_evaluation.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_fact_label_requires_exact_input_span(tmp_path):
    base = Path(__file__).resolve().parents[2] / "golden" / "pilot-controlled-v1" / "labels.jsonl"
    rows = [json.loads(line) for line in base.read_text(encoding="utf8").splitlines()]
    rows[0]["facts"][0]["object_text"] = "원문에 없는 물건"
    source = tmp_path / "labels.jsonl"
    source.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf8")
    with pytest.raises(ValueError, match="Fact label"):
        module.freeze(source, tmp_path / "frozen")


def test_existing_controlled_labels_can_be_frozen_to_new_version(tmp_path):
    base = Path(__file__).resolve().parents[2] / "golden" / "pilot-controlled-v1" / "labels.jsonl"
    target = tmp_path / "new-version"
    module.freeze(base, target)
    manifest = json.loads((target / "golden_freeze.json").read_text(encoding="utf8"))
    assert manifest["count"] == 56
    assert manifest["fact_label_count"] == 16
