"""애플리케이션 설정.

web/settings.py(APP_ 접두어 기반)를 기준으로 이전했다.
- PROJECT_ROOT 계산을 src/checkon 위치 기준으로 수정
- DB·업로드·작업 선점 설정 추가
- 0.0.0.0 바인딩 금지
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

DISCLAIMER = "이 답변은 일반적인 법률 정보이며 법률 자문이나 결과의 보증이 아닙니다."
ANALYSIS_DISCLAIMER = (
    "본 분석 결과는 입력된 약관과 검색된 법령·판례 근거를 구조화한 참고 자료이며, "
    "법률 자문이나 적법성 보증이 아닙니다."
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8-sig",
        env_prefix="APP_",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    # 기존 수집기 변수명 유지
    law_api_oc: SecretStr = Field(default=SecretStr(""), validation_alias="ocLAW_API_OC")
    easylaw_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="easylaw_api")

    # 실행 환경
    env: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # 경로
    data_dir: Path = Path("data")
    legal_raw_dir: Path = Path("data/legal_raw")
    cleaned_dir: Path = Path("data/cleaned")
    uploads_dir: Path = Path("data/uploads")
    exports_dir: Path = Path("data/exports")
    prompts_dir: Path = Path("prompts")
    log_dir: Path = Path("logs")
    easylaw_export_path: Path | None = None
    easylaw_auto_fetch: bool = False
    issue_discovery_enabled: bool = False

    # DB: 접속 문자열 전체를 비밀 값으로 취급
    database_url: SecretStr = SecretStr("")
    test_database_url: SecretStr = SecretStr("")

    # 모델
    ai_default_provider: Literal["gemini", "qwen"] = "qwen"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""
    qwen_base_url: str = "http://127.0.0.1:11434"
    qwen_model: str = "qwen2.5:14b"

    # 실행 한도
    ai_timeout_seconds: int = Field(default=180, ge=1)
    ai_max_retries_per_call: int = Field(default=2, ge=0)
    analysis_max_model_calls: int = Field(default=20, ge=1)
    analysis_max_research_rounds: int = Field(default=2, ge=0)
    worker_concurrency: int = Field(default=1, ge=1)

    # 업로드 (대용량 계약서·약관 PDF/이미지 배치 지원)
    default_workspace_slug: str = "local"
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    max_pdf_pages: int = Field(default=500, ge=1)
    min_extracted_chars: int = Field(default=100, ge=0)

    # 작업 선점
    job_lease_seconds: int = Field(default=300, ge=1)
    job_heartbeat_seconds: int = Field(default=60, ge=1)
    job_max_attempts: int = Field(default=3, ge=1)
    job_retry_delays_seconds: list[int] = Field(default_factory=lambda: [30, 120, 600])
    job_reclaim_interval_seconds: int = Field(default=60, ge=1)
    worker_poll_seconds: float = Field(default=2.0, gt=0)

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("host")
    @classmethod
    def local_only(cls, value: str) -> str:
        value = value.strip()
        if value not in LOCAL_HOSTS:
            raise ValueError("APP_HOST는 127.0.0.1 또는 localhost만 허용합니다.")
        return value

    @field_validator(
        "data_dir", "legal_raw_dir", "cleaned_dir", "uploads_dir",
        "exports_dir", "prompts_dir", "log_dir",
        mode="after",
    )
    @classmethod
    def resolve_project_path(cls, value: Path) -> Path:
        value = value.expanduser()
        if not value.is_absolute():
            value = PROJECT_ROOT / value
        return value.resolve()

    def provider_config_errors(self, provider: Literal["gemini", "qwen"]) -> list[str]:
        errors: list[str] = []
        if provider == "gemini":
            if not self.gemini_api_key.get_secret_value().strip():
                errors.append("APP_GEMINI_API_KEY가 비어 있습니다.")
            gemini_model = self.gemini_model.strip()
            if not gemini_model:
                errors.append("APP_GEMINI_MODEL이 비어 있습니다.")
            elif any(ch.isspace() for ch in gemini_model):
                errors.append("APP_GEMINI_MODEL에 공백을 포함할 수 없습니다.")
        elif provider == "qwen":
            if not self.qwen_base_url.strip():
                errors.append("APP_QWEN_BASE_URL이 비어 있습니다.")
            if not self.qwen_model.strip():
                errors.append("APP_QWEN_MODEL이 비어 있습니다.")
        else:
            raise ValueError("지원하지 않는 모델 공급자입니다.")
        return errors


@lru_cache
def get_settings() -> Settings:
    return Settings()
