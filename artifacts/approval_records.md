# 사용자 승인 기록부 (Approval Records)

```text
문서 버전: v1.4
작성자: 그래비티
프로젝트: paper_company
문서 상태: 승인 이력 보관용
```

---

## 1. 승인 이력 목록

### [승인 건 #1] 기존 소스 코드 교체 및 아카이브 백업
- **승인 일시**: 2026-11-25 16:19:34 KST
- **승인 대상**: `src/paper_company/` 내 기존 코드 (`settings.py`, `main.py`, `api.py`, `db.py`)
- **승인 범위**: 
  - 기존 초기 Paperclip용 코드를 개발지시서 v1.1~v1.4 규격의 FastAPI + SQLAlchemy 2.0 기반 코드로 교체
  - 교체 전 기존 소스 파일 전체를 `archive/20261125_stage1_src_backup/`에 안전하게 보존
- **승인자**: 사용자 (대화형 선택 승인 완료)
- **백업 위치**: `c:\projects\paper_company\archive\20261125_stage1_src_backup\`

---

### [승인 건 #2] Python 3.12 가상환경 재구축
- **승인 일시**: 2026-11-25 16:19:34 KST
- **승인 대상**: `c:\projects\paper_company\.venv`
- **승인 범위**: 기존 Python 3.11 가상환경을 지시서 기준인 Python 3.12.10 기반으로 재생성하고 `pyproject.toml` 의존성 설치
- **승인자**: 사용자 (대화형 선택 승인 완료)
- **백업 위치**: N/A (가상환경 재생성)

---

### [승인 건 #3] .env 설정 정비 및 .env.example 재작성
- **승인 일시**: 2026-11-25 16:19:34 KST
- **승인 대상**: `.env`, `.env.example`
- **승인 범위**: 구버전 환경변수명을 지시서 규격(`APP_` 접두어 체계)으로 정비하고 포트 5432 로컬 DB 기준으로 예시 파일 업데이트
- **승인자**: 사용자 (대화형 선택 승인 완료)
- **백업 위치**: `archive/20261125_stage1_src_backup/.env.example`

---

### [승인 건 #4] Qwen 모델 권장안 일치 (`Qwen2.5-14B-Instruct Q4`) [P0-3 옵션 A 적용]
- **승인 일시**: 2026-11-25 18:08:27 KST
- **승인 대상**: 로컬 Ollama 모델을 설계 기본 권장안인 `Qwen2.5-14B-Instruct Q4` (`qwen2.5:14b`, 약 9.0GB)로 설치 및 기본 설정
- **선택 사유**:
  - 지시서 v1.5 P0-3의 선택 옵션 중 사용자의 명시적 선택([옵션 A])에 따라 3단계 법률 분석 품질 기준에 완전히 부합하는 14B Q4 권장 모델을 직접 설치하기로 결정.
- **설정된 모델명**: `qwen2.5:14b`
- **승인자**: 사용자 (대화형 선택 옵션 A 확정)

- **Ollama 설치 목록**: `qwen2.5:14b` (9.0GB, 설치 완료), `qwen3.5:4b` (3.3GB), `gemma4:latest`, `qwen2.5:3b`, `exaone3.5:7.8b`, `qwen2.5:7b-instruct-q4_k_m`, `qwen3.6:latest` 등
- **호출 성공 응답 (HTTP 200)**:
  ```json
  POST http://127.0.0.1:11434/api/generate
  Request: {"model": "qwen2.5:14b", "prompt": "Say hello in Korean concisely.", "stream": false}
  Response (200 OK): "안녕하세요 (Annyeonghaseyo)"
  ```
- **FastAPI /api/v1/models 응답**:
  ```json
  GET /api/v1/models (Status: 200 OK)
  {
    "default_provider": "qwen",
    "providers": {
      "qwen": {
        "configured_model": "qwen2.5:14b",
        "available": true
      },
      "gemini": {
        "configured": true,
        "selectable": true
      }
    }
  }
  ```

---

### [승인 건 #5] Docker 제거 및 로컬 PostgreSQL 16 전환
- **승인 일시**: 2026-11-25 17:06:00 KST (지시서 v1.3/v1.4 반영)
- **승인 대상**: `docker-compose.yml`, `docker/` 폴더
- **승인 범위**:
  - Docker 사용을 완전히 중단하고 Windows 로컬 직접 구동 PostgreSQL 16.6 (기본 포트 5432) 사용
  - `C:\Users\Donga\pgsql`에 포터블 설치 및 클러스터 초기화 완료 (`initdb`, `pg_ctl`, `psql`, `pg_isready`)
  - 기존 `docker-compose.yml` 및 `docker/` 폴더는 삭제하지 않고 `archive/docker-db/`로 안전 격리 보관
- **승인자**: 개발지시서 v1.3/v1.4 명시적 지시 (사용자 전달)
- **백업 위치**: `c:\projects\paper_company\archive\docker-db\`
- **전환 검증 완료**:
  - `psql --version`: `psql (PostgreSQL) 16.6`
  - `pg_isready -h 127.0.0.1 -p 5432`: `127.0.0.1:5432 - accepting connections`
  - 데이터베이스: `paper_company`, `paper_company_test` 생성 완료
  - Alembic 마이그레이션 적용 및 26개 도메인 테이블 + alembic_version 생성 완료

---

### [승인 건 #6] 보안 P0 조치 (비밀번호 교체, scram-sha-256 전환, SUPERUSER 권한 박탈)
- **승인 일시**: 2026-11-25 18:04:31 KST (지시서 v1.5 반영)
- **승인 대상**: DB 사용자 인증 및 권한 체계
- **승인 범위**:
  - `paper` 사용자 비밀번호를 32자리 URL-safe 난수로 즉시 변경하고 `alembic.ini`에서 비밀번호 제거
  - `pg_hba.conf`에서 `trust` 인증을 제거하고 `scram-sha-256` 암호화 인증 적용
  - `paper` 사용자의 `SUPERUSER` 권한 박탈(`rolsuper: false`), `paper_company` 및 `paper_company_test` 데이터베이스 소유권만 부여
- **승인자**: 개발지시서 v1.5 명시적 지시 (사용자 전달)


