from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"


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
    law_api_oc: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="ocLAW_API_OC",
    )

    # 실행 환경
    env: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal[
        "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"
    ] = "INFO"

    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ]
    )

    # 경로
    data_dir: Path = Path("data")
    legal_raw_dir: Path = Path("data/legal_raw")
    cleaned_dir: Path = Path("data/cleaned")
    uploads_dir: Path = Path("data/uploads")
    exports_dir: Path = Path("data/exports")
    prompts_dir: Path = Path("prompts")
    log_dir: Path = Path("logs")

    # DB: 전체 접속 문자열을 비밀 값으로 취급
    database_url: SecretStr = SecretStr("")

    # 모델
    ai_default_provider: Literal["gemini", "qwen"] = "gemini"

    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""

    qwen_base_url: str = "http://127.0.0.1:11434"
    qwen_model: str = ""

    # 실행 한도
    ai_timeout_seconds: int = Field(default=180, ge=1)
    ai_max_retries_per_call: int = Field(default=2, ge=0)
    analysis_max_model_calls: int = Field(default=20, ge=1)
    analysis_max_research_rounds: int = Field(default=2, ge=0)
    worker_concurrency: int = Field(default=1, ge=1)

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator(
        "data_dir",
        "legal_raw_dir",
        "cleaned_dir",
        "uploads_dir",
        "exports_dir",
        "prompts_dir",
        "log_dir",
        mode="after",
    )
    @classmethod
    def resolve_project_path(cls, value: Path) -> Path:
        value = value.expanduser()

        if not value.is_absolute():
            value = PROJECT_ROOT / value

        return value.resolve()

    def provider_config_errors(
        self,
        provider: Literal["gemini", "qwen"],
    ) -> list[str]:
        errors: list[str] = []

        if provider == "gemini":
            if not self.gemini_api_key.get_secret_value().strip():
                errors.append("APP_GEMINI_API_KEY가 비어 있습니다.")
            if not self.gemini_model.strip():
                errors.append("APP_GEMINI_MODEL이 비어 있습니다.")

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