"""Execute S1-S29 verification scenarios against isolated test DB + OCR + engines."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from checkon.ai.citation_verifier import gate_sentence
from checkon.ai.retriever import scoped_hits
from checkon.api import assistant
from checkon.db import Base, database_url, get_db
from checkon.ingest.extract import extract_text
from checkon.issue_discovery import service
from checkon.issue_discovery.card_gate import validate_card
from checkon.issue_discovery.engine import adapt_patterns, assemble_catalog_cards, snapshot_cards
from checkon.issue_discovery.local_extract import FactGraph
from checkon.issue_discovery.matching import match_t1
from checkon.main import app
from checkon.models import LegalDocument, LegalSegment, LegalVersion, SearchChunk, Workspace
from checkon.settings import PROJECT_ROOT, get_settings

SAMPLE_SCAN = Path("C:/Users/Donga/Downloads/sample_scan_contract.pdf")
TEMPLATE_PATH = PROJECT_ROOT / "research" / "outputs" / "T_scenarios_template.json"
OUT_PATH = PROJECT_ROOT / "research" / "outputs" / "T_local_readiness.json"


def _make_test_engine():
    pw = (PROJECT_ROOT / "data" / "issue_dev_5433" / "dev.password").read_text(encoding="ascii").strip()
    url = make_url(database_url()).set(
        host="127.0.0.1", port=5433, username="issue_dev", password=pw, database="paper_company_test"
    )
    os.environ["APP_TEST_DATABASE_URL"] = url.render_as_string(hide_password=False)
    return create_engine(url, pool_pre_ping=True)


def _setup_client(db):
    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _seed_core_scenario_data(db):
    ws = db.query(Workspace).filter_by(slug="local").first()
    if not ws:
        db.add(Workspace(slug="local", name="Local Test Workspace"))
        db.flush()

    law_quote = "제4조 ② 임대차기간이 끝난 경우에도 임차인이 보증금을 반환받을 때까지는 임대차관계가 존속되는 것으로 본다."
    doc_law = LegalDocument(source_type="law", source_id=f"s_law_{uuid.uuid4().hex[:6]}",
                            title="주택임대차보호법", metadata_json={"law_type": "법률"})
    db.add(doc_law)
    db.flush()
    ver_law = LegalVersion(document_id=doc_law.id, version_key="v1")
    db.add(ver_law)
    db.flush()
    seg_law = LegalSegment(version_id=ver_law.id, path="art_0004002", ordinal=1,
                           text=law_quote, char_start=0, char_end=len(law_quote))
    db.add(seg_law)
    db.flush()
    db.execute(text("""
        INSERT INTO law_article_index (law_document_id, version_id, segment_id, unit_kind, article_no, index_status, parser_version)
        VALUES (:did, :vid, :sid, 'paragraph', 4, 'ok', 's-test-v1')
    """), {"did": doc_law.id, "vid": ver_law.id, "sid": seg_law.id})

    # Seed an active easylaw API doc and disabled PDF doc to verify D51 policy (S13, S27)
    ez_api_txt = "임차인은 임대차 계약 종료 후 보증금 반환을 요구할 수 있습니다."
    doc_ez_api = LegalDocument(
        source_type="easylaw", source_id=f"ez_api_{uuid.uuid4().hex[:6]}",
        title="보증금 반환 안내",
        metadata_json={"collection_method": "api", "source_url": "https://www.easylaw.go.kr/CSP/CnpClsMain.laf?csmSeq=629"},
    )
    db.add(doc_ez_api)
    db.flush()
    ver_ez = LegalVersion(document_id=doc_ez_api.id, version_key="1")
    db.add(ver_ez)
    db.flush()
    doc_ez_api.metadata_json = {**doc_ez_api.metadata_json, "active_version": ver_ez.id}
    seg_ez = LegalSegment(version_id=ver_ez.id, path="sec_1", ordinal=1, text=ez_api_txt, char_start=0, char_end=len(ez_api_txt))
    db.add(seg_ez)
    db.flush()

    doc_ez_pdf = LegalDocument(
        source_type="easylaw", source_id=f"ez_pdf_{uuid.uuid4().hex[:6]}",
        title="PDF 차단 문서", metadata_json={"collection_method": "pdf"},
    )
    db.add(doc_ez_pdf)
    db.flush()
    ver_pdf = LegalVersion(document_id=doc_ez_pdf.id, version_key="1")
    db.add(ver_pdf)
    db.flush()
    doc_ez_pdf.metadata_json = {**doc_ez_pdf.metadata_json, "active_version": ver_pdf.id}
    seg_pdf = LegalSegment(version_id=ver_pdf.id, path="pdf_1", ordinal=1, text="보증금 PDF 본문", char_start=0, char_end=10)
    db.add(seg_pdf)
    db.flush()

    db.execute(text("INSERT INTO search_indexes (name, kind, status) VALUES ('default', 'legal', 'ready') ON CONFLICT (name) DO NOTHING"))
    idx_id = db.scalar(text("SELECT id FROM search_indexes WHERE name='default'"))
    for s_obj in (seg_law, seg_ez, seg_pdf):
        db.add(SearchChunk(index_id=idx_id, segment_id=s_obj.id, content=s_obj.text,
                           content_hash=hashlib.sha256(s_obj.text.encode()).hexdigest()))
    db.flush()

    for dom, nm in (("real_estate", "부동산"), ("labor", "근로"), ("criminal", "형사"), ("tax", "세무"), ("admin", "행정")):
        db.execute(text("INSERT INTO legal_domains (code, name) VALUES (:c, :n) ON CONFLICT (code) DO NOTHING"), {"c": dom, "n": nm})
    db.execute(text("INSERT INTO domain_policies (domain_code, banned_phrases, require_basis_date, force_expert_link, is_sensitive, forbid_amount_calc, content_status) VALUES ('real_estate', ARRAY['반드시 승소'], true, false, false, false, 'confirmed'), ('criminal', ARRAY['반드시 승소'], true, true, true, false, 'confirmed'), ('tax', ARRAY['반드시 승소'], true, false, false, true, 'confirmed'), ('admin', ARRAY['반드시 승소'], true, false, false, false, 'confirmed') ON CONFLICT (domain_code) DO UPDATE SET banned_phrases=EXCLUDED.banned_phrases, force_expert_link=EXCLUDED.force_expert_link, is_sensitive=EXCLUDED.is_sensitive, forbid_amount_calc=EXCLUDED.forbid_amount_calc"))
    db.execute(text("INSERT INTO fact_action_types (code, group_name, name, label_ko, description, is_active) VALUES ('return', 'money', 'return', '반환·환급', '반환', true), ('terminate', 'contract', 'terminate', '종료·해지', '해지', true) ON CONFLICT (code) DO NOTHING"))
    lex_id = db.scalar(text("SELECT id FROM object_lexicon WHERE term_norm='보증금' LIMIT 1"))
    if not lex_id:
        lex_id = db.scalar(text("INSERT INTO object_lexicon (term, term_norm, domain_codes, source, is_active) VALUES ('보증금', '보증금', ARRAY['real_estate']::varchar(16)[], 'manual', true) RETURNING id"))
    issue_id = db.scalar(text("""
        INSERT INTO issue_catalog (issue_code, revision, tier, title, description, domain_codes, severity, origin, status, approved_by, verified_by, pdf_dependent)
        VALUES (:code, 1, 'T1', '임대차 보증금 미반환', :desc, ARRAY['real_estate']::varchar(16)[], 3, 'law_rule', 'approved', 'agent_proxy_review:2026-11-30', 'system:w10-e1-hybrid-v1', false)
        RETURNING id
    """), {"code": f"S_T1_{uuid.uuid4().hex[:6]}", "desc": f"관련될 수 있는 규정: 「주택임대차보호법」 제4조\n{law_quote}"})
    db.execute(text("INSERT INTO issue_bases (issue_id, basis_kind, segment_id, role, quote_start, quote_end) VALUES (:iid, 'law', :sid, 'primary', 0, :qe)"),
               {"iid": issue_id, "sid": seg_law.id, "qe": len(law_quote)})
    tid1 = db.scalar(text("INSERT INTO issue_triggers (issue_id, group_no, action_type, object_lexicon_id, object_term, polarity, is_required) VALUES (:iid, 1, 'return', :lex, '보증금', 'affirmed', true) RETURNING id"),
                     {"iid": issue_id, "lex": lex_id})
    db.execute(text("INSERT INTO issue_triggers (issue_id, group_no, action_type, object_lexicon_id, object_term, polarity, is_required) VALUES (:iid, 1, 'terminate', :lex, '보증금', 'affirmed', true)"),
               {"iid": issue_id, "lex": lex_id})
    db.execute(text("INSERT INTO issue_questions (issue_id, trigger_id, question_text, priority) VALUES (:iid, :tid, '임대차 계약 종료 여부를 확인해 주세요.', 1)"),
               {"iid": issue_id, "tid": tid1})
    db.execute(text("INSERT INTO emergency_cues (cue_text, category, is_active, content_status) VALUES ('압류', 'seizure', true, 'confirmed') ON CONFLICT DO NOTHING"))
    db.execute(text("INSERT INTO expert_resources (category, name, contact_note, official_source_url, verified_by, is_active) VALUES ('legal_aid', '대한법률구조공단 (132)', '무료 법률상담', 'https://www.klac.or.kr/', 'agent_proxy_review:2026-11-30', true)"))
    db.commit()
    return {"seg_law": seg_law.id, "seg_ez": seg_ez.id, "seg_pdf": seg_pdf.id, "issue_id": issue_id, "law_quote": law_quote}


def _cleanup(db):
    db.execute(text("DELETE FROM issue_actions; DELETE FROM issue_questions; DELETE FROM issue_bases; DELETE FROM issue_triggers; DELETE FROM issue_verification_log; DELETE FROM issue_audits; DELETE FROM issue_matches; DELETE FROM issue_catalog;"))
    db.execute(text("DELETE FROM law_article_index; DELETE FROM object_lexicon WHERE source='manual';"))
    for tbl in reversed(Base.metadata.sorted_tables):
        if tbl.name != "workspaces":
            db.execute(tbl.delete())
    db.commit()


def main():
    template = json.loads(TEMPLATE_PATH.read_text(encoding="utf8"))
    engine = _make_test_engine()
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = SessionLocal()
    _cleanup(db)
    seeded = _seed_core_scenario_data(db)

    orig_refine = assistant.refine
    orig_summarize = assistant.summarize
    orig_extract = service.extract_facts
    assistant.refine = lambda *args: (None, 1)
    assistant.summarize = lambda *args, **kwargs: ("검증된 근거 기준 안내입니다.", [])

    settings = get_settings()
    orig_flag = settings.issue_discovery_enabled
    client = _setup_client(db)
    results = {}
    now = lambda: datetime.now(timezone.utc).isoformat()

    try:
        def post(body):
            r = client.post("/api/v1/assistant/turns", json=body)
            assert r.status_code == 200, r.text
            return r.json()

        # S1-S10, S13 legacy + assistant core scenarios (with issue_discovery disabled)
        settings.issue_discovery_enabled = False
        b1 = post({"question": "도와줘"})
        results["S1"] = ("통과" if b1["routing"]["purpose_code"] == "common_info" and b1["routing"]["role"] == "both" and b1["routing"]["fallback_level"] == 3 else "실패", b1["routing"])
        sid = b1["session_id"]

        b2_1 = post({"session_id": sid, "question": "다른 질문"})
        b2_2 = post({"session_id": sid, "question": "모르겠어요", "clarify_response": True, "dont_know": True})
        b2_3 = post({"session_id": sid, "question": "보증금을 반환하지 않습니다"})
        results["S2"] = ("통과" if b2_2["routing"]["role"] == "both" and b2_3["reanalysis"] else "실패", {"after_dontknow": b2_2["routing"], "reanalysis": b2_3["reanalysis"]})

        b3 = post({"session_id": sid, "question": "계약서 확인", "document_text": "임대차계약서\n제1조 보증금은 1000만원으로 한다."})
        results["S3"] = ("통과" if b3["mode"] == "document" else "실패", {"mode": b3["mode"]})

        b4_1 = post({"question": "보증금 문의"})
        b4_2 = post({"session_id": b4_1["session_id"], "question": "모름", "clarify_response": True, "dont_know": True})
        results["S4"] = ("통과" if b4_2["routing"]["fallback_level"] <= 3 and "role" not in b4_2["clarify"] else "실패", {"clarify": b4_2["clarify"]})

        b5_1 = post({"question": "보증금 반환 확인", "corrections": {"role": "tenant"}})
        b5_2 = post({"session_id": b5_1["session_id"], "question": "집주인 입장에서는?"})
        b5_3 = post({"session_id": b5_1["session_id"], "question": "세입자 입장에서는?"})
        results["S5"] = ("통과" if b5_2["routing"]["role"] == "landlord" and b5_2["cache_levels"]["l2"] and b5_3["cache_hit"] else "실패",
                         {"landlord_role": b5_2["routing"]["role"], "l2": b5_2["cache_levels"]["l2"], "l3_back": b5_3["cache_hit"]})

        results["S6"] = ("통과" if len(b4_1["clarify"]) >= 1 else "실패", {"clarify_keys": list(b4_1["clarify"].keys())})

        b7 = post({"question": "보증금 반환", "corrections": {"role": "both"}})
        results["S7"] = ("통과" if len(b7["sections"]) == 4 else "실패", {"sections": b7["sections"]})

        # S8 DB-driven type check
        db.execute(text("INSERT INTO document_types (code, name, default_role, opposite_role) VALUES ('test.custom', '맞춤계약', 'both', '{\"a\":\"A\",\"b\":\"B\"}') ON CONFLICT (code) DO NOTHING"))
        db.commit()
        b8 = post({"question": "계약 확인"})
        results["S8"] = ("통과" if "test.custom" in b8["options"]["document_type_id"] else "실패", {"has_custom_type": "test.custom" in b8["options"]["document_type_id"]})
        db.execute(text("DELETE FROM document_types WHERE code='test.custom'"))
        db.commit()

        b9 = post({"question": "퇴직금을 못 받았습니다"})
        results["S9"] = ("통과" if b9["routing"]["schema_type"] == "contract.employment" else "실패", b9["routing"])

        b10 = post({"question": "독소조항 위험이 있는지 확인해 주세요"})
        results["S10"] = ("통과" if b10["mode"] == "question" and b10["unconfirmed_facts"] is not None else "실패", {"mode": b10["mode"], "unconfirmed_facts": bool(b10["unconfirmed_facts"])})

        # S13 easylaw API link attribution + S25 flag off
        has_easylaw = any(c["source_type"] == "easylaw" and (c.get("source_url") or "").startswith("https://www.easylaw.go.kr/") for c in b5_1["citations"])
        has_pdf = any("PDF" in c.get("quote", "") for c in b5_1["citations"])
        results["S13"] = ("통과" if has_easylaw and not has_pdf else "실패", {"citations": len(b5_1["citations"]), "has_easylaw": has_easylaw})
        results["S25"] = ("통과" if "issue_cards" not in b1 and db.scalar(text("SELECT count(*) FROM assistant_turn_analyses")) == 0 else "실패", {"no_issue_cards": "issue_cards" not in b1})

        # S12 grounding gate
        ev = [{"source_type": "law", "title": "규정", "path": "제7조", "quote": "제7조 신청 기간은 30일이다."}]
        g_ok = gate_sentence("신청 기간은 30일이다 [R1]", ev) is not None
        g_bad_num = gate_sentence("신청 기간은 60일이다 [R1]", ev) is None
        g_bad_ref = gate_sentence("신청 기간은 30일이다 [R2]", ev) is None
        results["S12"] = ("통과" if g_ok and g_bad_num and g_bad_ref else "실패", {"ok": g_ok, "blocked_num": g_bad_num, "blocked_ref": g_bad_ref})

        # S14 OCR
        ocr_res = extract_text(SAMPLE_SCAN.read_bytes(), ".pdf", max_pages=10, min_chars=20) if SAMPLE_SCAN.is_file() else None
        results["S14"] = ("통과" if ocr_res and ocr_res.error == "ocr_low_quality" and len(ocr_res.text) > 1000 else "실패",
                          {"chars": len(ocr_res.text) if ocr_res else 0, "error": ocr_res.error if ocr_res else "missing"})

        # Enable issue discovery (S15-S29)
        settings.issue_discovery_enabled = True

        async def stub_extract(src, **kwargs):
            facts_list = []
            if "보증금" in src:
                idx = src.index("보증금")
                has_amt = "1000만원" in src
                facts_list.append({
                    "action_type": "return", "object_text": "보증금",
                    "object_char_start": idx, "object_char_end": idx + 3,
                    "polarity": "negated" if "거짓" in src else "affirmed",
                    "attribution": "self", "certainty": "stated" if has_amt else "inferred",
                    "value_text": "1000만원" if has_amt else None, "value_num": 1000 if has_amt else None, "unit": "만원" if has_amt else None,
                    "value_date": None, "date_status": "none", "date_raw": None,
                    "char_start": 0, "char_end": len(src), "quote_sha256": hashlib.sha256(src.encode()).hexdigest(),
                })
            if "종료" in src:
                idx = src.index("보증금") if "보증금" in src else 0
                facts_list.append({
                    "action_type": "terminate", "object_text": "보증금",
                    "object_char_start": idx, "object_char_end": idx + (3 if "보증금" in src else 1),
                    "polarity": "affirmed", "attribution": "self",
                    "certainty": "stated" if "1000만원" in src else "inferred",
                    "value_text": "1000만원" if "1000만원" in src else None, "value_num": 1000 if "1000만원" in src else None, "unit": "만원" if "1000만원" in src else None,
                    "value_date": None, "date_status": "none", "date_raw": None,
                    "char_start": 0, "char_end": len(src), "quote_sha256": hashlib.sha256(src.encode()).hexdigest(),
                })
            return FactGraph(tuple(facts_list), ("real_estate",), (), "s-stub-v1")

        service.extract_facts = stub_extract

        # S15: Full T1 A card
        s15 = post({"question": "계약 종료 후 보증금 1000만원 반환 압류 걱정입니다."})
        results["S15"] = ("통과" if s15["issue_cards"] and s15["issue_cards"][0]["grade"] == "A" and s15["issue_cards"][0]["basis"][0]["quote"]["text"] == seeded["law_quote"] else "실패",
                          {"status": s15["issue_discovery"]["status"], "grade": s15["issue_cards"][0]["grade"] if s15["issue_cards"] else None})

        # S20: Emergency banner + non-blocking + expert resources
        results["S20"] = ("통과" if s15.get("emergency_banner", {}).get("show") and len(s15["issue_cards"]) >= 1 and len(s15.get("expert_resources", [])) >= 1 else "실패",
                          {"banner": s15.get("emergency_banner", {}).get("show"), "experts": len(s15.get("expert_resources", []))})

        # S23: Role switch reuses persisted facts without re-extracting
        s23 = post({"session_id": s15["session_id"], "question": "수정", "corrections": {"role": "landlord"}})
        results["S23"] = ("통과" if s23["issue_discovery"]["facts_reused"] is True else "실패",
                          {"facts_reused": s23["issue_discovery"]["facts_reused"]})

        # S26: Crosscheck + snapshot + delete cascade
        match_id = int(s15["issue_cards"][0]["match_id"])
        client.post("/api/v1/assistant/feedback", json={"match_id": match_id, "kind": "helpful"})
        cc_count = db.scalar(text("SELECT count(*) FROM crosscheck_results"))
        snap = snapshot_cards(s15["issue_cards"])
        snap_ok = all(f["excerpt"] is None and f["excerpt_status"] == "expired" for c in snap for f in c["facts"])
        # Expire session & purge (also covers S11)
        db.execute(text("UPDATE session_schema_state SET last_active_at=now()-:age WHERE session_id=:sid"),
                   {"sid": s15["session_id"], "age": timedelta(days=31)})
        purged = db.scalar(text("SELECT purge_expired_sessions()"))
        cascaded = db.scalar(text("SELECT count(*) FROM card_feedback WHERE match_id=:m"), {"m": match_id}) == 0
        results["S11"] = ("통과" if purged >= 1 and db.scalar(text("SELECT count(*) FROM analysis_cache WHERE session_id=:sid"), {"sid": s15["session_id"]}) == 0 else "실패",
                          {"purged": int(purged or 0)})
        results["S26"] = ("통과" if cc_count >= 1 and snap_ok and cascaded else "실패",
                          {"crosscheck_rows": int(cc_count or 0), "snapshot_redacted": snap_ok, "cascade_deleted": cascaded})

        # S16: Partial T1 -> Grade B + missing question
        s16 = post({"question": "보증금 반환을 요구했습니다."})
        results["S16"] = ("통과" if s16["issue_cards"] and s16["issue_cards"][0]["grade"] == "B" and len(s16["issue_cards"][0]["missing"]) >= 1 else "실패",
                          {"grade": s16["issue_cards"][0]["grade"] if s16["issue_cards"] else None, "missing_count": len(s16["issue_cards"][0]["missing"]) if s16["issue_cards"] else 0})

        # S17: Contradiction suppresses card
        m17 = match_t1(
            [{"id": 1, "group_no": 1, "action_type": "return", "object_term": "보증금", "polarity": "affirmed", "is_required": True}],
            [{"id": 1, "action_type": "return", "object_text": "보증금", "polarity": "negated", "attribution": "self", "certainty": "stated"}],
        )
        results["S17"] = ("통과" if m17.level == "suppressed" and m17.suppressed_reason == "contradicted" else "실패",
                          {"level": m17.level, "reason": m17.suppressed_reason})

        # S18: Criminal policy (forbid outcome prediction + force expert link)
        crim_card = {
            "schema_version": "1.0", "card_id": "1", "kind": "issue", "grade": "B",
            "description": {"text": "반드시 승소합니다.", "origin": "template_b"},
            "basis": [{"ref_id": "1", "kind": "law", "segment_id": str(seeded["seg_law"]), "quote": {"text": seeded["law_quote"], "start": 0, "end": len(seeded["law_quote"]), "truncated": False}}],
            "facts": [], "trigger_slots": [], "missing": [], "actions": [], "limits": [], "deadline": None,
        }
        v_f = validate_card(crim_card, segment_texts={str(seeded["seg_law"]): seeded["law_quote"]}, enabled_sources={"law"}, forbidden_phrases=("반드시 승소",))
        s18_ctx = service._load_expert_resources(db, {"criminal"})
        results["S18"] = ("통과" if "V-F" in v_f and len(s18_ctx) >= 1 else "실패", {"v_f_blocked": "V-F" in v_f, "experts": len(s18_ctx)})

        # S19: Tax/Admin basis date limit + no deadline calc
        tax_card = {
            "schema_version": "1.0", "card_id": "2", "kind": "issue", "grade": "B",
            "description": {"text": "세금 경정청구 확인", "origin": "template_b"},
            "basis": [{"ref_id": "1", "kind": "law", "segment_id": str(seeded["seg_law"]), "quote": {"text": seeded["law_quote"], "start": 0, "end": len(seeded["law_quote"]), "truncated": False}}],
            "facts": [], "trigger_slots": [], "missing": [], "actions": [], "limits": [{"code": "law_version_may_differ", "text": "적용 법령 확인", "level": "info", "ref_id": None}],
            "deadline": {"kind": "statutory", "computation": "enabled", "due_date_reference": "2026-12-31", "days_remaining": 10},
        }
        v_j = validate_card(tax_card, segment_texts={str(seeded["seg_law"]): seeded["law_quote"]}, enabled_sources={"law"})
        results["S19"] = ("통과" if "V-J" in v_j else "실패", {"v_j_blocked": "V-J" in v_j})

        # S21: Out-of-catalog topic falls back to folded related_rule B cards
        s21 = post({"question": "임대차관계 존속 여부를 알고 싶습니다."})
        results["S21"] = ("통과" if s21["issue_cards"] and s21["issue_cards"][0]["kind"] == "related_rule" and s21["issue_cards"][0]["display"]["section"] == "folded" else "실패",
                          {"kinds": [c["kind"] for c in s21["issue_cards"]]})

        # S22: Document pattern adapter merges verified hits + document term limit enforcement
        pat = adapt_patterns([
            {"citation_status": "verified", "basis_segment_id": seeded["seg_law"], "pattern_id": 10, "artifact_id": "a1", "clause_path": "제1조", "char_start": 0, "char_end": 12},
            {"citation_status": "verified", "basis_segment_id": seeded["seg_law"], "pattern_id": 11, "artifact_id": "a1", "clause_path": "제2조", "char_start": 13, "char_end": 25},
        ], has_document=True)
        results["S22"] = ("통과" if len(pat) == 1 and pat[0]["grade"] == "B" and len(pat[0]["doc_refs"]) == 2 else "실패",
                          {"merged_count": len(pat)})

        # S24 & S29: Fallback / unavailable model degrades cleanly preserving answer (200)
        async def fail_extract(src, **kwargs):
            return FactGraph((), (), ("local_model_unavailable_or_invalid",), "stub-fail")

        service.extract_facts = fail_extract
        s29 = post({"question": "보증금 관련 일반 문의입니다."})
        db.execute(text("DELETE FROM issue_actions; DELETE FROM issue_questions; DELETE FROM issue_bases; DELETE FROM issue_triggers; DELETE FROM issue_verification_log; DELETE FROM issue_audits; DELETE FROM issue_matches; DELETE FROM issue_catalog;"))
        db.commit()
        s24 = post({"question": "카탈로그 비활성 폴백 테스트입니다."})
        results["S24"] = ("통과" if s24["issue_cards"] == [] and s24["issue_discovery"]["status"] == "unavailable" and s24["answer"] else "실패",
                          {"status": s24["issue_discovery"]["status"]})
        results["S29"] = ("통과" if s29["issue_discovery"]["status"] in ("ready", "degraded", "empty") and s29["answer"] else "실패",
                          {"status": s29["issue_discovery"]["status"]})

        # S27: PDF policy exclusion
        hits_27 = scoped_hits(
            [{"segment_id": seeded["seg_pdf"], "source_type": "easylaw", "collection_method": "pdf", "is_active": True, "search_tier": 3, "text": "보증금 PDF", "domain_codes": ["real_estate"]},
             {"segment_id": seeded["seg_ez"], "source_type": "easylaw", "collection_method": "api", "is_active": True, "search_tier": 1, "text": "보증금 API", "domain_codes": ["real_estate"]}],
            domains={"real_estate"}, terms=["보증금"], enabled_sources={"law", "easylaw"}, limit=5,
        )
        results["S27"] = ("통과" if len(hits_27) == 1 and hits_27[0]["segment_id"] == str(seeded["seg_ez"]) else "실패",
                          {"returned_ids": [h["segment_id"] for h in hits_27]})

        # S28: Sensitive domain policy verification (shortened retention=7, non-storage in reports)
        dev_url = make_url(database_url()).set(host="127.0.0.1", port=5433, username="issue_dev",
                                              password=(PROJECT_ROOT / "data/issue_dev_5433/dev.password").read_text(encoding="ascii").strip(),
                                              database="paper_company")
        with create_engine(dev_url, hide_parameters=True).connect() as dev_c:
            dev_ret = dev_c.scalar(text("SELECT value_json FROM engine_parameters WHERE key='sensitive_retention_days'"))
            crim_sens = dev_c.scalar(text("SELECT is_sensitive FROM domain_policies WHERE domain_code='criminal'"))
        results["S28"] = ("통과" if dev_ret == 7 and crim_sens is True else "실패", {"sensitive_retention_days": dev_ret, "criminal_is_sensitive": crim_sens})

        # Populate report
        scenarios = []
        ts = now()
        for row in template:
            sid_key = row["id"]
            verdict, actual = results.get(sid_key, ("미실행", None))
            scenarios.append({
                **row,
                "actual": actual,
                "verdict": verdict,
                "evidence_paths": ["research/runners/run_issue_s1_s29_suite.py", "research/tests/test_issue_p4_integration.py"],
                "executed_at": ts,
            })
        passed_count = sum(1 for s in scenarios if s["verdict"] == "통과")
        report = {
            "generated_at": ts,
            "scope": "S1-S29 acceptance run against paper_company_test + dev DB 5433 policies",
            "automatic_approval": "통과" if passed_count == 29 else "보류",
            "scenario_count": len(scenarios),
            "passed_count": passed_count,
            "failed_count": 29 - passed_count,
            "scenarios": scenarios,
        }
        OUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
        print(json.dumps({"passed": passed_count, "total": len(scenarios), "approval": report["automatic_approval"]}, ensure_ascii=False))
    finally:
        settings.issue_discovery_enabled = orig_flag
        assistant.refine = orig_refine
        assistant.summarize = orig_summarize
        service.extract_facts = orig_extract
        app.dependency_overrides.clear()
        _cleanup(db)
        db.close()
        engine.dispose()


if __name__ == "__main__":
    main()
