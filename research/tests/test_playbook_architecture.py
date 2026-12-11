"""Tests for DB Standard Playbook architecture, Full-Context AI audit, and 5-page housing lease trap detection."""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

from sqlalchemy import text

from checkon.ai.contract_reviewer import (
    build_guide_legal_bases,
    extract_contract_clauses,
    extract_must_follow_items,
    persist_clause_reviews,
    review_clauses_with_db,
)
from checkon.ai.document_structure import prepare_document
from checkon.ai.playbook_engine import (
    load_effective_playbook,
    refine_doc_type_for_playbook,
    run_unified_playbook_audit,
)
from checkon.ai.playbook_seed import seed_playbooks
from checkon.models import LegalDocument, LegalSegment, LegalVersion

HOUSING_LEASE_SAMPLE = """주택 전세계약서
계약 당사자와 목적물
임대인 윤서림과 임차인 문해온은 아래 주택에 관하여 신규 전세계약을 체결한다.
임대인 윤서림 · 주소 새온시 해솔구 나루길 8, 401호
임대 범위 804호 전부와 그에 딸린 공용시설의 통상 사용

제1조 (보증금과 지급 일정)
① 전세보증금은 금 이억사천만원정(240,000,000원)이며 월차임은 없다. 계약금 24,000,000원은 계약일에 지급하고, 잔금 216,000,000원은 2027년 1월 15일에 지급한다.
② 계약금과 잔금은 양 당사자가 확인한 임대인 명의 계좌로 송금한다.

제2조 (임대차기간 및 인도)
임대차기간은 2027년 1월 15일부터 2029년 1월 14일까지로 한다. 임대인은 잔금 지급과 동시에 기존 점유자를 퇴거시키고 열쇠를 넘긴다.

제3조 (등기와 선순위 권리)
① 임대인은 계약 당시 이 주택을 단독 소유하며 등기사항증명서상 근저당권, 전세권, 압류 및 가압류가 없음을 확인한다.
② 임대인은 계약일부터 임차인이 주택을 인도받아 전입신고를 마친 다음 날까지 새로운 담보권을 설정하거나 소유권을 이전하지 않는다.

제4조 (정보 제시 및 입주 절차)
① 임대인은 계약 체결 시 법령에 따라 선순위 임대차 정보와 납세증명서를 제시한다.
② 입주 초기의 주소 확인은 임대인이 담당한다. 임차인은 잔금 지급일부터 30일 동안 전입신고를 유예하고, 그 기간 중 전입신고와 확정일자 신청에는 임대인의 사전 서면 동의를 받는다.
③ 계약이 신고 대상이면 당사자는 법정 기한 내에 주택임대차 신고를 한다.

제5조 (입주 전 수리)
임대인은 안방 창문 잠금장치 조정과 주방 수전 누수 수리를 인도일 전까지 자기 비용으로 마친다.

제6조 (사용 목적 및 관리)
① 임차인은 주택을 주거 목적으로 사용하고 임대인의 동의 없이 전대하지 않는다.
② 임대인은 수리나 점검을 위해 출입할 필요가 있으면 방문 목적과 시간을 미리 알린다.

제7조 (수선의 분담)
① 임대인은 보일러 본체, 주요 급배수관 등 주택 사용에 필요한 설비를 유지한다.
② 임차인은 고장이나 누수를 발견하면 발생 위치를 알린다.

제8조 (관리비 및 공과금)
① 공용관리비는 월 약 95,000원으로 예상하며 실제 고지액 기준으로 부담한다.
② 임차인이 대신 낸 장기수선충당금은 퇴거 때 임대인이 돌려준다.

제9조 (계약의 갱신과 통지)
① 당사자는 계약기간 종료일을 최종 퇴거일로 확정한다. 임차인은 계약 체결과 동시에 계약갱신요구권을 행사하지 않기로 하며, 임대인은 갱신 요청이 있더라도 이를 받아들일 의무를 지지 않는다.
② 갱신, 종료 또는 계약 조건 변경에 관한 의사표시는 도달 여부를 확인할 수 있는 방식으로 한다.

제10조 (해제와 해지)
한쪽이 계약상 의무를 이행하지 않으면 상대방은 상당한 기간을 두고 이행을 요구한 뒤 계약을 해제하거나 해지할 수 있다.

제11조 (인도와 보증금 반환)
① 임차인은 임대차 종료일에 주택을 먼저 반환한다. 임대인은 후속 임차인의 잔금을 수령한 날부터 30일 이내에 보증금 잔액을 지급하고, 그 전까지의 기간에 대해서는 지연이자를 부담하지 않는다.
② 미납 비용 또는 임차인 책임의 손해는 항목별 근거를 제공하여 정산하고, 다툼이 없는 보증금은 주택 반환과 동시에 지급한다.

제12조 (분쟁의 처리)
협의가 이루어지지 않으면 주택임대차분쟁조정위원회에 조정을 신청하거나 관할 법원에 청구할 수 있다.
"""


def _seed_synthetic_housing_laws(db_session) -> None:
    doc = LegalDocument(source_type="law", source_id="900001", title="주택임대차보호법")
    civil = LegalDocument(source_type="law", source_id="900002", title="민법")
    db_session.add_all([doc, civil])
    db_session.flush()
    v1 = LegalVersion(document_id=doc.id, version_key="2025-01")
    v2 = LegalVersion(document_id=civil.id, version_key="2025-01")
    db_session.add_all([v1, v2])
    db_session.flush()
    segs = [
        (v1.id, "art_0003001_p_1", 1, "제3조(대항력 등)", "① 임대차는 그 등기가 없는 경우에도 임차인이 주택의 인도와 주민등록을 마친 때에는 그 다음 날부터 제삼자에 대하여 효력이 생긴다."),
        (v1.id, "art_0003021_p_2", 2, "제3조의2(보증금의 회수)", "② 대항요건과 임대차계약증서상의 확정일자를 갖춘 임차인은 후순위권리자나 그 밖의 채권자보다 우선하여 보증금을 변제받을 권리가 있다."),
        (v1.id, "art_0004001_p_2", 3, "제4조(임대차기간 등)", "② 임대차기간이 끝난 경우에도 임차인이 보증금을 반환받을 때까지는 임대차관계가 존속되는 것으로 본다."),
        (v1.id, "art_0006031_p_1", 4, "제6조의3(계약갱신 요구 등)", "① 임대인은 임차인이 임대차기간이 끝나기 6개월 전부터 2개월 전까지의 기간 이내에 계약갱신을 요구할 경우 정당한 사유 없이 거절하지 못한다."),
        (v1.id, "art_0010001", 5, "제10조(강행규정)", "이 법에 위반된 약정으로서 임차인에게 불리한 것은 그 효력이 없다."),
        (v2.id, "art_0536001_p_1", 1, "제536조(동시이행의 항변권)", "① 쌍무계약의 당사자 일방은 상대방이 그 채무이행을 제공할 때까지 자기의 채무이행을 거절할 수 있다."),
    ]
    for vid, path, ord_no, heading, txt in segs:
        db_session.add(LegalSegment(version_id=vid, path=path, ordinal=ord_no, heading=heading, text=txt, char_start=0, char_end=len(txt)))
    db_session.flush()
    seed_playbooks(db_session)
    db_session.flush()


def test_playbook_hierarchy_templates_slots_and_legal_refs(db_session):
    _seed_synthetic_housing_laws(db_session)
    assert refine_doc_type_for_playbook("contract.lease", HOUSING_LEASE_SAMPLE) == "contract.lease.housing"

    pb = load_effective_playbook(db_session, "contract.lease", role="tenant", document=HOUSING_LEASE_SAMPLE)
    assert pb["effective_doc_type_id"] == "contract.lease.housing"
    assert pb["chain"] == ["common", "contract", "contract.lease", "contract.lease.housing"]
    assert len(pb["templates"]) >= 1
    assert any(t["code"] == "moj.housing_lease_standard" for t in pb["templates"])
    assert len(pb["slots"]) >= 7

    rule_codes = {r["code"] for r in pb["rules"]}
    assert {
        "common.gross_negligence_indemnity",
        "lease.housing.opposability_defer",
        "lease.housing.renewal_prewaiver",
        "lease.housing.deposit_defer_no_interest",
    }.issubset(rule_codes)

    opposability = pb["rules_by_code"]["lease.housing.opposability_defer"]
    assert len(opposability["verified_refs"]) >= 2
    assert all("주택임대차보호법" in ref["title"] for ref in opposability["verified_refs"])

    # Commercial lease must NOT inherit housing-only Playbook rules
    pb_comm = load_effective_playbook(
        db_session,
        "contract.lease",
        role="tenant",
        document="상가건물임대차계약서 권리금 회수 기회 보호 및 점포 임대차",
    )
    assert pb_comm["effective_doc_type_id"] == "contract.lease.commercial"
    comm_codes = {r["code"] for r in pb_comm["rules"]}
    assert "lease.commercial.key_money_protection" in comm_codes
    assert "lease.common.restoration_normal_wear" in comm_codes
    assert "lease.housing.opposability_defer" not in comm_codes
    assert "lease.housing.renewal_prewaiver" not in comm_codes

    # Schema parent_code ancestry fallback
    from checkon.api.assistant_logic import resolve_schema
    schema, _ = resolve_schema(db_session, True, "contract.lease.housing", "risk_review", None)
    if schema:
        assert schema.get("document_type_id") in ("contract.lease.housing", "contract.lease")


def test_5page_housing_lease_catches_all_traps_without_llm_and_with_full_context_ai(db_session):
    _seed_synthetic_housing_laws(db_session)
    signals = db_session.execute(text("SELECT document_type_id, signal_type, signal_value, weight FROM document_type_signals")).mappings().all()
    prepared = prepare_document(HOUSING_LEASE_SAMPLE, signals, classifier=lambda *_args: ("contract.lease", 0.9, ["주택"]))
    clauses = extract_contract_clauses(HOUSING_LEASE_SAMPLE, prepared["packets"])
    pb = load_effective_playbook(db_session, "contract.lease", role="tenant", document=HOUSING_LEASE_SAMPLE)

    # 1. Deterministic fallback check (even when offline/enable_llm=False)
    guides_offline = extract_must_follow_items(
        HOUSING_LEASE_SAMPLE, clauses, "tenant", doc_type_name="주택 임대차계약서", playbook=pb, enable_llm=False,
    )
    prohibitions = [g for g in guides_offline if g["category"] == "prohibition"]
    menus = {g["clause_title"] for g in prohibitions}
    assert {"전입신고·확정일자", "계약갱신요구권", "보증금 반환·선인도"}.issubset(menus)
    # Toxic 제11조 ① must NOT be emitted as a benign "30일 이내 지급 엄수" deadline guide
    deadlines = [g for g in guides_offline if g["category"] == "deadline"]
    assert not any("보증금 잔액을 지급" in d.get("action_text", "") for d in deadlines)

    # Legal bases resolve cleanly to Housing Lease Protection Act / Civil Act (no animal law noise!)
    bases = build_guide_legal_bases(db_session, guides_offline, doc_type_id=pb["effective_doc_type_id"])
    all_titles = {ev["title"] for b in bases for ev in b.get("evidence_refs", [])}
    assert "주택임대차보호법" in all_titles
    assert not any("동물" in t for t in all_titles)

    # 2. Full-Context Unified Playbook AI call check (verifying system_prompt/user_prompt + parsed_json + no [:6]/[:16] truncation)
    captured_calls = []

    class FakeAdapter:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def generate_json(self, *, purpose, system_prompt, user_prompt, **extra):
            payload = json.loads(user_prompt)
            captured_calls.append((purpose, system_prompt, payload))
            cls_list = payload["clauses"]
            idx_art4 = next(c["clause_index"] for c in cls_list if "전입신고" in c["text"] and "유예" in c["text"])
            idx_art9 = next(c["clause_index"] for c in cls_list if "계약갱신요구권" in c["text"])
            idx_art11_1 = next(c["clause_index"] for c in cls_list if "먼저 반환한다" in c["text"])
            idx_art11_2 = next(c["clause_index"] for c in cls_list if "주택 반환과 동시에 지급한다" in c["text"])
            res_obj = {
                "findings": [
                    {
                        "clause_index": idx_art4,
                        "matched_rule_code": "lease.housing.opposability_defer",
                        "finding_origin": "playbook_match",
                        "contradicts_clause_index": 0,
                        "severity": "critical",
                        "menu_label": "전입신고·확정일자",
                        "action_text": "30일 전입신고 유예 및 사전 동의 요구 삭제",
                        "reason": "대항력 및 우선변제권 확보를 30일간 차단해 보증금 회수 순위가 위험합니다.",
                        "recommended_text": "임차인은 잔금 지급 즉시 동의 없이 전입신고와 확정일자를 신청할 수 있다.",
                        "legal_queries": ["주택임대차보호법 제3조"],
                    },
                    {
                        "clause_index": idx_art9,
                        "matched_rule_code": "lease.housing.renewal_prewaiver",
                        "finding_origin": "playbook_match",
                        "contradicts_clause_index": 0,
                        "severity": "critical",
                        "menu_label": "계약갱신요구권",
                        "action_text": "갱신요구권 사전 포기 조항 삭제",
                        "reason": "주택임대차보호법 제6조의3에 반하는 사전 포기 약정은 제10조에 따라 무효입니다.",
                        "recommended_text": "임대차의 갱신은 주택임대차보호법 제6조의3 등 관계 법령에 따른다.",
                        "legal_queries": ["주택임대차보호법 제6조의3"],
                    },
                    {
                        "clause_index": idx_art11_1,
                        "matched_rule_code": "lease.housing.deposit_defer_no_interest",
                        "finding_origin": "contradiction",
                        "contradicts_clause_index": idx_art11_2,
                        "severity": "critical",
                        "menu_label": "보증금 반환·선인도",
                        "action_text": "선인도 및 후속 임차인 잔금 연동 유예 삭제",
                        "reason": "선반환 및 30일 반환 유예·지연이자 배제는 동시이행 원칙 및 제11조 ②와 모순됩니다.",
                        "recommended_text": "주택 인도와 보증금 전액 반환은 동시이행으로 한다.",
                        "legal_queries": ["주택임대차보호법 제4조", "민법 제536조"],
                    },
                ]
            }
            return SimpleNamespace(parsed_json=res_obj, raw_output=json.dumps(res_obj, ensure_ascii=False))

    pb_findings = run_unified_playbook_audit(
        clauses,
        role_label="임차인",
        doc_type_name="주택 임대차계약서",
        playbook=pb,
        adapter_cls=FakeAdapter,
    )
    assert len(captured_calls) == 1  # Full-context handled all clauses in ONE pass
    assert len(captured_calls[0][2]["clauses"]) == len(clauses)
    assert len(captured_calls[0][2]["document_clause_index"]) >= len(clauses) - 2
    assert len(captured_calls[0][2]["candidate_contradictions"]) >= 2
    assert any(f["finding_origin"] == "contradiction" and f["contradicts_clause_index"] for f in pb_findings)

    clause_reviews = review_clauses_with_db(
        db_session,
        clauses,
        role="tenant",
        doc_type_id=pb["effective_doc_type_id"],
        playbook=pb,
        playbook_findings=pb_findings,
        enable_llm=True,
    )
    risk_high = [r for r in clause_reviews if r["verdict"] == "risk_high"]
    assert len(risk_high) >= 3
    assert any(r.get("contradicts_clause_index") for r in risk_high)
    assert any(r.get("playbook_rule_id") is not None for r in risk_high)

    sid = uuid.uuid4()
    persist_clause_reviews(
        db_session,
        analysis_id=None,
        session_id=sid,
        document_hash="test-lease-hash",
        evaluated_role="tenant",
        reviews=clause_reviews,
    )
    db_session.flush()
    persisted = db_session.execute(
        text(
            "SELECT count(*) FROM contract_clause_reviews "
            "WHERE session_id = :sid AND verdict = 'risk_high' AND playbook_rule_id IS NOT NULL"
        ),
        {"sid": sid},
    ).scalar()
    assert persisted >= 3


def test_cross_clause_contradiction_graph_offline_override_and_numeric(db_session):
    from checkon.ai.contradiction_auditor import (
        detect_cross_clause_contradictions,
        merge_contradiction_pairs,
    )
    from checkon.ai.contract_reviewer import DOC_SUMMARY_SPECS, _resolve_family_entry

    _seed_synthetic_housing_laws(db_session)
    signals = db_session.execute(
        text("SELECT document_type_id, signal_type, signal_value, weight FROM document_type_signals")
    ).mappings().all()

    # 1. Offline detection on HOUSING_LEASE_SAMPLE must catch BOTH opposability and deposit_return pairs
    prepared = prepare_document(HOUSING_LEASE_SAMPLE, signals, classifier=lambda *_args: ("contract.lease", 0.9, ["주택"]))
    clauses = extract_contract_clauses(HOUSING_LEASE_SAMPLE, prepared["packets"])
    det = detect_cross_clause_contradictions(clauses, doc_type_id="contract.lease.housing", role="tenant")
    pair_menus = {p["menu_label"] for p in det["pairs"]}
    assert {"전입신고·확정일자", "보증금 반환·선인도"}.issubset(pair_menus)

    pb = load_effective_playbook(db_session, "contract.lease", role="tenant", document=HOUSING_LEASE_SAMPLE)
    guides_offline = extract_must_follow_items(
        HOUSING_LEASE_SAMPLE, clauses, "tenant", doc_type_name="주택 임대차계약서", playbook=pb, enable_llm=False,
    )
    assert any(g.get("contradicts_clause_index") for g in guides_offline)
    merged = merge_contradiction_pairs(clauses, guides_offline, [], det)
    assert len(merged) >= 2
    assert any(p["contradiction_type"] == "nullification" for p in merged)
    assert any(p["contradiction_type"] == "direct_conflict" for p in merged)

    # 2. Priority override + numeric percentage conflict test
    override_contract = """가맹계약서
제1조 (계약 해지 절차)
어느 일방이 계약을 위반한 경우 상대방은 14일 이상의 상당한 기간을 정해 서면 최고한 후 계약을 해지할 수 있다.

제2조 (위약금 기준)
계약 위반에 따른 위약금은 총 가맹금의 10%로 정한다.

제15조 (특약 우선 적용)
이 계약의 특약사항이 본문 조항과 다른 경우 본문보다 특약이 우선하여 적용된다.

제16조 (특약 - 즉시 해지 및 위약금)
본사의 판단으로 가맹점주의 위반이 인정되면 사전 최고 없이 즉시 계약을 해지하며 위약금은 총 가맹금의 35%로 한다.
"""
    prep2 = prepare_document(override_contract, signals, classifier=lambda *_args: ("contract.franchise_agency", 0.9, ["가맹"]))
    clauses2 = extract_contract_clauses(override_contract, prep2["packets"])
    det2 = detect_cross_clause_contradictions(clauses2, doc_type_id="contract.franchise_agency", role="contractor")
    types2 = {p["contradiction_type"] for p in det2["pairs"]}
    assert "override_trap" in types2
    assert "asymmetry_or_numeric" in types2

    # 3. Verify all 5 new contract/terms families have dedicated DOC_SUMMARY_SPECS
    for new_dt in ("contract.franchise_agency", "contract.ip_creative", "contract.invest_partner", "contract.settlement", "terms.consumer_life"):
        assert _resolve_family_entry(new_dt, DOC_SUMMARY_SPECS) is not None


def test_expanded_playbook_v2_families_schemas_overlays_and_domain_inference(db_session):
    from checkon.api.assistant import _DOC_TYPE_DEFAULT_PURPOSE, _bind_adapter_model
    from checkon.api.assistant_logic import resolve_schema
    from checkon.issue_discovery.domain_config import infer_domain_3stage

    seed_playbooks(db_session)
    db_session.flush()

    r_cnt = db_session.execute(text("SELECT count(*) FROM playbook_rules WHERE is_active = true")).scalar()
    s_cnt = db_session.execute(text("SELECT count(*) FROM standard_slots WHERE is_active = true")).scalar()
    t_cnt = db_session.execute(text("SELECT count(*) FROM standard_templates WHERE is_active = true")).scalar()
    assert r_cnt >= 44
    assert s_cnt >= 46
    assert t_cnt >= 14

    expected_families = {
        "contract.franchise_agency": ("franchise_review", "contractor", "consumer"),
        "contract.ip_creative": ("ip_creative_review", "contractor", "civil"),
        "contract.invest_partner": ("invest_review", "investor", "finance"),
        "contract.settlement": ("settlement_review", "contractor", "civil"),
        "terms.consumer_life": ("consumer_terms_review", "consumer", "consumer"),
    }
    for dt_id, (purpose_code, role, expected_dom) in expected_families.items():
        assert _DOC_TYPE_DEFAULT_PURPOSE.get(dt_id) == purpose_code
        schema, overlay = resolve_schema(db_session, True, dt_id, purpose_code, role)
        assert schema is not None, f"missing analysis_schema for {dt_id}"
        assert schema["document_type_id"] == dt_id
        assert overlay is not None, f"missing role_overlay for {dt_id}/{role}"
        inferred = infer_domain_3stage(db_session, combined_text="", document_type_id=dt_id)
        assert inferred["domain_code"] == expected_dom

    # Bound adapter must retain provider='qwen' so local Qwen compaction triggers
    from checkon.ai.qwen_adapter import QwenAdapter
    bound = _bind_adapter_model(QwenAdapter, "qwen2.5:7b-instruct-q4_k_m")
    assert getattr(bound, "provider", None) == "qwen"
    assert getattr(bound(), "model_name", None) == "qwen2.5:7b-instruct-q4_k_m"


def test_playbooks_api_overview_revisions_rule_patch_and_feedback(client, db_session):
    seed_playbooks(db_session)
    db_session.commit()

    ov_resp = client.get("/api/v1/playbooks")
    assert ov_resp.status_code == 200
    ov = ov_resp.json()
    assert ov["total_rules"] >= 44
    assert ov["total_slots"] >= 46
    assert len(ov["templates"]) >= 14

    det_resp = client.get("/api/v1/playbooks/contract.franchise_agency")
    assert det_resp.status_code == 200
    det = det_resp.json()
    assert det["effective_doc_type_id"] == "contract.franchise_agency"
    rule_codes = {r["code"] for r in det["rules"]}
    assert "franchise.information_disclosure_waiver" in rule_codes
    assert any(s["slot_key"] == "franchise_fee" for s in det["slots"])

    target_tpl = ov["templates"][0]
    orig_ver = target_tpl["standard_version"]
    rev_id = None
    target_rule = det["rules"][0]
    orig_active = target_rule["is_active"]
    fb_ids = []

    try:
        # 1. Template revision registration
        rev_resp = client.post(
            f"/api/v1/playbooks/templates/{target_tpl['id']}/revisions",
            json={"version_tag": "2026-test-rev", "change_summary": "테스트 개정 이력", "changed_by": "pytest"},
        )
        assert rev_resp.status_code == 201
        rev_id = rev_resp.json()["revision_id"]

        # 2. Rule toggle patch
        patch_resp = client.patch(
            f"/api/v1/playbooks/rules/{target_rule['id']}",
            json={"is_active": not orig_active},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["is_active"] is (not orig_active)

        # 3. Feedback create -> list -> patch status
        fb1 = client.post(
            "/api/v1/playbooks/feedback",
            json={
                "document_type_id": "contract.franchise_agency",
                "playbook_rule_id": target_rule["id"],
                "clause_index": 3,
                "clause_title": "가맹금 반환",
                "feedback_kind": "false_positive",
                "user_note": "정상 반환 조항인데 오탐됨",
            },
        )
        assert fb1.status_code == 201
        fb_ids.append(fb1.json()["feedback_id"])

        fb2 = client.post(
            "/api/v1/playbooks/feedback",
            json={
                "document_type_id": "contract.franchise_agency",
                "clause_title": "제12조 영업지역 침해",
                "feedback_kind": "missed_trap",
                "user_note": "반경 500m 보호 제외 특약 미탐",
            },
        )
        assert fb2.status_code == 201
        fb_ids.append(fb2.json()["feedback_id"])

        list_fb = client.get("/api/v1/playbooks/feedback?status=open")
        assert list_fb.status_code == 200
        returned_ids = {item["id"] for item in list_fb.json()["items"]}
        assert set(fb_ids).issubset(returned_ids)

        upd_fb = client.patch(f"/api/v1/playbooks/feedback/{fb_ids[1]}", json={"status": "applied"})
        assert upd_fb.status_code == 200
        assert upd_fb.json()["status"] == "applied"
    finally:
        # Clean up test mutations so seeded state stays clean
        if rev_id is not None:
            db_session.execute(text("DELETE FROM playbook_template_revisions WHERE id=:id"), {"id": rev_id})
            db_session.execute(text("UPDATE standard_templates SET standard_version=:v WHERE id=:tid"), {"v": orig_ver, "tid": target_tpl["id"]})
        db_session.execute(text("UPDATE playbook_rules SET is_active=:a WHERE id=:id"), {"a": orig_active, "id": target_rule["id"]})
        if fb_ids:
            db_session.execute(text("DELETE FROM playbook_feedback WHERE id = ANY(:ids)"), {"ids": fb_ids})
        db_session.commit()


def test_method_a_standard_docx_tracked_copy_and_residual_conflict_check(client):
    import pymupdf
    from checkon.ai.contradiction_auditor import verify_revised_contract_consistency
    from checkon.ai.contract_exporter import (
        apply_contract_revisions,
        build_revised_contract_docx,
        build_revised_contract_pdf,
    )

    sample_employment = """표준근로계약서
사용자 가상미래 주식회사(이하 “회사”라 한다)와 근로자 이예시(이하 “근로자”라 한다)는 다음과 같이 근로계약을 체결한다.
사용자 (회사)
상호(사업체명): 가상미래 주식회사
대표자: 김가상
사업장 주소: 서울특별시 예시구 모형로 10
근로자
성명: 이예시
주소: 서울특별시 예시구 시험로 20
2. 계약일: 2026년 11월 30일
3. 근로개시일: 2027년 1월 1일
4. 근무장소: 서울특별시 예시구 모형로 10
5. 업무내용: 사무행정 및 고객지원
6. 근로시간: 09:00 ~ 18:00
7. 주휴일: 일요일
8. 임금: 월 기본급 3,000,000원, 지급일 매월 25일
9. 연차유급휴가: 근로기준법에 따라 부여한다.
특약사항
① 업무상 필요 시 사용자 지시로 연장·야간·휴일근로를 하며 별도 수당은 청구하지 않는다.
② 회사의 사정에 의해 별도 사전 최고 없이 즉시 계약을 해지할 수 있다.
③ 근로자는 성실히 직무를 수행한다.
④ 과도한 비밀제한 특약은 삭제한다.
2026년 11월 30일
사용자 (회사)
상호: 가상미래 주식회사
서명(또는 날인): ________________
근로자
성명: 이예시
서명(또는 날인): ________________
"""

    revisions_clean = [
        {
            "menu_label": "임금·수당",
            "original_text": "① 업무상 필요 시 사용자 지시로 연장·야간·휴일근로를 하며 별도 수당은 청구하지 않는다.",
            "revised_text": "사용자는 연장·야간 및 휴일근로에 대하여 근로기준법 제56조에 따라 통상임금의 100분의 50 이상을 가산한 수당을 지급한다.",
            "legal_basis": "근로기준법 제56조",
        },
        {
            "menu_label": "해지 절차",
            "original_text": "② 회사의 사정에 의해 별도 사전 최고 없이 즉시 계약을 해지할 수 있다.",
            "revised_text": "사용자는 정당한 사유와 근로기준법상 서면 통지 절차를 거친 경우에 한해 해지할 수 있다.",
            "legal_basis": "근로기준법 제23조·제27조",
        },
        {
            "menu_label": "불필요 특약 삭제",
            "original_text": "④ 과도한 비밀제한 특약은 삭제한다.",
            "revised_text": "[삭제]",
            "legal_basis": "직업선택의 자유",
        },
    ]
    additions = [
        {
            "menu_label": "퇴직금",
            "value": "계속근로기간 1년 이상 퇴직 시 퇴직일로부터 14일 이내에 법정 퇴직금을 지급한다.",
            "example": "",
            "legal_basis": "근로자퇴직급여 보장법",
        }
    ]

    # 1. Clean revisions: tracked items contain kept, modified, deleted, AND added; post-rewrite check passes!
    applied = apply_contract_revisions(sample_employment, revisions=revisions_clean, additions=additions)
    statuses = {it["status"] for it in applied["tracked_items"]}
    assert {"kept", "modified", "deleted", "added"}.issubset(statuses)
    consistency_ok = verify_revised_contract_consistency(
        applied["revised_document"],
        tracked_items=applied["tracked_items"],
        doc_type_id="contract.employment",
    )
    assert consistency_ok["status"] == "passed"
    assert consistency_ok["conflict_count"] == 0

    # 2. Incomplete revision where a new protective clause conflicts with a surviving clause (② still immediate termination)
    #    AND/OR a new addition specifies conflicting payday (매월 10일 vs surviving 매월 25일)
    revisions_incomplete = [revisions_clean[0]]
    additions_conflicting = [
        {
            "menu_label": "해지 보호 특약",
            "value": "사용자가 계약을 해지하려면 14일 이상 서면 최고한 후 해지하여야 한다.",
            "example": "",
            "legal_basis": "민법 제544조",
        },
        {
            "menu_label": "급여 지급 특약",
            "value": "회사는 임금을 매월 10일에 지급한다.",
            "example": "",
            "legal_basis": "근로기준법 제43조",
        },
    ]
    verify_bad = client.post(
        "/api/v1/assistant/verify-draft",
        json={
            "document_text": sample_employment,
            "doc_type_id": "contract.employment",
            "doc_type_name": "표준근로계약서",
            "revisions": revisions_incomplete,
            "additions": additions_conflicting,
        },
    )
    assert verify_bad.status_code == 200
    v_data = verify_bad.json()
    assert v_data["status"] == "warnings_found"
    assert v_data["conflict_count"] >= 2
    kinds = {c["conflict_kind"] for c in v_data["conflicts"]}
    assert "new_vs_existing" in kinds or "numeric_mismatch" in kinds

    # 3. Export editable Method A DOCX & combined PDF (Clean + Tracked Check-Copy + Appendix)
    docx_bytes, meta = build_revised_contract_docx(
        sample_employment,
        doc_type_id="contract.employment",
        doc_type_name="표준근로계약서",
        revisions=revisions_clean,
        additions=additions,
    )
    assert docx_bytes[:2] == b"PK"
    assert meta["consistency"]["status"] == "passed"

    resp_docx = client.post(
        "/api/v1/assistant/export-docx",
        json={
            "document_text": sample_employment,
            "doc_type_id": "contract.employment",
            "doc_type_name": "표준근로계약서",
            "revisions": revisions_clean,
            "additions": additions,
            "include_diff_table": True,
        },
    )
    assert resp_docx.status_code == 200
    assert resp_docx.content[:2] == b"PK"

    pdf_bytes = build_revised_contract_pdf(
        sample_employment,
        doc_type_name="표준근로계약서",
        doc_type_id="contract.employment",
        revisions=revisions_clean,
        additions=additions,
        include_diff_table=True,
        include_tracked_copy=True,
        export_mode="standard_template",
    )
    pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    full_pdf_text = "\n".join(p.get_text() or "" for p in pdf_doc)
    assert "표준근로계약서" in full_pdf_text
    assert "체크표시" in full_pdf_text
    assert "[유지" in full_pdf_text
    assert "[수정" in full_pdf_text
    assert "[삭제" in full_pdf_text
    assert "[추가" in full_pdf_text
    assert "상충 검증 통과" in full_pdf_text
    assert "부록." in full_pdf_text


def test_open_semantic_rejects_lawful_employment_specs_and_hallucinated_articles(db_session):
    from checkon.ai.contract_reviewer import _collect_verified_legal_refs, extract_must_follow_items
    from checkon.ai.playbook_engine import is_plausible_open_semantic_finding, run_unified_playbook_audit
    from checkon.ai.retriever import LegalRetriever

    # 1. Exact reproduction of all 6 false-positive open_semantic outputs reported by user
    false_cases = [
        ("12:00 ~ 13:00 (1시간)", "휴게시간 조항", "휴게시간 조항 수정", "근로기준법 제24조에 따라 근로자에게 1시간의 휴게시간을 보장해야 합니다. 그러나 본 조항은 휴게시간을 1시간으로 제한하고 있어 위반 소지가 있습니다.", "12:00 ~ 13:00 (1시간)의 휴게시간을 보장한다."),
        ("1일 근로시간: 8시간, 주당 근로시간: 40시간", "근로시간 조항", "근로시간 조항 수정", "근로기준법 제22조에 따라 주당 근로시간은 40시간을 초과할 수 없습니다. 본 조항은 주당 근로시간을 40시간으로 제한하고 있으므로 위반 소지", "주 40시간 이내로 근로한다."),
        ("월 기본급: 3,000,000원 (세전)", "월 기본급 조항", "월 기본급 조항 수정", "근로기준법 제26조에 따라 기본급은 최저임금 이상이어야 합니다. 본 조항은 월 기본급을 3,000,000원으로 정하고 있으므로 위반", "월 기본급 3,000,000원을 지급한다."),
        ("매월 25일 (해당 월의 임금을 지급함)", "지급일 조항", "지급일 조항 수정", "근로기준법 제27조에 따라 지급일을 매월 25일로 정하고 있으므로 위반", "매월 25일에 지급한다."),
        ("근로기준법에 따라 1년간 80% 이상 출근한 경우 15일의 연차유급휴가를 부여한다.", "연차유급휴가 조항", "연차유급휴가 조항 수정", "근로기준법 제44조에 따라 15일의 연차유급휴가를 부여받을 권리가 있습니다. 본 조항은 15일 부여하므로 위반", "15일의 연차유급휴가를 부여한다."),
        ("국민연금, 건강보험, 고용보험, 산업재해보상보험 등 관련 법령에 따른 사회보험에 가입한다.", "사회보험 조항", "사회보험 조항 수정", "근로기준법 제41조에 따라 사회보험에 가입해야 합니다.", "사회보험에 가입한다."),
    ]
    for orig, menu, action, reason, rec in false_cases:
        assert is_plausible_open_semantic_finding(orig, menu, action, reason, rec) is False, f"False positive leaked: {menu}"

    # Genuine novel open_semantic trap MUST still be kept!
    assert is_plausible_open_semantic_finding(
        "근로자는 입사와 동시에 개인 휴대전화 위치추적 앱 설치를 의무화하며 거부 시 징계해고한다.",
        "개인위치 감시",
        "개인 스마트폰 상시 위치추적 의무 삭제",
        "근로자 사생활 및 개인정보자기결정권을 과도하게 침해합니다.",
        "회사는 근로자의 개인 단말기에 상시 위치추적 앱 설치를 강제하지 않는다.",
    ) is True

    # 2. End-to-end check inside run_unified_playbook_audit & extract_must_follow_items
    clauses = [
        {"clause_index": 5, "title": "휴게시간", "text": "12:00 ~ 13:00 (1시간)"},
        {"clause_index": 6, "title": "근로시간", "text": "1일 근로시간: 8시간, 주당 근로시간: 40시간"},
        {"clause_index": 10, "title": "사회보험", "text": "국민연금, 건강보험, 고용보험, 산업재해보상보험 등 관련 법령에 따른 사회보험에 가입한다."},
        {"clause_index": 13, "title": "특약 ①", "text": "근로자는 입사와 동시에 개인 휴대전화 위치추적 앱 설치를 의무화하며 거부 시 징계해고한다."},
    ]

    class FakeHallucinatingAdapter:
        provider = "qwen"

        def __init__(self, **kwargs):
            pass

        def generate_json(self, **kwargs):
            return SimpleNamespace(
                parsed_json={
                    "findings": [
                        {
                            "clause_index": 5,
                            "matched_rule_code": "",
                            "finding_origin": "open_semantic",
                            "contradicts_clause_index": 0,
                            "contradiction_type": "none",
                            "severity": "warn",
                            "menu_label": "휴게시간 조항",
                            "action_text": "휴게시간 조항 수정",
                            "reason": "근로기준법 제24조에 따라 근로자에게 1시간의 휴게시간을 보장해야 합니다. 그러나 본 조항은 휴게시간을 1시간으로 제한하고 있어 위반",
                            "recommended_text": "12:00 ~ 13:00 (1시간)의 휴게시간을 보장한다.",
                            "legal_queries": ["근로기준법 제24조"],
                        },
                        {
                            "clause_index": 10,
                            "matched_rule_code": "",
                            "finding_origin": "open_semantic",
                            "contradicts_clause_index": 0,
                            "contradiction_type": "none",
                            "severity": "warn",
                            "menu_label": "사회보험 조항",
                            "action_text": "사회보험 조항 수정",
                            "reason": "근로기준법 제41조에 따라 사회보험에 가입해야 합니다.",
                            "recommended_text": "사회보험에 가입한다.",
                            "legal_queries": ["근로기준법 제41조"],
                        },
                        {
                            "clause_index": 13,
                            "matched_rule_code": "",
                            "finding_origin": "open_semantic",
                            "contradicts_clause_index": 0,
                            "contradiction_type": "none",
                            "severity": "critical",
                            "menu_label": "사생활·위치추적",
                            "action_text": "개인 단말기 상시 위치추적 강제 삭제",
                            "reason": "정당한 동의 없는 개인 위치정보 상시 수집 및 거부 시 징계는 개인정보보호법 위반 소지가 큽니다.",
                            "recommended_text": "회사는 근로자의 개인 휴대전화에 위치추적 앱 설치를 강제하지 아니한다.",
                            "legal_queries": ["개인정보 보호법"],
                        },
                    ]
                },
                raw_output="{}",
            )

    pb = {"rules": [], "rules_by_code": {}}
    audit_findings = run_unified_playbook_audit(
        clauses, role_label="근로자", doc_type_name="근로계약서", playbook=pb, adapter_cls=FakeHallucinatingAdapter
    )
    menus = {f["menu_label"] for f in audit_findings}
    assert menus == {"사생활·위치추적"}

    # 3. Verify hallucinated explicit article (art 24 경영상 해고 on '휴게시간') is filtered out when verify_topic_on_explicit=True
    from checkon.models import LegalDocument, LegalSegment, LegalVersion

    labor_doc = LegalDocument(source_type="law", source_id="900099", title="근로기준법")
    db_session.add(labor_doc)
    db_session.flush()
    ver = LegalVersion(document_id=labor_doc.id, version_key="2025-01")
    db_session.add(ver)
    db_session.flush()
    art24 = "사용자가 경영상 이유에 의하여 근로자를 해고하려면 긴박한 경영상의 필요가 있어야 한다."
    art54 = "사용자는 근로시간이 4시간인 경우에는 30분 이상, 8시간인 경우에는 1시간 이상의 휴게시간을 근로시간 도중에 주어야 한다."
    db_session.add_all([
        LegalSegment(version_id=ver.id, path="art_0024001_p_1", ordinal=1, heading="제24조(경영상 이유에 의한 해고의 제한)", text=art24, char_start=0, char_end=len(art24)),
        LegalSegment(version_id=ver.id, path="art_0054001_p_1", ordinal=2, heading="제54조(휴게)", text=art54, char_start=0, char_end=len(art54)),
    ])
    db_session.flush()

    refs = _collect_verified_legal_refs(
        LegalRetriever(db_session),
        ["근로기준법 제24조", "휴게시간"],
        doc_type_id="contract.employment",
        menu_label="휴게시간",
        topic_queries=["근로기준법 제24조", "휴게시간"],
        verify_topic_on_explicit=True,
    )
    assert all("제24조" not in r["path"] for r in refs)
    assert any("제54조" in r["path"] for r in refs)

    # Also verify extract_must_follow_items blocks fallback false positives cleanly
    guides = extract_must_follow_items(
        "휴게시간 12:00 ~ 13:00 (1시간)\n" + clauses[3]["text"],
        clauses,
        "employee",
        doc_type_name="근로계약서",
        playbook=pb,
        playbook_findings=audit_findings,
        enable_llm=False,
    )
    guide_titles = {g["clause_title"] for g in guides if g["category"] == "prohibition"}
    assert "휴게시간 조항" not in guide_titles
    assert "사회보험 조항" not in guide_titles
    assert "사생활·위치추적" in guide_titles


def test_seed_version_cache_invalidation_clean_llm_skip_and_export_header(client, db_session):
    import base64
    from checkon.ai.contract_reviewer import extract_must_follow_items
    from checkon.issue_discovery.cache import seed_version

    seed_playbooks(db_session)
    db_session.commit()

    # 1. All active playbook rules now have deterministic fallback_regex patterns
    missing_fb = db_session.execute(
        text("SELECT count(*) FROM playbook_rules WHERE is_active = true AND (fallback_regex IS NULL OR trim(fallback_regex) = '')")
    ).scalar()
    assert missing_fb == 0

    # 2. seed_version must change when playbook_rules changes so stale caches invalidate immediately
    v_before = seed_version(db_session)
    sample_rule = db_session.execute(text("SELECT id, is_active FROM playbook_rules ORDER BY id LIMIT 1")).first()
    assert sample_rule is not None
    try:
        db_session.execute(
            text("UPDATE playbook_rules SET is_active = :act WHERE id = :id"),
            {"act": not bool(sample_rule.is_active), "id": sample_rule.id},
        )
        db_session.flush()
        v_after = seed_version(db_session)
        assert v_after != v_before
    finally:
        db_session.execute(
            text("UPDATE playbook_rules SET is_active = :act WHERE id = :id"),
            {"act": bool(sample_rule.is_active), "id": sample_rule.id},
        )
        db_session.commit()

    # 3. Clean contract where run_unified_playbook_audit returned [] must NOT invoke fallback _llm_scan_unfair_clauses
    called = []

    class ExplodingAdapter:
        provider = "qwen"

        def __init__(self, **kwargs):
            pass

        def generate_json(self, **kwargs):
            called.append(kwargs.get("purpose"))
            raise AssertionError("Should not run redundant _llm_scan_unfair_clauses when playbook_findings=[] is supplied")

    clean_clauses = [{"clause_index": 1, "title": "제1조", "text": "임대인과 임차인은 신의성실 원칙에 따라 계약을 이행한다."}]
    extract_must_follow_items(
        "임대인과 임차인은 신의성실 원칙에 따라 계약을 이행한다.",
        clean_clauses,
        "tenant",
        doc_type_name="주택 임대차계약서",
        playbook={"rules": [], "rules_by_code": {}},
        playbook_findings=[],
        adapter_cls=ExplodingAdapter,
        enable_llm=True,
    )
    assert called == []

    # 4. Single-pass export-pdf and export-docx both return X-Checkon-Consistency header
    doc_sample = "표준근로계약서\n특약사항\n① 연장근로 시 별도 수당은 청구하지 않는다.\n"
    revs = [{
        "menu_label": "임금·수당",
        "original_text": "① 연장근로 시 별도 수당은 청구하지 않는다.",
        "revised_text": "사용자는 근로기준법 제56조에 따라 가산수당을 지급한다.",
        "legal_basis": "근로기준법 제56조",
    }]
    for ep in ("/api/v1/assistant/export-docx", "/api/v1/assistant/export-pdf"):
        resp = client.post(
            ep,
            json={
                "document_text": doc_sample,
                "doc_type_id": "contract.employment",
                "doc_type_name": "표준근로계약서",
                "revisions": revs,
                "additions": [],
                "include_diff_table": True,
                "include_tracked_copy": True,
                "export_mode": "standard_template",
            },
        )
        assert resp.status_code == 200
        hdr = resp.headers.get("X-Checkon-Consistency")
        assert hdr
        decoded = json.loads(base64.b64decode(hdr).decode("utf-8"))
        assert decoded["status"] == "passed"
        assert decoded["tracked_summary"]["modified"] == 1


def test_insurance_terms_no_employment_or_privacy_false_positives():
    """Auto-insurance terms with '과실 비율만큼 공제', '책임공제', and '개인정보를 보험사고 처리 목적 이용' must not trigger employment/privacy false positives."""
    ins_clauses = [
        {
            "clause_index": 1,
            "title": "제18조 피보험자",
            "text": "제18조 (피보험자) 「무보험자동차에 의한 상해」에서 피보험자는 기명피보험자 및 배우자이며 손해배상액을 확정할 경우 피해자의 과실 비율만큼 공제합니다.",
        },
        {
            "clause_index": 2,
            "title": "보험기간 ①",
            "text": "마지막 날 24시까지 보험기간이 유지되며 의무보험(책임공제)에 따라 보상합니다.",
        },
        {
            "clause_index": 3,
            "title": "보험회사의 개인정보 ①",
            "text": "보험회사는 피해자 및 증인의 개인정보를 보험사고의 처리를 위한 목적으로만 이용할 수 있습니다.",
        },
    ]
    ins_text = "\n".join(c["text"] for c in ins_clauses)
    ins_guides = extract_must_follow_items(
        ins_text,
        ins_clauses,
        "consumer",
        doc_type_name="보험 약관",
        summary_box={"doc_type_id": "terms.insurance", "rows": []},
        playbook={"effective_doc_type_id": "terms.insurance", "rules": [], "rules_by_code": {}},
        playbook_findings=[],
        enable_llm=False,
    )
    prohibitions = [g for g in ins_guides if g.get("category") == "prohibition"]
    assert prohibitions == [], f"Unexpected false positives on insurance terms: {prohibitions}"

    # Verify legitimate employment wage-penalty detection remains intact
    emp_clauses = [
        {
            "clause_index": 1,
            "title": "특약사항 ③",
            "text": "근로자가 퇴사 30일 전에 통지하지 않으면 마지막 달 임금에서 1,000,000원을 위약금으로 공제한다.",
        }
    ]
    emp_guides = extract_must_follow_items(
        emp_clauses[0]["text"],
        emp_clauses,
        "employee",
        doc_type_name="근로계약서",
        summary_box={"doc_type_id": "contract.employment", "rows": []},
        playbook={"effective_doc_type_id": "contract.employment", "rules": [], "rules_by_code": {}},
        playbook_findings=[],
        enable_llm=False,
    )
    assert any("임금·위약금" in str(g.get("clause_title")) for g in emp_guides)
