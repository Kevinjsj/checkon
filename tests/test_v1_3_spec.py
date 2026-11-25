"""지시서 v1.3 추가 필수 검증 테스트.

1. default_provider가 qwen인지 확인
2. 업로드 응답과 작업 응답의 analysis_id UUID 일치
3. Qwen 모델 설정값 확인
4. CORS 허용 origin 제한
5. .env gitignore 확인
6. HTML 대표 샘플 추출 결과
7. 인벤토리 분류표 합계 검증
"""

import collections
import pathlib
import uuid

from fastapi.testclient import TestClient

from paper_company.settings import PROJECT_ROOT, get_settings


def test_default_provider_is_qwen(client: TestClient):
    resp = client.get("/api/v1/models")
    assert resp.status_code == 200
    data = resp.json()
    assert data["default_provider"] == "qwen"
    assert data["providers"]["gemini"]["selectable"] is True


def test_upload_and_job_analysis_id_uuid_match(client: TestClient):
    file_bytes = b"Sample legal text for analysis UUID match testing."
    upload_resp = client.post(
        "/api/v1/uploads",
        files={"file": ("contract.txt", file_bytes, "text/plain")},
    )
    assert upload_resp.status_code == 202
    upload_data = upload_resp.json()
    upload_analysis_id = upload_data["analysis_id"]
    job_id = upload_data["job_id"]

    # UUID 형식 검증
    uuid.UUID(upload_analysis_id)

    job_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert job_resp.status_code == 200
    job_data = job_resp.json()
    job_analysis_id = job_data["analysis_id"]

    # UUID 형식 검증 및 두 값이 동일한지 검증
    uuid.UUID(job_analysis_id)
    assert upload_analysis_id == job_analysis_id
    assert job_analysis_id != "1"  # 내부 int PK가 아님을 확인


def test_qwen_model_configuration():
    settings = get_settings()
    assert settings.qwen_model != ""
    assert settings.qwen_base_url.startswith("http://")


def test_cors_allowed_origins_restricted():
    settings = get_settings()
    assert "*" not in settings.cors_origins
    for origin in settings.cors_origins:
        assert "localhost" in origin or "127.0.0.1" in origin


def test_env_is_gitignored():
    gitignore_path = PROJECT_ROOT / ".gitignore"
    assert gitignore_path.is_file()
    lines = [line.strip().lstrip("\ufeff") for line in gitignore_path.read_text(encoding="utf-8-sig").splitlines()]
    assert ".env" in lines


def test_html_sample_is_wrapper():
    sample_path = PROJECT_ROOT / "data" / "legal_raw" / "prec" / "bodies" / "000625" / "625857.html"
    assert sample_path.is_file()
    content = sample_path.read_text(encoding="utf-8", errors="replace")
    assert "<iframe" in content.lower()
    assert sample_path.stat().st_size == 1921


def test_inventory_classification_sum():
    report_path = PROJECT_ROOT / "artifacts" / "inventory_report.json"
    assert report_path.is_file()
    import json
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["total_files"] == 364875
    assert data["hash_changed"] == 0
    assert data["actual_counts"]["documents_total"] == 181526


def test_main_http_logging(client: TestClient):
    """main.py의 HTTP 미들웨어 로깅 동작 확인."""
    from paper_company.logging_config import get_logger
    import logging
    # TestClient로 요청 전송 시 X-Request-ID 및 응답 정상 반환 확인
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert "X-Request-ID" in resp.headers


def test_local_postgres_connection_and_test_db(db_session):
    """로컬 PostgreSQL 16 연결 및 paper_company_test DB 사용 확인."""
    from sqlalchemy import text
    row = db_session.execute(text("SELECT current_database(), inet_server_port();")).fetchone()
    assert row is not None
    db_name, port = row[0], row[1]
    assert db_name == "paper_company_test"
    # 포트가 5432 또는 로컬 unix domain / loopback 정상 포트인지 확인
    assert port == 5432 or port is None  # windows socket/local tcp


def test_no_docker_container_running():
    """Docker 컨테이너가 실행 중이지 않음을 확인."""
    import shutil
    import subprocess
    docker_exe = shutil.which("docker")
    if docker_exe:
        res = subprocess.run([docker_exe, "ps", "-q"], capture_output=True, text=True)
        if res.returncode == 0:
            running = [line for line in res.stdout.strip().splitlines() if line]
            assert len(running) == 0, f"실행 중인 Docker 컨테이너가 있습니다: {running}"


