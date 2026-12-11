"""3단계 AI 분석 파이프라인 패키지 (Qwen 어댑터, 법률 검색, 인용 검증, LangGraph A~D)."""

from typing import Literal

from checkon.ai.citation_verifier import (
    VerifiedCitation,
    evaluate_finding_publishability,
    gate_sentence,
    verify_quote,
)
from checkon.ai.gemini_adapter import GeminiAdapter
from checkon.ai.qwen_adapter import (
    LLMResponse,
    ModelAdapter,
    ModelBudgetExceeded,
    ModelCallError,
    QwenAdapter,
)
from checkon.ai.retriever import (
    LegalRetriever,
    SearchHit,
    judge_hits,
    judge_relevance,
    scoped_hits,
)


def create_adapter(provider: Literal["qwen", "gemini"] | str = "qwen") -> ModelAdapter:
    """Select an explicit model provider adapter without automatic fallback."""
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


from checkon.ai.workflow import AnalysisState, JobCancelledError, run_analysis_pipeline


__all__ = [
    "AnalysisState",
    "GeminiAdapter",
    "JobCancelledError",
    "LLMResponse",
    "LegalRetriever",
    "ModelAdapter",
    "ModelBudgetExceeded",
    "ModelCallError",
    "QwenAdapter",
    "SearchHit",
    "VerifiedCitation",
    "create_adapter",
    "evaluate_finding_publishability",
    "gate_sentence",
    "judge_hits",
    "judge_relevance",
    "run_analysis_pipeline",
    "scoped_hits",
    "verify_quote",
]
