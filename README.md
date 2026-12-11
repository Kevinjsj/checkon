# CHECKON 법률·계약서 검토 시스템 (`checkon`)

계약서·약관(PDF/DOCX/이미지/텍스트)을 업로드하거나 법률 질문을 입력하면, 대한민국 법령·판례·생활법령 DB 근거를 대조해 당사자 관점 요약, 독소·위법 조항 진단, 수정 권고 및 수정본 A4 PDF 내보내기까지 수행하는 로컬 우선 법률 검토 서비스입니다.

## 현재 시스템 구성

- **백엔드**: Python 3.12 + FastAPI + SQLAlchemy 2.x + Alembic (`src/checkon/`)
- **프론트엔드**: Next.js 15 + React 19 + TypeScript (`web/`)
- **DB**: PostgreSQL 16 (로컬 개발 클러스터 `127.0.0.1:5433`, 운영 기준 `127.0.0.1:5432`)
- **AI 모델**: 로컬 Ollama `qwen2.5:14b` (기본) / Google Gemini API (선택)
- **문서·OCR 처리**: PyMuPDF, pdfplumber, pypdf, RapidOCR, ReportLab
- **테스트**: pytest (`research/tests/`)

## 디렉터리 구조

| 경로 | 역할 |
|---|---|
| `src/checkon/api/` | FastAPI 라우터 (`assistant`, `uploads`, `analyses`, `results`, `cases`, `jobs`, `models_api`, `playbooks`, `health`) |
| `src/checkon/ai/` | 계약서 검토(`contract_reviewer`), 도메인 규칙(`contract_domain_rules`), 수치 감사(`contract_math_auditor`), PDF 내보내기(`contract_exporter`), 법률 검색(`retriever`), 인용 검증(`citation_verifier`), LangGraph(`workflow`) |
| `src/checkon/ingest/` | 텍스트·OCR 추출(`extract`), 생활법령 수집(`easylaw*`), 일괄 적재(`batch_loader`) |
| `src/checkon/issue_discovery/` | 기능 플래그(`APP_ISSUE_DISCOVERY_ENABLED`) 기반 쟁점 카드 파이프라인 |
| `src/checkon/worker/` | 비동기 추출·분석 워커 (`python -m checkon.worker`) |
| `web/src/` | Next.js App Router UI (`/` CHECKON 포털, `/history`, `/analyses/[id]`, `/cases`, `/playbooks`) |
| `migrations/` | Alembic DB 마이그레이션 (최신 head: `20261204_playbook_v2_expansion`) |
| `scripts/` | 환경 확인·DB 관리·터널 프록시·테스트용 평가 스크립트 (12개) |
| `research/` | `tests/` (pytest 186건), `runners/` (평가 실행기), `outputs/` |
| `golden/` | 검증용 동결 골든셋 (`pilot-controlled-v1`, `v2`) |
| `data/` | `issue_dev_5433/` (개발 DB), `legal_raw/` (원천 보관), `uploads/`, `tools/tessdata/` |
| `docs/`, `reports/` | 현행 명세·런북(`docs/`), 마일스톤 보고서(`reports/`) 및 `history/` 보관본 |

## 주요 실행 및 검증 명령

```powershell
# 1. PostgreSQL (개발 5433)
postgres.exe -D C:\projects\checkon\data\issue_dev_5433\cluster -p 5433

# 2. FastAPI 백엔드 (127.0.0.1:8000)
.\.venv\Scripts\uvicorn.exe checkon.main:app --host 127.0.0.1 --port 8000

# 3. Next.js 프론트엔드 (127.0.0.1:3000)
cd web; npm run dev -- --port 3000

# 4. 전체 회귀 테스트 & 타입 검사
.\.venv\Scripts\python.exe -m pytest -q research/tests
cd web; npx tsc --noEmit
```

## 운영 원칙

- 원천 법률 데이터(`data/legal_raw/`)는 읽기 전용으로 보존하며 삭제·수정하지 않습니다.
- AI 출력만으로 법령 인용이나 수치를 확정하지 않고 DB 원문 조항·인용 검증을 거칩니다.
- 운영 DB(`5432`) 마이그레이션은 별도 백업·승인 절차(`docs/W6_migration_runbook.md`) 후 진행합니다.
