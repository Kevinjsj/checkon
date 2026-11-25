"""모델 공급자 선택 팩토리.

원칙:
- 기본값은 항상 qwen이다.
- gemini는 사용자가 명시적으로 선택한 경우에만 생성하며, 자동 폴백은 허용하지 않는다.
"""

from __future__ import annotations

from typing import Literal

from paper_company.ai.gemini_adapter import GeminiAdapter
from paper_company.ai.qwen_adapter import ModelAdapter, ModelCallError, QwenAdapter


def create_adapter(provider: Literal["qwen", "gemini"] | str = "qwen") -> ModelAdapter:
    normalized = (provider or "qwen").strip().lower()
    if normalized == "qwen":
        return QwenAdapter()
    if normalized == "gemini":
        return GeminiAdapter()
    raise ModelCallError(
        "unsupported_provider",
        f"지원하지 않는 모델 공급자입니다: {provider}",
        retryable=False,
    )
