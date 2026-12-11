"""Run offline probes for S1-S29 without claiming comprehensive acceptance."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

from pypdf import PdfReader
from checkon.ingest.extract import extract_text

from checkon.ai.citation_verifier import gate_sentence
from checkon.issue_discovery.matching import match_t1

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = Path("C:/Users/Donga/Downloads/sample_scan_contract.pdf")


def s12_probe():
    evidence = [{"source_type": "law", "title": "합성 규정", "path": "제7조",
                 "quote": "제7조 신청 기간은 30일이다."}]
    cases = [("정상", "법령상 제7조 신청 기간은 30일이다 [R1]", True),
             ("수치 오류", "신청 기간은 60일이다 [R1]", False),
             ("참조 오류", "신청 기간은 30일이다 [R2]", False)]
    observed = [{"name": name, "accepted": gate_sentence(sentence, evidence) is not None,
                 "expected": expected} for name, sentence, expected in cases]
    return {"passed": all(row["accepted"] == row["expected"] for row in observed),
            "cases": observed, "scope": "offline unit probe only"}


def s17_probe():
    trigger = [{"id": 1, "group_no": 1, "action_type": "return", "object_term": "보증금",
                "polarity": "negated", "is_required": True}]
    facts = [{"id": 1, "action_type": "return", "object_text": "보증금",
              "polarity": "affirmed", "attribution": "self", "certainty": "stated"}]
    result = match_t1(trigger, facts)
    return {"passed": result.level == "suppressed" and result.suppressed_reason == "contradicted",
            "level": result.level, "reason": result.suppressed_reason,
            "scope": "offline trigger evaluation only"}


def s14_probe():
    if not SAMPLE.is_file():
        return {"passed": False, "reason": "sample_missing", "scope": "metadata only"}
    document = PdfReader(SAMPLE)
    lengths = [len((page.extract_text() or "").strip()) for page in document.pages]
    result = extract_text(SAMPLE.read_bytes(), ".pdf", max_pages=10, min_chars=20)
    return {"passed": bool(result.text) and result.error == "ocr_low_quality",
            "metadata_valid": len(document.pages) > 0,
            "reason": result.error, "pages": len(document.pages),
            "text_layer_characters": sum(lengths), "ocr_executed": bool(result.text),
            "ocr_characters": len(result.text),
            "scope": "OCR extraction and low-quality classification; no transcription accuracy claim"}


def main():
    template = json.loads((ROOT / "research/outputs/T_scenarios_template.json").read_text(encoding="utf8"))
    if len(template) != 29 or [record["id"] for record in template] != [f"S{i}" for i in range(1, 30)]:
        raise RuntimeError("Expected complete S1-S29 template")
    probes = {"S12": s12_probe(), "S17": s17_probe(), "S14": s14_probe()}
    now = datetime.now(timezone.utc).isoformat()
    records = [{**record, "verdict": "미실행", "readiness_probe": probes.get(record["id"])}
               for record in template]
    output = {"generated_at": now, "scope": "offline readiness, not G1-G4 execution",
              "automatic_approval": "보류", "reason": "29 comprehensive scenarios unexecuted",
              "scenario_count": len(records), "offline_probe_passed": sum(
                  bool(probe["passed"]) for probe in probes.values()), "scenarios": records}
    path = ROOT / "research/outputs/T_local_readiness.json"
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps({"scenarios": len(records), "offline_probe_passed": output["offline_probe_passed"],
                      "automatic_approval": output["automatic_approval"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
