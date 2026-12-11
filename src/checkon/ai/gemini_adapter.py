"""사용자 선택 시에만 호출되는 Gemini 어댑터.

원칙 (v2.0 4장, 14장, 16장, 21장):
- 기본 모델은 항상 Qwen이며, Gemini는 사용자가 명시적으로 선택한 경우에만 사용한다.
- Qwen 실패 시 Gemini로 자동 폴백하지 않는다.
- API 키·원문 프롬프트·제공자 원문 오류를 로그나 DB에 노출하지 않는다.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from sqlalchemy.orm import Session

from checkon.ai.qwen_adapter import (
    LLMResponse,
    ModelBudgetExceeded,
    ModelCallError,
    extract_json_object,
    record_model_call,
)
from checkon.logging_config import get_logger
from checkon.settings import get_settings

log = get_logger("ai.gemini")

_GEMINI_ENDPOINT_TMPL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)


_GEMINI_SCHEMA_UNSUPPORTED_KEYS = frozenset({
    "additionalProperties",
    "$schema",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "pattern",
    "title",
    "default",
})


def _sanitize_gemini_schema(node: Any) -> Any:
    """Convert standard JSON Schema into Gemini REST responseSchema subset cleanly."""
    if isinstance(node, list):
        return [_sanitize_gemini_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    # Convert Pydantic {"anyOf": [{"type": "string", ...}, {"type": "null"}]} -> {"type": "string", "nullable": True}
    if "anyOf" in node and isinstance(node["anyOf"], list):
        non_null = [item for item in node["anyOf"] if isinstance(item, dict) and item.get("type") != "null"]
        has_null = any(isinstance(item, dict) and item.get("type") == "null" for item in node["anyOf"])
        if non_null:
            base = _sanitize_gemini_schema(non_null[0])
            if isinstance(base, dict) and has_null:
                base["nullable"] = True
            return base
    cleaned: dict[str, Any] = {}
    for k, v in node.items():
        if k in _GEMINI_SCHEMA_UNSUPPORTED_KEYS:
            continue
        cleaned[k] = _sanitize_gemini_schema(v)
    return cleaned


class GeminiAdapter:
    """Google Gemini REST API 기반 보조 모델 어댑터 (사용자 선택 시에만 사용)."""

    provider = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
        max_calls: int | None = None,
        transport: httpx.BaseTransport | None = None,
        response_schema: dict[str, Any] | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        s = get_settings()
        self._api_key = (api_key if api_key is not None else s.gemini_api_key.get_secret_value()).strip()
        self.model_name = (model if model is not None else s.gemini_model).strip()
        if not self._api_key or not self.model_name:
            raise ModelCallError(
                "gemini_not_configured",
                "Gemini API 키 또는 모델명이 설정되지 않았습니다.",
                retryable=False,
            )
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else s.ai_timeout_seconds
        self.max_retries = max_retries if max_retries is not None else s.ai_max_retries_per_call
        self.max_calls = max_calls if max_calls is not None else s.analysis_max_model_calls
        self._transport = transport
        self._response_schema = response_schema
        self._max_output_tokens = max_output_tokens
        self._call_count = 0

    @property
    def call_count(self) -> int:
        return self._call_count

    def generate_json(
        self,
        *,
        purpose: str,
        system_prompt: str,
        user_prompt: str,
        session: Session | None = None,
        job_id: int | None = None,
        run_id: int | None = None,
    ) -> LLMResponse:
        if self._call_count >= self.max_calls:
            record_model_call(
                session,
                job_id=job_id,
                run_id=run_id,
                provider=self.provider,
                model=self.model_name,
                purpose=purpose,
                status="failed",
                input_tokens=None,
                output_tokens=None,
                latency_ms=0,
                error_code="model_budget_exceeded",
            )
            raise ModelBudgetExceeded(
                f"최대 모델 호출 횟수({self.max_calls})를 초과했습니다."
            )

        url = _GEMINI_ENDPOINT_TMPL.format(model=self.model_name)
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        gen_cfg: dict[str, object] = {
            "temperature": 0.0 if self._response_schema else 0.1,
            "responseMimeType": "application/json",
        }
        if self._max_output_tokens is not None:
            gen_cfg["maxOutputTokens"] = self._max_output_tokens
        if self._response_schema:
            gen_cfg["responseSchema"] = _sanitize_gemini_schema(self._response_schema)
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }

        last_exc: Exception | None = None
        last_code = "gemini_call_failed"

        for attempt in range(self.max_retries + 1):
            self._call_count += 1
            t0 = time.perf_counter()
            try:
                with httpx.Client(timeout=float(self.timeout_seconds), transport=self._transport) as client:
                    resp = client.post(url, headers=headers, json=payload)
                latency_ms = int((time.perf_counter() - t0) * 1000)

                if resp.status_code >= 500 or resp.status_code == 429:
                    last_code = f"gemini_http_{resp.status_code}"
                    record_model_call(
                        session,
                        job_id=job_id,
                        run_id=run_id,
                        provider=self.provider,
                        model=self.model_name,
                        purpose=purpose,
                        status="failed",
                        input_tokens=None,
                        output_tokens=None,
                        latency_ms=latency_ms,
                        error_code=last_code,
                    )
                    raise ModelCallError(
                        last_code,
                        "Gemini 일시적 오류가 발생했습니다.",
                        retryable=True,
                    )

                if resp.status_code >= 400:
                    last_code = f"gemini_http_{resp.status_code}"
                    record_model_call(
                        session,
                        job_id=job_id,
                        run_id=run_id,
                        provider=self.provider,
                        model=self.model_name,
                        purpose=purpose,
                        status="failed",
                        input_tokens=None,
                        output_tokens=None,
                        latency_ms=latency_ms,
                        error_code=last_code,
                    )
                    # 제공자 원문 오류 메시지는 응답/로그에 노출하지 않음
                    raise ModelCallError(
                        last_code,
                        "Gemini 요청이 거부되었습니다.",
                        retryable=False,
                    )

                data = resp.json()
                candidates = data.get("candidates") or []
                text_parts: list[str] = []
                if candidates:
                    parts = (candidates[0].get("content") or {}).get("parts") or []
                    text_parts = [str(p.get("text") or "") for p in parts if p.get("text")]
                raw_text = "\n".join(text_parts).strip()

                usage = data.get("usageMetadata") or {}
                input_tokens = usage.get("promptTokenCount")
                output_tokens = usage.get("candidatesTokenCount")

                parsed = extract_json_object(raw_text)

                record_model_call(
                    session,
                    job_id=job_id,
                    run_id=run_id,
                    provider=self.provider,
                    model=self.model_name,
                    purpose=purpose,
                    status="completed",
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                )
                log.info(
                    "model_call_completed",
                    extra={
                        "fields": {
                            "provider": self.provider,
                            "model": self.model_name,
                            "purpose": purpose,
                            "latency_ms": latency_ms,
                            "input_tokens": input_tokens,
                            "output_tokens": output_tokens,
                            "attempt": attempt + 1,
                        }
                    },
                )
                return LLMResponse(
                    provider=self.provider,
                    model=self.model_name,
                    content=raw_text,
                    parsed_json=parsed,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                )
            except ModelCallError as exc:
                last_exc = exc
                if not exc.retryable:
                    raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                latency_ms = int((time.perf_counter() - t0) * 1000)
                last_code = "gemini_unavailable"
                last_exc = exc
                record_model_call(
                    session,
                    job_id=job_id,
                    run_id=run_id,
                    provider=self.provider,
                    model=self.model_name,
                    purpose=purpose,
                    status="failed",
                    input_tokens=None,
                    output_tokens=None,
                    latency_ms=latency_ms,
                    error_code=last_code,
                )
            except (ValueError, json.JSONDecodeError) as exc:
                latency_ms = int((time.perf_counter() - t0) * 1000)
                last_code = "invalid_model_output"
                last_exc = exc
                record_model_call(
                    session,
                    job_id=job_id,
                    run_id=run_id,
                    provider=self.provider,
                    model=self.model_name,
                    purpose=purpose,
                    status="failed",
                    input_tokens=None,
                    output_tokens=None,
                    latency_ms=latency_ms,
                    error_code=last_code,
                )

            if self._call_count >= self.max_calls:
                break

        log.warning(
            "model_call_failed",
            extra={
                "fields": {
                    "provider": self.provider,
                    "model": self.model_name,
                    "purpose": purpose,
                    "error_code": last_code,
                }
            },
        )
        raise ModelCallError(
            last_code,
            f"Gemini 모델 호출이 실패했습니다 ({last_code}).",
            retryable=(last_code != "invalid_model_output"),
        ) from last_exc
