"""작업 워커.

실행: python -m checkon.worker
"""

from __future__ import annotations

import os
import signal
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from sqlalchemy import text

from checkon.db import get_sessionmaker
from checkon.ingest.easylaw import import_export
from checkon.ingest.easylaw_fetch import run as fetch_easylaw
from checkon.logging_config import configure_logging, get_logger
from checkon.settings import get_settings
from checkon.worker import queue
from checkon.worker.handlers import HANDLERS, Outcome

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


def refresh_easylaw(settings) -> None:
    try:
        if settings.easylaw_auto_fetch:
            _, report = fetch_easylaw(apply=True)
            log.info("easylaw_refresh_result", extra={"fields": {
                "coverage": report["coverage"], "failure_count": len(report["failures"]),
                "changed_documents": report.get("changed_documents", 0),
            }})
        elif settings.easylaw_export_path:
            _, changed = import_export(settings.easylaw_export_path)
            log.info("easylaw_refresh_completed", extra={"fields": {"changed_documents": changed}})
    except Exception as exc:
        log.warning("easylaw_refresh_failed", extra={"fields": {"error_type": type(exc).__name__}})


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
    next_session_purge = 0.0
    next_easylaw_refresh = 0.0
    refresh = None
    while not stop.is_set():
        if time.monotonic() >= next_reclaim:
            with Session() as session:
                queue.reclaim_expired(session)
            next_reclaim = time.monotonic() + s.job_reclaim_interval_seconds
        try:
            if time.monotonic() >= next_session_purge:
                next_session_purge = time.monotonic() + 86400
                with Session.begin() as session:
                    available = session.scalar(text("SELECT to_regprocedure('purge_expired_sessions()') IS NOT NULL"))
                    removed = None
                    if available:
                        removed = session.scalar(text("SELECT purge_expired_sessions()"))
                if removed is not None:
                    log.info("session_retention_purge", extra={"fields": {"deleted_sessions": removed}})
            if (s.easylaw_export_path or s.easylaw_auto_fetch) and time.monotonic() >= next_easylaw_refresh:
                if refresh is None or not refresh.is_alive():
                    next_easylaw_refresh = time.monotonic() + 86400 * 7
                    refresh = threading.Thread(target=refresh_easylaw, args=(s,), daemon=True)
                    refresh.start()
            busy = process_one(owner)
        except Exception as exc:
            log.error("worker_loop_error", exc_info=exc)
            busy = False
        if not busy:
            stop.wait(s.worker_poll_seconds)
    log.info("worker_stopped", extra={"fields": {"owner": owner}})

