"""qwen2.5:14b 호출 테스트 및 /api/v1/models 검증 스크립트."""

import httpx
from fastapi.testclient import TestClient
from paper_company.main import app

def test_inference():
    print("[test_qwen14b] Ollama qwen2.5:14b 직접 추론 호출 시작...")
    url = "http://127.0.0.1:11434/api/generate"
    payload = {
        "model": "qwen2.5:14b",
        "prompt": "Say hello in Korean concisely.",
        "stream": False,
    }
    resp = httpx.post(url, json=payload, timeout=180.0)
    print(f"[test_qwen14b] 응답 상태 코드: {resp.status_code}")
    ans = resp.json().get("response", "").strip()
    print(f"[test_qwen14b] 생성 응답:\n{ans}")
    assert resp.status_code == 200
    assert len(ans) > 0


def test_models_api():
    print("[test_qwen14b] FastAPI /api/v1/models 엔드포인트 확인...")
    client = TestClient(app)
    resp = client.get("/api/v1/models")
    print(f"[test_qwen14b] GET /api/v1/models 상태: {resp.status_code}")
    data = resp.json()
    print(f"[test_qwen14b] default_provider: {data.get('default_provider')}")
    qwen_info = data.get("providers", {}).get("qwen", {})
    print(f"[test_qwen14b] qwen configured_model: {qwen_info.get('configured_model')}")
    print(f"[test_qwen14b] qwen available: {qwen_info.get('available')}")
    assert data.get("default_provider") == "qwen"
    assert qwen_info.get("configured_model") == "qwen2.5:14b"
    assert qwen_info.get("available") is True
    print("[test_qwen14b] 모든 검증 통과!")


if __name__ == "__main__":
    test_inference()
    test_models_api()

