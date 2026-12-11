"""모델 상태 확인 API.

GET /api/v1/models
"""

from __future__ import annotations

from fastapi import APIRouter

from checkon.ai.qwen_adapter import get_ollama_installed_tags
from checkon.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["models"])


@router.get("/models")
async def list_models() -> dict:
    settings = get_settings()
    installed_models = get_ollama_installed_tags(settings.qwen_base_url)
    qwen_available = bool(
        settings.qwen_model
        and any(m.startswith(settings.qwen_model) or settings.qwen_model in m for m in installed_models)
    )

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
