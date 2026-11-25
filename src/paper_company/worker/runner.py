"""작업 워커.

실행: python -m paper_company.worker
"""

from __future__ import annotations

import os
import signal
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from paper_company.db import get_sessionmaker
from paper_company.logging_config import configure_logging, get_logger
from paper_company.settings import get_settings
from paper_company.worker import queue
from paper_company.worker.handlers import HANDLERS, Outcome

log = get_logger("worker")


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def process_one(owner: str | None = None, heartbeat_seconds: float | None = None) -> bool:
    """작업 하나를 선점·처리한다. 처리한 작업이 있으면 True."""
    s = get_settings()
    owner = owner or worker_id()
    hb = heartbeat_seconds or s.job_heartbeat_seconds
    Session = get_sessionmaker()

    with Session() as session:
        job = queue.claim(session, owner)
    if job is None:
        return False

    handler = HANDLERS.get(job.kind)
    outcome: Outcome | None = None
    lease_ok = True
    with ThreadPoolExecutor(max_workers=1) as pool:
        def run() -> Outcome:
            with Session() as work_session:
                if handler is None:
                    return Outcome(False, error="unknown_kind", message="알 수 없는 작업 유형입니다.")
                return handler(work_session, job)

        future = pool.submit(run)
        while True:
            try:
                outcome = future.result(timeout=hb)
                break
            except FutureTimeout:
                with Session() as hb_session:
                    if not queue.heartbeat(hb_session, job.id, job.lease_token):
                        lease_ok = False
                        log.warning("lease_lost", extra={"fields": {"job_id": str(job.public_id)}})
            except Exception as exc:  # 처리기 예외 → 재시도 가능 실패
                log.error("handler_error", exc_info=exc, extra={"fields": {"job_id": str(job.public_id)}})
                outcome = Outcome(False, error="handler_error", message="작업 처리 중 오류가 발생했습니다.",
                                  retryable=True)
                break

    try:
        with Session() as session:
            if outcome.waiting_user:
                queue.wait_user(session, job.id, job.lease_token, outcome.result, outcome.apply)
                log.info("job_waiting_user", extra={"fields": {"job_id": str(job.public_id)}})
            elif outcome.ok:
                queue.complete(session, job.id, job.lease_token, outcome.result, outcome.apply)
                log.info("job_completed", extra={"fields": {"job_id": str(job.public_id)}})
            else:
                queue.fail(session, job.id, job.lease_token, outcome.error or "error",
                           outcome.message, outcome.retryable, outcome.apply)
    except queue.LeaseLost:
        log.warning("late_write_blocked", extra={"fields": {"job_id": str(job.public_id),
                                                             "lease_ok_during_run": lease_ok}})
    finally:
        if outcome and outcome.cleanup:
            outcome.cleanup()
    return True


def run_forever() -> None:
    s = get_settings()
    configure_logging(s.log_level, s.log_dir)
    owner = worker_id()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    log.info("worker_started", extra={"fields": {"owner": owner}})
    Session = get_sessionmaker()
    next_reclaim = 0.0
    while not stop.is_set():
        if time.monotonic() >= next_reclaim:
            with Session() as session:
                queue.reclaim_expired(session)
            next_reclaim = time.monotonic() + s.job_reclaim_interval_seconds
        try:
            busy = process_one(owner)
        except Exception as exc:
            log.error("worker_loop_error", exc_info=exc)
            busy = False
        if not busy:
            stop.wait(s.worker_poll_seconds)
    log.info("worker_stopped", extra={"fields": {"owner": owner}})

