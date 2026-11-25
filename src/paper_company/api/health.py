"""헬스 체크 API.

- live: 프로세스 응답만 확인
- ready: DB 연결, Alembic 마이그레이션 버전, 업로드 디렉토리 쓰기 가능 여부
(Qwen 미설치여도 1단계에서는 ready=true)
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from paper_company.db import get_engine
from paper_company.errors import problem_response
from paper_company.settings import get_settings

router = APIRouter(tags=["health"])


@router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", response_model=None)
def ready(response: Response) -> Any:
    settings = get_settings()
    checks: dict[str, Any] = {}
    is_ready = True

    # 1. DB 연결 및 마이그레이션 버전 확인
    db_ok = False
    current_rev = None
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            db_ok = True
            # alembic_version 테이블 확인
            rev_row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
            if rev_row:
                current_rev = rev_row[0]
    except Exception as exc:
        db_ok = False
        checks["database_error"] = type(exc).__name__

    checks["database"] = "ok" if db_ok else "failed"
    checks["migration_version"] = current_rev
    if not db_ok:
        is_ready = False

    # 2. 업로드 디렉토리 쓰기 가능 여부
    upload_ok = False
    try:
        uploads_dir = Path(settings.uploads_dir)
        uploads_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=uploads_dir, prefix=".write_test_", delete=True) as tmp:
            tmp.write(b"ok")
            tmp.flush()
        upload_ok = True
    except Exception as exc:
        upload_ok = False
        checks["uploads_dir_error"] = type(exc).__name__

    checks["uploads_dir"] = "writable" if upload_ok else "failed"
    if not upload_ok:
        is_ready = False

    # 1단계 요구사항: Qwen 미설치여도 ready=true
    checks["ready"] = is_ready

    if not is_ready:
        return problem_response(
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            detail="서비스가 준비되지 않았습니다.",
            instance="/health/ready",
            extra={"checks": checks},
        )

    return {"status": "ready", "checks": checks}

