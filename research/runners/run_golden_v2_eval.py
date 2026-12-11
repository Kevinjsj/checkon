"""Evaluate frozen golden/v2/labels.jsonl (59 reviewed cases) against dev DB 5433 read-only."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from issue_dev_db import ROLE, ROOT
from checkon.ai.retriever import LegalRetriever
from checkon.db import database_url
from checkon.issue_discovery.card_gate import NUMBER, validate_card
from checkon.issue_discovery.engine import assemble_related_rules
from checkon.issue_discovery.local_extract import STOP_STEMS, source_object_candidates
from score_issue_evaluation import read_jsonl, score

GOLDEN_DIR = Path("golden/v2")
OUT_SCORES = Path("research/outputs/W9_evaluation_v2_scores.json")

DOMAIN_TERMS = {
    "real_estate": ("임대차", "보증금", "전세", "월세", "집", "아파트", "주택", "임차", "경매"),
    "labor": ("근로", "퇴직금", "임금", "월급", "해고", "근로자", "회사", "출산", "임신"),
    "consumer": ("소비자", "청약철회", "환불", "할부", "쇼핑몰", "중고", "통신판매"),
    "finance": ("이자", "대출", "채권추심", "대부", "과징금", "선이자"),
    "civil": ("손해", "위법", "배상", "상속", "유언", "증거보전", "집행문", "창면", "주식"),
    "criminal": ("형사", "수색", "성폭력", "추행", "녹음", "범죄피해", "고소", "체포", "영장"),
    "family": ("이혼", "입양", "가사조정", "배우자", "양부모"),
    "tax": ("세금", "세무서", "국세", "지방교육세", "환급", "소득세", "법인"),
    "admin": ("행정", "민원", "행정청", "면허증", "행정심판", "비용납부"),
}


def infer_domain(text_in: str) -> str:
    scores = {d: sum(w in text_in for w in kws) for d, kws in DOMAIN_TERMS.items()}
    best_dom, best_score = max(scores.items(), key=lambda x: (x[1], x[0]))
    return best_dom if best_score > 0 else "other"


def extract_query_terms(text_in: str) -> list[str]:
    stems = [s for s in sorted(source_object_candidates(text_in), key=lambda x: (-len(x), x)) if len(s) >= 2 and s not in STOP_STEMS]
    tokens = [t for t in re.findall(r"[가-힣]{2,12}", text_in) if t not in STOP_STEMS]
    uniq = list(dict.fromkeys([*stems, *tokens]))[:6]
    return uniq or [text_in[:40]]


def main() -> None:
    manifest = json.loads((GOLDEN_DIR / "golden_freeze.json").read_text(encoding="utf8"))
    labels_path = GOLDEN_DIR / "labels.jsonl"
    if hashlib.sha256(labels_path.read_bytes()).hexdigest() != manifest["labels_sha256"]:
        raise RuntimeError("Golden v2 labels SHA-256 mismatch")
    labels = read_jsonl(labels_path)

    url = make_url(database_url()).set(
        host="127.0.0.1", port=5433, username=ROLE,
        password=(ROOT / "dev.password").read_text(encoding="ascii").strip(),
    )
    engine = create_engine(url, hide_parameters=True)
    outputs = []
    pdf_exposures = 0

    with Session(engine) as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        if db.scalar(text("SELECT inet_server_port()")) != 5433:
            raise RuntimeError("Expected dev port 5433")
        retriever = LegalRetriever(db)
        enabled_sources = {
            r[0]
            for r in db.execute(
                text("SELECT source_type, collection_method FROM source_policy WHERE enabled_for_service")
            ).all()
            if not (r[0] == "easylaw" and r[1] != "api")
        }

        for row in labels:
            q_terms = extract_query_terms(row["input"])
            query_list = [" ".join(q_terms[:2])] if len(q_terms) > 1 else q_terms
            hits = retriever.search_ordered(query_list, limit_per_tier=5, include_easylaw=True, easylaw_limit=3)
            if any(h.source_type == "easylaw" and "pdf" in (h.path or "").lower() for h in hits):
                pdf_exposures += 1
            law_seg_ids = [h.segment_id for h in hits if h.source_type == "law"]
            bases_out = []
            citation_violations = 0
            unsupported_numbers = 0

            if law_seg_ids:
                meta_rows = db.execute(
                    text("""
                        SELECT s.id AS segment_id, s.text, v.effective_date, v.promulgated_date,
                               d.id AS document_id, d.source_id, d.title, d.metadata,
                               a.article_no, a.article_branch, a.paragraph_no, a.article_title
                        FROM legal_segments s
                        JOIN legal_versions v ON v.id = s.version_id
                        JOIN legal_documents d ON d.id = v.document_id
                        JOIN law_article_index a ON a.segment_id = s.id AND a.index_status='ok' AND a.article_no IS NOT NULL
                        WHERE d.source_type='law' AND s.id = ANY(:ids)
                    """),
                    {"ids": law_seg_ids},
                ).mappings().all()
                seg_map = {str(r["segment_id"]): str(r["text"]) for r in meta_rows}
                basis_rows = [
                    {
                        "id": f"eval-{r['segment_id']}",
                        "basis_kind": "law",
                        "segment_id": r["segment_id"],
                        "document_id": r["document_id"],
                        "role": "primary",
                        "quote_start": 0,
                        "quote_end": len(r["text"]),
                        "metadata": {
                            "law_name": r["title"] or "",
                            "law_type": str((r["metadata"] or {}).get("law_type") or "법령"),
                            "article": {
                                "no": int(r["article_no"] or 1),
                                "branch": r["article_branch"],
                                "paragraph": r["paragraph_no"],
                                "title": r["article_title"],
                            },
                            "effective_date": r["effective_date"].isoformat() if r["effective_date"] else None,
                            "promulgated_date": r["promulgated_date"].isoformat() if r["promulgated_date"] else None,
                            "scope_note": "current_version_only",
                        },
                    }
                    for r in meta_rows
                ]
                out = assemble_related_rules(
                    hits=[{"segment_id": r["segment_id"]} for r in meta_rows],
                    judgments=[{"segment_id": r["segment_id"], "verdict": "yes"} for r in meta_rows],
                    basis_rows=basis_rows,
                    segments=seg_map,
                    enabled_sources=enabled_sources,
                    max_cards=5,
                )
                meta_by_seg = {str(r["segment_id"]): r for r in meta_rows}
                for card in out.cards:
                    fails = validate_card(card, segment_texts=seg_map, enabled_sources=enabled_sources)
                    if fails:
                        if "V-D" in fails or "V-H" in fails or "V-G" in fails:
                            citation_violations += 1
                        if "V-E" in fails:
                            unsupported_numbers += 1
                        continue
                    for b in card["basis"]:
                        mr = meta_by_seg[str(b["segment_id"])]
                        bases_out.append({
                            "grade": "related_rule",
                            "source_type": "law",
                            "source_id": mr["source_id"],
                            "article_no": int(mr["article_no"]),
                            "article_branch": mr["article_branch"],
                        })
            outputs.append({
                "input_sha256": row["input_sha256"],
                "responded": True,
                "domain": infer_domain(row["input"]),
                "citation_violations": citation_violations,
                "unsupported_numbers": unsupported_numbers,
                "bases": bases_out,
            })

    summary = score(labels, outputs)
    payload = {
        "golden_version": "v2-reviewed",
        "labels_sha256": manifest["labels_sha256"],
        "total_scenarios": len(labels),
        "pdf_exposures": pdf_exposures,
        "hard_gates": {
            "citation_violations": sum(d.get("citation_violations", 0) for d in summary.values()),
            "unsupported_numbers": sum(d.get("unsupported_numbers", 0) for d in summary.values()),
            "no_response": sum(d.get("no_response", 0) for d in summary.values()),
            "pdf_exposures": pdf_exposures,
        },
        "by_domain": summary,
    }
    OUT_SCORES.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps({"total": len(labels), "hard_gates": payload["hard_gates"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
