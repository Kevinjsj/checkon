"""검증된 사례 관리 및 재사용 API (v2.0 3장, 7.3절, 12장).

- GET  /api/v1/cases
- POST /api/v1/cases
- GET  /api/v1/cases/{case_id}
- POST /api/v1/cases/{case_id}/revisions
- POST /api/v1/cases/{case_id}/reuse
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paper_company.api.idempotency import (
    check_idempotency,
    compute_request_hash,
    save_idempotency,
)
from paper_company.api.uploads import get_or_create_workspace
from paper_company.db import get_db
from paper_company.errors import ProblemError
from paper_company.models import (
    Analysis,
    AnalysisCase,
    CaseEvidence,
    CaseReuse,
    CaseRevision,
    LegalDocument,
    LegalSegment,
    LegalVersion,
)
from paper_company.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["cases"])


class CreateCaseRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    summary: str = Field(min_length=1, max_length=5000)
    source_analysis_id: uuid.UUID | None = None
    segment_ids: list[int] = Field(default_factory=list)
    status: Literal["draft", "published"] = "draft"


class CreateCaseRevisionRequest(BaseModel):
    summary: str = Field(min_length=1, max_length=5000)
    segment_ids: list[int] = Field(default_factory=list)
    publish: bool = False


class ReuseCaseRequest(BaseModel):
    analysis_id: uuid.UUID


def _get_case_or_404(db: Session, workspace_id: int, case_id: str) -> AnalysisCase:
    try:
        cid = uuid.UUID(case_id)
    except (ValueError, TypeError):
        raise ProblemError(status=404, code="case_not_found", detail="사례를 찾을 수 없습니다.")
    row = db.scalars(
        select(AnalysisCase).where(
            AnalysisCase.workspace_id == workspace_id,
            AnalysisCase.public_id == cid,
        )
    ).first()
    if row is None:
        raise ProblemError(status=404, code="case_not_found", detail="사례를 찾을 수 없습니다.")
    return row


def _validate_segments_exist(db: Session, segment_ids: list[int]) -> list[int]:
    unique_ids = list(dict.fromkeys(segment_ids))
    for seg_id in unique_ids:
        if db.get(LegalSegment, seg_id) is None:
            raise ProblemError(
                status=404,
                code="segment_not_found",
                detail=f"근거 구간({seg_id})을 찾을 수 없습니다.",
            )
    return unique_ids


@router.get("/cases")
def list_cases(
    status_filter: Literal["all", "draft", "published"] = Query(default="all", alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)

    stmt = select(AnalysisCase).where(AnalysisCase.workspace_id == ws.id)
    count_stmt = select(func.count(AnalysisCase.id)).where(AnalysisCase.workspace_id == ws.id)
    if status_filter != "all":
        stmt = stmt.where(AnalysisCase.status == status_filter)
        count_stmt = count_stmt.where(AnalysisCase.status == status_filter)

    total = int(db.scalars(count_stmt).one())
    cases = db.scalars(
        stmt.order_by(AnalysisCase.created_at.desc(), AnalysisCase.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()

    items: list[dict[str, Any]] = []
    for c in cases:
        latest_rev = db.scalars(
            select(CaseRevision)
            .where(CaseRevision.case_id == c.id)
            .order_by(CaseRevision.revision_no.desc())
            .limit(1)
        ).first()
        src_uuid = None
        if c.source_analysis_id:
            src_an = db.get(Analysis, c.source_analysis_id)
            if src_an:
                src_uuid = str(src_an.public_id)
        reuse_count = int(
            db.scalars(select(func.count(CaseReuse.id)).where(CaseReuse.case_id == c.id)).one()
        )
        items.append(
            {
                "case_id": str(c.public_id),
                "title": c.title,
                "status": c.status,
                "source_analysis_id": src_uuid,
                "latest_revision_no": latest_rev.revision_no if latest_rev else 0,
                "summary": latest_rev.summary if latest_rev else "",
                "reuse_count": reuse_count,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
        )

    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.post("/cases", status_code=status.HTTP_201_CREATED)
def create_case(
    body: CreateCaseRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)

    req_hash = compute_request_hash(body.model_dump(mode="json"))
    replay = check_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
    )
    if replay is not None:
        return replay

    seg_ids = _validate_segments_exist(db, body.segment_ids)
    if body.status == "published" and not seg_ids:
        raise ProblemError(
            status=422,
            code="case_requires_evidence",
            detail="사례를 게시하려면 최소 1개 이상의 검증된 법령·판례 근거가 필요합니다.",
        )

    src_id: int | None = None
    if body.source_analysis_id is not None:
        src = db.scalars(
            select(Analysis).where(
                Analysis.workspace_id == ws.id,
                Analysis.public_id == body.source_analysis_id,
            )
        ).first()
        if src is None:
            raise ProblemError(status=404, code="analysis_not_found", detail="원본 분석을 찾을 수 없습니다.")
        src_id = src.id

    case = AnalysisCase(
        workspace_id=ws.id,
        source_analysis_id=src_id,
        title=body.title.strip(),
        status=body.status,
    )
    db.add(case)
    db.flush()

    rev = CaseRevision(case_id=case.id, revision_no=1, summary=body.summary.strip())
    db.add(rev)
    db.flush()

    for seg_id in seg_ids:
        db.add(CaseEvidence(revision_id=rev.id, segment_id=seg_id, note="검증된 근거"))
    db.flush()

    resp_body = {
        "case_id": str(case.public_id),
        "title": case.title,
        "status": case.status,
        "revision_no": 1,
        "evidence_count": len(seg_ids),
    }
    save_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        method="POST",
        path="/api/v1/cases",
        request_hash=req_hash,
        response_status=201,
        response_body=resp_body,
    )
    db.commit()
    return JSONResponse(content=resp_body, status_code=status.HTTP_201_CREATED)


@router.get("/cases/{case_id}")
def get_case(case_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    case = _get_case_or_404(db, ws.id, case_id)

    revs = db.scalars(
        select(CaseRevision)
        .where(CaseRevision.case_id == case.id)
        .order_by(CaseRevision.revision_no.desc())
    ).all()

    rev_items: list[dict[str, Any]] = []
    for rev in revs:
        evs = db.scalars(select(CaseEvidence).where(CaseEvidence.revision_id == rev.id)).all()
        ev_items: list[dict[str, Any]] = []
        for ev in evs:
            seg = db.get(LegalSegment, ev.segment_id)
            ver = db.get(LegalVersion, seg.version_id) if seg else None
            doc = db.get(LegalDocument, ver.document_id) if ver else None
            ev_items.append(
                {
                    "segment_id": ev.segment_id,
                    "source_type": doc.source_type if doc else None,
                    "source_id": doc.source_id if doc else None,
                    "document_title": doc.title if doc else None,
                    "path": seg.path if seg else None,
                    "heading": seg.heading if seg else None,
                    "text": seg.text if seg else None,
                    "note": ev.note,
                }
            )
        rev_items.append(
            {
                "revision_no": rev.revision_no,
                "summary": rev.summary,
                "evidence": ev_items,
                "created_at": rev.created_at.isoformat() if rev.created_at else None,
            }
        )

    reuse_count = int(
        db.scalars(select(func.count(CaseReuse.id)).where(CaseReuse.case_id == case.id)).one()
    )
    src_uuid = None
    if case.source_analysis_id:
        src_an = db.get(Analysis, case.source_analysis_id)
        if src_an:
            src_uuid = str(src_an.public_id)

    return {
        "case_id": str(case.public_id),
        "title": case.title,
        "status": case.status,
        "source_analysis_id": src_uuid,
        "reuse_count": reuse_count,
        "revisions": rev_items,
        "created_at": case.created_at.isoformat() if case.created_at else None,
    }


@router.post("/cases/{case_id}/revisions", status_code=status.HTTP_201_CREATED)
def add_case_revision(
    case_id: str,
    body: CreateCaseRevisionRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """기존 확정 사례 리비전을 덮어쓰지 않고 새 리비전 번호로 추가한다."""
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    case = _get_case_or_404(db, ws.id, case_id)

    seg_ids = _validate_segments_exist(db, body.segment_ids)
    if body.publish and not seg_ids:
        raise ProblemError(
            status=422,
            code="case_requires_evidence",
            detail="사례를 게시하려면 최소 1개 이상의 근거 구간이 필요합니다.",
        )

    max_rev = int(
        db.scalars(
            select(func.coalesce(func.max(CaseRevision.revision_no), 0)).where(
                CaseRevision.case_id == case.id
            )
        ).one()
    )
    rev = CaseRevision(case_id=case.id, revision_no=max_rev + 1, summary=body.summary.strip())
    db.add(rev)
    db.flush()

    for seg_id in seg_ids:
        db.add(CaseEvidence(revision_id=rev.id, segment_id=seg_id, note="검증된 근거"))
    if body.publish:
        case.status = "published"
    db.commit()

    return {
        "case_id": str(case.public_id),
        "revision_no": rev.revision_no,
        "status": case.status,
        "evidence_count": len(seg_ids),
    }


@router.post("/cases/{case_id}/reuse")
def reuse_case(
    case_id: str,
    body: ReuseCaseRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    case = _get_case_or_404(db, ws.id, case_id)

    an = db.scalars(
        select(Analysis).where(
            Analysis.workspace_id == ws.id,
            Analysis.public_id == body.analysis_id,
        )
    ).first()
    if an is None:
        raise ProblemError(status=404, code="analysis_not_found", detail="대상 분석을 찾을 수 없습니다.")

    existing = db.scalars(
        select(CaseReuse).where(CaseReuse.case_id == case.id, CaseReuse.analysis_id == an.id)
    ).first()
    if existing is None:
        db.add(CaseReuse(case_id=case.id, analysis_id=an.id))
        db.commit()

    return {
        "case_id": str(case.public_id),
        "analysis_id": str(an.public_id),
        "reused": True,
    }
