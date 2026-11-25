"""API 멱등성(Idempotency-Key) 공통 헬퍼."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from paper_company.errors import ProblemError
from paper_company.models import ApiIdempotency


def compute_request_hash(payload: Any) -> str:
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def check_idempotency(
    db: Session,
    *,
    workspace_id: int,
    idempotency_key: str | None,
    request_hash: str,
) -> JSONResponse | None:
    """기존 멱등성 기록을 조회해 재응답하거나 충돌 시 409 ProblemError를 발생시킨다."""
    if not idempotency_key:
        return None
    idem = db.scalars(
        select(ApiIdempotency).where(
            ApiIdempotency.workspace_id == workspace_id,
            ApiIdempotency.idempotency_key == idempotency_key,
        )
    ).first()
    if idem is None:
        return None
    if idem.request_hash != request_hash:
        raise ProblemError(
            status=409,
            code="idempotency_conflict",
            detail="동일한 Idempotency-Key로 다른 요청이 이미 제출되었습니다.",
        )
    if idem.status == "completed" and idem.response_body is not None:
        return JSONResponse(
            content=idem.response_body,
            status_code=idem.response_status or 202,
        )
    if idem.status == "processing":
        return JSONResponse(
            content=idem.response_body or {"status": "queued"},
            status_code=202,
        )
    if idem.status == "failed" and idem.response_body is not None:
        return JSONResponse(
            content=idem.response_body,
            status_code=idem.response_status or 400,
        )
    return None


def save_idempotency(
    db: Session,
    *,
    workspace_id: int,
    idempotency_key: str | None,
    method: str,
    path: str,
    request_hash: str,
    response_status: int,
    response_body: dict[str, Any],
    job_id: int | None = None,
) -> None:
    if not idempotency_key:
        return
    db.add(
        ApiIdempotency(
            workspace_id=workspace_id,
            idempotency_key=idempotency_key,
            method=method[:8],
            path=path[:255],
            request_hash=request_hash,
            status="completed",
            response_status=response_status,
            response_body=response_body,
            job_id=job_id,
        )
    )
