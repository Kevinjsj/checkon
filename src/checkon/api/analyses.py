"""분석 관리·확인·상태 조회 API (v2.0 12장).

- POST /api/v1/analyses
- GET  /api/v1/analyses
- GET  /api/v1/analyses/{analysis_id}
- PATCH /api/v1/analyses/{analysis_id}
- POST /api/v1/analyses/{analysis_id}/confirm
- GET  /api/v1/analyses/{analysis_id}/status
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from checkon.api.idempotency import check_idempotency, compute_request_hash, save_idempotency
from checkon.api.jobs import ALLOWED_ACTIONS
from checkon.api.uploads import get_or_create_workspace
from checkon.db import get_db
from checkon.errors import ProblemError
from checkon.logging_config import get_logger
from checkon.models import (
    Analysis,
    AnalysisCase,
    AnalysisFinalization,
    AnalysisInput,
    AnalysisMessage,
    AnalysisRun,
    ApiIdempotency,
    Artifact,
    CaseReuse,
    Citation,
    Evidence,
    Finding,
    Issue,
    Job,
    JobCommand,
    ModelCall,
    RunEvent,
    Workspace,
)
from checkon.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["analyses"])
log = get_logger("api.analyses")


class CreateAnalysisRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    terms_text: str | None = None
    artifact_id: uuid.UUID | None = None
    purpose_text: str = ""
    user_concerns: str = ""
    provider: Literal["qwen", "gemini"] = "qwen"


class PatchAnalysisRequest(BaseModel):
    lock_version: int = Field(ge=1)
    title: str | None = Field(default=None, max_length=255)
    terms_text: str | None = None
    purpose_text: str | None = None
    user_concerns: str | None = None
    provider: Literal["qwen", "gemini"] | None = None


class ConfirmAnalysisRequest(BaseModel):
    lock_version: int | None = Field(default=None, ge=1)
    confirmed_understanding: dict[str, Any] | None = None
    purpose_text: str | None = None
    user_concerns: str | None = None
    provider: Literal["qwen", "gemini"] | None = None


def _validate_provider_selection(provider: Literal["qwen", "gemini"], *, pasted: bool) -> None:
    if provider == "gemini":
        if not pasted:
            raise ProblemError(status=422, code="document_local_only",
                               detail="업로드 파일은 로컬 Qwen만 사용할 수 있습니다.")
        if get_settings().provider_config_errors("gemini"):
            raise ProblemError(status=400, code="gemini_not_configured",
                               detail="Gemini 사용을 위한 API 키 또는 모델이 설정되지 않았습니다.")


def _get_analysis_or_404(db: Session, workspace_id: int, analysis_id: str) -> Analysis:
    try:
        an_uuid = uuid.UUID(analysis_id)
    except (ValueError, TypeError):
        raise ProblemError(status=404, code="analysis_not_found", detail="분석 요청을 찾을 수 없습니다.")
    an = db.scalars(
        select(Analysis).where(Analysis.workspace_id == workspace_id, Analysis.public_id == an_uuid)
    ).first()
    if an is None:
        raise ProblemError(status=404, code="analysis_not_found", detail="분석 요청을 찾을 수 없습니다.")
    return an


def _store_pasted_terms_artifact(db: Session, ws: Workspace, text: str) -> Artifact:
    s = get_settings()
    raw_bytes = text.encode("utf-8")
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    existing = db.scalars(
        select(Artifact).where(Artifact.workspace_id == ws.id, Artifact.sha256 == sha256)
    ).first()
    if existing is not None:
        return existing

    art_uuid = uuid.uuid4()
    storage_dir = Path(s.uploads_dir) / ws.slug / str(art_uuid)
    storage_dir.mkdir(parents=True, exist_ok=True)
    source_path = storage_dir / "source.txt"
    extracted_path = storage_dir / "extracted.txt"
    source_path.write_bytes(raw_bytes)
    extracted_path.write_text(text, encoding="utf-8")

    art = Artifact(
        public_id=art_uuid,
        workspace_id=ws.id,
        sha256=sha256,
        original_filename="pasted_terms.txt",
        media_type="text/plain",
        size_bytes=len(raw_bytes),
        storage_path=str(source_path),
        extraction_status="completed",
        extracted_chars=len(text),
        extracted_text_path=str(extracted_path),
    )
    db.add(art)
    db.flush()
    return art


def _latest_run(db: Session, analysis_id: int) -> AnalysisRun | None:
    return db.scalars(
        select(AnalysisRun)
        .where(AnalysisRun.analysis_id == analysis_id)
        .order_by(AnalysisRun.run_no.desc(), AnalysisRun.id.desc())
        .limit(1)
    ).first()


def _latest_job(db: Session, analysis_id: int) -> Job | None:
    return db.scalars(
        select(Job)
        .where(Job.analysis_id == analysis_id)
        .order_by(Job.id.desc())
        .limit(1)
    ).first()


@router.post("/analyses", status_code=status.HTTP_202_ACCEPTED)
def create_analysis(
    body: CreateAnalysisRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)

    has_pasted = bool(body.terms_text and body.terms_text.strip())
    _validate_provider_selection(body.provider, pasted=has_pasted and body.artifact_id is None)
    if not has_pasted and body.artifact_id is None:
        raise ProblemError(
            status=422,
            code="missing_terms_input",
            detail="약관 텍스트(terms_text) 또는 업로드 파일 ID(artifact_id)가 필요합니다.",
        )

    req_hash = compute_request_hash(body.model_dump(mode="json"))
    replay = check_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
    )
    if replay is not None:
        return replay

    if body.artifact_id is not None:
        artifact = db.scalars(
            select(Artifact).where(
                Artifact.workspace_id == ws.id,
                Artifact.public_id == body.artifact_id,
            )
        ).first()
        if artifact is None:
            raise ProblemError(status=404, code="artifact_not_found", detail="업로드된 파일을 찾을 수 없습니다.")
    else:
        artifact = _store_pasted_terms_artifact(db, ws, body.terms_text.strip())

    input_meta = {
        "purpose_text": body.purpose_text.strip(),
        "user_concerns": body.user_concerns.strip(),
        "provider": body.provider,
        "input_kind": "paste" if body.artifact_id is None else "upload",
    }
    analysis = Analysis(
        workspace_id=ws.id,
        title=body.title or artifact.original_filename,
        status="queued",
        input_data=input_meta,
    )
    db.add(analysis)
    db.flush()

    db.add(
        AnalysisInput(
            workspace_id=ws.id,
            analysis_id=analysis.id,
            artifact_id=artifact.id,
            role="terms",
        )
    )

    job = Job(
        workspace_id=ws.id,
        analysis_id=analysis.id,
        kind="analyze",
        status="queued",
        payload={
            "analysis_id": analysis.id,
            "purpose_text": input_meta["purpose_text"],
            "user_concerns": input_meta["user_concerns"],
            "provider": body.provider,
        },
    )
    db.add(job)
    db.flush()

    resp_body = {
        "analysis_id": str(analysis.public_id),
        "job_id": str(job.public_id),
        "status": "queued",
        "status_url": f"/api/v1/jobs/{job.public_id}",
    }
    save_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        method="POST",
        path="/api/v1/analyses",
        request_hash=req_hash,
        response_status=202,
        response_body=resp_body,
        job_id=job.id,
    )
    db.commit()
    return JSONResponse(content=resp_body, status_code=status.HTTP_202_ACCEPTED)


@router.get("/analyses")
def list_analyses(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)

    total = db.scalars(
        select(func.count(Analysis.id)).where(
            Analysis.workspace_id == ws.id,
            Analysis.input_data["input_kind"].astext.is_distinct_from("assistant_turn"),
        )
    ).one()
    rows = db.scalars(
        select(Analysis)
        .where(Analysis.workspace_id == ws.id,
               Analysis.input_data["input_kind"].astext.is_distinct_from("assistant_turn"))
        .order_by(Analysis.created_at.desc(), Analysis.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()

    items = [
        {
            "analysis_id": str(an.public_id),
            "title": an.title,
            "status": an.status,
            "lock_version": an.lock_version,
            "provider": (an.input_data or {}).get("provider", "qwen"),
            "created_at": an.created_at.isoformat() if an.created_at else None,
            "updated_at": an.updated_at.isoformat() if an.updated_at else None,
        }
        for an in rows
    ]
    return {"total": int(total), "limit": limit, "offset": offset, "items": items}


@router.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    run = _latest_run(db, an.id)
    job = _latest_job(db, an.id)
    inp = db.scalars(select(AnalysisInput).where(AnalysisInput.analysis_id == an.id)).first()
    meta = an.input_data or {}

    return {
        "analysis_id": str(an.public_id),
        "title": an.title,
        "status": an.status,
        "lock_version": an.lock_version,
        "provider": meta.get("provider", "qwen"),
        "purpose_text": meta.get("purpose_text", ""),
        "user_concerns": meta.get("user_concerns", ""),
        "confirmed_understanding": meta.get("confirmed_understanding"),
        "has_terms_input": inp is not None,
        "latest_run": (
            {
                "run_id": str(run.public_id),
                "run_no": run.run_no,
                "status": run.status,
                "current_step": run.current_step,
                "model_name": run.model_name,
                "understanding": (run.state_json or {}).get("understanding"),
                "confirmation_questions": (run.state_json or {}).get("confirmation_questions", []),
            }
            if run
            else None
        ),
        "latest_job": (
            {
                "job_id": str(job.public_id),
                "kind": job.kind,
                "status": job.status,
                "allowed_actions": ALLOWED_ACTIONS.get(job.status, []),
            }
            if job
            else None
        ),
        "created_at": an.created_at.isoformat() if an.created_at else None,
        "updated_at": an.updated_at.isoformat() if an.updated_at else None,
    }


@router.patch("/analyses/{analysis_id}")
def patch_analysis(
    analysis_id: str,
    body: PatchAnalysisRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    req_hash = compute_request_hash(
        {"analysis_id": str(an.public_id), **body.model_dump(mode="json")}
    )
    replay = check_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
    )
    if replay is not None:
        return replay

    if an.version != body.lock_version:
        raise ProblemError(
            status=409,
            code="version_conflict",
            detail="다른 변경이 먼저 반영되었습니다. 최신 lock_version을 다시 조회하세요.",
        )

    meta = dict(an.input_data or {})
    if body.terms_text and body.terms_text.strip():
        meta["input_kind"] = "paste"
    _validate_provider_selection(body.provider or meta.get("provider", "qwen"),
                                 pasted=meta.get("input_kind") == "paste")

    if body.title is not None:
        an.title = body.title

    if body.purpose_text is not None:
        meta["purpose_text"] = body.purpose_text.strip()
    if body.user_concerns is not None:
        meta["user_concerns"] = body.user_concerns.strip()
    if body.provider is not None:
        meta["provider"] = body.provider
    # JSONB 참조 교체를 통해 SQLAlchemy 변경 감지 및 lock_version 자동 증가 보장
    an.input_data = meta

    if body.terms_text is not None and body.terms_text.strip():
        art = _store_pasted_terms_artifact(db, ws, body.terms_text.strip())
        existing_inp = db.scalars(
            select(AnalysisInput).where(AnalysisInput.analysis_id == an.id)
        ).first()
        if existing_inp is not None:
            existing_inp.artifact_id = art.id
        else:
            db.add(
                AnalysisInput(
                    workspace_id=ws.id,
                    analysis_id=an.id,
                    artifact_id=art.id,
                    role="terms",
                )
            )

    db.flush()
    db.refresh(an)
    resp_body = {
        "analysis_id": str(an.public_id),
        "title": an.title,
        "status": an.status,
        "lock_version": an.lock_version,
        "provider": (an.input_data or {}).get("provider", "qwen"),
        "purpose_text": (an.input_data or {}).get("purpose_text", ""),
        "user_concerns": (an.input_data or {}).get("user_concerns", ""),
    }
    save_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        method="PATCH",
        path=f"/api/v1/analyses/{an.public_id}",
        request_hash=req_hash,
        response_status=200,
        response_body=resp_body,
    )
    db.commit()
    return JSONResponse(content=resp_body, status_code=status.HTTP_200_OK)


@router.post("/analyses/{analysis_id}/confirm", status_code=status.HTTP_202_ACCEPTED)
def confirm_analysis(
    analysis_id: str,
    body: ConfirmAnalysisRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    req_hash = compute_request_hash(
        {"analysis_id": str(an.public_id), **body.model_dump(mode="json")}
    )
    replay = check_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
    )
    if replay is not None:
        return replay

    if body.lock_version is not None and an.version != body.lock_version:
        raise ProblemError(
            status=409,
            code="version_conflict",
            detail="다른 변경이 먼저 반영되었습니다. 최신 lock_version을 확인하세요.",
        )

    latest = _latest_job(db, an.id)
    if latest is not None and latest.status == "running":
        raise ProblemError(
            status=409,
            code="analysis_running",
            detail="이미 실행 중인 작업이 완료 또는 중단된 후 재개할 수 있습니다.",
        )

    meta = dict(an.input_data or {})
    if body.purpose_text is not None:
        meta["purpose_text"] = body.purpose_text.strip()
    if body.user_concerns is not None:
        meta["user_concerns"] = body.user_concerns.strip()
    if body.provider is not None:
        meta["provider"] = body.provider

    effective_provider = meta.get("provider", "qwen")
    _validate_provider_selection(effective_provider, pasted=meta.get("input_kind") == "paste")

    # confirmed_understanding 기본값 구성 (명시 제공 시 우선)
    confirmed = body.confirmed_understanding or {
        "terms_type": "확인된 약관",
        "purpose": meta.get("purpose_text", ""),
        "concerns": [meta["user_concerns"]] if meta.get("user_concerns") else [],
        "needs_confirmation": False,
        "questions": [],
    }
    meta["confirmed_understanding"] = confirmed
    an.input_data = meta
    an.status = "queued"

    # waiting_user 상태였던 직전 작업은 respond 명령으로 완료 처리
    if latest is not None and latest.status == "waiting_user":
        latest.status = "completed"
        latest.finished_at = db.execute(select(func.now())).scalar_one()
        db.add(
            JobCommand(
                job_id=latest.id,
                command="respond",
                payload={"confirmed": True},
                status="applied",
                applied_at=latest.finished_at,
            )
        )

    new_job = Job(
        workspace_id=ws.id,
        analysis_id=an.id,
        kind="analyze",
        status="queued",
        payload={
            "analysis_id": an.id,
            "purpose_text": meta.get("purpose_text", ""),
            "user_concerns": meta.get("user_concerns", ""),
            "provider": effective_provider,
            "confirmed_understanding": confirmed,
        },
    )
    db.add(new_job)
    db.flush()

    resp_body = {
        "analysis_id": str(an.public_id),
        "job_id": str(new_job.public_id),
        "status": "queued",
        "status_url": f"/api/v1/jobs/{new_job.public_id}",
    }
    save_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        method="POST",
        path=f"/api/v1/analyses/{an.public_id}/confirm",
        request_hash=req_hash,
        response_status=202,
        response_body=resp_body,
        job_id=new_job.id,
    )
    db.commit()
    return JSONResponse(content=resp_body, status_code=status.HTTP_202_ACCEPTED)


@router.get("/analyses/{analysis_id}/status")
def get_analysis_status(analysis_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    run = _latest_run(db, an.id)
    job = _latest_job(db, an.id)

    model_calls_count = 0
    events: list[dict[str, Any]] = []
    if run is not None:
        model_calls_count = int(
            db.scalars(select(func.count(ModelCall.id)).where(ModelCall.run_id == run.id)).one()
        )
        ev_rows = db.scalars(
            select(RunEvent).where(RunEvent.run_id == run.id).order_by(RunEvent.id)
        ).all()
        events = [
            {
                "event_type": ev.event_type,
                "data": ev.data,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in ev_rows
        ]

    return {
        "analysis_id": str(an.public_id),
        "status": an.status,
        "lock_version": an.lock_version,
        "job_id": str(job.public_id) if job else None,
        "job_status": job.status if job else None,
        "allowed_actions": ALLOWED_ACTIONS.get(job.status, []) if job else [],
        "run_id": str(run.public_id) if run else None,
        "run_status": run.status if run else None,
        "current_step": run.current_step if run else None,
        "model_name": run.model_name if run else None,
        "confirmation_questions": (run.state_json or {}).get("confirmation_questions", []) if run else [],
        "model_calls_count": model_calls_count,
        "events": events,
    }


@router.delete("/analyses/{analysis_id}")
def delete_analysis(analysis_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """명시적 삭제 전파 절차 (soft delete 금지, v2.0 7.3절 & 17장 6단계).

    법률 원천 데이터(legal_documents/segments/search_chunks) 및 검증 사례(analysis_cases)는 보존하고
    해당 분석에 귀속된 실행·근거·인용·대화·작업 기록만 FK 역순으로 완전히 제거한다.
    """
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    running_job = db.scalars(
        select(Job).where(Job.analysis_id == an.id, Job.status == "running")
    ).first()
    if running_job is not None:
        raise ProblemError(
            status=409,
            code="analysis_running",
            detail="실행 중인 작업이 있어 삭제할 수 없습니다. 먼저 작업을 중단(cancel)하세요.",
        )

    run_ids = list(
        db.scalars(select(AnalysisRun.id).where(AnalysisRun.analysis_id == an.id)).all()
    )
    job_ids = list(
        db.scalars(select(Job.id).where(Job.analysis_id == an.id)).all()
    )

    # FK 역순 삭제
    if job_ids:
        db.execute(delete(ApiIdempotency).where(ApiIdempotency.job_id.in_(job_ids)))
        db.execute(delete(RunEvent).where(RunEvent.job_id.in_(job_ids)))
        db.execute(delete(ModelCall).where(ModelCall.job_id.in_(job_ids)))
        db.execute(delete(JobCommand).where(JobCommand.job_id.in_(job_ids)))

    if run_ids:
        db.execute(delete(Citation).where(Citation.run_id.in_(run_ids)))
        db.execute(delete(Finding).where(Finding.run_id.in_(run_ids)))
        db.execute(delete(Evidence).where(Evidence.run_id.in_(run_ids)))
        db.execute(delete(Issue).where(Issue.run_id.in_(run_ids)))
        db.execute(delete(AnalysisFinalization).where(AnalysisFinalization.run_id.in_(run_ids)))
        db.execute(delete(RunEvent).where(RunEvent.run_id.in_(run_ids)))
        db.execute(delete(ModelCall).where(ModelCall.run_id.in_(run_ids)))

    db.execute(delete(AnalysisFinalization).where(AnalysisFinalization.analysis_id == an.id))
    db.execute(delete(Job).where(Job.analysis_id == an.id))
    db.execute(delete(AnalysisRun).where(AnalysisRun.analysis_id == an.id))
    db.execute(delete(AnalysisMessage).where(AnalysisMessage.analysis_id == an.id))
    db.execute(delete(CaseReuse).where(CaseReuse.analysis_id == an.id))

    # 검증된 사례는 삭제하지 않고 원본 분석 참조만 해제
    cases = db.scalars(
        select(AnalysisCase).where(AnalysisCase.source_analysis_id == an.id)
    ).all()
    for c in cases:
        c.source_analysis_id = None

    db.execute(delete(AnalysisInput).where(AnalysisInput.analysis_id == an.id))
    db.delete(an)
    db.commit()

    log.info("analysis_deleted", extra={"fields": {"analysis_id": analysis_id}})
    return {"analysis_id": analysis_id, "deleted": True}
