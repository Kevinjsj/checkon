"""작업 처리기 (텍스트 추출 extract_text 및 AI 분석 analyze)."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from checkon.ai.qwen_adapter import ModelBudgetExceeded, ModelCallError
from checkon.ai.workflow import JobCancelledError, run_analysis_pipeline
from checkon.ingest.extract import extract_text
from checkon.models import Analysis, AnalysisInput, Artifact, JobCommand
from checkon.settings import get_settings
from checkon.worker.queue import ClaimedJob


@dataclass
class Outcome:
    ok: bool
    result: dict[str, Any] = field(default_factory=dict)
    apply: Callable[[Session], None] | None = None
    error: str | None = None
    message: str | None = None
    retryable: bool = False
    cleanup: Callable[[], None] | None = None
    waiting_user: bool = False


def handle_extract_text(session: Session, job: ClaimedJob) -> Outcome:
    s = get_settings()
    artifact = session.get(Artifact, job.payload["artifact_id"])
    analysis_id = job.payload.get("analysis_id")
    session.rollback()  # 읽기 트랜잭션 종료 (추출 중 잠금 보유 금지)
    if artifact is None:
        return Outcome(False, error="artifact_missing", message="업로드 파일 정보를 찾을 수 없습니다.")

    if artifact.extraction_status in ("completed", "partial"):
        result = {"artifact_id": str(artifact.public_id), "extraction_status": artifact.extraction_status,
                  "reused": True, "extracted_chars": artifact.extracted_chars}

        def apply_reuse(sess: Session) -> None:
            if analysis_id:
                sess.get(Analysis, analysis_id).status = "extracted"
        return Outcome(True, result, apply_reuse)

    stored = Path(artifact.storage_path)
    data = stored.read_bytes()
    ext = stored.suffix.lower()
    res = extract_text(data, ext, s.max_pdf_pages, s.min_extracted_chars)

    final_path = stored.parent / "extracted.txt"
    tmp_path = stored.parent / f"extracted.{job.lease_token.hex}.tmp"
    if res.status != "failed":
        tmp_path.write_text(res.text, encoding="utf-8")

    def apply(sess: Session) -> None:
        a = sess.get(Artifact, artifact.id, with_for_update=True)
        a.extraction_status = res.status
        a.extraction_error = res.error
        a.extraction_message = res.message
        a.page_count = res.page_count if res.page_count is not None else a.page_count
        a.extracted_chars = len(res.text) if res.status != "failed" else 0
        if res.status != "failed":
            os.replace(tmp_path, final_path)
            a.extracted_text_path = str(final_path)
        if analysis_id:
            an = sess.get(Analysis, analysis_id)
            an.status = "failed" if res.status == "failed" else "extracted"

    def cleanup() -> None:
        tmp_path.unlink(missing_ok=True)

    result = {"artifact_id": str(artifact.public_id), "extraction_status": res.status,
              "extracted_chars": len(res.text), "page_count": res.page_count}
    if res.status == "failed":
        # 이미지 전용·암호·손상 PDF는 재시도해도 같으므로 재시도하지 않는다.
        return Outcome(False, result, apply, res.error, res.message, retryable=False, cleanup=cleanup)
    if res.error:
        result["warning"] = res.error
    return Outcome(True, result, apply, cleanup=cleanup)


def _load_terms_text_for_analysis(session: Session, analysis_id: int, payload: dict[str, Any]) -> str:
    if payload.get("terms_text"):
        return str(payload["terms_text"])
    inp = session.scalars(
        select(AnalysisInput).where(AnalysisInput.analysis_id == analysis_id)
    ).first()
    if inp is not None:
        artifact = session.get(Artifact, inp.artifact_id)
        if artifact and artifact.extracted_text_path:
            p = Path(artifact.extracted_text_path)
            if p.is_file():
                return p.read_text(encoding="utf-8")
    return ""


def handle_analyze(session: Session, job: ClaimedJob) -> Outcome:
    analysis_id = job.payload.get("analysis_id")
    if not analysis_id:
        return Outcome(False, error="analysis_id_missing", message="analysis_id가 없습니다.", retryable=False)

    analysis = session.get(Analysis, analysis_id)
    if analysis is None:
        return Outcome(False, error="analysis_missing", message="분석 요청을 찾을 수 없습니다.", retryable=False)

    pending_cancel = session.scalars(
        select(JobCommand).where(
            JobCommand.job_id == job.id,
            JobCommand.command == "cancel",
            JobCommand.status == "pending",
        )
    ).first()
    if pending_cancel is not None:
        pending_cancel.status = "applied"
        analysis.status = "cancelled"
        session.commit()
        return Outcome(False, error="cancelled", message="사용자에 의해 분석이 중단되었습니다.", retryable=False)

    terms_text = _load_terms_text_for_analysis(session, analysis.id, job.payload)
    if not terms_text.strip():
        return Outcome(False, error="empty_terms_text", message="분석할 약관 텍스트가 없습니다.", retryable=False)

    input_meta = dict(analysis.input_data or {})
    purpose_text = str(job.payload.get("purpose_text") or input_meta.get("purpose_text") or "")
    user_concerns = str(job.payload.get("user_concerns") or input_meta.get("user_concerns") or "")
    confirmed = job.payload.get("confirmed_understanding") or input_meta.get("confirmed_understanding")
    provider = str(job.payload.get("provider") or input_meta.get("provider") or "qwen")
    if provider == "gemini" and input_meta.get("input_kind") != "paste":
        return Outcome(False, error="document_local_only",
                       message="업로드 파일은 로컬 Qwen만 사용할 수 있습니다.", retryable=False)

    try:
        run, final_state = run_analysis_pipeline(
            session,
            analysis=analysis,
            terms_text=terms_text,
            purpose_text=purpose_text,
            user_concerns=user_concerns,
            confirmed_understanding=confirmed,
            job_id=job.id,
            provider=provider,
        )
        session.commit()
    except JobCancelledError:
        session.commit()
        return Outcome(False, error="cancelled", message="사용자에 의해 분석이 중단되었습니다.", retryable=False)
    except ModelBudgetExceeded as exc:
        session.rollback()
        return Outcome(False, error="model_budget_exceeded", message=str(exc), retryable=False)
    except ModelCallError as exc:
        session.rollback()
        return Outcome(False, error=exc.code, message=exc.message, retryable=exc.retryable)

    if final_state.get("status") == "waiting_user":
        return Outcome(
            ok=True,
            waiting_user=True,
            result={
                "analysis_id": str(analysis.public_id),
                "analysis_run_id": str(run.public_id),
                "status": "waiting_user",
                "confirmation_questions": final_state.get("confirmation_questions") or [],
            },
        )

    return Outcome(
        ok=True,
        result={
            "analysis_id": str(analysis.public_id),
            "analysis_run_id": str(run.public_id),
            "status": "completed",
            "findings_count": len(final_state.get("final_findings_summary") or []),
            "findings_summary": final_state.get("final_findings_summary") or [],
        },
    )


HANDLERS: dict[str, Callable[[Session, ClaimedJob], Outcome]] = {
    "extract_text": handle_extract_text,
    "analyze": handle_analyze,
}


def load_artifact_by_public_id(session: Session, public_id) -> Artifact | None:
    return session.scalars(select(Artifact).where(Artifact.public_id == public_id)).first()

