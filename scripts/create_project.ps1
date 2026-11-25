# 프로젝트 루트 생성 스크립트
# 사용법: .\scripts\create_project.ps1 -Root "C:\projects\paper_company"

param(
    [string]$Root = ".\paper_company"
)

$ErrorActionPreference = "Stop"

$directories = @(
    "$Root",
    "$Root\configs\roles",
    "$Root\configs\policies",
    "$Root\prompts\00operations",
    "$Root\prompts\01legal-data",
    "$Root\prompts\02terms-analysis",
    "$Root\prompts\03review",
    "$Root\prompts\04dev",
    "$Root\prompts\05ops",
    "$Root\workspaces\00operations",
    "$Root\workspaces\01legal-data",
    "$Root\workspaces\02terms-analysis",
    "$Root\workspaces\03review",
    "$Root\workspaces\04dev",
    "$Root\workspaces\05ops",
    "$Root\projects\legal-db-2026\plan",
    "$Root\projects\legal-db-2026\tasks",
    "$Root\projects\legal-db-2026\shared",
    "$Root\projects\legal-db-2026\reports",
    "$Root\data\raw",
    "$Root\data\cleaned",
    "$Root\data\exports",
    "$Root\logs",
    "$Root\migrations\versions",
    "$Root\tests",
    "$Root\scripts",
    "$Root\docs",
    "$Root\src\paper_company",
    "$Root\web\src\app",
    "$Root\web\src\components",
    "$Root\web\src\lib",
    "$Root\web\src\types",
    "$Root\web\public"
)

foreach ($directory in $directories) {
    if (-not (Test-Path $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }
}

$files = @{
    "$Root\README.md" = @"
# paper_company

AI 사원이 역할별 업무를 수행하고, 운영총괄이 진행을 관리하며,
대표가 최종 승인하는 가상 AI 회사 프로젝트입니다.

## 기본 구성

- 회사 운영: Paperclip
- 백엔드: Python + FastAPI
- 업무 흐름: LangGraph
- DB: PostgreSQL + SQLAlchemy 2.x + Alembic
- 로컬 모델: Qwen3.5:4B + Ollama
- 외부 모델: Gemini 무료 API
- UI: Next.js + React + TypeScript
- UI 스타일: Tailwind CSS + shadcn/ui
- UI 상태: TanStack Query
- 테스트: pytest
- 코드 품질: Ruff + mypy

## 사원 구성

| 식별자 | 직책 | 담당 |
|---|---|---|
| 00operations | 운영총괄 | 목표 분해, 업무 배정, 검수, 반려, 예외 보고 |
| 01legal-data | 법률 데이터 담당 | 법령·판례·약관 원본 수집, 정제, 검증, DB 적재 |
| 02terms-analysis | 약관 분석 담당 | 약관 조문 분석, 위험 신호 표시, 근거 연결 |
| 03review | 독립 검수 담당 | 산출물·근거·버전 검증, 결함 보고 |
| 04dev | 개발 담당 | 서비스·API·UI·워크플로 개발 |
| 05ops | 운영 담당 | 배포·모니터링·장애 대응·갱신 |

## 운영 원칙

- 사원은 승인된 권한과 도구만 사용한다.
- 원본은 삭제하거나 덮어쓰지 않는다.
- 운영 DB 반영은 별도 승인이 필요하다.
- 모델의 판단만으로 완료 처리하지 않는다.
- 모든 작업은 작업 ID·상태·산출물·검증 결과를 남긴다.
"@

    "$Root\.env.example" = @"
# PostgreSQL
DATABASE_URL=postgresql+psycopg://postgres:password@localhost:5432/paper_company

# FastAPI
API_HOST=127.0.0.1
API_PORT=8000

# Ollama / Qwen
OLLAMA_BASE_URL=http://127.0.0.1:11434
QWEN_MODEL=qwen3.5:4b

# Gemini
GEMINI_API_KEY=your_gemini_api_key

# Paperclip
PAPERCLIP_BASE_URL=http://127.0.0.1:3000
PAPERCLIP_API_TOKEN=your_paperclip_token

# 운영 한도
MAX_CONCURRENT_TASKS=2
MAX_MODEL_CALLS_PER_HOUR=100
MAX_TASK_RUNTIME_MINUTES=60
MAX_RETRY_PER_TASK=3

# 데이터 정책
ALLOW_EXTERNAL_LLM=false
"@

    "$Root\.gitignore" = @"
.env
.venv/
__pycache__/
*.pyc
.mypy_cache/
.ruff_cache/
.pytest_cache/
node_modules/
.next/
dist/
build/
logs/
data/raw/
data/cleaned/
data/exports/
models/
*.db
*.sqlite3
"@

    "$Root\configs\roles\00operations.yaml" = @"
employee_id: 00operations
display_name: 00operations
role: 운영총괄
status: active

responsibilities:
  - 상위 목표를 실행 가능한 작업으로 분할
  - 담당 사원에게 작업 배정
  - 작업 진행 상태 확인
  - 산출물과 검증 결과 검수
  - 반려·수정·재배정 지시
  - 예외와 승인 필요 사항을 대표에게 보고

allowed_tools:
  - get_company_overview
  - get_project_status
  - get_task_status
  - assign_task
  - request_revision
  - create_approval_request
  - write_report

denied_actions:
  - delete_source_files
  - deploy_to_production
  - modify_production_database
  - increase_budget_limit
"@

    "$Root\configs\roles\01legal-data.yaml" = @"
employee_id: 01legal-data
display_name: 01legal-data
role: 법률 데이터 담당
status: active

responsibilities:
  - 승인된 공식 원천에서 법령·판례·약관 원본 수집
  - 원본 파일의 해시·형식·필수 필드 검증
  - XML·HTML 문서 정제
  - 정제 결과 자동 검증
  - 준비용 DB 적재
  - 수집·정제·검증 결과 보고

allowed_tools:
  - get_collection_status
  - download_official_document
  - parse_xml_document
  - parse_html_document
  - validate_document
  - write_staging_record
  - create_task_report

denied_actions:
  - delete_source_files
  - modify_production_database
  - deploy_to_production
  - send_sensitive_data_to_external_llm
"@

    "$Root\configs\roles\02terms-analysis.yaml" = @"
employee_id: 02terms-analysis
display_name: 02terms-analysis
role: 약관 분석 담당
status: inactive

responsibilities:
  - 검증된 약관 문서 분석
  - 이용 목적과 조문의 충돌 가능성 검토
  - 위험 신호와 관련 법령 후보 표시
  - 약관 원문·관련 법령·근거 연결
  - 법적 결론이 아닌 확인 필요 사항 보고

allowed_tools:
  - get_validated_document
  - analyze_terms_document
  - link_legal_references
  - create_analysis_report

denied_actions:
  - delete_source_files
  - modify_production_database
  - deploy_to_production
  - make_final_legal_conclusion
"@

    "$Root\configs\roles\03review.yaml" = @"
employee_id: 03review
display_name: 03review
role: 독립 검수 담당
status: inactive

responsibilities:
  - 산출물과 원본의 일치 검증
  - 추출·정제·분석 결과의 품질 검수
  - 결함·누락·근거 부족 항목 보고
  - 수정 요청 생성

allowed_tools:
  - get_task_artifacts
  - compare_source_and_output
  - create_review_report
  - request_revision

denied_actions:
  - modify_source_files
  - modify_production_database
  - deploy_to_production
"@

    "$Root\configs\roles\04dev.yaml" = @"
employee_id: 04dev
display_name: 04dev
role: 개발 담당
status: inactive

responsibilities:
  - 백엔드·API·DB·워크플로 개발
  - 사무실 UI 개발
  - 테스트 작성과 실행
  - 오류 수정과 재검증

allowed_tools:
  - read_repository
  - write_source_code
  - run_tests
  - run_lint
  - create_pull_request

denied_actions:
  - delete_source_files
  - deploy_to_production
  - modify_production_database
"@

    "$Root\configs\roles\05ops.yaml" = @"
employee_id: 05ops
display_name: 05ops
role: 운영 담당
status: inactive

responsibilities:
  - 서비스 상태 모니터링
  - 오류·장애 확인과 복구
  - 정기 갱신 작업 실행
  - 운영 지표 보고

allowed_tools:
  - get_system_status
  - get_error_logs
  - restart_worker
  - create_operations_report

denied_actions:
  - delete_source_files
  - deploy_to_production_without_approval
  - modify_production_database_without_approval
"@

    "$Root\configs\policies\operating-policy.yaml" = @"
policy_version: 0.1

database:
  engine: postgresql
  schema_strategy: shared_database_with_role_permissions
  raw_file_storage: filesystem
  staging_database_required: true

execution:
  max_concurrent_tasks: 2
  max_task_runtime_minutes: 60
  max_retry_per_task: 3
  retry_backoff_seconds: 30

models:
  default_local_model: qwen3.5:4b
  external_model: gemini
  external_llm_allowed_by_default: false

approvals:
  required_for:
    - new_data_source
    - production_database_write
    - source_file_deletion
    - deployment
    - budget_or_rate_limit_increase
    - sensitive_data_external_transfer

safety:
  forbid_prompt_injection_execution: true
  require_artifact_and_validation_for_completion: true
  preserve_original_files: true
"@

    "$Root\projects\legal-db-2026\plan\project-plan.md" = @"
# legal-db-2026

## 목표

법령·판례 원본을 수집·정제·검증하여 PostgreSQL 기반 법률 DB를 구축한다.

## 담당

| 사원 | 역할 |
|---|---|
| 00operations | 운영총괄 |
| 01legal-data | 법률 데이터 담당 |
| 03review | 독립 검수 담당 |
| Zione | 최종 승인 |

## 작업 흐름

1. 법령·판례 목록 수집
2. 원본 다운로드
3. 해시·형식·필수 필드 검증
4. XML·HTML 정제
5. 자동 검증
6. 준비용 DB 적재
7. 표본 검수
8. 운영 반영 승인
9. 운영 DB 반영

## 완료 조건

- 목록과 실제 수집 결과가 대조되어야 한다.
- 실패·보류·누락 항목이 명시되어야 한다.
- 원본 해시와 출처가 기록되어야 한다.
- 정제 결과가 검증 기준을 통과해야 한다.
- 운영 DB 반영은 별도 승인 후에만 진행된다.
"@

    "$Root\workspaces\00operations\employee_state.json" = @"
{
  "employee_id": "00operations",
  "display_name": "00operations",
  "role": "운영총괄",
  "status": "active",
  "current_task_id": null,
  "last_activity_at": null
}
"@

    "$Root\workspaces\01legal-data\employee_state.json" = @"
{
  "employee_id": "01legal-data",
  "display_name": "01legal-data",
  "role": "법률 데이터 담당",
  "status": "active",
  "current_task_id": null,
  "last_activity_at": null
}
"@

    "$Root\workspaces\02terms-analysis\employee_state.json" = @"
{
  "employee_id": "02terms-analysis",
  "display_name": "02terms-analysis",
  "role": "약관 분석 담당",
  "status": "inactive",
  "current_task_id": null,
  "last_activity_at": null
}
"@

    "$Root\workspaces\03review\employee_state.json" = @"
{
  "employee_id": "03review",
  "display_name": "03review",
  "role": "독립 검수 담당",
  "status": "inactive",
  "current_task_id": null,
  "last_activity_at": null
}
"@

    "$Root\workspaces\04dev\employee_state.json" = @"
{
  "employee_id": "04dev",
  "display_name": "04dev",
  "role": "개발 담당",
  "status": "inactive",
  "current_task_id": null,
  "last_activity_at": null
}
"@

    "$Root\workspaces\05ops\employee_state.json" = @"
{
  "employee_id": "05ops",
  "display_name": "05ops",
  "role": "운영 담당",
  "status": "inactive",
  "current_task_id": null,
  "last_activity_at": null
}
"@

    "$Root\src\paper_company\main.py" = @"
from fastapi import FastAPI

app = FastAPI(title="Paper Company API", version="0.1.0")


@app.get("/api/v1/health")
def health() -> dict:
    return {"status": "ok"}
"@

    "$Root\src\paper_company\settings.py" = @"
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
"@

    "$Root\src\paper_company\db.py" = @"
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase

from paper_company.settings import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
"@

    "$Root\src\paper_company\api.py" = @"
from fastapi import APIRouter

router = APIRouter(prefix="/api/v1")


@router.get("/overview")
def overview() -> dict:
    return {
        "company_status": "initialized",
        "active_tasks": 0,
        "waiting_tasks": 0,
        "review_tasks": 0,
        "approval_pending": 0,
        "failed_tasks": 0,
    }
"@

    "$Root\web\package.json" = @"
{
  "name": "paper-company-web",
  "version": "0.1.0",
  "private": true,
  "scripts": {
    "dev": "next dev",
    "build": "next build",
    "start": "next start"
  }
}
"@
}

foreach ($path in $files.Keys) {
    if (-not (Test-Path $path)) {
        New-Item -ItemType File -Path $path -Force | Out-Null
        Set-Content -Path $path -Value $files[$path] -Encoding UTF8
    }
}

Write-Host "프로젝트가 생성되었습니다: $Root"
Write-Host "운영총괄: 00operations"
Write-Host "첫 사원: 01legal-data"
Write-Host "첫 프로젝트: legal-db-2026"