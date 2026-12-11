"""Ollama Qwen2.5-14B 어댑터 및 호출 기록(model_calls).

원칙:
- 기본 모델은 설정된 Qwen(qwen2.5:14b)만 사용한다.
- Gemini로 자동 폴백하지 않는다.
- 로그 및 model_calls 테이블에 원문 프롬프트·약관 원문·비밀값을 저장하지 않는다.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from sqlalchemy.orm import Session

from checkon.logging_config import get_logger
from checkon.models import ModelCall
from checkon.settings import get_settings

log = get_logger("ai.qwen")

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


class ModelBudgetExceeded(Exception):
    """분석당 최대 모델 호출 횟수를 초과함."""


class ModelCallError(Exception):
    """모델 호출 실패."""

    def __init__(self, code: str, message: str, retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class LLMResponse:
    provider: str
    model: str
    content: str
    parsed_json: dict[str, Any] | None
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int


class ModelAdapter(Protocol):
    provider: str
    model_name: str

    def generate_json(
        self,
        *,
        purpose: str,
        system_prompt: str,
        user_prompt: str,
        session: Session | None = None,
        job_id: int | None = None,
        run_id: int | None = None,
    ) -> LLMResponse: ...


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """응답 문자열에서 JSON 객체를 파싱한다."""
    text = raw_text.strip()
    if not text:
        raise ValueError("빈 모델 응답입니다.")
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    match = _JSON_BLOCK_RE.search(text)
    if match:
        obj = json.loads(match.group(1))
        if isinstance(obj, dict):
            return obj

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        obj = json.loads(text[start : end + 1])
        if isinstance(obj, dict):
            return obj

    raise ValueError("JSON 객체를 추출할 수 없습니다.")


def record_model_call(
    session: Session | None,
    *,
    job_id: int | None,
    run_id: int | None,
    provider: str,
    model: str,
    purpose: str,
    status: str,
    input_tokens: int | None,
    output_tokens: int | None,
    latency_ms: int,
    error_code: str | None = None,
) -> None:
    """model_calls 테이블에 호출 메타데이터만 기록한다 (원문 프롬프트 저장 금지)."""
    if session is None:
        return
    try:
        row = ModelCall(
            job_id=job_id,
            run_id=run_id,
            provider=provider[:32],
            model=model[:100],
            purpose=purpose[:64],
            status=status[:16],
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            error_code=error_code[:64] if error_code else None,
        )
        session.add(row)
        session.flush()
    except Exception:
        pass


_OLLAMA_TAGS_LOCK = threading.Lock()
_OLLAMA_TAGS_CACHE: dict[str, tuple[float, list[str]]] = {}


def get_ollama_installed_tags(base_url: str, *, ttl_seconds: float = 30.0) -> list[str]:
    """Return installed Ollama model names with short in-memory TTL cache to avoid repeated tag probes."""
    norm_url = base_url.rstrip("/")
    now = time.monotonic()
    with _OLLAMA_TAGS_LOCK:
        hit = _OLLAMA_TAGS_CACHE.get(norm_url)
        if hit and (now - hit[0]) < ttl_seconds:
            return list(hit[1])
    tags: list[str] = []
    try:
        resp = httpx.get(f"{norm_url}/api/tags", timeout=0.6)
        if resp.status_code == 200:
            tags = [
                str(m.get("name") or "").strip()
                for m in (resp.json().get("models") or ())
                if str(m.get("name") or "").strip()
            ]
    except Exception:
        tags = []
    with _OLLAMA_TAGS_LOCK:
        _OLLAMA_TAGS_CACHE[norm_url] = (now, list(tags))
    return tags


class QwenAdapter:
    """로컬 Ollama API 기반 Qwen2.5-14B 어댑터."""

    provider = "qwen"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
        max_calls: int | None = None,
        transport: httpx.BaseTransport | None = None,
        response_schema: dict[str, Any] | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        s = get_settings()
        self.base_url = (base_url or s.qwen_base_url).rstrip("/")
        self.model_name = model or s.qwen_model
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

        url = f"{self.base_url}/api/chat"
        options: dict[str, Any] = {
            "temperature": 0 if self._response_schema else 0.1,
            "num_ctx": 6144,
        }
        if self._max_output_tokens is not None:
            options["num_predict"] = self._max_output_tokens
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "format": self._response_schema or "json",
            "stream": False,
            "keep_alive": "30m",
            "options": options,
        }

        last_exc: Exception | None = None
        last_code = "qwen_call_failed"

        for attempt in range(self.max_retries + 1):
            self._call_count += 1
            t0 = time.perf_counter()
            try:
                with httpx.Client(timeout=float(self.timeout_seconds), transport=self._transport) as client:
                    resp = client.post(url, json=payload)
                latency_ms = int((time.perf_counter() - t0) * 1000)

                if resp.status_code >= 500:
                    last_code = f"qwen_http_{resp.status_code}"
                    raise ModelCallError(last_code, f"Ollama 서버 오류 ({resp.status_code})", retryable=True)
                if resp.status_code >= 400:
                    last_code = f"qwen_http_{resp.status_code}"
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
                    raise ModelCallError(last_code, f"Ollama 요청 오류 ({resp.status_code})", retryable=False)

                data = resp.json()
                message_content = data.get("message", {}).get("content") or data.get("response", "")
                input_tokens = data.get("prompt_eval_count")
                output_tokens = data.get("eval_count")

                parsed = extract_json_object(message_content)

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
                    content=message_content,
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
                last_code = "qwen_unavailable"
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
            f"Qwen 모델 호출이 실패했습니다 ({last_code}).",
            retryable=(last_code != "invalid_model_output"),
        ) from last_exc
