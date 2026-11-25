"""작업 조회 API.

GET /api/v1/jobs/{job_id}
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paper_company.db import get_db
from paper_company.errors import ProblemError
from paper_company.models import Analysis, Job, JobCommand

router = APIRouter(prefix="/api/v1", tags=["jobs"])

ALLOWED_ACTIONS: dict[str, list[str]] = {
    "queued": ["cancel"],
    "running": ["cancel"],
    "waiting_user": ["respond", "cancel"],
    "failed": ["retry"],
    "completed": [],
}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        job_uuid = uuid.UUID(job_id)
    except (ValueError, TypeError):
        raise ProblemError(status=404, code="job_not_found", detail="작업을 찾을 수 없습니다.")

    job = db.scalars(select(Job).where(Job.public_id == job_uuid)).first()
    if job is None:
        raise ProblemError(status=404, code="job_not_found", detail="작업을 찾을 수 없습니다.")

    allowed = ALLOWED_ACTIONS.get(job.status, [])

    # P0-2: analysis_id는 내부 PK가 아니라 공개 UUID여야 한다.
    analysis_uuid_str = None
    if job.analysis_id:
        an_public_id = db.scalars(
            select(Analysis.public_id).where(Analysis.id == job.analysis_id)
        ).first()
        if an_public_id:
            analysis_uuid_str = str(an_public_id)

    return {
        "job_id": str(job.public_id),
        "analysis_id": analysis_uuid_str,
        "kind": job.kind,
        "status": job.status,
        "allowed_actions": allowed,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "last_error": job.last_error,
        "last_error_message": job.last_error_message,
        "result": job.result,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def _get_job_or_404(db: Session, job_id: str) -> Job:
    try:
        job_uuid = uuid.UUID(job_id)
    except (ValueError, TypeError):
        raise ProblemError(status=404, code="job_not_found", detail="작업을 찾을 수 없습니다.")
    job = db.scalars(select(Job).where(Job.public_id == job_uuid)).first()
    if job is None:
        raise ProblemError(status=404, code="job_not_found", detail="작업을 찾을 수 없습니다.")
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, db: Session = Depends(get_db)) -> JSONResponse:
    job = _get_job_or_404(db, job_id)
    allowed = ALLOWED_ACTIONS.get(job.status, [])
    if "cancel" not in allowed:
        raise ProblemError(
            status=409,
            code="invalid_job_state",
            detail=f"현재 상태({job.status})에서는 중단(cancel)할 수 없습니다.",
        )

    now = db.execute(select(func.now())).scalar_one()
    if job.status in ("queued", "waiting_user"):
        job.status = "failed"
        job.last_error = "cancelled"
        job.last_error_message = "사용자에 의해 중단되었습니다."
        job.finished_at = now
        job.lease_token = None
        job.lease_expires_at = None
        if job.analysis_id:
            an = db.get(Analysis, job.analysis_id)
            if an is not None:
                an.status = "cancelled"
        db.add(
            JobCommand(
                job_id=job.id,
                command="cancel",
                status="applied",
                applied_at=now,
            )
        )
        db.commit()
        return JSONResponse(
            content={
                "job_id": str(job.public_id),
                "status": job.status,
                "allowed_actions": ALLOWED_ACTIONS.get(job.status, []),
                "cancel_applied": True,
            },
            status_code=status.HTTP_200_OK,
        )

    # running 상태: 워커가 다음 단계 진입 시 협력적으로 중단하도록 pending 명령 기록
    db.add(JobCommand(job_id=job.id, command="cancel", status="pending"))
    db.commit()
    return JSONResponse(
        content={
            "job_id": str(job.public_id),
            "status": job.status,
            "allowed_actions": allowed,
            "cancel_requested": True,
        },
        status_code=status.HTTP_202_ACCEPTED,
    )


@router.post("/jobs/{job_id}/retry", status_code=status.HTTP_202_ACCEPTED)
def retry_job(job_id: str, db: Session = Depends(get_db)) -> JSONResponse:
    job = _get_job_or_404(db, job_id)
    allowed = ALLOWED_ACTIONS.get(job.status, [])
    if "retry" not in allowed:
        raise ProblemError(
            status=409,
            code="invalid_job_state",
            detail=f"현재 상태({job.status})에서는 재시도(retry)할 수 없습니다.",
        )

    now = db.execute(select(func.now())).scalar_one()
    job.status = "queued"
    job.attempts = 0
    job.run_after = now
    job.last_error = None
    job.last_error_message = None
    job.finished_at = None
    job.lease_token = None
    job.lease_expires_at = None
    if job.analysis_id:
        an = db.get(Analysis, job.analysis_id)
        if an is not None:
            an.status = "queued"
    db.add(JobCommand(job_id=job.id, command="retry", status="applied", applied_at=now))
    db.commit()

    return JSONResponse(
        content={
            "job_id": str(job.public_id),
            "status": "queued",
            "status_url": f"/api/v1/jobs/{job.public_id}",
            "allowed_actions": ALLOWED_ACTIONS["queued"],
        },
        status_code=status.HTTP_202_ACCEPTED,
    )
