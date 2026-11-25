from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://postgres:password@localhost:5432/paper_company"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    ollama_base_url: str = "http://127.0.0.1:11434"
    qwen_model: str = "qwen3.5:4b"
    gemini_api_key: str = ""
    paperclip_base_url: str = "http://127.0.0.1:3000"
    paperclip_api_token: str = ""
    max_concurrent_tasks: int = 2
    max_model_calls_per_hour: int = 100
    max_task_runtime_minutes: int = 60
    max_retry_per_task: int = 3
    allow_external_llm: bool = False

    class Config:
        env_file = ".env"


settings = Settings()
