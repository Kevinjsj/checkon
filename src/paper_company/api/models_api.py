"""모델 상태 확인 API.

GET /api/v1/models
"""

from __future__ import annotations

import httpx
from fastapi import APIRouter

from paper_company.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["models"])


@router.get("/models")
async def list_models() -> dict:
    settings = get_settings()

    qwen_available = False
    installed_models: list[str] = []

    # Ollama 상태 조회
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{settings.qwen_base_url.rstrip('/')}/api/tags")
            if resp.status_code == 200:
                data = resp.json()
                models = [m.get("name", "") for m in data.get("models", [])]
                installed_models = models
                if settings.qwen_model and any(
                    m.startswith(settings.qwen_model) or settings.qwen_model in m for m in models
                ):
                    qwen_available = True
    except Exception:
        qwen_available = False

    gemini_key_configured = bool(settings.gemini_api_key.get_secret_value().strip())

    return {
        "default_provider": "qwen",  # P0-1: 기본 제공자는 반드시 qwen
        "providers": {
            "qwen": {
                "configured_model": settings.qwen_model,
                "available": qwen_available,
                "installed_models": installed_models,
            },
            "gemini": {
                "configured": gemini_key_configured,
                "selectable": True,
            },
        },
    }
