"""4단계(사용자 확인·중단/재개·Gemini 선택·분석 API) 검증 테스트.

- 합성 픽스처만 사용한다.
- 외부 Gemini API 네트워크 호출 없이 MockTransport로 검증한다.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from paper_company.ai.gemini_adapter import GeminiAdapter
from paper_company.ai.provider import create_adapter
from paper_company.ai.qwen_adapter import LLMResponse, ModelCallError, record_model_call
from paper_company.models import (
    Analysis,
    Job,
    JobCommand,
    LegalDocument,
    LegalSegment,
    LegalVersion,
    ModelCall,
    SearchChunk,
    SearchIndex,
    Workspace,
)
from paper_company.settings import get_settings
from paper_company.worker.runner import process_one


def test_create_list_get_patch_analyses_with_lock_version_and_idempotency(
    client: TestClient,
    db_session: Session,
):
    payload = {
        "title": "전자상거래 약관 초안",
        "terms_text": "제1조(목적) 이 약관은 서비스 이용에 관한 사항을 정합니다.",
        "purpose_text": "",
        "user_concerns": "면책 조항",
        "provider": "qwen",
    }

    # 1. 멱등성 접수 (202)
    r1 = client.post("/api/v1/analyses", json=payload, headers={"Idempotency-Key": "idem-an-1"})
    assert r1.status_code == 202
    d1 = r1.json()
    an_id = d1["analysis_id"]
    assert d1["status"] == "queued"
    assert d1["status_url"].endswith(d1["job_id"])

    # 2. 동일 키·동일 본문 재요청 -> 동일 응답 재사용
    r2 = client.post("/api/v1/analyses", json=payload, headers={"Idempotency-Key": "idem-an-1"})
    assert r2.status_code == 202
    assert r2.json() == d1

    # 3. 동일 키·다른 본문 -> 409 idempotency_conflict
    r_conflict = client.post(
        "/api/v1/analyses",
        json={**payload, "title": "다른 제목"},
        headers={"Idempotency-Key": "idem-an-1"},
    )
    assert r_conflict.status_code == 409
    assert r_conflict.headers["content-type"].startswith("application/problem+json")
    assert r_conflict.json()["code"] == "idempotency_conflict"

    # 4. 목록 및 단건 조회
    list_resp = client.get("/api/v1/analyses")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1
    assert list_resp.json()["items"][0]["analysis_id"] == an_id
    assert list_resp.json()["items"][0]["lock_version"] == 1

    get_resp = client.get(f"/api/v1/analyses/{an_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["has_terms_input"] is True
    assert get_resp.json()["provider"] == "qwen"

    # 5. PATCH 낙관적 잠금 성공 (lock_version 1 -> 2)
    patch_ok = client.patch(
        f"/api/v1/analyses/{an_id}",
        json={"lock_version": 1, "purpose_text": "신규 서비스 출시 전 약관 검토"},
    )
    assert patch_ok.status_code == 200
    assert patch_ok.json()["lock_version"] == 2
    assert patch_ok.json()["purpose_text"] == "신규 서비스 출시 전 약관 검토"

    # 6. 오래된 lock_version=1로 PATCH 시 409 충돌
    patch_stale = client.patch(
        f"/api/v1/analyses/{an_id}",
        json={"lock_version": 1, "title": "충돌 테스트"},
    )
    assert patch_stale.status_code == 409
    assert patch_stale.json()["code"] == "version_conflict"


def test_user_confirmation_and_resume_flow(
    client: TestClient,
    db_session: Session,
    test_engine,
    monkeypatch,
):
    SessionLocal = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("paper_company.worker.runner.get_sessionmaker", lambda: SessionLocal)

    # 합성 법령 시드
    idx = SearchIndex(name="legal_fts_trgm", kind="fts_trgm", status="ready")
    db_session.add(idx)
    db_session.flush()
    doc = LegalDocument(source_type="law", source_id="STAGE4_LAW_1", title="약관법(합성)")
    db_session.add(doc)
    db_session.flush()
    ver = LegalVersion(document_id=doc.id, version_key="v1")
    db_session.add(ver)
    db_session.flush()
    law_text = "제6조 신의성실의 원칙을 위반하여 공정성을 잃은 약관 조항은 무효이다."
    seg = LegalSegment(
        version_id=ver.id,
        path="art_6",
        ordinal=1,
        heading="제6조",
        text=law_text,
        char_start=0,
        char_end=len(law_text),
    )
    db_session.add(seg)
    db_session.flush()
    db_session.add(
        SearchChunk(
            index_id=idx.id,
            segment_id=seg.id,
            content=law_text,
            content_hash=hashlib.sha256(law_text.encode("utf-8")).hexdigest(),
        )
    )
    db_session.commit()

    # 1. 목적 없이 접수 -> 워커가 A단계에서 waiting_user로 정지해야 함
    r = client.post(
        "/api/v1/analyses",
        json={
            "title": "확인 대기 흐름 테스트",
            "terms_text": "제10조 회사는 손해배상 책임을 지지 않는다.",
            "purpose_text": "",
        },
    )
    assert r.status_code == 202
    an_id = r.json()["analysis_id"]

    assert process_one("stage4-worker") is True

    st_resp = client.get(f"/api/v1/analyses/{an_id}/status")
    assert st_resp.status_code == 200
    st = st_resp.json()
    assert st["status"] == "waiting_user"
    assert st["job_status"] == "waiting_user"
    assert st["allowed_actions"] == ["respond", "cancel"]
    assert len(st["confirmation_questions"]) >= 1

    # 2. 스텁 어댑터 주입 후 /confirm 으로 사용자 확인·재개
    class _ResumeStubAdapter:
        provider = "qwen"
        model_name = "qwen2.5:14b"

        def generate_json(self, *, purpose: str, system_prompt: str, user_prompt: str, session=None, job_id=None, run_id=None):
            if purpose == "stage_b_plan":
                payload = {"issues": [{"code": "CONF_1", "title": "신의성실 검토", "queries": ["신의성실"]}]}
            elif purpose == "stage_c_analyze":
                payload = {
                    "risk_level": "high",
                    "conclusion": "신의성실 원칙 위반 가능성 있음",
                    "pro_grounds": ["불공정 약관 금지"],
                    "con_grounds": [],
                    "exceptions": [],
                    "limitations": ["개별 사정 확인 필요"],
                    "citations": [{"segment_id": seg.id, "quote": "신의성실의 원칙을 위반하여 공정성을 잃은 약관 조항은 무효이다."}],
                }
            else:
                payload = {"verdict": "approved", "review_notes": "승인", "additional_queries": []}
            record_model_call(
                session, job_id=job_id, run_id=run_id, provider="qwen", model="qwen2.5:14b",
                purpose=purpose, status="completed", input_tokens=50, output_tokens=30, latency_ms=5,
            )
            return LLMResponse("qwen", "qwen2.5:14b", json.dumps(payload), payload, 50, 30, 5)

    monkeypatch.setattr("paper_company.ai.workflow.create_adapter", lambda provider="qwen": _ResumeStubAdapter())

    conf_resp = client.post(
        f"/api/v1/analyses/{an_id}/confirm",
        json={"purpose_text": "서비스 개편 약관 면책조항 검토"},
        headers={"Idempotency-Key": "idem-confirm-1"},
    )
    assert conf_resp.status_code == 202
    assert process_one("stage4-worker") is True

    st_after = client.get(f"/api/v1/analyses/{an_id}/status").json()
    assert st_after["status"] == "completed"
    assert st_after["run_status"] == "completed"
    assert st_after["current_step"] == "done"
    assert st_after["model_calls_count"] >= 3


def test_job_cancel_retry_and_cooperative_worker_cancel(
    client: TestClient,
    db_session: Session,
    test_engine,
    monkeypatch,
):
    SessionLocal = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("paper_company.worker.runner.get_sessionmaker", lambda: SessionLocal)

    r = client.post(
        "/api/v1/analyses",
        json={"terms_text": "제1조 약관 본문", "purpose_text": "일반 검토"},
    )
    assert r.status_code == 202
    an_id = r.json()["analysis_id"]
    job_id = r.json()["job_id"]

    # 1. queued 상태에서 즉시 중단(cancel)
    c_resp = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert c_resp.status_code == 200
    assert c_resp.json()["status"] == "failed"
    assert c_resp.json()["allowed_actions"] == ["retry"]

    an_detail = client.get(f"/api/v1/analyses/{an_id}").json()
    assert an_detail["status"] == "cancelled"

    # 2. 이미 중단(failed)된 상태에서 다시 cancel 시도 -> 409
    c_again = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert c_again.status_code == 409
    assert c_again.json()["code"] == "invalid_job_state"

    # 3. retry 후 협력적 중단(pending JobCommand cancel) 검증
    retry_resp = client.post(f"/api/v1/jobs/{job_id}/retry")
    assert retry_resp.status_code == 202
    assert retry_resp.json()["status"] == "queued"

    # running 직전 또는 pending cancel 명령 삽입 시나리오
    job_row = db_session.scalars(select(Job)).one()
    db_session.add(JobCommand(job_id=job_row.id, command="cancel", status="pending"))
    db_session.commit()

    assert process_one("cancel-worker") is True
    db_session.expire_all()
    job_after = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job_after["status"] == "failed"
    assert job_after["last_error"] == "cancelled"


def test_gemini_only_when_user_selected_and_records_model_call(
    client: TestClient,
    db_session: Session,
    monkeypatch,
):
    # 1. Gemini 미설정 상태에서 provider='gemini' 명시 선택 시 Qwen으로 자동 폴백하지 않고 400 반환
    s = get_settings()
    monkeypatch.setattr(s, "gemini_model", "")
    r_err = client.post(
        "/api/v1/analyses",
        json={"terms_text": "제1조 약관", "purpose_text": "검토", "provider": "gemini"},
    )
    assert r_err.status_code == 400
    assert r_err.json()["code"] == "gemini_not_configured"

    # 2. Gemini 설정 시 (MockTransport) x-goog-api-key 헤더 사용 및 키/프롬프트 비노출 검증
    secret_key = "SUPER_SECRET_GEMINI_KEY_999"
    secret_prompt = "CONFIDENTIAL_TERMS_FOR_GEMINI"
    monkeypatch.setattr(s.gemini_api_key, "_secret_value", secret_key)
    monkeypatch.setattr(s, "gemini_model", "gemini-2.5-pro")

    assert create_adapter("qwen").provider == "qwen"

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        # API 키는 쿼리스트링이 아닌 헤더로만 전송
        assert secret_key not in str(request.url)
        assert request.headers.get("x-goog-api-key") == secret_key
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"terms_type": "이용약관", "needs_confirmation": false}'}]}}],
                "usageMetadata": {"promptTokenCount": 140, "candidatesTokenCount": 32},
            },
        )

    adapter = GeminiAdapter(transport=httpx.MockTransport(gemini_handler))
    resp = adapter.generate_json(
        purpose="stage_a_understand",
        system_prompt="JSON 반환",
        user_prompt=secret_prompt,
        session=db_session,
    )
    db_session.commit()

    assert resp.provider == "gemini"
    assert resp.model == "gemini-2.5-pro"
    assert resp.parsed_json["terms_type"] == "이용약관"

    mc = db_session.scalars(select(ModelCall)).one()
    assert mc.provider == "gemini"
    assert mc.model == "gemini-2.5-pro"
    assert mc.input_tokens == 140
    assert mc.output_tokens == 32
    assert secret_key not in str(mc.__dict__)
    assert secret_prompt not in str(mc.__dict__)

    # 3. API 레벨에서 provider='gemini' 선택 접수 및 조회 확인
    r_gem = client.post(
        "/api/v1/analyses",
        json={"terms_text": "제1조 약관", "purpose_text": "검토", "provider": "gemini"},
    )
    assert r_gem.status_code == 202
    detail = client.get(f"/api/v1/analyses/{r_gem.json()['analysis_id']}").json()
    assert detail["provider"] == "gemini"

    # 4. Gemini 오류 시 제공자 원문 오류 비노출 검증
    def gemini_fail(_: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "SENSITIVE_UPSTREAM_PROVIDER_ERROR"}})

    fail_adapter = GeminiAdapter(transport=httpx.MockTransport(gemini_fail))
    try:
        fail_adapter.generate_json(purpose="stage_a_understand", system_prompt="s", user_prompt="u")
        assert False, "ModelCallError 발생 필요"
    except ModelCallError as exc:
        assert "SENSITIVE_UPSTREAM_PROVIDER_ERROR" not in exc.message
        assert exc.code == "gemini_http_403"
