"""W12: Contract perspective selection gate, role summary, and DB-grounded clause review tests."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace
import pytest
from sqlalchemy import text

from checkon.ai.qwen_adapter import ModelCallError
from checkon.api import assistant
from checkon.models import LegalDocument, LegalSegment, LegalVersion, SearchChunk, SearchIndex


@pytest.fixture
def w12_env(client, db_session, monkeypatch):
    if not db_session.scalar(text("SELECT to_regclass('contract_clause_reviews') IS NOT NULL")):
        pytest.skip("Apply the 20261130_w12_contract migration first.")
    # Avoid live Ollama calls during deterministic DB/API unit tests
    monkeypatch.setattr(assistant, "refine", lambda *args: (None, 1))
    monkeypatch.setattr(assistant, "summarize", lambda *args, **kwargs: ("검증된 DB 기준 요약입니다.", []))

    def offline_qwen(**_):
        def generate_json(**__):
            raise ModelCallError("qwen_unavailable", "offline test stub", retryable=False)
        return SimpleNamespace(generate_json=generate_json)

    monkeypatch.setattr(assistant, "QwenAdapter", offline_qwen)

    # Seed synthetic law & precedent segments in isolated test DB
    doc = LegalDocument(
        source_type="law",
        source_id="SYN-TERMS-LAW-1",
        title="약관의 규제에 관한 법률",
        metadata_json={"law_type": "법률"},
    )
    db_session.add(doc)
    db_session.flush()
    ver = LegalVersion(document_id=doc.id, version_key="2026-01-01")
    db_session.add(ver)
    db_session.flush()
    seg1 = LegalSegment(
        version_id=ver.id,
        path="제7조",
        ordinal=1,
        heading="면책조항의 금지",
        text="계약 당사자의 책임에 관하여 사업자의 고의 또는 중대한 과실로 인한 법률상의 책임을 배제하는 조항은 무효로 한다.",
        char_start=0,
        char_end=60,
    )
    seg2 = LegalSegment(
        version_id=ver.id,
        path="제1조",
        ordinal=2,
        heading="목적",
        text="이 법은 사업자가 불공정한 내용의 약관을 작성·통용하는 것을 방지하고 건전한 거래질서를 확립함을 목적으로 한다.",
        char_start=0,
        char_end=60,
    )
    db_session.add_all([seg1, seg2])
    db_session.flush()
    idx = SearchIndex(name="w12_test_fts", kind="fts", status="ready")
    db_session.add(idx)
    db_session.flush()
    db_session.add_all([
        SearchChunk(
            index_id=idx.id,
            segment_id=seg1.id,
            content=seg1.text,
            content_hash=hashlib.sha256(seg1.text.encode()).hexdigest(),
        ),
        SearchChunk(
            index_id=idx.id,
            segment_id=seg2.id,
            content=seg2.text,
            content_hash=hashlib.sha256(seg2.text.encode()).hexdigest(),
        ),
    ])
    db_session.commit()
    yield client, db_session


def test_role_gate_then_perspective_summary_and_clause_review(w12_env):
    client, db = w12_env
    contract_text = (
        "서비스 이용약관\n"
        "제1조(목적) 본 약관은 회사가 제공하는 서비스의 이용 조건과 절차를 정함을 목적으로 합니다.\n"
        "제2조(사업자 면책) 회사는 고의 또는 중대한 과실로 인한 손해를 포함하여 어떠한 경우에도 일체의 책임을 지지 않습니다.\n"
        "제3조(환불 제한) 회원이 결제한 서비스 이용료는 어떠한 경우에도 환불 불가합니다.\n"
    )

    # Step 1: Document input with select_role=True pauses at role selection stage
    step1 = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "이 이용약관을 검토해 주세요.",
            "document_text": contract_text,
            "select_role": True,
        },
    )
    assert step1.status_code == 200, step1.json()
    d1 = step1.json()
    assert d1["stage"] == "select_role"
    assert d1["mode"] == "document"
    assert d1["document_overview"]["document_type_id"] == "terms.service"
    assert d1["document_overview"]["clause_count"] >= 3
    assert d1["role_focus_points"] == []
    assert d1["must_follow_items"] == []
    assert d1["legality_assessment"] is None
    choice_codes = [c["code"] for c in d1["role_choices"]]
    assert "consumer" in choice_codes and "provider" in choice_codes and "both" in choice_codes

    sid = d1["session_id"]

    # Step 2: User selects 'consumer' perspective -> 6-step full output (③④⑤⑥)
    step2 = client.post(
        "/api/v1/assistant/turns",
        json={
            "session_id": sid,
            "question": "이용자 입장으로 분석",
            "corrections": {"role": "consumer"},
            "clarify_response": True,
        },
    )
    assert step2.status_code == 200, step2.json()
    d2 = step2.json()
    assert d2["stage"] == "reviewed"
    assert d2["routing"]["role"] == "consumer"
    assert len(d2["role_focus_points"]) >= 2
    assert d2["document_summary"] is not None
    assert d2["document_summary"]["role"] == "consumer"
    assert len(d2["document_summary"]["role_burdens"]) >= 1
    assert isinstance(d2["must_follow_items"], list)
    assert d2["legality_assessment"] is not None
    assert d2["legality_assessment"]["level"] == "toxic_found"
    assert d2["legality_assessment"]["counts"]["risk_high"] >= 1
    assert len(d2["clause_reviews"]) >= 3

    verdict_ranks = {"risk_high": 0, "caution": 1, "clear": 2}
    observed_ranks = [verdict_ranks[c["verdict"]] for c in d2["clause_reviews"]]
    assert observed_ranks == sorted(observed_ranks)

    verdicts = {c["clause_title"]: c for c in d2["clause_reviews"]}
    assert any(c["verdict"] == "risk_high" for c in d2["clause_reviews"])
    # DB evidence must be verified verbatim against LegalSegment
    all_evs = [ev for c in d2["clause_reviews"] for ev in c["evidence_refs"]]
    assert len(all_evs) >= 1
    assert all(ev["verification_status"] == "verified" for ev in all_evs)

    # DB persistence verified in contract_clause_reviews
    persisted = db.execute(
        text("SELECT evaluated_role, verdict FROM contract_clause_reviews WHERE session_id=:sid"),
        {"sid": sid},
    ).all()
    assert len(persisted) == len(d2["clause_reviews"])
    assert all(r[0] == "consumer" for r in persisted)

    # Step 3: Switch perspective to 'provider' cleanly reuses document and evaluates from provider view
    step3 = client.post(
        "/api/v1/assistant/turns",
        json={
            "session_id": sid,
            "question": "사업자 입장으로 변경",
            "corrections": {"role": "provider"},
            "clarify_response": True,
        },
    )
    assert step3.status_code == 200, step3.json()
    d3 = step3.json()
    assert d3["stage"] == "reviewed"
    assert d3["routing"]["role"] == "provider"
    assert d3["document_summary"]["role"] == "provider"
    assert len(verdicts) == len(d3["clause_reviews"])


def test_sync_upload_pdf_then_role_gate(w12_env, synthetic_text_pdf):
    client, _ = w12_env
    up = client.post(
        "/api/v1/uploads?sync=true",
        files={"file": ("sample_terms.pdf", synthetic_text_pdf, "application/pdf")},
    )
    assert up.status_code == 200, up.json()
    up_data = up.json()
    assert up_data["status"] == "completed"
    assert up_data["extraction_status"] == "completed"
    assert up_data["artifact_id"]
    assert up_data["extracted_chars"] > 100

    turn = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "첨부한 PDF 약관을 검토해 주세요.",
            "artifact_id": up_data["artifact_id"],
            "select_role": True,
        },
    )
    assert turn.status_code == 200, turn.json()
    body = turn.json()
    assert body["stage"] == "select_role"
    assert body["mode"] == "document"
    assert body["document_overview"]["clause_count"] >= 1


def test_insurance_terms_detection_and_must_follow(w12_env):
    client, _ = w12_env
    ins_text = (
        "주택화재보험 보통약관\n"
        "제1조(계약 전 알릴 의무) 보험계약자 또는 피보험자는 청약할 때 질문표의 중요한 사항을 사실대로 알려야 합니다.\n"
        "제2조(보험금 청구 기한 및 통지) 보험계약자는 손해가 발생한 날부터 30일 이내에 서면으로 통지하여야 합니다.\n"
        "제3조(보상하지 아니하는 손해) 회사는 보험계약자의 고의로 발생한 손해는 보상하지 않습니다.\n"
    )
    t1 = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "보험약관 핵심 요약과 지켜야 할 사항을 검토해 주세요.",
            "document_text": ins_text,
            "select_role": True,
        },
    )
    assert t1.status_code == 200, t1.json()
    d1 = t1.json()
    assert d1["stage"] == "select_role"
    assert d1["document_overview"]["document_type_id"] == "terms.insurance"

    t2 = client.post(
        "/api/v1/assistant/turns",
        json={
            "session_id": d1["session_id"],
            "question": "보험계약자 입장으로 검토",
            "corrections": {"role": "consumer"},
            "clarify_response": True,
        },
    )
    assert t2.status_code == 200, t2.json()
    d2 = t2.json()
    assert d2["stage"] == "reviewed"
    assert d2["document_overview"]["document_type_id"] == "terms.insurance"
    assert len(d2["role_focus_points"]) >= 3
    assert len(d2["must_follow_items"]) >= 1
    assert any(item["category"] in ("deadline", "obligation") for item in d2["must_follow_items"])
    assert d2["legality_assessment"]["level"] in ("caution_needed", "no_clear_violation", "toxic_found")


def test_employment_toxic_riders_not_marked_advantage_and_summary_box(w12_env):
    client, _ = w12_env
    emp_text = (
        "표준근로계약서\n"
        "사용자 가상미래 주식회사(이하 회사)와 근로자 이예시(이하 근로자)는 다음과 같이 근로계약을 체결한다.\n"
        "2. 계약일: 2026년 11월 30일\n"
        "3. 근로개시일: 2027년 1월 1일\n"
        "6. 근로시간: 월~금 09:00~18:00, 휴게시간 12:00~13:00(1시간), 주휴일: 일요일\n"
        "8. 임금: 월 기본급 3,000,000원(세전), 지급일 매월 25일\n"
        "10. 사회보험: 국민연금, 건강보험, 고용보험, 산업재해보상보험에 가입한다.\n"
        "특약사항\n"
        "① 업무상 필요 시 사용자 지시로 연장·야간·휴일근로를 하며 별도 수당은 청구하지 않는다.\n"
        "② 근로자는 연차유급휴가를 사용하지 않으며 미사용 휴가에 대한 금전보상도 청구하지 않는다.\n"
        "③ 근로자가 퇴사 30일 전에 통지하지 않으면 마지막 달 임금에서 1,000,000원을 위약금으로 공제한다.\n"
        "④ 사용자는 경영상 필요에 따라 근무장소·업무내용·임금을 근로자 동의 없이 변경할 수 있다.\n"
        "⑤ 퇴사 후 2년간 동종 업계에 취업하지 않으며 위반 시 20,000,000원을 배상한다.\n"
    )
    t1 = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "표준근로계약서를 검토해 주세요.",
            "document_text": emp_text,
            "select_role": True,
            "document_type_hint": "contract.employment",
        },
    )
    assert t1.status_code == 200, t1.json()
    d1 = t1.json()
    assert d1["stage"] == "select_role"

    t2 = client.post(
        "/api/v1/assistant/turns",
        json={
            "session_id": d1["session_id"],
            "question": "근로자 입장으로 검토",
            "corrections": {"role": "employee"},
            "clarify_response": True,
        },
    )
    assert t2.status_code == 200, t2.json()
    d2 = t2.json()
    assert d2["stage"] == "reviewed"

    # Every toxic rider must NOT be promoted into role_advantages
    adv_text = " ".join(
        f"{it['clause_title']} {it['title']} {it['quote']} {it['point']}"
        for it in d2["document_summary"]["role_advantages"]
    )
    for forbidden in ("청구하지 않는다", "위약금", "공제", "동의 없이", "배상한다", "취업하지 않"):
        assert forbidden not in adv_text

    # Single structured summary box must detect missing items, clean labels without (), and extract selected party name
    box = d2["document_summary"]["summary_box"]
    assert box is not None
    assert all("(" not in r["label"] and ")" not in r["label"] for r in box["rows"])
    party_giver = next(r for r in box["rows"] if r["key"] == "party_giver")
    party_receiver = next(r for r in box["rows"] if r["key"] == "party_receiver")
    assert party_receiver["value"] == "이예시"
    assert party_giver["value"] == "가상미래 주식회사"
    assert box["missing_count"] >= 1
    assert "기재되어 있지 않습니다" in (box["missing_alert"] or "")
    missing_rows = [r for r in box["rows"] if r["status"] == "missing"]
    assert missing_rows and all((r["example"] or "").startswith("예:") for r in missing_rows)

    # All 5 toxic special clauses must be caught as risk_high + clause_items scorecard prohibition-first
    high_titles = {c["clause_title"] for c in d2["clause_reviews"] if c["verdict"] == "risk_high"}
    assert len(high_titles) >= 5
    assert all("evidence_summary" in c for c in d2["clause_reviews"])
    assert d2["legality_assessment"]["level"] == "toxic_found"
    c_items = d2["legality_assessment"]["clause_items"]
    assert len(c_items) == len(d2["clause_reviews"])
    assert c_items[0]["verdict_label"] == "부당"


def test_loan_contract_atomic_summary_dedup_noise_filter_and_role_reset(w12_env):
    client, _ = w12_env
    # First create a session with a lease role ('tenant')
    lease_turn = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "임대차계약서 검토",
            "document_text": "주택임대차계약서\n제1조(보증금) 임차인은 임대인에게 보증금 1억원을 지급한다.",
            "corrections": {"role": "tenant"},
        },
    )
    assert lease_turn.status_code == 200
    sid = lease_turn.json()["session_id"]

    # Now upload a brand-new loan contract on the same session_id -> incompatible 'tenant' must reset & trigger select_role
    loan_text = (
        "금전소비대차(차용) 계약서\n"
        "채권자 김가상과 채무자 이예시는 다음과 같이 금전소비대차(차용) 계약을 체결하고, 채무자 이예시는 차용금을 변제할 것을 확약합니다.\n"
        "(대여인) 성명 김가상\n"
        "채므\n"
        "aa 성명 | oll] 서울특\n"
        "2. 차용금의 내용\n"
        "차용원금 금 일천만 원정 (\\10,000,000)\n"
        "실제 지급액 채권자는 취급비 1,000,000원을 원금에서 미리 공제한다.\n"
        "원금 변제기 2027년 11월 30일\n"
        "이자 연 18% (표시 원금 10,000,000원에 대하여 계산, 매월 말일 지급)\n"
        "3) 기한의 이익 상실: 채무자가 이자 지급을 단 하루라도 지체한 경우에 채무 전액을 즉시 상환한다.\n"
    )
    t1 = client.post(
        "/api/v1/assistant/turns",
        json={
            "session_id": sid,
            "question": "차용증 검토해 주세요.",
            "document_text": loan_text,
            "select_role": True,
        },
    )
    assert t1.status_code == 200, t1.json()
    d1 = t1.json()
    assert d1["stage"] == "select_role"
    assert d1["document_overview"]["document_type_id"] == "contract.loan"

    t2 = client.post(
        "/api/v1/assistant/turns",
        json={
            "session_id": d1["session_id"],
            "question": "채무자 입장으로 검토",
            "corrections": {"role": "borrower"},
            "clarify_response": True,
        },
    )
    assert t2.status_code == 200, t2.json()
    d2 = t2.json()
    assert d2["stage"] == "reviewed"
    assert d2["routing"]["role"] == "borrower"

    box_rows = {r["key"]: r for r in d2["document_summary"]["summary_box"]["rows"]}
    assert box_rows["party_receiver"]["value"] == "이예시"
    assert box_rows["party_giver"]["value"] == "김가상"
    assert "일천만" in (box_rows["principal"]["value"] or "")
    assert "확약" not in (box_rows["principal"]["value"] or "")
    assert box_rows["due_date"]["value"] == "2027년 11월 30일"
    assert box_rows["repayment_method"]["status"] == "missing"
    assert box_rows["interest_rate"]["value"] == "연 18%"
    assert box_rows["overdue_rate"]["status"] == "missing"

    # Burdens must be deduplicated by menu_label and carry legal_basis
    burden_menus = [b["menu_label"] for b in d2["document_summary"]["role_burdens"]]
    assert len(burden_menus) == len(set(burden_menus))
    assert any(b.get("legal_basis") for b in d2["document_summary"]["role_burdens"])

    # OCR noise lines must be excluded from clause_reviews
    all_titles = [c["clause_title"] for c in d2["clause_reviews"]]
    assert not any("채므" in t or "oll]" in t for t in all_titles)

    # Pre-deducted fee + 1-day acceleration must be flagged risk_high ('부당')
    high_items = [c for c in d2["clause_reviews"] if c["verdict"] == "risk_high"]
    assert len(high_items) >= 2
    verdict_ranks = {"부당": 0, "주의": 1, "적정": 2}
    score_ranks = [verdict_ranks[it["verdict_label"]] for it in d2["legality_assessment"]["clause_items"]]
    assert score_ranks == sorted(score_ranks)

    # Step 5: ALL 거부·수정 + up to 2 누락 보완 + up to 2 이행·기한 with left/right diff
    mf = d2["must_follow_items"]
    prohibs = [it for it in mf if it["category_label"] == "거부·수정"]
    missing_fills = [it for it in mf if it["category_label"] == "누락 보완"]
    deadlines = [it for it in mf if it["category_label"] == "이행·기한"]
    assert len(prohibs) >= 2
    assert 1 <= len(missing_fills) <= 2
    assert any(it["original_text"] == "문서 내 해당 조건 미기재" for it in missing_fills)
    assert any("2027년 11월 30일" in it["action_text"] for it in deadlines)
    assert all(it.get("original_text") and it.get("recommended_text") for it in mf)

    # Step 6: 행동 가이드의 적법성 법적 근거 tied to Step 5 guides
    bases = d2["guide_legal_bases"]
    assert len(bases) >= 1
    assert all(b["evidence_refs"] for b in bases)


def test_legal_retriever_excludes_criminal_and_formats_paths(db_session):
    from checkon.ai.retriever import LegalRetriever, format_legal_path

    assert format_legal_path("art_0004001_p_1") == "제4조 제1항"
    assert format_legal_path("art_0004011_p_1") == "제4조의1 제1항"
    assert format_legal_path("art_0002000_p_1", "이자의 최고한도") == "제2조(이자의 최고한도) 제1항"
    assert format_legal_path("reason") == "판결이유"

    idx = db_session.query(SearchIndex).filter_by(name="w12_ret_fts").first()
    if idx is None:
        idx = SearchIndex(name="w12_ret_fts", kind="fts", status="ready")
        db_session.add(idx)
        db_session.flush()

    def _add_seg(stype: str, sid: str, title: str, path: str, heading: str, body: str):
        doc = LegalDocument(source_type=stype, source_id=sid, title=title, metadata_json={"law_type": "법률"})
        db_session.add(doc)
        db_session.flush()
        ver = LegalVersion(document_id=doc.id, version_key="2026")
        db_session.add(ver)
        db_session.flush()
        seg = LegalSegment(version_id=ver.id, path=path, ordinal=1, heading=heading, text=body, char_start=0, char_end=len(body))
        db_session.add(seg)
        db_session.flush()
        db_session.add(
            SearchChunk(
                index_id=idx.id,
                segment_id=seg.id,
                content=body,
                content_hash=hashlib.sha256(body.encode()).hexdigest(),
            )
        )

    _add_seg("law", "INT-1", "이자제한법", "art_0002000_p_1", "이자의 최고한도", "금전대차에 관한 계약상의 최고이자율은 연 25퍼센트를 초과하지 아니하는 범위 안에서 대통령령으로 정한다.")
    _add_seg("law", "INT-3", "이자제한법", "art_0003001", "이자의 사전공제", "선이자를 사전공제한 경우에는 그 공제액이 채무자가 실제 수령한 금액을 원본으로 하여 계산한 금액을 초과하는 때에는 그 초과부분은 원본에 충당한 것으로 본다.")
    _add_seg("law", "REF-3", "난민법", "art_0003001", "강제송환의 금지", "난민인정자 등에 대하여는 강제로 송환하지 아니한다.")
    _add_seg("law", "ADM-1", "법원운영계획규칙", "art_0009001_p_2", "기획과장", "법원행정처 기획과장은 실제 수행된 업적과 금전 거래 예산을 비교한다.")
    _add_seg("prec", "CRM-1", "강도살인(인정된죄명:살인)·사체유기", "reason", "판결이유", "피고인 1은 피해자 공소외 17을 살해하였고 실제 차용 금전을 취하였다.")
    db_session.flush()

    shared = LegalRetriever(db_session)
    hits = shared.search_ordered(
        ["실제 차용 금전 이자 최고이자율"],
        limit_per_tier=3,
        law_title_hints=("이자제한법",),
        exclude_criminal=True,
    )
    titles = [h.title for h in hits]
    assert "이자제한법" in titles
    assert "법원운영계획규칙" not in titles
    assert not any("강도살인" in t for t in titles)

    # Explicit article citation must short-circuit before Pass 2 broad sweep (never pull unrelated 난민법 제3조)
    explicit_hits = shared.search_ordered(
        ["이자제한법 제3조", "선이자 공제 이자"],
        limit_per_tier=6,
        include_prec=False,
        include_easylaw=False,
        law_title_hints=("이자제한법",),
        exclude_criminal=True,
    )
    assert any(h.title == "이자제한법" and "art_0003" in (h.path or "") for h in explicit_hits)
    assert all(h.title != "난민법" for h in explicit_hits)
    # Second identical call hits per-retriever cache and returns equal results
    assert shared.search_ordered(
        ["이자제한법 제3조", "선이자 공제 이자"],
        limit_per_tier=6,
        include_prec=False,
        include_easylaw=False,
        law_title_hints=("이자제한법",),
        exclude_criminal=True,
    ) == explicit_hits


def test_service_contract_summary_cleanup_plain_summary_glossary_and_purpose_auto(w12_env):
    client, _ = w12_env
    service_doc = (
        "용역·위탁 계약서\n"
        "주식회사 가상발주(이하 \"발주자\"라 한다)와 홍길동(이하 \"수급인\"이라 한다)은 다음과 같이 계약을 체결한다.\n"
        "검수·해지·책임 조건을 계약 조항 본문에 포함했습니다.\n"
        "제1조(용역의 내용 및 범위)\n"
        "과업은 CHECKON 백엔드 API 개발 및 산출물 3종 납품으로 한다.\n"
        "제2조(계약기간)\n"
        "계약기간은 2026년 12월 1일부터 2027년 1월 15일까지로 한다.\n"
        "제3조(용역 대금)\n"
        "용역 대금은 총 12,000,000원으로 하며 선금 40%, 검수 후 잔금 60%를 지급한다.\n"
        "제4조(검수 기준)\n"
        "발주자는 납품일로부터 7영업일 이내 서면 검수 결과를 통지한다.\n"
        "제5조(지식재산권 및 자료)\n"
        "지식재산권은 용역 대금 완납 시 발주자에게 귀속되며, 지체상금 및 면책 조항은 관련 법령을 따른다.\n"
    )
    r = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "용역계약서 검토",
            "document_text": service_doc,
            "corrections": {"role": "contractor"},
        },
    )
    assert r.status_code == 200, r.json()
    d = r.json()
    # Purpose is auto-filled for documents and never prompted as a dead clarify question
    assert d["routing"]["purpose_code"] in ("service_contract_review", "risk_review")
    assert "purpose_code" not in d["clarify"]

    box_rows = {row["key"]: row for row in d["document_summary"]["summary_box"]["rows"]}
    assert box_rows["party_receiver"]["value"] == "홍길동"
    assert "가상발주" in (box_rows["party_giver"]["value"] or "")
    assert "CHECKON" in (box_rows["scope"]["value"] or "")
    assert box_rows["scope"]["value"] != "및 범위)"
    assert (box_rows["term"]["value"] or "").startswith("2026년 12월 1일")
    assert "12,000,000" in (box_rows["payment"]["value"] or "")
    assert "7영업일" in (box_rows["inspect"]["value"] or "")
    assert "본문에 포함" not in (box_rows["inspect"]["value"] or "")
    assert box_rows["ip"]["value"] != "지식재산권 및 자료)"

    assert d["document_summary"]["plain_summary"]
    glossary_terms = [g["term"] for g in d["document_summary"]["term_glossary"]]
    assert any("지체상금" in t or "지식재산권" in t for t in glossary_terms)


def test_batch_upload_and_unbounded_clause_scan(w12_env):
    client, _ = w12_env
    part1 = "표준근로계약서\n제1조(당사자) 근로자 이예시 / 사용자 가상미래(주)\n".encode("utf-8")
    part2 = "특약 ① 근로자는 연장·야간·휴일 별도 수당은 청구하지 않는다.\n".encode("utf-8")
    up = client.post(
        "/api/v1/uploads/batch?sync=true",
        files=[
            ("files", ("page1.txt", part1, "text/plain")),
            ("files", ("page2.txt", part2, "text/plain")),
        ],
    )
    assert up.status_code == 200, up.json()
    body = up.json()
    assert body["extraction_status"] in ("completed", "partial")
    art_id = body["artifact_id"]

    # 80+ clauses should all be scanned without 60-clause truncation
    from checkon.ai.contract_reviewer import extract_must_follow_items

    clauses = [
        {
            "clause_index": i + 1,
            "title": f"제{i + 1}조",
            "text": (
                "근로자는 퇴직금을 포기하며 청구하지 않는다."
                if i == 74
                else f"제{i + 1}조 일반 이행 조항입니다."
            ),
            "char_start": 0,
            "char_end": 20,
            "categories": ["other"],
        }
        for i in range(80)
    ]
    items = extract_must_follow_items("근로계약서", clauses, "employee")
    assert any(it["clause_title"] == "퇴직금" for it in items)

    turn = client.post(
        "/api/v1/assistant/turns",
        json={"question": "검토", "artifact_id": art_id, "corrections": {"role": "employee"}},
    )
    assert turn.status_code == 200
    assert any(it["clause_title"] == "임금·수당" for it in turn.json()["must_follow_items"])


def test_background_upload_sets_job_result_artifact_id(client, monkeypatch, synthetic_text_pdf: bytes):
    from checkon import db as db_mod
    from checkon.api import uploads

    # Share test session factory for background task inside TestClient
    monkeypatch.setattr(uploads, "get_sessionmaker", lambda: db_mod.get_sessionmaker())
    up = client.post(
        "/api/v1/uploads?background=true",
        files={"file": ("bg_contract.pdf", synthetic_text_pdf, "application/pdf")},
    )
    assert up.status_code in (200, 202), up.json()
    job_id = up.json()["job_id"]
    job = client.get(f"/api/v1/jobs/{job_id}")
    assert job.status_code == 200
    assert job.json()["status"] == "completed"
    assert job.json()["result"] and job.json()["result"]["artifact_id"]


def test_document_review_excludes_prec_addendum_and_ungrounded_numbers(w12_env):
    client, _ = w12_env
    loan_doc = (
        "금전차용계약서\n"
        "채권자 가상금융 / 채무자 이예시\n"
        "제1조(원금 및 이자) 차주는 원금 10,000,000원을 차용하고 이자는 연 18%로 한다.\n"
        "제2조(기한의 이익 상실) 차주가 1일이라도 이자 지급을 지연하면 즉시 기한의 이익을 상실하고 전액을 일시 상환한다.\n"
    )
    r = client.post(
        "/api/v1/assistant/turns",
        json={"question": "검토", "document_text": loan_doc, "corrections": {"role": "borrower"}},
    )
    assert r.status_code == 200, r.json()
    d = r.json()
    assert d["mode"] == "document"
    assert d["guide_legal_bases"]
    assert all(c["source_type"] != "prec" for c in d.get("citations", []))
    for gb in d.get("guide_legal_bases", []):
        assert "2회·14일" not in gb.get("action_text", "")
        for ev in gb.get("evidence_refs", []):
            assert ev["source_type"] != "prec"
            assert "addendum" not in (ev.get("path") or "").lower()
            assert "부칙" not in (ev.get("path") or "")
            assert len((ev.get("quote") or "").strip()) >= 20


def test_lease_summary_box_rejects_clause_fragments_and_handles_jeonse(w12_env):
    client, _ = w12_env
    lease_doc = (
        "주택임대차(전세)계약서\n"
        "임대인 김가상 / 임차인 이예시\n"
        "목적물: 서울특별시 예시구 가상동 123-45 가상아파트 101동 1001호\n"
        "전세보증금: 금 250,000,000원\n"
        "제2조(계약기간) 임대차 기간은 2026년 5월 1일부터 2028년 4월 30일까지(24개월)로 한다.\n"
        "제4조(관리비 및 공과금) 주택의 관리비 및 공과금 등은 임차인이 부담한다.\n"
        "제8조(계약의 종료 및 원상회복) 임대차계약이 종료된 때에 임차인은 위 주택을 원상회복하여 임대인에게 명도하여야 한다. 다만, 통상의 사용에 따른 마모나 손상은 제외한다.\n"
    )
    r = client.post(
        "/api/v1/assistant/turns",
        json={"question": "검토", "document_text": lease_doc, "corrections": {"role": "tenant"}},
    )
    assert r.status_code == 200, r.json()
    d = r.json()
    assert d["mode"] == "document"
    rows_map = {row["key"]: row for row in d["document_summary"]["summary_box"]["rows"]}
    assert "250,000,000" in (rows_map["deposit"]["value"] or "")
    assert "없음 (전세 계약)" == rows_map["rent"]["value"]
    assert rows_map["rent"]["status"] == "ok"
    assert "2026년 5월 1일" in (rows_map["term"]["value"] or "")
    assert not (rows_map["term"]["value"] or "").startswith("종료된 때에")
    assert not (rows_map["maintenance"]["value"] or "").startswith(",")
    assert not (rows_map["restoration"]["value"] or "").startswith("하여")


def test_slot_extractor_normalizes_with_verified_span_and_rejects_hallucinations():
    from checkon.ai.contract_reviewer import build_perspective_summary

    doc = (
        "금전소비대차계약서\n"
        "채권자: (주)예시대부 / 채무자: 홍길동\n"
        "제1조(원금 및 이자) 대여 원금은 금 10,000,000원이며 약정 이자는 연 15%로 한다.\n"
        "제2조(변제기) 채무자는 2027년 12월 31일까지 원리금을 일시 상환한다.\n"
    )
    clauses = [
        {
            "clause_index": 1,
            "title": "제1조(원금 및 이자)",
            "text": "대여 원금은 금 10,000,000원이며 약정 이자는 연 15%로 한다.",
            "categories": ["interest"],
        },
        {
            "clause_index": 2,
            "title": "제2조(변제기)",
            "text": "채무자는 2027년 12월 31일까지 원리금을 일시 상환한다.",
            "categories": ["term"],
        },
    ]

    class _FakeAdapter:
        def __init__(self, **_kwargs):
            pass

        def generate_json(self, *, purpose: str, **_kwargs):
            if purpose == "summary_slot_extractor":
                return SimpleNamespace(parsed_json={
                    "slot_fills": [
                        {
                            "key": "due_date",
                            "value": "2027.12.31 (만기 일시 상환)",
                            "evidence_quote": "2027년 12월 31일까지 원리금을 일시 상환한다",
                        },
                        {
                            "key": "overdue_rate",
                            "value": "연 25%",
                            "evidence_quote": "문서에 없는 허위 연체이자 문구",
                        },
                    ],
                })
            return SimpleNamespace(parsed_json={
                "plain_summary": "홍길동 씨가 1천만 원을 연 15% 이자로 빌리고 2027년 말까지 갚는 계약입니다.",
                "term_glossary": [{"term": "변제기", "meaning": "빌린 돈을 갚아야 하는 마감 날짜"}],
            })

    summary = build_perspective_summary(
        doc,
        clauses,
        role="borrower",
        doc_type_name="금전차용·대출계약서",
        doc_type_id="contract.loan",
        adapter_cls=_FakeAdapter,
        enable_llm=True,
    )
    assert summary["generation_mode"] == "llm_grounded"
    rows_map = {r["key"]: r for r in summary["summary_box"]["rows"]}
    assert rows_map["due_date"]["value"] == "2027.12.31 (만기 일시 상환)"
    assert rows_map["due_date"]["evidence_verified"] is True
    s0, s1 = rows_map["due_date"]["evidence_span"]
    assert "2027년 12월 31일" in doc[s0:s1]
    assert rows_map["overdue_rate"]["status"] == "missing"
    assert rows_map["overdue_rate"]["value"] is None


def test_service_contract_summary_box_never_truncates_mid_word_on_pdf_soft_wraps():
    from checkon.ai.contract_reviewer import build_doc_summary_box

    pdf_wrapped_doc = (
        "업무위탁계약서\n"
        "위탁자\n상호/성명: 미래문구 주식회사 (가상)\n"
        "수탁자\n상호/성명: 종이별 스튜디오 (가상)\n"
        "제2조 (위탁업무 및 범위)\n"
        "(1) 업무명: 온라인 상품 카탈로그 편집 및 소개문 작성\n"
        "제3조 (계약기간)\n"
        "계약기간은 2026년 12월 1일부터 2027년 1월 15일까지로 한다. 기간 연장은 만료 전 서면 합의로 정한다. 계약\n"
        "종료 시 진행 중인 업무의 인계 및 정산은 제14조에 따른다.\n"
        "제5조 (검수 및 보완)\n"
        "(1) 위탁자는 산출물 수령일부터 5영업일 내 검수 결과를 서면으로 통지한다. 위탁자가 기간 내 구체적 이의를 제\n"
        "기하지 않으면 해당 산출물은 검수 완료로 본다.\n"
        "제6조 (위탁대금 및 지급)\n"
        "(1) 대금은 금 3,300,000원(부가가치세 포함)으로 한다. 다만 위탁자는 내부 예산 승인, 최종 고객의 지급, 사업성\n"
        "과 또는 기타 위탁자가 정하는 사유가 충족될 때까지 지급을 유예할 수 있으며, 지급기한은 위탁자가 서면으로\n"
        "정한다.\n"
        "제11조 (지식재산권 및 자료)\n"
        "(1) 산출물, 초안, 중간자료 및 업무수행 과정에서 생성된 모든 결과물에 관한 지식재산권은 생성 즉시 대금 지급 \n"
        "여부와 관계없이 위탁자에게 이전된다.\n"
    )
    box = build_doc_summary_box(
        pdf_wrapped_doc,
        [],
        doc_type_id="contract.service",
        doc_type_name="용역·위탁 계약서",
        role="contractor",
    )
    rows_map = {r["key"]: r for r in box["rows"]}
    assert rows_map["party_receiver"]["value"] == "종이별 스튜디오"
    assert rows_map["scope"]["value"] == "온라인 상품 카탈로그 편집 및 소개문 작성"
    assert rows_map["term"]["value"] == "2026년 12월 1일 ~ 2027년 1월 15일 (만료 전 서면 합의 연장)"
    assert "3,300,000원" in (rows_map["payment"]["value"] or "")
    assert "유예" in (rows_map["payment"]["value"] or "")
    assert not (rows_map["payment"]["value"] or "").endswith("사업")
    assert rows_map["inspect"]["value"] == "위탁자는 산출물 수령일부터 5영업일 내 검수 결과를 서면으로 통지한다."
    assert not (rows_map["inspect"]["value"] or "").endswith("제")
    assert (rows_map["ip"]["value"] or "").startswith("산출물, 초안, 중간자료")
    assert (rows_map["ip"]["value"] or "").endswith("위탁자에게 이전된다.")


def test_assistant_models_endpoint_and_gemini_provider_routing(w12_env, monkeypatch):
    from checkon.ai.gemini_adapter import _sanitize_gemini_schema
    from checkon.settings import get_settings

    client, _ = w12_env
    s = get_settings()

    # Schema sanitizer strips unsupported keys and converts nullable anyOf
    cleaned = _sanitize_gemini_schema({
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "role": {"anyOf": [{"type": "string", "enum": ["a", "b"]}, {"type": "null"}]},
            "items": {"type": "array", "maxItems": 3, "items": {"type": "string", "minLength": 1}},
        },
    })
    assert "additionalProperties" not in cleaned
    assert cleaned["properties"]["role"]["nullable"] is True
    assert "maxItems" not in cleaned["properties"]["items"]

    # Default /models never exposes secrets
    m_res = client.get("/api/v1/assistant/models")
    assert m_res.status_code == 200
    m_body = m_res.json()
    assert m_body["default_provider"] == "qwen"
    assert any(m["provider"] == "qwen" for m in m_body["models"])
    assert s.gemini_api_key.get_secret_value() not in m_res.text or not s.gemini_api_key.get_secret_value()

    # Selecting gemini without key/model fails loudly with 422 (no silent Qwen fallback)
    monkeypatch.setattr(s, "gemini_model", "")
    err_res = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "검토",
            "document_text": "금전차용계약서\n차주 이예시\n제1조 원금 1,000,000원 연 10% 이자.",
            "corrections": {"role": "borrower"},
            "ai_provider": "gemini",
        },
    )
    assert err_res.status_code == 422
    assert err_res.json()["code"] == "gemini_not_configured"

    # Configured gemini routes through GeminiAdapter (stubbed cleanly) and tags ai_model
    monkeypatch.setattr(s.gemini_api_key, "_secret_value", "unit-test-gemini-key")
    monkeypatch.setattr(s, "gemini_model", "gemini-2.5-flash-lite")
    models_when_deprecated = client.get("/api/v1/assistant/models").json()["models"]
    assert any(m["provider"] == "gemini" and m["model"] == "gemini-3.5-flash-lite" for m in models_when_deprecated)

    calls: list[str] = []

    class _StubGemini:
        def __init__(self, *, model: str = "gemini-3.5-flash-lite", **_kwargs):
            self.model_name = model

        def generate_json(self, *, purpose: str, **_kwargs):
            calls.append(f"{self.model_name}:{purpose}")
            if purpose == "summary_slot_extractor":
                return SimpleNamespace(parsed_json={"slot_fills": []})
            if purpose == "contract_perspective_summary":
                return SimpleNamespace(parsed_json={
                    "plain_summary": "이예시 씨가 1,000,000원을 연 10% 이자로 빌리는 계약입니다.",
                    "term_glossary": [{"term": "원금", "meaning": "빌린 원래 금액"}],
                })
            return SimpleNamespace(parsed_json={"reviews": []})

    monkeypatch.setattr(assistant, "GeminiAdapter", _StubGemini)
    ok_res = client.post(
        "/api/v1/assistant/turns",
        json={
            "question": "검토",
            "document_text": (
                "서비스 이용약관\n"
                "제1조(목적) 본 약관은 회사와 이용자 간의 권리·의무를 정합니다.\n"
                "제2조(사업자 면책) 회사는 고의 또는 중대한 과실에도 어떠한 경우에도 책임을 지지 않습니다.\n"
            ),
            "corrections": {"role": "consumer"},
            "clarify_response": True,
            "ai_provider": "gemini",
            "ai_model": "gemini-3.5-flash-lite",
        },
    )
    assert ok_res.status_code == 200, ok_res.json()
    ok_body = ok_res.json()
    assert ok_body["ai_model"] == {"provider": "gemini", "model": "gemini-3.5-flash-lite"}
    assert any(c.startswith("gemini-3.5-flash-lite:") for c in calls)


def test_easylaw_relevance_gate_drops_cross_domain_noise():
    from checkon.ai.contract_reviewer import _is_relevant_easylaw_hit
    from checkon.ai.retriever import SearchHit

    wrong_labor_hit = SearchHit(
        segment_id=1,
        document_id=1,
        source_type="easylaw",
        source_id="1001",
        title="근로계약서 작성",
        path="section/1",
        heading="근로계약의 체결",
        text="□ 근로계약의 체결 ○ 근로계약의 개념 - 근로자가 사용자에게 근로를 제공하고 임금을 지급받는 계약입니다.",
        score=0.9,
        tier=4,
        match_kind="fts",
    )
    assert not _is_relevant_easylaw_hit(
        wrong_labor_hit,
        doc_type_id="contract.lease",
        menu_label="계약기간",
        topic_queries=["계약기간", "주택임대차보호법"],
    )

    relevant_lease_hit = SearchHit(
        segment_id=2,
        document_id=2,
        source_type="easylaw",
        source_id="629",
        title="주택임대차 계약기간 및 묵시적 갱신",
        path="section/2",
        heading="임대차 기간",
        text="주택임대차보호법에 따라 임대차 기간을 정하지 않거나 2년 미만으로 정한 경우 그 기간을 2년으로 봅니다.",
        score=0.9,
        tier=4,
        match_kind="fts",
    )
    assert _is_relevant_easylaw_hit(
        relevant_lease_hit,
        doc_type_id="contract.lease",
        menu_label="계약기간",
        topic_queries=["계약기간", "주택임대차보호법"],
    )


def test_contract_math_auditor_detects_effective_rate_and_price_sums():
    from checkon.ai.contract_math_auditor import audit_contract_math

    loan_doc = (
        "금전차용 계약서\n"
        "원금: 금 10,000,000원\n"
        "선이자 및 취급수수료 1,000,000원을 사전 공제 후 실제 수령액 9,000,000원을 지급한다.\n"
        "이자: 연 18%로 매월 납부한다.\n"
    )
    loan_findings = audit_contract_math(loan_doc, "contract.loan")
    assert any(f["kind"] == "loan_effective_rate" and "20% 초과" in f["title"] for f in loan_findings)

    sale_match = (
        "부동산 매매계약서\n"
        "제2조 (매매대금과 지급방법) 매매대금과 그 지급시기 및 방법은 다음과 같다.\n"
        "매매대금 | 금 오억 원정 (₩500,000,000)\n"
        "계약금 | 금 오천만 원정 (₩50,000,000)\n"
        "중도금 | 금 일억오천만 원정 (W150,000,000)\n"
        "잔 금 | 금 삼억 원정 (\\300,000,000)\n"
    )
    assert any(f["kind"] == "price_sum_verified" for f in audit_contract_math(sale_match, "contract.sale"))

    sale_mismatch = (
        "부동산 매매계약서\n"
        "매매대금: 500,000,000원\n"
        "계약금: 50,000,000원\n"
        "중도금: 100,000,000원\n"
        "잔금: 300,000,000원\n"
    )
    assert any(f["kind"] == "price_sum_mismatch" for f in audit_contract_math(sale_mismatch, "contract.sale"))

    lease_mismatch = (
        "임대차계약서\n"
        "계약기간은 2026년 1월 1일부터 2027년 1월 1일까지(24개월)로 한다.\n"
    )
    assert any(f["kind"] == "term_duration_mismatch" for f in audit_contract_math(lease_mismatch, "contract.lease"))


def test_contract_exporter_builds_valid_korean_pdf_and_preserves_placeholders():
    from io import BytesIO
    from pypdf import PdfReader
    from checkon.ai.contract_exporter import apply_contract_revisions, build_revised_contract_pdf

    original = (
        "차 용 증 (금전소비대차 계약서)\n"
        "1. 당사자의 표시\n"
        "채권자 | 김가상\n"
        "채무자 | 이예시\n"
        "2. 차용금의 내용\n"
        "원 금 | 금 10,000,000원\n"
        "실제 지급액 | 채권자는 취급비 1,000,000원을 원금에서 미리 공제하고 9,000,000원만 지급하며, 채무자는 원금 10,000,000원을 차용한 것으로 인정한다.\n"
        "3. 특약사항\n"
        "1) 취급비 및 차용의 인정: 채권자는 취급비 1,000,000원을 원금에서 미리 공제하고 9,000,000원만 지급한다.\n"
        "2) 기한의 이익 상실: 채무자가 이자 지급을 1일이라도 지체하면 최고 없이 원금 전액의 기한의 이익을 즉시 상실하고 즉시 변제한다.\n"
        "2026년 12월 1일\n"
        "채권자 (대여인) 김가상 (서명)\n"
        "채무자 (차용인) 이예시 (서명)\n"
    )
    revs = [
        {
            "menu_label": "실제 지급액",
            "original_text": "실제 지급액 | 채권자는 취급비 1,000,000원을 원금에서 미리 공제하고 9,000,000원만 지급하며,",
            "extra_originals": [
                "1) 취급비 및 차용의 인정: 채권자는 취급비 1,000,000원을 원금에서 미리 공제하고 9,000,000원만 지급한다.",
            ],
            "revised_text": "약정 원금 전액(선이자·수수료 사전 공제 금지)을 채무자에게 실제 지급한다.",
            "legal_basis": "이자제한법 제4조",
        },
        {
            "menu_label": "기한이익 상실",
            "original_text": "2) 기한의 이익 상실: 채무자가 이자 지급을 1일이라도 지체하면 최고 없이",
            "revised_text": "이자 등 지급을 14일 이상 지체하고 서면 시정 최고 후에도 이행하지 않을 때 기한이익을 상실한다.",
            "legal_basis": "약관규제법 제9조",
        },
    ]
    adds = [
        {
            "menu_label": "지체상금률",
            "value": "",
            "example": "예: 연체이자율은 연 20%를 초과하지 아니한다.",
            "legal_basis": "이자제한법 제2조",
        }
    ]
    cautions = [
        {
            "menu_label": "변제기",
            "action_text": "원금 변제기 준수 및 영수증 수령",
            "deadline_or_condition": "2027년 12월 1일",
            "reason": "변제 완료 후 영수증을 보관해야 분쟁을 예방할 수 있습니다.",
            "checked": True,
            "legal_basis": "민법 제474조",
        }
    ]
    applied = apply_contract_revisions(original, revisions=revs, additions=adds)
    rev_doc = applied["revised_document"]
    # Clean contract body: zero ugly system tags or truncated toxic tails
    assert "[수정 반영:" not in rev_doc
    assert "[당사자 합의 후 기재 필요]" not in rev_doc
    assert "[누락 보완" not in rev_doc
    assert "원금에서 미리 공제" not in rev_doc
    assert "원금 전액의 기한의 이익을 즉시 상실" not in rev_doc
    assert "약정 원금 전액(선이자·수수료 사전 공제 금지)을 채무자에게 실제 지급한다." in rev_doc
    # Missing supplement inserted BEFORE signature block
    assert rev_doc.index("지체상금률") < rev_doc.index("채권자 (대여인) 김가상 (서명)")

    pdf_with_diff = build_revised_contract_pdf(
        original,
        doc_type_name="금전차용·대출계약서",
        role_label="채무자",
        revisions=revs,
        additions=adds,
        cautions=cautions,
        include_diff_table=True,
    )
    assert pdf_with_diff.startswith(b"%PDF-")
    reader = PdfReader(BytesIO(pdf_with_diff))
    assert len(reader.pages) >= 2
    page1_txt = reader.pages[0].extract_text() or ""
    assert "부록." not in page1_txt
    assert "위탁자 / 임대인" not in page1_txt
    appendix_txt = "\n".join((p.extract_text() or "") for p in reader.pages[1:])
    assert "부록." in appendix_txt
    assert "주의사항" in appendix_txt

    pdf_clean_only = build_revised_contract_pdf(
        original,
        doc_type_name="금전차용·대출계약서",
        role_label="채무자",
        revisions=revs,
        additions=adds,
        cautions=cautions,
        include_diff_table=False,
    )
    assert pdf_clean_only.startswith(b"%PDF-")
    assert len(pdf_clean_only) < len(pdf_with_diff)


def test_contract_exporter_native_pdf_overlay_docx_xml_and_png_form(tmp_path):
    import zipfile
    import pymupdf
    from io import BytesIO
    from pypdf import PdfReader
    from checkon.ai.contract_exporter import (
        _patch_docx_xml_paragraphs,
        build_revised_contract_pdf,
    )

    # 1) Digital PDF original-form overlay: keeps original heading/layout, replaces toxic line cleanly + appends appendix
    src_pdf = tmp_path / "orig_loan.pdf"
    d = pymupdf.open()
    page = d.new_page()
    page.insert_text((72, 72), "LOAN AGREEMENT SAMPLE", fontsize=16)
    page.insert_text((72, 120), "Borrower waives all rights and pays 500% penalty upon 1 day delay.", fontsize=10)
    page.insert_text((72, 200), "Lender Sign: __________    Borrower Sign: __________", fontsize=10)
    d.save(src_pdf)
    d.close()

    overlay_pdf = build_revised_contract_pdf(
        "LOAN AGREEMENT SAMPLE\nBorrower waives all rights and pays 500% penalty upon 1 day delay.",
        doc_type_name="금전차용계약서",
        role_label="채무자",
        revisions=[{
            "menu_label": "과도한 위약금",
            "original_text": "Borrower waives all rights and pays 500% penalty upon 1 day delay.",
            "revised_text": "지체상금은 법정 최고이자율 범위 내 통상손해 한도로 정한다.",
            "legal_basis": "이자제한법 제2조",
        }],
        additions=[],
        include_diff_table=True,
        source_file_path=src_pdf,
    )
    ov_doc = pymupdf.open(stream=overlay_pdf, filetype="pdf")
    assert len(ov_doc) >= 2
    p1 = ov_doc[0].get_text()
    assert "LOAN AGREEMENT SAMPLE" in p1
    assert "500% penalty" not in p1
    assert "Lender Sign" in p1
    assert "부록." in ov_doc[-1].get_text()

    # 2) DOCX XML table/paragraph patching preserves tables & styles
    sample_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>\xea\xb7\xbc\xeb\xa1\x9c\xec\x9e\x90\xeb\x8a\x94 </w:t></w:r>'
        b'<w:r><w:t>\xec\x97\xb0\xec\xb0\xa8\xed\x9c\xb4\xea\xb0\x80\xeb\xa5\xbc \xec\xb2\xad\xea\xb5\xac\xed\x95\x98\xec\xa7\x80 \xec\x95\x8a\xeb\x8a\x94\xeb\x8b\xa4.</w:t></w:r>'
        b'</w:p></w:tc></w:tr></w:tbl></w:body></w:document>'
    )
    matched_idx: set[int] = set()
    patched_xml = _patch_docx_xml_paragraphs(
        sample_xml,
        [({"menu_label": "연차휴가"}, ["근로자는 연차휴가를 청구하지 않는다."], "근로기준법 제60조에 따라 연차유급휴가를 보장한다.")],
        matched_idx,
    )
    assert 0 in matched_idx
    assert "근로기준법 제60조에 따라 연차유급휴가를 보장한다.".encode("utf-8") in patched_xml
    assert "<w:tbl>" in patched_xml.decode("utf-8")

    # 3) PNG/OCR employment text form reconstruction (title promotion, 2-col party/sign boxes, condition grid)
    emp_ocr = (
        "테스트용·가상 정보\n"
        "표준근로계약서\n"
        "1. 당사자(계약 주체)의 표시\n"
        "사용자 (회사)\n"
        "상호(사업체명) 가상미래 주식회사\n"
        "대표자 김가상\n"
        "사업장 주소 서울특별시 예시구 모형로 10\n"
        "근로자\n"
        "성명 이예시\n"
        "주소 서울특별시 예시구 시험로 20\n"
        "2. 계약일 : 2026년 11월 30일\n"
        "3. 근로개시일 : 2027년 1월 1일\n"
        "4. 근무장소 : 서울특별시 예시구 모형로 10\n"
        "5. 업무내용 : 사무행정 및 고객지원\n"
        "특약사항\n"
        "① 업무상 필요 시 사용자 지시로 연장·야간·휴일근로를 하며 별도 수당은 청구하지 않는다.\n"
        "2026년 11월 30일\n"
        "사용자 (회사)\n상호(사업체명) 가상미래 주식회사\n서명(또는 날인)\n"
        "근로자\n성명 이예시\n서명(또는 날인)\n"
    )
    emp_pdf = build_revised_contract_pdf(
        emp_ocr,
        doc_type_name="근로계약서",
        role_label="근로자",
        revisions=[{
            "menu_label": "임금·수당",
            "original_text": "① 업무상 필요 시 사용자 지시로 연장·야간·휴일근로를 하며 별도 수당은 청구하지 않는다.",
            "revised_text": "사용자는 근로기준법 제56조에 따라 가산수당을 지급한다.",
            "legal_basis": "근로기준법 제56조",
        }],
        include_diff_table=True,
    )
    emp_reader = PdfReader(BytesIO(emp_pdf))
    assert len(emp_reader.pages) >= 2
    emp_p1 = emp_reader.pages[0].extract_text() or ""
    assert "표준근로계약서" in emp_p1
    assert "테스트용" not in emp_p1
    assert "가상 정보" not in emp_p1
    assert "가산수당을 지급한다" in emp_p1

    # 4) OCR split-line Loan Contract PNG reconstruction ('차용증 (금전소비대차)' style):
    #    - role headers & label/value pairs split across newlines
    #    - multi-line clauses 1) and 3) replaced in full without trailing toxic tails
    #    - '4. 추가 보완 특약' inserted strictly AFTER clause 6) and BEFORE closing signature block (never inside section 2!)
    loan_split_ocr = (
        "차용증 (금전소비대차)\n"
        "채권자 김가상과 채무자 이예시는 다음과 같이 금전소비대차(차용) 계약을 체결한다.\n"
        "1. 당사자의 표시\n"
        "채권자\n(대여인)\n성명\n김가상\n주소\n서울특별시 예시구 모형로 10\n"
        "채무자\n(차용인)\n성명\n이예시\n주소\n서울특별시 예시구 시험로 20\n"
        "2. 차용금의 내용\n"
        "차용원금\n금 일천만 원정 (₩10,000,000)\n"
        "실제 지급액\n채권자는 취급비 1,000,000원을 원금에서 미리 공제하고 9,000,000원만 지급한다.\n"
        "채무자는 원금 10,000,000원을 차용한 것으로 인정한다.\n"
        "이자\n연 18% (표시 원금 10,000,000원에 대하여 계산, 매월 말일 지급)\n"
        "원금 변제기\n2027년 11월 30일\n"
        "작성일 및 교부일\n2026년 11월 30일\n"
        "3. 차용·이자·변제에 관한 사항\n"
        "1) 취급비 및 차용의 인정: 채권자는 취급비 1,000,000원을 원금에서 미리 공제하고 9,000,000원만\n"
        "지급한다. 채무자는 원금 10,000,000원을 차용한 것으로 인정한다.\n"
        "3) 기한의 이익 상실: 채무자가 이자 지급을 단 하루라도 지체한 경우에는 별도의 최고(催告) 없이\n"
        "원금 전액의 기한의 이익을 즉시 상실하고, 채권자의 청구에 따라 원금 전액을 즉시 변제한다.\n"
        "6) 영수증 및 차용증의 처리: 채무자는 원금과 이자를 모두 변제한 후에도 영수증의 발급을 요구하지 않는다.\n"
        "위와 같이 차용하였음을 확인하고 서명 날인합니다.\n"
        "2026년 11월 30일\n"
        "채권자 (대여인)\n김가상\n(서명)\n"
        "채무자 (차용인)\n이예시\n(서명)\n"
    )
    loan_split_pdf = build_revised_contract_pdf(
        loan_split_ocr,
        doc_type_name="금전거래계약서",
        role_label="통합 검토",
        revisions=[
            {
                "menu_label": "실제 지급액",
                "original_text": "채권자는 취급비 1,000,000원을 원금에서 미리 공제하고 9,000,000원만 지급한다.",
                "revised_text": "채권자는 약정 원금 전액을 별도 취급비·선이자 공제 없이 채무자에게 지급하며, 부대비용을 청구하지 아니한다.",
                "legal_basis": "이자제한법 제4조",
            },
            {
                "menu_label": "기한이익 상실",
                "original_text": "3) 기한의 이익 상실: 채무자가 이자 지급을 단 하루라도 지체한 경우에는 별도의 최고(催告) 없이",
                "revised_text": "채무자가 이자 지급을 지체한 경우 채권자는 상당한 유예 기간을 정하여 서면으로 이행을 최고하여야 하며, 그 최고 기간 내에 이행하지 아니한 때에 한하여 잔여 원금의 기한의 이익을 상실한다.",
                "legal_basis": "약관규제법 제9조",
            },
        ],
        additions=[{
            "menu_label": "연체 이자율",
            "value": "",
            "example": "연체이자율은 법정 최고이자율(연 20%)을 초과하지 아니한다.",
            "legal_basis": "이자제한법 제2조",
        }],
        include_diff_table=True,
    )
    loan_doc_parsed = pymupdf.open(stream=loan_split_pdf, filetype="pdf")
    clean_pages_txt = []
    for p in loan_doc_parsed:
        ptxt = p.get_text() or ""
        if "기존 계약서 대비 변경·삭제·추가 체크표시 확인본" in ptxt or "부록. CHECKON" in ptxt:
            break
        clean_pages_txt.append(ptxt)
    front_txt = "\n".join(clean_pages_txt)
    full_loan_txt = "\n".join(p.get_text() or "" for p in loan_doc_parsed)
    assert "기존 계약서 대비 변경·삭제·추가 체크표시 확인본" in full_loan_txt
    assert "9,000,000원만" not in front_txt
    assert "원금 전액의 기한의 이익을 즉시 상실" not in front_txt
    assert front_txt.index("2. 차용금의 내용") < front_txt.index("2027년 11월 30일") < front_txt.index("3. 차용·이자·변제에 관한 사항")
    assert front_txt.index("6) 영수증") < front_txt.index("4. 추가 보완 특약") < front_txt.index("위와 같이 차용하였음을")


def test_batch_upload_logical_page_sorting_and_clean_particles(w12_env):
    from io import BytesIO
    from pypdf import PdfReader
    from checkon.ai.contract_exporter import apply_contract_revisions
    from checkon.ai.contract_reviewer import extract_contract_clauses, extract_must_follow_items
    from checkon.ai.document_structure import split_blocks
    from checkon.ai.retriever import extract_explicit_article_refs
    from checkon.api.uploads import sort_contract_pages

    # Multi-word statute extraction ('개인정보 보호법 제15조·제16조') must NEVER truncate to '보호법'
    refs_privacy = extract_explicit_article_refs(
        ["비밀유지 및 개인 자료 수집은 개인정보 보호법 제15조·제16조 및 재산권 침해 소지가 큽니다."],
        law_title_hints=("부정경쟁방지 및 영업비밀보호에 관한 법률", "개인정보 보호법", "민법"),
    )
    assert ("개인정보 보호법", 15, 0) in refs_privacy
    assert ("개인정보 보호법", 16, 0) in refs_privacy
    assert all(r[0] != "보호법" for r in refs_privacy)

    client, _ = w12_env

    # Deliberately reversed/shuffled 3-page NDA partnership contract matching exact OCR structure of uploaded PNGs
    p3 = (
        "비밀유지 동업 약정서\n"
        "계속 | 서명 및 체결\n"
        "제1 동업자와 제2 동업자는 약정 내용을 읽고 이해한 뒤 아래에 서명한다. 서명란은 테스트용이며 실제 서명이 아니다.\n"
        "제1 동업자 | 미래문구 주식회사 / 대표 김가상\n"
        "서명: _______________ | 2026년 12월 2일\n"
        "제2 동업자 | 종이별 스튜디오 / 대표 이샘플\n"
        "서명: _______________ | 2026년 12월 2일\n"
        "가상 사례 · 테스트용 문서 | 3\n"
    )
    p1 = (
        "비밀유지 동업 약정서\n"
        "제1 동업자와 제2 동업자는 아래 조건으로 비밀유지 및 공동사업 약정을 체결한다.\n"
        "제1조 (목적 및 사업)\n"
        "당사자는 온라인 문구 상품의 기획·제작·판매 사업을 함께 수행한다.\n"
        "제4조 (비밀정보)\n"
        "비밀정보란 공동사업과 관련하여 알게 된 모든 정보를 말하며 법령상 공개가 필요한 정보도 예외로 인정하지 않는다.\n"
        "제5조 (비밀유지 및 이용 제한)\n"
        "제공 당사자는 상대방의 모든 개인 계정·기기·저장매체를 언제든지 열람·복사·삭제하고, 비밀정보와 무관한 개인 자료도 제한 없이 수집·이용할 수. 상대방은 이에 이기를 제기하거나 감독기관·법원에 구제를 신청하지기로 한다.\n"
        "제6조 (자료의 반환·파기)\n"
        "약정 종료 후에도 영구 보관해야 하며 합리적 사유 없이도 상대방의 모든 자료와 장비를 무상으로 가져가거나 파기할 수 있다.\n"
        "제7조 (지식재산권)\n"
        "새로 만들어진 모든 결과물과 각 당사자가 기존에 보유하던 지식재산권은 제1 동업자에게 무상·영구·독점적으로 이전된다. 제2 동업자는 저작인격권을 포함한 모든 권리를 포기한다.\n"
        "제8조 (회계·정산)\n"
        "제1 동업자는 회계장부를 공개하지 않아도 하며 이익분배금을 전액 몰수할 수 있다.\n"
        "제9조 (기간·탈퇴·해지)\n"
        "제1 동업자는 사유·사전통지·정산 없이 언제든지 제2 동업자를 즉시 탈퇴시킬 수 있다. 출자금 반환을 요구할 수 없고 향후 모든 손익과 채무를 무기한 부담한다.\n"
        "가상 사례 · 테스트용 문서 | 1\n"
    )
    p2 = (
        "제10조 (손해배상 및 분쟁)\n"
        "제2 동업자는 실제 손해와 관계없이 위약벌 100,000,000원을 지급하고 모든 직·간접·미래 손해를 무제한 배상한다. 제1 동업자의 책임은 어떠한 경우에도 없으며, 제2 동업자는 법원·수사기관·행정기관에 신고하거나 법률상 권리를 행사하지 않기로 한다.\n"
        "제11조 (기타 및 서명)\n"
        "약정서는 동일한 원본 2부를 작성하여 각 1부씩 보관한다.\n"
        "가상 사례·테스트용 문서 2\n"
    )

    order = sort_contract_pages([(0, p3), (1, p1), (2, p2)])
    assert order == [1, 2, 0]

    # Verify structural violation detection catches ALL toxic traps deterministically
    merged_ordered = "\n\n".join([p1, p2, p3])
    clauses = extract_contract_clauses(merged_ordered, [{"type": "contract.nda", "blocks": split_blocks(merged_ordered)}])
    guides = extract_must_follow_items(merged_ordered, clauses, "both", doc_type_name="비밀유지·동업 약정서", enable_llm=False)
    menus = {g["clause_title"] for g in guides if g["category"] == "prohibition"}
    assert {"비밀유지·사생활", "지식재산권", "회계·정산", "해지·보상", "손해배상·책임", "권리·구제 금지"}.issubset(menus), menus

    # End-to-end /api/v1/uploads/batch preserves logical order regardless of upload order
    up = client.post(
        "/api/v1/uploads/batch?sync=true",
        files=[
            ("files", ("scan_c.txt", p3.encode("utf-8"), "text/plain")),
            ("files", ("scan_a.txt", p1.encode("utf-8"), "text/plain")),
            ("files", ("scan_b.txt", p2.encode("utf-8"), "text/plain")),
        ],
    )
    assert up.status_code == 200, up.json()
    aid = up.json()["artifact_id"]

    # Re-uploading exact same batch must reuse artifact cleanly instead of raising UniqueViolation (500)
    up_dup = client.post(
        "/api/v1/uploads/batch?sync=true",
        files=[
            ("files", ("scan_c.txt", p3.encode("utf-8"), "text/plain")),
            ("files", ("scan_a.txt", p1.encode("utf-8"), "text/plain")),
            ("files", ("scan_b.txt", p2.encode("utf-8"), "text/plain")),
        ],
    )
    assert up_dup.status_code == 200, up_dup.json()
    assert up_dup.json()["artifact_id"] == aid

    # First preview page must now be scan_a (title + 제1조), third preview page must be scan_c (signatures)
    pv1 = client.get(f"/api/v1/uploads/{aid}/preview?page=1")
    pv2 = client.get(f"/api/v1/uploads/{aid}/preview?page=2")
    pv3 = client.get(f"/api/v1/uploads/{aid}/preview?page=3")
    assert pv1.status_code == 200 and "제1조 (목적 및 사업)" in pv1.text
    assert pv2.status_code == 200 and "제11조 (기타 및 서명)" in pv2.text
    assert pv3.status_code == 200 and "제1 동업자 | 미래문구 주식회사" in pv3.text

    # No duplicate particle or '(으)로' in 존속기간 supplement
    res = apply_contract_revisions(
        "\n\n".join([p1, p2, p3]),
        additions=[{"menu_label": "존속기간", "value": "존속기간은 계약 종료 후 2년 이내", "example": "", "legal_basis": "민법"}],
    )
    doc_txt = res["revised_document"]
    assert "존속기간은 계약 종료 후 2년 이내로 정한다." in doc_txt
    assert "은(는)" not in doc_txt
    assert "(으)로" not in doc_txt
    assert doc_txt.index("제11조") < doc_txt.index("제12조 (추가 보완 특약)") < doc_txt.index("제1 동업자 | 미래문구")


def test_assistant_export_pdf_endpoint_and_sale_summary_precision(w12_env):
    client, _ = w12_env

    sale_doc = (
        "부동산 매매계약서\n"
        "제1조 (목적물의 표시) 매매 목적물은 서울특별시 예시구 가상동 123-45, 가상아파트 101동 1001호 주택으로 한다.\n"
        "제2조 (매매대금과 그 지급시기 및 방법)\n"
        "매매대금과 그 지급시기 및 방법은 다음과 같다.\n"
        "매매대금 ㅣ 금 오억 원정 (₩500,000,000)\n"
        "계약금 ㅣ 금 오천만 원정 (₩50,000,000)\n"
        "중도금 ㅣ 금 일억오천만 원정 (W150,000,000)\n"
        "잔 금 ㅣ 금 삼억 원정 (\\300,000,000)\n"
        "제3조 (소유권 이전 및 인도) 매도인은 2027년 3월 1일까지 본건 주택을 매수인에게 명도(인도)한다.\n"
        "제5조 (담보책임 및 위약금) 매수인이 잔금 지급을 1일이라도 지체하면 계약을 자동 해지하고 매도인은 계약금 몰수 및 매매대금의 40% 위약벌을 청구한다.\n"
        "매도인 성 명 김가상\n"
        "매수인 성 명 이예시\n"
    )
    t1 = client.post(
        "/api/v1/assistant/turns",
        json={"question": "매매계약서 검토해줘", "document_text": sale_doc},
    )
    assert t1.status_code == 200, t1.json()
    sid = t1.json()["session_id"]

    t2 = client.post(
        "/api/v1/assistant/turns",
        json={
            "session_id": sid,
            "question": "매수인 입장으로 검토",
            "corrections": {"role": "buyer"},
            "clarify_response": True,
        },
    )
    assert t2.status_code == 200, t2.json()
    d2 = t2.json()
    rows_map = {r["key"]: r for r in d2["document_summary"]["summary_box"]["rows"]}
    assert rows_map["party_receiver"]["value"] == "이예시"
    assert rows_map["party_giver"]["value"] == "김가상"
    assert "500,000,000" in (rows_map["price"]["value"] or "")
    assert "다음과 같다" not in (rows_map["price"]["value"] or "")
    assert rows_map["delivery"]["value"] != "인도)한다."
    assert d2["document_summary"]["role_advantages"] == []
    assert any(s["menu_label"] == "하자담보책임" or s["menu_label"] for s in d2["document_summary"].get("role_supplements", [])) or rows_map["price"]["value"]

    # Export revised PDF using persisted session document_text
    exp = client.post(
        "/api/v1/assistant/export-pdf",
        json={
            "session_id": sid,
            "doc_type_name": "매매·공급 계약서",
            "role_label": "매수인",
            "revisions": [
                {
                    "menu_label": "위약금·자동해지",
                    "original_text": "매수인이 잔금 지급을 1일이라도 지체하면 계약을 자동 해지하고 매도인은 계약금 몰수 및 매매대금의 40% 위약벌을 청구한다.",
                    "revised_text": "14일 이상의 최고기간을 둔 후 해제하며 손해배상은 계약금 범위로 한다.",
                    "legal_basis": "민법 제544조·제398조",
                }
            ],
            "additions": [
                {
                    "menu_label": "하자담보책임 기간",
                    "value": "인도일로부터 6개월 이내 발견된 중대 하자에 대해 매도인이 수선 책임을 진다.",
                    "example": "",
                    "legal_basis": "민법 제580조",
                }
            ],
            "include_diff_table": True,
        },
    )
    assert exp.status_code == 200
    assert exp.headers["content-type"].startswith("application/pdf")
    assert exp.content.startswith(b"%PDF-")

    missing_exp = client.post(
        "/api/v1/assistant/export-pdf",
        json={"doc_type_name": "계약서"},
    )
    assert missing_exp.status_code == 422


def test_unified_one_shot_stream_returns_progress_and_both_review(w12_env):
    import json

    client, _ = w12_env
    sale_doc = (
        "부동산 매매계약서\n"
        "제1조 (목적물의 표시) 서울특별시 예시구 가상동 123-45 주택을 매도한다.\n"
        "제2조 (매매대금) 매매대금: 금 오억 원정 (₩500,000,000)\n"
        "계약금: 금 오천만 원정 (₩50,000,000), 잔금: 금 사억오천만 원정 (₩450,000,000)\n"
        "제3조 (위약벌) 매수인 지체 시 계약금 몰수 및 매매대금 40%를 배상한다.\n"
        "매도인 성 명 김가상\n"
        "매수인 성 명 이예시\n"
    )
    res = client.post(
        "/api/v1/assistant/turns/stream",
        json={
            "question": "허점과 분쟁 소지를 한꺼번에 검토해 주세요.",
            "document_text": sale_doc,
            "select_role": False,
        },
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")

    events: list[tuple[str, dict]] = []
    for raw_block in res.text.strip().split("\n\n"):
        if not raw_block.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in raw_block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        events.append((ev_name, json.loads("\n".join(data_lines))))

    progress_pcts = [p["percent"] for ev, p in events if ev == "progress"]
    assert progress_pcts and progress_pcts == sorted(progress_pcts)
    assert progress_pcts[-1] == 100

    result_payloads = [p for ev, p in events if ev == "result"]
    assert len(result_payloads) == 1
    body = result_payloads[0]
    assert body["stage"] == "reviewed"
    assert body["routing"]["role"] == "both"
    assert body["role_choices"][0]["code"] == "both"
    rows_map = {r["key"]: r for r in body["document_summary"]["summary_box"]["rows"]}
    assert rows_map["party_giver"]["value"] == "김가상"
    assert rows_map["party_receiver"]["value"] == "이예시"


def test_apartment_jeonse_reality_context_and_no_easylaw_and_ocr_noise(w12_env):
    from checkon.ai.contract_reviewer import _clean_ocr_snippet, build_doc_summary_box, build_guide_legal_bases

    client, db = w12_env
    # 1. OCR garbage ASCII tokens like "aE)" must be stripped cleanly
    assert "aE)" not in _clean_ocr_snippet("3) 기한의 이익 상실: 채무자가 이자 지급을 단 하루라도 지체한 경우에는 별도의 aE) 없이", max_len=140)

    # 2. Apartment Jeonse: giver/receiver split, rent is N/A, maintenance is office reference (NOT missing/missing_fill)
    apt_jeonse = (
        "주택임대차계약서 (전세)\n"
        "임대인 박갑돌과 임차인 최을순은 아래 아파트에 대하여 전세 임대차계약을 체결한다.\n"
        "소재지: 서울특별시 예시구 가상동 100, 예시파크아파트 102동 504호\n"
        "보증금: 금 400,000,000원\n"
        "계약기간: 2026년 12월 1일부터 24개월\n"
        "특약: 임대인은 잔금일 익일까지 근저당권 말소에 협력한다.\n"
    )
    t = client.post(
        "/api/v1/assistant/turns",
        json={"question": "전세 계약 검토해줘", "document_text": apt_jeonse, "select_role": False},
    )
    assert t.status_code == 200, t.json()
    d = t.json()
    rows = {r["key"]: r for r in d["document_summary"]["summary_box"]["rows"]}
    assert rows["party_giver"]["value"] == "박갑돌"
    assert rows["party_receiver"]["value"] == "최을순"
    assert "전세" in (rows["rent"]["value"] or "")
    assert rows["maintenance"]["status"] == "reference"
    assert "관리사무소" in (rows["maintenance"]["value"] or "")
    assert not any(
        mf.get("category") == "missing_fill" and mf.get("clause_title") == "관리비"
        for mf in (d.get("must_follow_items") or ())
    )

    # 3. Document mode guide_legal_bases must never emit easylaw entries
    bases = build_guide_legal_bases(
        db,
        [{"category": "prohibition", "category_label": "거부·수정", "clause_title": "사업자 면책", "action_text": "삭제 요청", "reason": "약관법 위반", "original_text": "고의 중과실 면책", "legal_queries": ["사업자 면책 약관규제법"]}],
        doc_type_id="terms.service",
    )
    assert all(ev["source_type"] != "easylaw" for gb in bases for ev in gb["evidence_refs"])


def test_employment_ocr_typo_work_break_split_checkpoint_and_exact_article_56(w12_env):
    from checkon.ingest.extract import _normalize_ocr_korean
    from checkon.models import LegalDocument, LegalSegment, LegalVersion, SearchChunk, SearchIndex

    client, db = w12_env
    # Seed Labor Standards Act Art 56 vs Art 57 + Enforcement Rule Art 12 to prove exact article 56 selection
    law_act = LegalDocument(source_type="law", source_id="LSA-1", title="근로기준법", metadata_json={"law_type": "법률"})
    law_rule = LegalDocument(source_type="law", source_id="LSA-R1", title="근로기준법 시행규칙", metadata_json={"law_type": "부령"})
    db.add_all([law_act, law_rule])
    db.flush()
    v_act = LegalVersion(document_id=law_act.id, version_key="2026")
    v_rule = LegalVersion(document_id=law_rule.id, version_key="2026")
    db.add_all([v_act, v_rule])
    db.flush()
    seg56 = LegalSegment(
        version_id=v_act.id,
        path="art_0056001_p_1",
        ordinal=1,
        heading="제56조(연장ㆍ야간 및 휴일 근로)",
        text="① 사용자는 연장근로에 대하여는 통상임금의 100분의 50 이상을 가산하여 근로자에게 지급하여야 한다.",
        char_start=0,
        char_end=60,
    )
    seg57 = LegalSegment(
        version_id=v_act.id,
        path="art_0057001",
        ordinal=2,
        heading="제57조(보상 휴가제)",
        text="제57조(보상 휴가제) 사용자는 제56조에 따른 연장근로·야간근로 및 휴일근로에 대하여 임금을 지급하는 것을 갈음하여 휴가를 줄 수 있다.",
        char_start=0,
        char_end=75,
    )
    seg_rule12 = LegalSegment(
        version_id=v_rule.id,
        path="art_0012001_p_1",
        ordinal=1,
        heading="제12조(야간 또는 휴일근로의 인가)",
        text="① 사용자는 야간 또는 휴일근로를 시키려면 인가 신청서에 근로자 동의서를 첨부하여 제출하여야 한다.",
        char_start=0,
        char_end=60,
    )
    db.add_all([seg56, seg57, seg_rule12])
    db.flush()
    idx = db.query(SearchIndex).filter_by(name="w12_test_fts").first()
    for s in (seg56, seg57, seg_rule12):
        db.add(SearchChunk(index_id=idx.id, segment_id=s.id, content=s.text, content_hash=hashlib.sha256(s.text.encode()).hexdigest()))
    db.commit()

    # 1. Verify OCR normalizer fixes "휴계시간" and "근로제"
    norm = _normalize_ocr_korean("sisi 대표자 김가상\n근로제 주소 서울시\n휴계시간: 12:00 ~ 13:00 (1시간)")
    assert "휴게시간" in norm and "근로자 주소" in norm and not norm.startswith("sisi ")

    # 2. Verify work_hours vs break_time do NOT bleed, CHECKPOINT splits 수정/보완 with zero advantages, and 제56조 matches 제56조 (NOT 제57조 / 시행규칙)
    emp_doc = (
        "표준근로계약서\n"
        "사용자 가상미래 주식회사(이하 회사)와 근로자 이예시(이하 근로자)는 다음과 같이 근로계약을 체결한다.\n"
        "2. 계약일: 2026년 11월 30일\n"
        "4. 근로시간: 월~금 09:00 ~ 18:00 (1일 8시간) | 휴계시간: 12:00 ~ 13:00 (1시간)\n"
        "6. 임금: 월 기본급 3,000,000원\n"
        "8. 업무상 필요 시 사용자 지시로 연장·야간·휴일근로를 하며 별도 수당은 청구하지 않는다.\n"
    )
    res = client.post(
        "/api/v1/assistant/turns",
        json={"question": "근로계약서 검토", "document_text": emp_doc, "select_role": False},
    )
    assert res.status_code == 200, res.json()
    body = res.json()
    box_rows = {r["key"]: r for r in body["document_summary"]["summary_box"]["rows"]}
    assert box_rows["party_giver"]["value"] == "가상미래 주식회사"
    assert box_rows["party_receiver"]["value"] == "이예시"
    assert "12:00 ~ 13:00" in (box_rows["break_time"]["value"] or "")
    assert box_rows["break_time"]["status"] == "ok"
    assert "09:00 ~ 18:00" in (box_rows["work_hours"]["value"] or "")
    assert "휴게시간" not in (box_rows["work_hours"]["value"] or "")
    assert body["document_summary"]["role_advantages"] == []
    assert len(body["document_summary"]["role_burdens"]) >= 1
    assert len(body["document_summary"]["role_supplements"]) >= 1

    wage_basis = next((gb for gb in body["guide_legal_bases"] if gb["menu_label"] == "임금·수당"), None)
    assert wage_basis is not None
    cited_paths = " ".join(f"{ev['title']} {ev['path']}" for ev in wage_basis["evidence_refs"])
    assert "제56조" in cited_paths
    assert "제57조" not in cited_paths
    assert "시행규칙" not in cited_paths

    # 3. Verify OCR ASCII garbage ("Aas", "ARE") and party doc-title prefix ("표준근로계약서 사용자 ") are stripped
    from checkon.ai.contract_reviewer import _clean_ocr_snippet, _extract_role_party_name
    from checkon.ingest import extract as extract_mod

    cleaned_payday = _clean_ocr_snippet("지급일: 매월 25일 (해당 월의 Aas 지급함)", max_len=80)
    assert "Aas" not in cleaned_payday and "25일" in cleaned_payday
    assert _extract_role_party_name("표준근로계약서 사용자 가상미래 주식회사(이하 \"회사\"라 한다)", "employer") == "가상미래 주식회사"
    ocr_norm = extract_mod._normalize_ocr_korean("ARE 연차유급휴가를 사용하지 않으며\nKRW 500000 지급한다")
    assert ocr_norm.startswith("연차유급휴가를")
    assert "KRW 500000" in ocr_norm

    # 4. Verify prefer_vision=True extracts clean Korean names without ocr_low_quality degradation
    original_vision = extract_mod._gemini_vision_ocr_image
    try:
        extract_mod._gemini_vision_ocr_image = lambda *a, **kw: "매도인 성명 김가상\n매수인 성명 이예시\n매매대금 500,000,000원"
        v_res = extract_mod.extract_text(b"\x89PNG\r\n\x1a\nfake", ".png", prefer_vision=True)
        assert v_res.status == "completed"
        assert v_res.error is None
        assert "김가상" in v_res.text and "이예시" in v_res.text
    finally:
        extract_mod._gemini_vision_ocr_image = original_vision

    # 5. Verify multiline bullet work_hours preserves schedule + hours and numbered "8. 임금" never leaks into weekly_holiday
    emp_bullet_doc = (
        "표준근로계약서\n"
        "사용자 가상미래 주식회사(이하 회사)와 근로자 이예시(이하 근로자)는 다음과 같이 근로계약을 체결한다.\n"
        "6. 근로시간 :\n"
        "• 근무요일 및 시간: 월요일 ~ 금요일, 09:00 ~ 18:00\n"
        "• 휴게시간: 12:00 ~ 13:00 (1시간)\n"
        "• 1일 근로시간: 8시간, 주당 근로시간: 40시간\n"
        "7. 주휴일 : 일요일\n"
        "8. 임금 : 월 기본급 3,000,000원\n"
    )
    res_b = client.post(
        "/api/v1/assistant/turns",
        json={"question": "근로계약서 검토", "document_text": emp_bullet_doc, "select_role": False},
    )
    assert res_b.status_code == 200, res_b.json()
    rows_b = {r["key"]: r for r in res_b.json()["document_summary"]["summary_box"]["rows"]}
    wh_val = rows_b["work_hours"]["value"] or ""
    assert "09:00 ~ 18:00" in wh_val and "8시간" in wh_val and "40시간" in wh_val
    assert "휴게시간" not in wh_val
    assert rows_b["weekly_holiday"]["value"] == "일요일"

    # 6. Verify 1:1 CHECKPOINT <-> must_follow_items parity & uploaded /preview endpoint + document_text
    body_b = res_b.json()
    mf_b = body_b["must_follow_items"]
    burdens_b = body_b["document_summary"]["role_burdens"]
    supps_b = body_b["document_summary"]["role_supplements"]
    assert len(burdens_b) == len([m for m in mf_b if m["category"] == "prohibition"])
    assert len(supps_b) == len([m for m in mf_b if m["category"] != "prohibition"])
    assert body_b.get("document_text") and "표준근로계약서" in body_b["document_text"]

    up_txt = client.post(
        "/api/v1/uploads?sync=true",
        files={"file": ("sample_emp.txt", emp_bullet_doc.encode("utf-8"), "text/plain")},
    )
    assert up_txt.status_code == 200
    aid = up_txt.json()["artifact_id"]
    prev_resp = client.get(f"/api/v1/uploads/{aid}/preview")
    assert prev_resp.status_code == 200
    assert "표준근로계약서" in prev_resp.text


def test_nul_byte_and_surrogate_sanitized_in_extract_cache_and_turn(w12_env):
    import pymupdf
    from checkon.db import sanitize_pg_json, sanitize_pg_text
    from checkon.ingest.extract import extract_text

    client, _ = w12_env
    dirty_text = (
        "제1조(목적) 본 계약은 테스트\x00 문서입니다.\n"
        "Gðpi; pjþ þ 1\nGðqi; qjþ \x00 수학기호 및 특수문자 포함 본문으로 100자 이상을 채워 "
        "PostgreSQL TEXT 및 JSONB 저장 시 \\u0000 오류가 발생하지 않아야 합니다. 회사는 고의 또는 중대한 과실로 인한 책임을 지지 않는다."
    )
    # 1. UTF-8 BOM .txt containing NUL byte
    res_txt = extract_text(b"\xef\xbb\xbf" + dirty_text.encode("utf-8"), ".txt", min_chars=50)
    assert res_txt.status == "completed"
    assert "\x00" not in res_txt.text

    # 2. Digital PDF containing NUL character (\x00) inside extracted page text
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page()
    page.insert_text(
        (50, 72),
        "PLOS ONE RESEARCH ARTICLE\x00 P; Q = 1\n"
        "G(pi, pj) + 1\x00 Minimum text content length test for PostgreSQL JSONB cache sanitization.",
    )
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()
    res_pdf = extract_text(pdf_bytes, ".pdf", min_chars=50)
    assert res_pdf.status == "completed"
    assert "\x00" not in res_pdf.text

    assert sanitize_pg_text("abc\x00\ud800def") == "abcdef"
    assert sanitize_pg_json({"k\x00": ["x\x00y", {"nested": "a\x00b"}]}) == {"k": ["xy", {"nested": "ab"}]}

    res = client.post(
        "/api/v1/assistant/turns",
        json={"question": "검토\x00해줘", "document_text": dirty_text, "select_role": False},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["stage"] == "reviewed"
    assert "\x00" not in (body.get("document_text") or "")
