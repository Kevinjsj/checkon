"""3단계(Qwen 어댑터·법률 검색·인용 검증·LangGraph A~D·워커) 검증 테스트.

- 합성 픽스처만 사용한다.
- data/legal_raw는 건드리지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from paper_company.ai.citation_verifier import (
    evaluate_finding_publishability,
    verify_quote,
)
from paper_company.ai.qwen_adapter import (
    LLMResponse,
    ModelBudgetExceeded,
    QwenAdapter,
    record_model_call,
)
from paper_company.ai.retriever import LegalRetriever
from paper_company.ai.workflow import run_analysis_pipeline
from paper_company.models import (
    Analysis,
    AnalysisCase,
    AnalysisRun,
    CaseEvidence,
    CaseRevision,
    Citation,
    Finding,
    Job,
    LegalDocument,
    LegalSegment,
    LegalVersion,
    ModelCall,
    RunEvent,
    SearchChunk,
    SearchIndex,
    Workspace,
)
from paper_company.worker.runner import process_one


class _StubAdapter:
    """결정적 테스트용 LLM 스텁 어댑터."""

    provider = "qwen"
    model_name = "qwen2.5:14b"

    def __init__(self, responder) -> None:
        self._responder = responder
        self.calls: list[str] = []

    def generate_json(
        self,
        *,
        purpose: str,
        system_prompt: str,
        user_prompt: str,
        session: Session | None = None,
        job_id: int | None = None,
        run_id: int | None = None,
    ) -> LLMResponse:
        self.calls.append(purpose)
        payload = self._responder(purpose, user_prompt, len(self.calls))
        record_model_call(
            session,
            job_id=job_id,
            run_id=run_id,
            provider=self.provider,
            model=self.model_name,
            purpose=purpose,
            status="completed",
            input_tokens=120,
            output_tokens=80,
            latency_ms=15,
        )
        return LLMResponse(
            provider=self.provider,
            model=self.model_name,
            content=json.dumps(payload, ensure_ascii=False),
            parsed_json=payload,
            input_tokens=120,
            output_tokens=80,
            latency_ms=15,
        )


def _seed_legal_corpus(db: Session) -> dict[str, int]:
    """법령 1건, 판례 1건, 검증 사례 1건을 합성 시드한다."""
    idx = db.scalars(select(SearchIndex).where(SearchIndex.name == "legal_fts_trgm")).first()
    if idx is None:
        idx = SearchIndex(name="legal_fts_trgm", kind="fts_trgm", status="ready")
        db.add(idx)
        db.flush()

    ws = db.scalars(select(Workspace).where(Workspace.slug == "local")).one()

    # 1. 법령
    law_doc = LegalDocument(source_type="law", source_id="SYNTH_LAW_001", title="약관의 규제에 관한 법률(합성)")
    db.add(law_doc)
    db.flush()
    law_ver = LegalVersion(document_id=law_doc.id, version_key="v20260101")
    db.add(law_ver)
    db.flush()
    law_text = "제6조(일반원칙) 신의성실의 원칙을 위반하여 공정성을 잃은 약관 조항은 무효이다."
    law_seg = LegalSegment(
        version_id=law_ver.id,
        path="art_0006000",
        ordinal=1,
        heading="제6조(일반원칙)",
        text=law_text,
        char_start=0,
        char_end=len(law_text),
    )
    db.add(law_seg)
    db.flush()
    db.add(
        SearchChunk(
            index_id=idx.id,
            segment_id=law_seg.id,
            content=law_text,
            content_hash=hashlib.sha256(law_text.encode("utf-8")).hexdigest(),
        )
    )

    # 2. 판례
    prec_doc = LegalDocument(source_type="prec", source_id="SYNTH_PREC_001", title="대법원 손해배상 면책판결(합성)")
    db.add(prec_doc)
    db.flush()
    prec_ver = LegalVersion(document_id=prec_doc.id, version_key="v20260101")
    db.add(prec_ver)
    db.flush()
    prec_text = "사업자의 고의 또는 중대한 과실로 인한 법률상 책임을 배제하는 면책 조항은 무효로 본다."
    prec_seg = LegalSegment(
        version_id=prec_ver.id,
        path="holding",
        ordinal=1,
        heading="판시사항",
        text=prec_text,
        char_start=0,
        char_end=len(prec_text),
    )
    db.add(prec_seg)
    db.flush()
    db.add(
        SearchChunk(
            index_id=idx.id,
            segment_id=prec_seg.id,
            content=prec_text,
            content_hash=hashlib.sha256(prec_text.encode("utf-8")).hexdigest(),
        )
    )

    # 3. 검증된 사례
    case_doc = LegalDocument(source_type="law", source_id="SYNTH_CASE_LAW_001", title="사례 참조법령(합성)")
    db.add(case_doc)
    db.flush()
    case_ver = LegalVersion(document_id=case_doc.id, version_key="v20260101")
    db.add(case_ver)
    db.flush()
    case_text = "해지 위약금이 부당하게 과중한 경우 그 손해배상액 예정 조항은 무효이다."
    case_seg = LegalSegment(
        version_id=case_ver.id,
        path="art_0008000",
        ordinal=1,
        heading="제8조",
        text=case_text,
        char_start=0,
        char_end=len(case_text),
    )
    db.add(case_seg)
    db.flush()

    case = AnalysisCase(workspace_id=ws.id, title="과도한 해지 위약금 무효 사례", status="published")
    db.add(case)
    db.flush()
    rev = CaseRevision(case_id=case.id, revision_no=1, summary="해지 위약금 무효 검증 사례")
    db.add(rev)
    db.flush()
    db.add(CaseEvidence(revision_id=rev.id, segment_id=case_seg.id, note="참조 근거"))
    db.commit()

    return {"law_seg_id": law_seg.id, "prec_seg_id": prec_seg.id, "case_seg_id": case_seg.id}


def test_qwen_adapter_records_model_call_and_no_prompt_leaked(db_session: Session):
    secret_prompt_marker = "CONFIDENTIAL_USER_TERMS_XYZ"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "qwen2.5:14b"
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"ok": true, "terms_type": "서비스 이용약관"}'},
                "prompt_eval_count": 210,
                "eval_count": 45,
            },
        )

    adapter = QwenAdapter(transport=httpx.MockTransport(handler))
    resp = adapter.generate_json(
        purpose="stage_a_understand",
        system_prompt="JSON으로 답하세요",
        user_prompt=secret_prompt_marker,
        session=db_session,
    )
    db_session.commit()

    assert resp.provider == "qwen"
    assert resp.model == "qwen2.5:14b"
    assert resp.parsed_json == {"ok": True, "terms_type": "서비스 이용약관"}

    mc = db_session.scalars(select(ModelCall)).one()
    assert mc.provider == "qwen"
    assert mc.model == "qwen2.5:14b"
    assert mc.purpose == "stage_a_understand"
    assert mc.status == "completed"
    assert mc.input_tokens == 210
    assert mc.output_tokens == 45
    assert secret_prompt_marker not in str(mc.__dict__)


def test_qwen_adapter_enforces_max_calls_budget(db_session: Session):
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": '{"step": 1}'}})

    adapter = QwenAdapter(max_calls=2, transport=httpx.MockTransport(handler))
    adapter.generate_json(purpose="p1", system_prompt="s", user_prompt="u", session=db_session)
    adapter.generate_json(purpose="p2", system_prompt="s", user_prompt="u", session=db_session)

    try:
        adapter.generate_json(purpose="p3", system_prompt="s", user_prompt="u", session=db_session)
        assert False, "ModelBudgetExceeded가 발생해야 합니다."
    except ModelBudgetExceeded:
        pass

    failed_call = db_session.scalars(select(ModelCall).where(ModelCall.purpose == "p3")).one()
    assert failed_call.status == "failed"
    assert failed_call.error_code == "model_budget_exceeded"


def test_retriever_ordered_law_prec_case(db_session: Session):
    seeded = _seed_legal_corpus(db_session)
    retriever = LegalRetriever(db_session)

    hits = retriever.search_ordered(["무효", "면책", "위약금"], limit_per_tier=5)
    assert len(hits) >= 3

    tiers = [h.tier for h in hits]
    # 반드시 법령(1) -> 판례(2) -> 사례(3) 순서를 유지
    assert tiers == sorted(tiers)
    assert 1 in tiers and 2 in tiers and 3 in tiers
    seg_ids = [h.segment_id for h in hits]
    assert seeded["law_seg_id"] in seg_ids
    assert seeded["prec_seg_id"] in seg_ids
    assert seeded["case_seg_id"] in seg_ids


def test_citation_verifier_verified_ambiguous_rejected():
    seg_text = "제6조(일반원칙) 신의성실의 원칙을 위반하여   공정성을 잃은 약관 조항은 무효이다."

    # 1. 정확 일치 -> verified
    ok = verify_quote(1, "신의성실의 원칙을 위반하여", seg_text)
    assert ok.verification_status == "verified"
    assert ok.quote_start is not None and ok.quote_end is not None
    assert seg_text[ok.quote_start : ok.quote_end] == "신의성실의 원칙을 위반하여"

    # 2. 공백 변형 일치 -> ambiguous
    amb_ws = verify_quote(1, "위반하여 공정성을 잃은 약관", seg_text)
    assert amb_ws.verification_status == "ambiguous"

    # 3. 생략부호 부분 일치 -> ambiguous
    amb_ellipsis = verify_quote(1, "신의성실의 원칙을 ... 약관 조항은 무효이다.", seg_text)
    assert amb_ellipsis.verification_status == "ambiguous"

    # 4. 원문 미존재 -> rejected
    rej = verify_quote(1, "존재하지 않는 임의 생성 조문입니다.", seg_text)
    assert rej.verification_status == "rejected"

    # 5. 너무 짧은 인용 -> rejected
    short = verify_quote(1, "무효", seg_text)
    assert short.verification_status == "rejected"


def test_publishability_never_allows_d_approve_alone():
    seg_text = "사업자의 고의 또는 중대한 과실로 인한 책임을 배제하는 조항은 무효이다."
    v_ok = verify_quote(1, "중대한 과실로 인한 책임을 배제하는 조항은 무효이다.", seg_text)
    v_amb = verify_quote(1, "사업자의 고의 ... 조항은 무효이다.", seg_text)
    v_rej = verify_quote(1, "허위 인용 문장입니다.", seg_text)

    # D approve만으로 인용 없으면 게시 불가
    assert evaluate_finding_publishability([], d_review_approved=True) == (False, "no_citations")
    # ambiguous 인용 포함 시 D approve여도 게시 불가
    assert evaluate_finding_publishability([v_ok, v_amb], d_review_approved=True) == (
        False,
        "ambiguous_citation_present",
    )
    # rejected 인용 포함 시 게시 불가
    assert evaluate_finding_publishability([v_rej], d_review_approved=True) == (
        False,
        "rejected_citation_present",
    )
    # 코드 검증 통과 + D 미승인 -> 게시 불가
    assert evaluate_finding_publishability([v_ok], d_review_approved=False) == (
        False,
        "d_review_not_approved",
    )
    # 코드 검증 통과 + D 승인 -> 게시 가능
    assert evaluate_finding_publishability([v_ok], d_review_approved=True) == (
        True,
        "verified_and_approved",
    )


def test_langgraph_a_to_waiting_user_when_unclear(db_session: Session):
    ws = db_session.scalars(select(Workspace).where(Workspace.slug == "local")).one()
    analysis = Analysis(workspace_id=ws.id, title="불명확 요청 테스트", status="queued")
    db_session.add(analysis)
    db_session.flush()

    adapter = _StubAdapter(lambda *_: {})
    run, final_state = run_analysis_pipeline(
        db_session,
        analysis=analysis,
        terms_text="제1조 목적 ...",
        purpose_text="",  # 이용 목적 누락 -> waiting_user 분기
        adapter=adapter,
    )
    db_session.commit()

    assert run.status == "waiting_user"
    assert run.current_step == "waiting_user"
    assert analysis.status == "waiting_user"
    assert final_state["needs_confirmation"] is True
    assert len(adapter.calls) == 0  # 목적 누락 시 모델 호출 없이 즉시 확인 대기


def test_langgraph_full_a_to_d_with_citation_verification(db_session: Session):
    seeded = _seed_legal_corpus(db_session)
    ws = db_session.scalars(select(Workspace).where(Workspace.slug == "local")).one()
    analysis = Analysis(workspace_id=ws.id, title="면책조항 약관 검토", status="queued")
    db_session.add(analysis)
    db_session.flush()

    def responder(purpose: str, user_prompt: str, call_idx: int) -> dict[str, Any]:
        if purpose == "stage_a_understand":
            return {
                "terms_type": "전자상거래 이용약관",
                "purpose": "면책 및 손해배상 조항 위법성 검토",
                "concerns": ["사업자 면책 조항"],
                "needs_confirmation": False,
                "questions": [],
            }
        if purpose == "stage_b_plan":
            return {
                "issues": [
                    {"code": "ISSUE_VALID_CIT", "title": "사업자 고의·중과실 면책", "queries": ["면책", "신의성실"]},
                    {"code": "ISSUE_FAKE_CIT", "title": "허위 인용 차단 검증", "queries": ["무효"]},
                ]
            }
        if purpose == "stage_c_analyze":
            if "ISSUE_VALID_CIT" in user_prompt:
                return {
                    "risk_level": "high",
                    "conclusion": "고의 또는 중대한 과실 면책 조항은 무효 소지가 높습니다.",
                    "pro_grounds": ["고의·중과실 면책 금지 원칙"],
                    "con_grounds": ["경과실 제한 가능성"],
                    "exceptions": ["개별 약정으로 경과실 범위 조정 시"],
                    "limitations": ["구체적 손해 유형 확인 필요"],
                    "citations": [
                        {
                            "segment_id": seeded["prec_seg_id"],
                            "quote": "고의 또는 중대한 과실로 인한 법률상 책임을 배제하는 면책 조항은 무효로 본다.",
                        }
                    ],
                }
            return {
                "risk_level": "medium",
                "conclusion": "허위 인용 포함 결론",
                "pro_grounds": ["근거1"],
                "con_grounds": [],
                "exceptions": [],
                "limitations": ["한계1"],
                "citations": [
                    {
                        "segment_id": seeded["law_seg_id"],
                        "quote": "원문에 존재하지 않는 LLM 환각 인용 문장입니다.",
                    }
                ],
            }
        if purpose == "stage_d_review":
            # D가 무조건 approve를 주더라도 코드 검증이 실패한 Finding은 게시 불가여야 함!
            return {
                "verdict": "approved",
                "review_notes": "형식 검토 통과",
                "additional_queries": [],
            }
        return {}

    adapter = _StubAdapter(responder)
    run, final_state = run_analysis_pipeline(
        db_session,
        analysis=analysis,
        terms_text="제10조 회사는 일체의 손해배상 책임을 지지 아니한다.",
        purpose_text="신규 서비스 약관의 면책 조항 적정성 검토",
        user_concerns="사업자 전면 면책이 가능한지",
        adapter=adapter,
    )
    db_session.commit()

    assert run.status == "completed"
    assert run.current_step == "done"
    assert run.model_name == "qwen2.5:14b"
    assert analysis.status == "completed"

    findings = db_session.scalars(select(Finding).where(Finding.run_id == run.id)).all()
    assert len(findings) == 2

    by_conclusion = {f.conclusion: f for f in findings}
    valid_finding = by_conclusion["고의 또는 중대한 과실 면책 조항은 무효 소지가 높습니다."]
    fake_finding = by_conclusion["허위 인용 포함 결론"]

    assert valid_finding.details_json["publish_eligible"] is True
    assert fake_finding.details_json["publish_eligible"] is False
    assert fake_finding.details_json["publish_block_reason"] == "rejected_citation_present"

    cits = db_session.scalars(select(Citation).where(Citation.run_id == run.id)).all()
    statuses = {c.quote: c.verification_status for c in cits}
    assert statuses["고의 또는 중대한 과실로 인한 법률상 책임을 배제하는 면책 조항은 무효로 본다."] == "verified"
    assert statuses["원문에 존재하지 않는 LLM 환각 인용 문장입니다."] == "rejected"


def test_langgraph_d_research_loop_and_worker_analyze_job(db_session: Session, test_engine, monkeypatch):
    SessionLocal = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("paper_company.worker.runner.get_sessionmaker", lambda: SessionLocal)
    seeded = _seed_legal_corpus(db_session)
    ws = db_session.scalars(select(Workspace).where(Workspace.slug == "local")).one()

    # 1. D 재조사 루프 검증
    analysis = Analysis(workspace_id=ws.id, title="재조사 루프 검증", status="queued")
    db_session.add(analysis)
    db_session.flush()

    d_calls = 0

    def loop_responder(purpose: str, user_prompt: str, call_idx: int) -> dict[str, Any]:
        nonlocal d_calls
        if purpose == "stage_a_understand":
            return {"terms_type": "약관", "purpose": "검토", "concerns": [], "needs_confirmation": False}
        if purpose == "stage_b_plan":
            return {"issues": [{"code": "LOOP_1", "title": "위약금 검토", "queries": ["신의성실"]}]}
        if purpose == "stage_c_analyze":
            return {
                "risk_level": "low",
                "conclusion": "신의성실 원칙 적용 검토",
                "pro_grounds": ["신의성실 위반 시 무효"],
                "con_grounds": ["정상 위약금 범위 내 유효"],
                "exceptions": [],
                "limitations": ["구체 금액 확인 필요"],
                "citations": [
                    {"segment_id": seeded["law_seg_id"], "quote": "신의성실의 원칙을 위반하여 공정성을 잃은 약관 조항은 무효이다."}
                ],
            }
        if purpose == "stage_d_review":
            d_calls += 1
            if d_calls == 1:
                return {
                    "verdict": "needs_revision",
                    "review_notes": "판례 추가 검색 필요",
                    "additional_queries": ["면책"],
                }
            return {"verdict": "approved", "review_notes": "보완 완료", "additional_queries": []}
        return {}

    adapter = _StubAdapter(loop_responder)
    run, _ = run_analysis_pipeline(
        db_session,
        analysis=analysis,
        terms_text="제5조 위약금 조항",
        purpose_text="위약금 조항 검토",
        adapter=adapter,
    )
    db_session.commit()
    assert d_calls == 2
    assert run.status == "completed"

    # 2. 워커 process_one으로 analyze 작업 waiting_user 처리 검증
    an2 = Analysis(workspace_id=ws.id, title="워커 확인대기 테스트", status="queued")
    db_session.add(an2)
    db_session.flush()
    job = Job(
        workspace_id=ws.id,
        analysis_id=an2.id,
        kind="analyze",
        payload={"analysis_id": an2.id, "terms_text": "제1조 약관 본문", "purpose_text": ""},
    )
    db_session.add(job)
    db_session.commit()

    processed = process_one("test-worker-1")
    assert processed is True
    db_session.expire_all()
    refreshed_job = db_session.get(Job, job.id)
    assert refreshed_job.status == "waiting_user"
    assert refreshed_job.result["status"] == "waiting_user"
    assert len(refreshed_job.result["confirmation_questions"]) >= 1
