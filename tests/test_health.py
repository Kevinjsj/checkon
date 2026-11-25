"""7. 헬스 체크 API 테스트."""

from fastapi.testclient import TestClient


def test_health_live(client: TestClient):
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_health_ready(client: TestClient):
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["uploads_dir"] == "writable"
    assert body["checks"]["ready"] is True


def test_models_api(client: TestClient):
    resp = client.get("/api/v1/models")
    assert resp.status_code == 200
    body = resp.json()
    assert body["default_provider"] == "qwen"
    assert "providers" in body
    assert "qwen" in body["providers"]
    assert "gemini" in body["providers"]

