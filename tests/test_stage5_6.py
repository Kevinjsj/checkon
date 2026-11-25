"""5~6단계(게시 규칙·후속 대화·사례 재사용·삭제 전파·보안/관측성) 검증 테스트.

- 합성 픽스처만 사용한다.
- data/legal_raw는 건드리지 않는다.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paper_company.ai.qwen_adapter import LLMResponse, record_model_call
from paper_company.models import (
    Analysis,
    AnalysisCase,
    AnalysisFinalization,
    AnalysisInput,
    AnalysisMessage,
    AnalysisRun,
    Artifact,
    CaseReuse,
    Citation,
    Evidence,
    Finding,
    Issue,
    Job,
    JobCommand,
    LegalDocument,
    LegalSegment,
    LegalVersion,
    ModelCall,
    RunEvent,
    SearchChunk,
    SearchIndex,
    Workspace,
)
from paper_company.settings import PROJECT_ROOT, Settings


def _seed_completed_analysis(db: Session, *, all_ambiguous: bool = False) -> dict:
    ws = db.scalars(select(Workspace).where(Workspace.slug == "local")).one()
    idx = db.scalars(select(SearchIndex).where(SearchIndex.name == "legal_fts_trgm")).first()
    if idx is None:
        idx = SearchIndex(name="legal_fts_trgm", kind="fts_trgm", status="ready")
        db.add(idx)
        db.flush()

    doc = LegalDocument(source_type="law", source_id=f"S5_LAW_{all_ambiguous}", title="약관법(합성)")
    db.add(doc)
    db.flush()
    ver = LegalVersion(document_id=doc.id, version_key="v1")
    db.add(ver)
    db.flush()
    seg_text = "제6조 신의성실의 원칙을 위반하여 공정성을 잃은 약관 조항은 무효이다."
    seg = LegalSegment(
        version_id=ver.id, path="art_6", ordinal=1, heading="제6조",
        text=seg_text, char_start=0, char_end=len(seg_text),
    )
    db.add(seg)
    db.flush()
    db.add(
        SearchChunk(
            index_id=idx.id, segment_id=seg.id, content=seg_text,
            content_hash=hashlib.sha256(seg_text.encode("utf-8")).hexdigest(),
        )
    )

    an = Analysis(
        workspace_id=ws.id,
        title="5단계 테스트 분석",
        status="completed",
        input_data={"purpose_text": "위법성 점검", "provider": "qwen"},
    )
    db.add(an)
    db.flush()

    job = Job(workspace_id=ws.id, analysis_id=an.id, kind="analyze", status="completed")
    db.add(job)
    db.flush()
    db.add(JobCommand(job_id=job.id, command="respond", status="applied"))

    run = AnalysisRun(
        analysis_id=an.id, run_no=1, status="completed",
        current_step="done", model_name="qwen2.5:14b",
    )
    db.add(run)
    db.flush()
    db.add(RunEvent(job_id=job.id, run_id=run.id, event_type="stage_d_completed", data={"ok": True}))
    db.add(ModelCall(job_id=job.id, run_id=run.id, provider="qwen", model="qwen2.5:14b",
                     purpose="stage_c_analyze", status="completed", input_tokens=100, output_tokens=50, latency_ms=20))

    iss1 = Issue(analysis_id=an.id, run_id=run.id, code="ISS_1", title="신의성실 원칙")
    iss2 = Issue(analysis_id=an.id, run_id=run.id, code="ISS_2", title="모호한 인용 차단")
    db.add_all([iss1, iss2])
    db.flush()

    ev1 = Evidence(run_id=run.id, issue_id=iss1.id, segment_id=seg.id, score=0.9)
    ev2 = Evidence(run_id=run.id, issue_id=iss2.id, segment_id=seg.id, score=0.5)
    db.add_all([ev1, ev2])
    db.flush()

    f1 = Finding(
        run_id=run.id, issue_id=iss1.id, risk_level="high",
        conclusion="검증된 인용 포함 결론",
        details_json={"pro_grounds": ["근거1"], "con_grounds": [], "exceptions": [], "limitations": ["한계1"], "d_verdict": "approved"},
    )
    f2 = Finding(
        run_id=run.id, issue_id=iss2.id, risk_level="medium",
        conclusion="모호한 인용 포함 결론 (D는 승인했으나 게시 불가)",
        details_json={"pro_grounds": [], "con_grounds": [], "exceptions": [], "limitations": [], "d_verdict": "approved"},
    )
    db.add_all([f1, f2])
    db.flush()

    q1 = "신의성실의 원칙을 위반하여 공정성을 잃은 약관 조항은 무효이다."
    c1 = Citation(
        run_id=run.id, finding_id=f1.id, evidence_id=ev1.id,
        quote=q1, quote_hash=hashlib.sha256(q1.encode()).hexdigest(),
        quote_start=4, quote_end=4 + len(q1),
        verification_status="ambiguous" if all_ambiguous else "verified",
    )
    q2 = "신의성실의 원칙을 ... 무효이다."
    c2 = Citation(
        run_id=run.id, finding_id=f2.id, evidence_id=ev2.id,
        quote=q2, quote_hash=hashlib.sha256(q2.encode()).hexdigest(),
        verification_status="ambiguous",
    )
    db.add_all([c1, c2])
    db.commit()
    return {"analysis": an, "run": run, "job": job, "segment": seg, "doc": doc}


def test_results_and_finalize_blocks_unverified_and_freezes_snapshot(
    client: TestClient,
    db_session: Session,
):
    seeded = _seed_completed_analysis(db_session, all_ambiguous=False)
    an_id = str(seeded["analysis"].public_id)

    # 1. 게시 전 결과 조회 (unpublished)
    r_pre = client.get(f"/api/v1/analyses/{an_id}/results")
    assert r_pre.status_code == 200
    pre_data = r_pre.json()
    assert pre_data["result_status"] == "unpublished"
    assert pre_data["analysis_finalization_id"] is None
    assert len(pre_data["findings"]) == 2
    assert pre_data["findings"][0]["publish_eligible"] is True
    assert pre_data["findings"][1]["publish_eligible"] is False
    assert pre_data["findings"][1]["publish_block_reason"] == "ambiguous_citation_present"

    # 2. 게시 확정 (검증된 인용이 있는 finding 1건만 고정 스냅샷에 포함)
    fin_resp = client.post(
        f"/api/v1/analyses/{an_id}/finalize",
        headers={"Idempotency-Key": "fin-key-1"},
    )
    assert fin_resp.status_code == 200
    fin_data = fin_resp.json()
    assert fin_data["status"] == "published"
    assert fin_data["published_findings_count"] == 1
    assert fin_data["excluded_findings_count"] == 1
    fin_id = fin_data["analysis_finalization_id"]

    # 3. 동일 멱등 키 재요청 -> 동일 응답 재생
    fin_replay = client.post(
        f"/api/v1/analyses/{an_id}/finalize",
        headers={"Idempotency-Key": "fin-key-1"},
    )
    assert fin_replay.status_code == 200
    assert fin_replay.json()["analysis_finalization_id"] == fin_id

    # 4. 다른 키로 중복 게시 시도 -> 409 (기존 게시 결과 덮어쓰기 금지)
    fin_dup = client.post(
        f"/api/v1/analyses/{an_id}/finalize",
        headers={"Idempotency-Key": "fin-key-2"},
    )
    assert fin_dup.status_code == 409
    assert fin_dup.json()["code"] == "already_finalized"

    # 5. 게시 후 결과 조회 -> published 스냅샷(검증 통과 1건만 노출)
    r_post = client.get(f"/api/v1/analyses/{an_id}/results")
    assert r_post.status_code == 200
    post_data = r_post.json()
    assert post_data["result_status"] == "published"
    assert post_data["analysis_finalization_id"] == fin_id
    assert len(post_data["findings"]) == 1
    assert post_data["findings"][0]["issue_code"] == "ISS_1"

    # 6. 게시 철회(withdraw) -> withdrawn_at 기록 및 결과 상태 withdrawn 확인
    w_resp = client.post(f"/api/v1/analyses/{an_id}/withdraw")
    assert w_resp.status_code == 200
    assert w_resp.json()["status"] == "withdrawn"
    assert w_resp.json()["withdrawn_at"] is not None

    r_withdrawn = client.get(f"/api/v1/analyses/{an_id}/results")
    assert r_withdrawn.status_code == 200
    assert r_withdrawn.json()["result_status"] == "withdrawn"
    assert r_withdrawn.json()["findings"] == []


def test_finalize_rejected_when_all_findings_lack_verified_citations(
    client: TestClient,
    db_session: Session,
):
    seeded = _seed_completed_analysis(db_session, all_ambiguous=True)
    an_id = str(seeded["analysis"].public_id)

    fin_resp = client.post(f"/api/v1/analyses/{an_id}/finalize")
    assert fin_resp.status_code == 422
    assert fin_resp.json()["code"] == "no_publishable_findings"


def test_followup_messages_with_verified_context(
    client: TestClient,
    db_session: Session,
    monkeypatch,
):
    seeded = _seed_completed_analysis(db_session, all_ambiguous=False)
    an_id = str(seeded["analysis"].public_id)

    class _ChatStub:
        provider = "qwen"
        model_name = "qwen2.5:14b"

        def generate_json(self, *, purpose: str, system_prompt: str, user_prompt: str, session=None, job_id=None, run_id=None):
            assert "신의성실의 원칙" in user_prompt
            payload = {"answer": "검증된 제6조 근거에 따르면 공정성을 잃은 면책 조항은 수정이 권고됩니다."}
            record_model_call(
                session, job_id=job_id, run_id=run_id, provider="qwen", model="qwen2.5:14b",
                purpose=purpose, status="completed", input_tokens=80, output_tokens=40, latency_ms=10,
            )
            return LLMResponse("qwen", "qwen2.5:14b", json.dumps(payload), payload, 80, 40, 10)

    monkeypatch.setattr("paper_company.api.results.create_adapter", lambda p="qwen": _ChatStub())

    post_resp = client.post(
        f"/api/v1/analyses/{an_id}/messages",
        json={"content": "제6조 기준으로 약관을 어떻게 수정해야 하나요?"},
    )
    assert post_resp.status_code == 200
    assert post_resp.json()["assistant_message"]["role"] == "assistant"
    assert "제6조" in post_resp.json()["assistant_message"]["content"]

    list_resp = client.get(f"/api/v1/analyses/{an_id}/messages")
    assert list_resp.status_code == 200
    assert len(list_resp.json()["messages"]) == 2


def test_cases_crud_revisions_and_reuse_no_overwrite(
    client: TestClient,
    db_session: Session,
):
    seeded = _seed_completed_analysis(db_session, all_ambiguous=False)
    an_id = str(seeded["analysis"].public_id)
    seg_id = seeded["segment"].id

    # 1. 근거 없이 published 사례 생성 시 422 차단 (자동/무근거 공용 발행 금지)
    bad = client.post(
        "/api/v1/cases",
        json={"title": "근거 없는 사례", "summary": "요약", "segment_ids": [], "status": "published"},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "case_requires_evidence"

    # 2. 검증된 근거로 사례 생성 (201)
    ok = client.post(
        "/api/v1/cases",
        json={
            "title": "신의성실 위반 약관 사례",
            "summary": "제6조 근거로 무효 판단된 사례 요약",
            "source_analysis_id": an_id,
            "segment_ids": [seg_id],
            "status": "published",
        },
        headers={"Idempotency-Key": "case-idem-1"},
    )
    assert ok.status_code == 201
    case_id = ok.json()["case_id"]

    # 3. 리비전 추가 시 v1을 덮어쓰지 않고 v2로 append
    rev2 = client.post(
        f"/api/v1/cases/{case_id}/revisions",
        json={"summary": "보완된 v2 요약", "segment_ids": [seg_id], "publish": True},
    )
    assert rev2.status_code == 201
    assert rev2.json()["revision_no"] == 2

    # 4. 사례 재사용 기록 및 상세 확인
    reuse = client.post(f"/api/v1/cases/{case_id}/reuse", json={"analysis_id": an_id})
    assert reuse.status_code == 200
    assert reuse.json()["reused"] is True

    detail = client.get(f"/api/v1/cases/{case_id}").json()
    assert len(detail["revisions"]) == 2
    assert detail["reuse_count"] == 1


def test_explicit_delete_propagation_preserves_legal_corpus_and_cases(
    client: TestClient,
    db_session: Session,
):
    seeded = _seed_completed_analysis(db_session, all_ambiguous=False)
    an_id = str(seeded["analysis"].public_id)
    an_pk = seeded["analysis"].id
    seg_id = seeded["segment"].id
    doc_id = seeded["doc"].id

    # 게시 확정 + 대화 + 연결된 검증 사례까지 생성
    assert client.post(f"/api/v1/analyses/{an_id}/finalize").status_code == 200
    db_session.add(AnalysisMessage(analysis_id=an_pk, role="user", content="질문"))
    db_session.commit()

    case_resp = client.post(
        "/api/v1/cases",
        json={
            "title": "보존 대상 검증 사례",
            "summary": "요약",
            "source_analysis_id": an_id,
            "segment_ids": [seg_id],
            "status": "published",
        },
    )
    assert case_resp.status_code == 201
    case_id = case_resp.json()["case_id"]
    assert client.post(f"/api/v1/cases/{case_id}/reuse", json={"analysis_id": an_id}).status_code == 200

    # 명시적 삭제 전파 실행
    del_resp = client.delete(f"/api/v1/analyses/{an_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    db_session.expire_all()
    assert db_session.get(Analysis, an_pk) is None
    assert db_session.scalars(select(func.count(AnalysisRun.id))).one() == 0
    assert db_session.scalars(select(func.count(Finding.id))).one() == 0
    assert db_session.scalars(select(func.count(Citation.id))).one() == 0
    assert db_session.scalars(select(func.count(AnalysisFinalization.id))).one() == 0
    assert db_session.scalars(select(func.count(AnalysisMessage.id))).one() == 0
    assert db_session.scalars(select(func.count(CaseReuse.id))).one() == 0

    # 법률 원천 데이터 및 검증 사례는 반드시 보존 (source_analysis_id만 해제)
    assert db_session.get(LegalDocument, doc_id) is not None
    assert db_session.get(LegalSegment, seg_id) is not None
    preserved_case = client.get(f"/api/v1/cases/{case_id}").json()
    assert preserved_case["title"] == "보존 대상 검증 사례"
    assert preserved_case["source_analysis_id"] is None


def test_stage6_security_and_host_binding_rules():
    # 0.0.0.0 바인딩 차단 확인
    with pytest.raises(ValueError):
        Settings(host="0.0.0.0")

    # alembic.ini 비밀번호 비노출 확인
    alembic_ini = (PROJECT_ROOT / "alembic.ini").read_text(encoding="utf-8")
    assert "sqlalchemy.url = postgresql+psycopg://paper@127.0.0.1:5432/paper_company" in alembic_ini

    # pg_hba.conf scram-sha-256 확인 (로컬 설치 존재 시)
    from pathlib import Path
    pg_hba = Path(r"C:\Users\Donga\pgsql\data\pg_hba.conf")
    if pg_hba.is_file():
        active_lines = [
            line for line in pg_hba.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        assert any("scram-sha-256" in ln for ln in active_lines)
        assert all("trust" not in ln.lower() for ln in active_lines)
