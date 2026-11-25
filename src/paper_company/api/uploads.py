"""파일 업로드 API.

POST /api/v1/uploads
- 허용: .txt, 텍스트 PDF (최대 10MB, 최대 200페이지)
- 멱등성 (Idempotency-Key)
- 중복 파일(SHA-256) 재사용
- 비동기 처리: 202 Accepted + 작업 선점 큐(jobs) 등록
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, Request, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from paper_company.db import get_db
from paper_company.errors import ProblemError, problem_response
from paper_company.ingest.extract import (
    UploadRejected,
    sanitize_filename,
    validate_upload,
)
from paper_company.models import (
    Analysis,
    AnalysisInput,
    ApiIdempotency,
    Artifact,
    Job,
    Workspace,
)
from paper_company.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["uploads"])


def get_or_create_workspace(db: Session, slug: str = "local") -> Workspace:
    ws = db.scalars(select(Workspace).where(Workspace.slug == slug)).first()
    if ws is None:
        ws = Workspace(slug=slug, name="Local Workspace")
        db.add(ws)
        db.flush()
    return ws


@router.post("/uploads", status_code=status.HTTP_202_ACCEPTED)
async def upload_file(
    request: Request,
    file: UploadFile,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    settings = get_settings()

    # 파일 읽기
    content = await file.read()
    raw_filename = file.filename or "upload"
    safe_filename = sanitize_filename(raw_filename)

    # 유효성 검사 (크기, 형식, 매직 바이트, 페이지 수)
    try:
        val = validate_upload(
            filename=raw_filename,
            declared_type=file.content_type,
            data=content,
            max_bytes=settings.max_upload_bytes,
            max_pages=settings.max_pdf_pages,
        )
    except UploadRejected as exc:
        raise ProblemError(status=exc.status, code=exc.code, detail=exc.detail)

    file_sha256 = hashlib.sha256(content).hexdigest()

    # 작업공간 확인
    ws = get_or_create_workspace(db, slug=settings.default_workspace_slug)

    # 멱등성 검사
    if idempotency_key:
        req_hash = hashlib.sha256(f"{file_sha256}:{safe_filename}".encode("utf-8")).hexdigest()
        idem = db.scalars(
            select(ApiIdempotency).where(
                ApiIdempotency.workspace_id == ws.id,
                ApiIdempotency.idempotency_key == idempotency_key,
            )
        ).first()

        if idem:
            if idem.request_hash != req_hash:
                raise ProblemError(
                    status=409,
                    code="idempotency_conflict",
                    detail="동일한 Idempotency-Key로 다른 요청이 이미 제출되었습니다.",
                )
            if idem.status == "completed" and idem.response_body:
                return JSONResponse(
                    content=idem.response_body,
                    status_code=idem.response_status or 202,
                )
            if idem.status == "processing":
                # 처리 중인 경우 이전 job_id를 포함한 202 재응답
                return JSONResponse(
                    content=idem.response_body or {"status": "queued"},
                    status_code=202,
                )
            if idem.status == "failed" and idem.response_body:
                return JSONResponse(
                    content=idem.response_body,
                    status_code=idem.response_status or 400,
                )

    # 중복 파일 확인 (동일 작업공간 내 sha256)
    artifact = db.scalars(
        select(Artifact).where(
            Artifact.workspace_id == ws.id,
            Artifact.sha256 == file_sha256,
        )
    ).first()

    if artifact is None:
        art_uuid = uuid.uuid4()
        # 저장 경로: data/uploads/{workspace_slug}/{artifact_id}/
        storage_dir = Path(settings.uploads_dir) / ws.slug / str(art_uuid)
        storage_dir.mkdir(parents=True, exist_ok=True)
        stored_file_path = storage_dir / f"source{val.extension}"
        stored_file_path.write_bytes(content)

        artifact = Artifact(
            public_id=art_uuid,
            workspace_id=ws.id,
            sha256=file_sha256,
            original_filename=safe_filename,
            media_type=val.media_type,
            size_bytes=len(content),
            page_count=val.page_count,
            storage_path=str(stored_file_path),
            extraction_status="pending",
        )
        db.add(artifact)
        db.flush()

    # 분석 레코드 생성
    analysis = Analysis(
        workspace_id=ws.id,
        title=safe_filename,
        status="queued",
    )
    db.add(analysis)
    db.flush()

    # 분석 입력 레코드 연결
    inp = AnalysisInput(
        workspace_id=ws.id,
        analysis_id=analysis.id,
        artifact_id=artifact.id,
        role="terms",
    )
    db.add(inp)

    # 작업 큐에 extract_text 작업 등록
    job = Job(
        workspace_id=ws.id,
        analysis_id=analysis.id,
        kind="extract_text",
        status="queued",
        payload={
            "artifact_id": artifact.id,
            "analysis_id": analysis.id,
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

    # 멱등성 키 기록
    if idempotency_key:
        idem = ApiIdempotency(
            workspace_id=ws.id,
            idempotency_key=idempotency_key,
            method="POST",
            path="/api/v1/uploads",
            request_hash=req_hash,
            status="completed",
            response_status=202,
            response_body=resp_body,
            job_id=job.id,
        )
        db.add(idem)

    db.commit()

    return JSONResponse(content=resp_body, status_code=status.HTTP_202_ACCEPTED)

