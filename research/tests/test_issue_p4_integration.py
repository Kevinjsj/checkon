"""Integration checks for P4 issue discovery API, feedback, fact reuse, and cascade deletion."""
from __future__ import annotations

from datetime import timedelta
import hashlib
import uuid

import pytest
from sqlalchemy import text

from checkon.api import assistant
from checkon.issue_discovery import service
from checkon.issue_discovery.local_extract import FactGraph
from checkon.models import LegalDocument, LegalSegment, LegalVersion


@pytest.fixture
def p4_env(client, db_session, monkeypatch):
    if not db_session.scalar(text("SELECT to_regclass('issue_catalog') IS NOT NULL")):
        pytest.skip("Issue discovery migrations not applied in test DB.")
    monkeypatch.setattr(assistant, "refine", lambda *args: (None, 1))
    monkeypatch.setattr(assistant, "summarize", lambda *args, **kwargs: ("요약 안내입니다.", []))
    yield client, db_session


def _seed_t1_env(db, *, doc_title: str = "주택임대차보호법테스트", quote_text: str = "제4조 ② 임대차기간이 끝난 경우에도 임차인이 보증금을 반환받을 때까지는 임대차관계가 존속되는 것으로 본다."):
    doc = LegalDocument(source_type="law", source_id=f"test_{uuid.uuid4().hex[:8]}", title=doc_title, metadata_json={"law_type": "법률"})
    db.add(doc)
    db.flush()
    ver = LegalVersion(document_id=doc.id, version_key="v1")
    db.add(ver)
    db.flush()
    seg = LegalSegment(version_id=ver.id, path="art_0004002", ordinal=1, text=quote_text, char_start=0, char_end=len(quote_text))
    db.add(seg)
    db.flush()
    db.execute(text("""
        INSERT INTO law_article_index (law_document_id, version_id, segment_id, unit_kind, article_no, index_status, parser_version)
        VALUES (:did, :vid, :sid, 'paragraph', 4, 'ok', 'test-v1')
    """), {"did": doc.id, "vid": ver.id, "sid": seg.id})
    db.execute(text("INSERT INTO source_policy (source_type, collection_method, enabled_for_service) VALUES ('law', '', true) ON CONFLICT (source_type, collection_method) DO UPDATE SET enabled_for_service=true"))
    db.execute(text("INSERT INTO legal_domains (code, name) VALUES ('real_estate', '부동산') ON CONFLICT (code) DO NOTHING"))
    db.execute(text("INSERT INTO domain_policies (domain_code, banned_phrases, require_basis_date, content_status) VALUES ('real_estate', ARRAY['반드시 승소'], true, 'confirmed') ON CONFLICT (domain_code) DO NOTHING"))
    db.execute(text("INSERT INTO fact_action_types (code, group_name, name, label_ko, description, is_active) VALUES ('return', 'money', 'return', '반환·환급', '반환', true) ON CONFLICT (code) DO NOTHING"))
    db.execute(text("INSERT INTO ui_labels (code, group_name, text_ko, content_status) VALUES ('core', 'issue_card', '핵심 쟁점', 'confirmed'), ('grade', 'issue_card', '등급', 'confirmed') ON CONFLICT (code) DO NOTHING"))
    lex_id = db.scalar(text("INSERT INTO object_lexicon (term, term_norm, domain_codes, source, is_active) VALUES ('보증금', '보증금', ARRAY['real_estate']::varchar(16)[], 'manual', true) ON CONFLICT DO NOTHING RETURNING id"))
    if lex_id is None:
        lex_id = db.scalar(text("SELECT id FROM object_lexicon WHERE term_norm='보증금' LIMIT 1"))
    issue_code = f"TEST_T1_{uuid.uuid4().hex[:8]}"
    issue_id = db.scalar(text("""
        INSERT INTO issue_catalog (issue_code, revision, tier, title, description, domain_codes, severity, origin, status, approved_by, verified_by, pdf_dependent)
        VALUES (:code, 1, 'T1', '보증금 미반환', :desc, ARRAY['real_estate']::varchar(16)[], 3, 'law_rule', 'approved', 'test', 'system:test', false)
        RETURNING id
    """), {"code": issue_code, "desc": f"관련될 수 있는 규정: 「{doc_title}」 제4조\n{quote_text}"})
    db.execute(text("INSERT INTO issue_bases (issue_id, basis_kind, segment_id, role, quote_start, quote_end) VALUES (:iid, 'law', :sid, 'primary', 0, :qe)"),
               {"iid": issue_id, "sid": seg.id, "qe": len(quote_text)})
    db.execute(text("INSERT INTO issue_triggers (issue_id, group_no, action_type, object_lexicon_id, object_term, polarity, is_required) VALUES (:iid, 1, 'return', :lex, '보증금', 'affirmed', true)"),
               {"iid": issue_id, "lex": lex_id})
    db.execute(text("INSERT INTO emergency_cues (cue_text, category, is_active, content_status) VALUES ('압류', 'seizure', true, 'confirmed') ON CONFLICT DO NOTHING"))
    db.execute(text("INSERT INTO expert_resources (category, name, contact_note, official_source_url, verified_by, is_active) VALUES ('legal_aid', '대한법률구조공단', '132', 'https://www.klac.or.kr/', 'test', true)"))
    db.commit()
    return issue_id, seg.id


def test_p4_flag_off_keeps_legacy_payload(p4_env, monkeypatch):
    client, db = p4_env
    from checkon import settings as settings_mod
    monkeypatch.setattr(settings_mod.get_settings(), "issue_discovery_enabled", False)
    db.execute(text("UPDATE feature_flags SET enabled=false WHERE key='issue_discovery_enabled'"))
    db.commit()
    res = client.post("/api/v1/assistant/turns", json={"question": "전세 보증금 질문입니다."})
    assert res.status_code == 200
    body = res.json()
    assert "issue_cards" not in body
    assert db.scalar(text("SELECT count(*) FROM assistant_turn_analyses")) == 0


def test_p4_flag_on_unavailable_without_catalog(p4_env, monkeypatch):
    client, db = p4_env
    from checkon import settings as settings_mod
    monkeypatch.setattr(settings_mod.get_settings(), "issue_discovery_enabled", True)
    db.execute(text("DELETE FROM issue_actions; DELETE FROM issue_questions; DELETE FROM issue_bases; DELETE FROM issue_triggers; DELETE FROM issue_verification_log; DELETE FROM issue_audits; DELETE FROM issue_matches; DELETE FROM issue_catalog;"))
    db.commit()
    res = client.post("/api/v1/assistant/turns", json={"question": "보증금을 반환받지 못했습니다."})
    assert res.status_code == 200
    body = res.json()
    assert body["issue_cards"] == []
    assert body["issue_discovery"]["status"] == "unavailable"


def test_p4_verified_cards_reuse_feedback_and_cascade(p4_env, monkeypatch):
    client, db = p4_env
    from checkon import settings as settings_mod
    monkeypatch.setattr(settings_mod.get_settings(), "issue_discovery_enabled", True)
    db.execute(text("DELETE FROM issue_actions; DELETE FROM issue_questions; DELETE FROM issue_bases; DELETE FROM issue_triggers; DELETE FROM issue_verification_log; DELETE FROM issue_audits; DELETE FROM issue_matches; DELETE FROM issue_catalog;"))
    _seed_t1_env(db)

    calls = {"count": 0}
    question = "2026년 10월 1일 보증금 1000만원 반환 압류 걱정됩니다."

    async def fake_extract(source, **kwargs):
        calls["count"] += 1
        idx = source.index("보증금")
        val_idx = source.index("1000만원")
        return FactGraph(
            facts=({
                "action_type": "return",
                "object_text": "보증금",
                "object_char_start": idx,
                "object_char_end": idx + len("보증금"),
                "polarity": "affirmed",
                "attribution": "self",
                "certainty": "stated",
                "value_text": "1000만원",
                "value_num": 1000,
                "unit": "만원",
                "value_date": None,
                "date_status": "none",
                "date_raw": None,
                "char_start": 0,
                "char_end": len(source),
                "quote_sha256": hashlib.sha256(source.encode()).hexdigest(),
            },),
            domains=("real_estate",),
            notes=(),
            extractor_version="test-ext-v1",
        )

    monkeypatch.setattr(service, "extract_facts", fake_extract)

    r1 = client.post("/api/v1/assistant/turns", json={"question": question})
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert calls["count"] == 1
    assert b1["issue_discovery"]["status"] == "ready"
    assert len(b1["issue_cards"]) == 1
    card = b1["issue_cards"][0]
    assert card["grade"] == "A"
    assert b1["ui_labels"]["core"] == "핵심 쟁점"
    assert b1["emergency_banner"]["show"] is True
    assert len(b1["expert_resources"]) >= 1
    match_id = int(card["match_id"])

    # Feedback endpoint
    fb = client.post("/api/v1/assistant/feedback", json={"match_id": match_id, "kind": "helpful"})
    assert fb.status_code == 200
    assert db.scalar(text("SELECT count(*) FROM card_feedback WHERE match_id=:m"), {"m": match_id}) == 1

    # Role switch must reuse facts without calling extract_facts again
    sid = b1["session_id"]
    r2 = client.post("/api/v1/assistant/turns", json={"session_id": sid, "question": "수정", "corrections": {"role": "both"}})
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert calls["count"] == 1
    assert b2["issue_discovery"]["facts_reused"] is True

    # Session purge cascades cleanly to case_facts, issue_matches, card_feedback, assistant_turn_analyses
    db.execute(text("UPDATE session_schema_state SET last_active_at=now()-:age WHERE session_id=:sid"),
               {"sid": sid, "age": timedelta(days=31)})
    assert db.scalar(text("SELECT purge_expired_sessions()")) >= 1
    assert db.scalar(text("SELECT count(*) FROM assistant_turn_analyses WHERE session_id=:sid"), {"sid": sid}) == 0
    assert db.scalar(text("SELECT count(*) FROM card_feedback WHERE match_id=:m"), {"m": match_id}) == 0

    # Cleanup seeded catalog rows and M2 FKs referencing ORM legal_* tables for clean teardown
    db.execute(text("DELETE FROM issue_actions; DELETE FROM issue_questions; DELETE FROM issue_bases; DELETE FROM issue_triggers; DELETE FROM issue_verification_log; DELETE FROM issue_audits; DELETE FROM issue_matches; DELETE FROM issue_catalog;"))
    db.execute(text("DELETE FROM law_article_index; DELETE FROM object_lexicon WHERE source='manual';"))
    db.commit()
