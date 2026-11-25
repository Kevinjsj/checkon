"""작업 큐: 선점(FOR UPDATE SKIP LOCKED)·하트비트·임대 회수.

- 임대 5분, 하트비트 60초, 최대 시도 3회, 재시도 간격 30초/2분/10분
- 모든 상태 쓰기는 lease_token 일치 조건으로만 수행해 늦은 워커 쓰기를 차단
- 시간 기준은 DB의 now()(UTC)
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from paper_company.logging_config import get_logger
from paper_company.models import Job
from paper_company.settings import get_settings

log = get_logger("queue")


class LeaseLost(Exception):
    """임대를 잃은 워커의 쓰기 시도."""


@dataclass(frozen=True)
class ClaimedJob:
    id: int
    public_id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempts: int
    lease_token: uuid.UUID


def _now(session: Session):
    return session.execute(select(func.now())).scalar_one()


def retry_delay(attempts: int) -> timedelta:
    delays = get_settings().job_retry_delays_seconds
    idx = min(max(attempts, 1), len(delays)) - 1
    return timedelta(seconds=delays[idx])


def claim(session: Session, owner: str) -> ClaimedJob | None:
    s = get_settings()
    now = _now(session)
    job = session.scalars(
        select(Job)
        .where(Job.status == "queued", Job.run_after <= now)
        .order_by(Job.priority, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if job is None:
        session.rollback()
        return None
    token = uuid.uuid4()
    job.status = "running"
    job.attempts += 1
    job.lease_token = token
    job.lease_owner = owner[:100]
    job.heartbeat_at = now
    job.lease_expires_at = now + timedelta(seconds=s.job_lease_seconds)
    claimed = ClaimedJob(job.id, job.public_id, job.kind, dict(job.payload or {}), job.attempts, token)
    session.commit()
    log.info("job_claimed", extra={"fields": {"job_id": str(claimed.public_id), "kind": claimed.kind,
                                              "attempt": claimed.attempts}})
    return claimed


def heartbeat(session: Session, job_id: int, token: uuid.UUID) -> bool:
    s = get_settings()
    res = session.execute(
        update(Job)
        .where(Job.id == job_id, Job.lease_token == token, Job.status == "running")
        .values(heartbeat_at=func.now(),
                lease_expires_at=func.now() + timedelta(seconds=s.job_lease_seconds),
                version=Job.version + 1)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    return res.rowcount == 1


def _lock_owned(session: Session, job_id: int, token: uuid.UUID) -> Job:
    job = session.scalars(
        select(Job)
        .where(Job.id == job_id, Job.lease_token == token, Job.status == "running")
        .with_for_update()
    ).first()
    if job is None:
        session.rollback()
        raise LeaseLost(f"job {job_id}")
    return job


def complete(session: Session, job_id: int, token: uuid.UUID,
             result: dict[str, Any] | None = None,
             apply: Callable[[Session], None] | None = None) -> None:
    """임대 확인 → 도메인 쓰기(apply) → 완료를 한 트랜잭션으로 처리한다."""
    job = _lock_owned(session, job_id, token)
    if apply is not None:
        apply(session)
    job.status = "completed"
    job.result = result
    job.finished_at = _now(session)
    job.lease_token = None
    job.lease_expires_at = None
    session.commit()


def wait_user(session: Session, job_id: int, token: uuid.UUID,
              result: dict[str, Any] | None = None,
              apply: Callable[[Session], None] | None = None) -> None:
    """임대 확인 → 도메인 쓰기(apply) → 사용자 확인 대기(waiting_user) 상태로 전이한다."""
    job = _lock_owned(session, job_id, token)
    if apply is not None:
        apply(session)
    job.status = "waiting_user"
    job.result = result
    job.lease_token = None
    job.lease_expires_at = None
    job.lease_owner = None
    session.commit()


def _fail_locked(session: Session, job: Job, code: str, message: str | None, retryable: bool) -> str:
    now = _now(session)
    job.last_error = code[:64]
    job.last_error_message = message
    job.lease_token = None
    job.lease_expires_at = None
    job.lease_owner = None
    if retryable and job.attempts < job.max_attempts:
        job.status = "queued"
        job.run_after = now + retry_delay(job.attempts)
    else:
        job.status = "failed"
        job.finished_at = now
    return job.status


def fail(session: Session, job_id: int, token: uuid.UUID, code: str,
         message: str | None = None, retryable: bool = True,
         apply: Callable[[Session], None] | None = None) -> str:
    job = _lock_owned(session, job_id, token)
    if apply is not None:
        apply(session)
    status = _fail_locked(session, job, code, message, retryable)
    session.commit()
    log.info("job_failed", extra={"fields": {"job_id": str(job.public_id), "code": code,
                                             "next_status": status}})
    return status


def reclaim_expired(session: Session, limit: int = 100) -> dict[str, int]:
    """임대가 만료된 running 작업을 재대기 또는 실패로 회수한다."""
    now = _now(session)
    jobs = session.scalars(
        select(Job)
        .where(Job.status == "running", Job.lease_expires_at < now)
        .order_by(Job.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    counts = {"requeued": 0, "failed": 0}
    for job in jobs:
        status = _fail_locked(session, job, "lease_expired", "작업 임대가 만료되었습니다.", True)
        counts["requeued" if status == "queued" else "failed"] += 1
    session.commit()
    if jobs:
        log.info("jobs_reclaimed", extra={"fields": counts})
    return counts

