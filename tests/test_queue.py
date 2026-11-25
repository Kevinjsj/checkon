"""5. 작업 선점(FOR UPDATE SKIP LOCKED)·임대 만료 회수·하트비트 테스트."""

import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from paper_company.models import Job, Workspace
from paper_company.worker import queue


def test_job_claim_and_complete(db_session: Session):
    ws = db_session.query(Workspace).filter_by(slug="local").first()
    job = Job(
        workspace_id=ws.id,
        kind="extract_text",
        status="queued",
        payload={"sample": "data"},
    )
    db_session.add(job)
    db_session.commit()

    # 1. 작업 선점
    claimed = queue.claim(db_session, owner="worker-1")
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.attempts == 1
    assert claimed.lease_token is not None

    # 중복 선점 방지 (다른 워커가 시도 시 None)
    second_claim = queue.claim(db_session, owner="worker-2")
    assert second_claim is None

    # 2. 하트비트 갱신
    hb_ok = queue.heartbeat(db_session, claimed.id, claimed.lease_token)
    assert hb_ok is True

    # 3. 정상 완료
    queue.complete(db_session, claimed.id, claimed.lease_token, result={"extracted": True})

    db_session.refresh(job)
    assert job.status == "completed"
    assert job.lease_token is None


def test_job_lease_expired_reclaim(db_session: Session):
    ws = db_session.query(Workspace).filter_by(slug="local").first()
    # 이미 임대가 만료된 작업
    expired_time = datetime.now(timezone.utc) - timedelta(minutes=10)
    job = Job(
        workspace_id=ws.id,
        kind="extract_text",
        status="running",
        attempts=1,
        max_attempts=3,
        lease_token=uuid.uuid4(),
        lease_owner="dead-worker",
        lease_expires_at=expired_time,
    )
    db_session.add(job)
    db_session.commit()

    # 회수 실행
    counts = queue.reclaim_expired(db_session)
    assert counts["requeued"] == 1

    db_session.refresh(job)
    assert job.status == "queued"
    assert job.last_error == "lease_expired"

