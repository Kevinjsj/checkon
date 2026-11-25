"""워커 텍스트 추출 e2e 테스트."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from paper_company.models import Artifact, Job
from paper_company.worker.runner import process_one


def test_worker_extract_terms_e2e(client: TestClient, test_engine, monkeypatch, synthetic_text_pdf: bytes):
    SessionLocal = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("paper_company.worker.runner.get_sessionmaker", lambda: SessionLocal)

    # 1. 파일 업로드 API 호출
    resp = client.post(
        "/api/v1/uploads",
        files={"file": ("contract.pdf", synthetic_text_pdf, "application/pdf")},
    )
    assert resp.status_code == 202
    data = resp.json()
    job_id_str = data["job_id"]

    # 2. 워커 1회 실행 (작업 선점 및 텍스트 추출 수행)
    processed = process_one(owner="test-worker")
    assert processed is True

    # 3. Job 및 Artifact 상태 검증
    job_resp = client.get(f"/api/v1/jobs/{job_id_str}")
    assert job_resp.status_code == 200
    job_data = job_resp.json()
    assert job_data["status"] == "completed"
    assert job_data["result"]["extraction_status"] == "completed"
    assert job_data["result"]["extracted_chars"] > 0
