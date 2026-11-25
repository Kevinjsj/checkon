"""8. Problem Details (RFC 9457) 오류 응답 형식 테스트."""

from fastapi.testclient import TestClient


def test_404_problem_details(client: TestClient):
    resp = client.get("/non_existent_path")
    assert resp.status_code == 404
    assert resp.headers["content-type"] == "application/problem+json"
    body = resp.json()
    assert body["type"].startswith("urn:paper-company:problem:")
    assert body["status"] == 404
    assert body["code"] == "not_found"
    assert "detail" in body
    assert "instance" in body
    assert "request_id" in body
    assert "trace_id" in body


def test_job_not_found_problem_details(client: TestClient):
    resp = client.get("/api/v1/jobs/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404
    assert resp.headers["content-type"] == "application/problem+json"
    body = resp.json()
    assert body["code"] == "job_not_found"

