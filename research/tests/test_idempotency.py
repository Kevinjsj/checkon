"""9. 멱등성 및 업로드 API 테스트."""

from fastapi.testclient import TestClient


def test_upload_success_and_job_status(client: TestClient):
    file_bytes = b"Hello terms content. Article 1. General rules. Strictly testing upload flow."
    resp = client.post(
        "/api/v1/uploads",
        files={"file": ("terms.txt", file_bytes, "text/plain")},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert "job_id" in body
    assert "analysis_id" in body
    assert body["status"] == "queued"
    assert body["status_url"].startswith("/api/v1/jobs/")

    job_id = body["job_id"]
    job_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert job_resp.status_code == 200
    job_body = job_resp.json()
    assert job_body["status"] == "queued"
    assert "cancel" in job_body["allowed_actions"]


def test_idempotency_same_key_same_body(client: TestClient):
    key = "idem-key-test-12345"
    file_bytes = b"Idempotent test content. General conditions."

    # 첫 번째 요청
    resp1 = client.post(
        "/api/v1/uploads",
        headers={"Idempotency-Key": key},
        files={"file": ("terms.txt", file_bytes, "text/plain")},
    )
    assert resp1.status_code == 202
    body1 = resp1.json()

    # 두 번째 요청 (동일 키 + 동일 본문) -> 동일한 응답 재사용
    resp2 = client.post(
        "/api/v1/uploads",
        headers={"Idempotency-Key": key},
        files={"file": ("terms.txt", file_bytes, "text/plain")},
    )
    assert resp2.status_code == 202
    body2 = resp2.json()
    assert body1["job_id"] == body2["job_id"]
    assert body1["analysis_id"] == body2["analysis_id"]


def test_idempotency_conflict_same_key_different_body(client: TestClient):
    key = "idem-key-conflict-test"
    file_bytes1 = b"Original content for idempotency test."
    file_bytes2 = b"Different content with the same key!"

    # 첫 번째 요청
    resp1 = client.post(
        "/api/v1/uploads",
        headers={"Idempotency-Key": key},
        files={"file": ("terms.txt", file_bytes1, "text/plain")},
    )
    assert resp1.status_code == 202

    # 두 번째 요청 (동일 키 + 다른 본문) -> 409 Conflict
    resp2 = client.post(
        "/api/v1/uploads",
        headers={"Idempotency-Key": key},
        files={"file": ("terms.txt", file_bytes2, "text/plain")},
    )
    assert resp2.status_code == 409
    assert resp2.headers["content-type"] == "application/problem+json"
    body2 = resp2.json()
    assert body2["code"] == "idempotency_conflict"

