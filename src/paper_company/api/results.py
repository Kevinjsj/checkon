"""분석 결과·게시 확정·후속 대화 API (v2.0 11장 & 12장).

- GET  /api/v1/analyses/{analysis_id}/results
- POST /api/v1/analyses/{analysis_id}/finalize
- GET  /api/v1/analyses/{analysis_id}/messages
- POST /api/v1/analyses/{analysis_id}/messages
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paper_company.ai.citation_verifier import (
    VerifiedCitation,
    evaluate_finding_publishability,
)
from paper_company.ai.provider import create_adapter
from paper_company.ai.qwen_adapter import ModelBudgetExceeded, ModelCallError
from paper_company.ai.retriever import LegalRetriever
from paper_company.api.analyses import _get_analysis_or_404, _latest_run
from paper_company.api.idempotency import (
    check_idempotency,
    compute_request_hash,
    save_idempotency,
)
from paper_company.api.uploads import get_or_create_workspace
from paper_company.db import get_db
from paper_company.errors import ProblemError
from paper_company.models import (
    AnalysisFinalization,
    AnalysisMessage,
    AnalysisRun,
    Citation,
    Evidence,
    Finding,
    Issue,
    LegalDocument,
    LegalSegment,
    LegalVersion,
)
from paper_company.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["results"])

DISCLAIMER_TEXT = (
    "본 분석 결과는 입력된 약관과 검색된 법령·판례 근거를 구조화한 참고 자료이며, "
    "법률 자문이나 적법성 보증이 아닙니다."
)


class FollowupMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    provider: Literal["qwen", "gemini"] | None = None


def _build_findings_payload(db: Session, run: AnalysisRun) -> list[dict[str, Any]]:
    issues = {
        iss.id: iss
        for iss in db.scalars(select(Issue).where(Issue.run_id == run.id)).all()
    }
    findings = db.scalars(
        select(Finding).where(Finding.run_id == run.id).order_by(Finding.id)
    ).all()

    items: list[dict[str, Any]] = []
    for f in findings:
        iss = issues.get(f.issue_id)
        details = dict(f.details_json or {})
        cits = db.scalars(
            select(Citation).where(Citation.finding_id == f.id).order_by(Citation.id)
        ).all()

        cit_items: list[dict[str, Any]] = []
        vc_list: list[VerifiedCitation] = []
        for c in cits:
            ev = db.get(Evidence, c.evidence_id)
            seg = db.get(LegalSegment, ev.segment_id) if ev else None
            ver = db.get(LegalVersion, seg.version_id) if seg else None
            doc = db.get(LegalDocument, ver.document_id) if ver else None
            vc_list.append(
                VerifiedCitation(
                    segment_id=seg.id if seg else -1,
                    quote=c.quote or "",
                    quote_hash=c.quote_hash,
                    quote_start=c.quote_start,
                    quote_end=c.quote_end,
                    verification_status=c.verification_status,
                    reason="",
                )
            )
            cit_items.append(
                {
                    "citation_id": c.id,
                    "segment_id": seg.id if seg else None,
                    "source_type": doc.source_type if doc else None,
                    "source_id": doc.source_id if doc else None,
                    "document_title": doc.title if doc else None,
                    "path": seg.path if seg else None,
                    "heading": seg.heading if seg else None,
                    "quote": c.quote,
                    "quote_hash": c.quote_hash,
                    "quote_start": c.quote_start,
                    "quote_end": c.quote_end,
                    "verification_status": c.verification_status,
                }
            )

        # 코드 기반 게시 가능성 재검증 (D approve 단독 게시 방지)
        d_approved = details.get("d_verdict") == "approved"
        publish_eligible, block_reason = evaluate_finding_publishability(vc_list, d_approved)

        items.append(
            {
                "finding_id": str(f.public_id),
                "issue_code": iss.code if iss else "",
                "issue_title": iss.title if iss else "",
                "risk_level": f.risk_level,
                "conclusion": f.conclusion,
                "pro_grounds": details.get("pro_grounds", []),
                "con_grounds": details.get("con_grounds", []),
                "exceptions": details.get("exceptions", []),
                "limitations": details.get("limitations", []),
                "d_verdict": details.get("d_verdict"),
                "review_notes": details.get("review_notes"),
                "publish_eligible": publish_eligible,
                "publish_block_reason": block_reason,
                "citations": cit_items,
            }
        )
    return items


@router.get("/analyses/{analysis_id}/results")
def get_analysis_results(analysis_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)
    run = _latest_run(db, an.id)

    if run is None:
        return {
            "analysis_id": str(an.public_id),
            "result_status": "unpublished",
            "analysis_finalization_id": None,
            "finalized_at": None,
            "disclaimer": DISCLAIMER_TEXT,
            "run": None,
            "findings": [],
        }

    fin = db.scalars(
        select(AnalysisFinalization).where(
            AnalysisFinalization.analysis_id == an.id,
            AnalysisFinalization.run_id == run.id,
        )
    ).first()

    if fin is not None and fin.status == "published" and fin.snapshot_json is not None:
        return {
            "analysis_id": str(an.public_id),
            "result_status": "published",
            "analysis_finalization_id": str(fin.public_id),
            "finalized_at": fin.finalized_at.isoformat() if fin.finalized_at else None,
            "disclaimer": DISCLAIMER_TEXT,
            "run": {
                "run_id": str(run.public_id),
                "run_no": run.run_no,
                "status": run.status,
                "model_name": run.model_name,
            },
            "findings": fin.snapshot_json.get("findings", []),
            "excluded_count": fin.snapshot_json.get("excluded_count", 0),
        }

    if fin is not None and fin.status == "withdrawn":
        return {
            "analysis_id": str(an.public_id),
            "result_status": "withdrawn",
            "analysis_finalization_id": str(fin.public_id),
            "finalized_at": fin.finalized_at.isoformat() if fin.finalized_at else None,
            "disclaimer": DISCLAIMER_TEXT,
            "run": {
                "run_id": str(run.public_id),
                "run_no": run.run_no,
                "status": run.status,
                "model_name": run.model_name,
            },
            "findings": [],
        }

    findings = _build_findings_payload(db, run)
    return {
        "analysis_id": str(an.public_id),
        "result_status": "unpublished",
        "analysis_finalization_id": None,
        "finalized_at": None,
        "disclaimer": DISCLAIMER_TEXT,
        "run": {
            "run_id": str(run.public_id),
            "run_no": run.run_no,
            "status": run.status,
            "model_name": run.model_name,
        },
        "findings": findings,
    }


@router.post("/analyses/{analysis_id}/finalize")
def finalize_analysis(
    analysis_id: str,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """검증된 인용이 있는 finding만 불변 스냅샷으로 고정해 게시한다."""
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    run = _latest_run(db, an.id)
    if run is None or run.status != "completed":
        raise ProblemError(
            status=409,
            code="analysis_not_completed",
            detail="완료된 분석 실행이 없어 게시 확정할 수 없습니다.",
        )

    req_hash = compute_request_hash({"analysis_id": str(an.public_id), "run_id": str(run.public_id)})
    replay = check_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
    )
    if replay is not None:
        return replay

    existing = db.scalars(
        select(AnalysisFinalization).where(
            AnalysisFinalization.analysis_id == an.id,
            AnalysisFinalization.run_id == run.id,
        )
    ).first()
    if existing is not None:
        raise ProblemError(
            status=409,
            code="already_finalized",
            detail="이미 게시 확정된 실행입니다. 게시 후 수정은 새 버전 실행으로만 가능합니다.",
        )

    all_findings = _build_findings_payload(db, run)
    publishable = [f for f in all_findings if f["publish_eligible"] is True]
    if not publishable:
        raise ProblemError(
            status=422,
            code="no_publishable_findings",
            detail="검증된 인용 근거를 충족한 검토 결과가 없어 게시할 수 없습니다.",
        )

    excluded_count = len(all_findings) - len(publishable)
    now = db.execute(select(func.now())).scalar_one()
    snapshot = {
        "run_id": str(run.public_id),
        "run_no": run.run_no,
        "findings": publishable,
        "excluded_count": excluded_count,
        "disclaimer": DISCLAIMER_TEXT,
    }
    fin = AnalysisFinalization(
        analysis_id=an.id,
        run_id=run.id,
        status="published",
        snapshot_json=snapshot,
        finalized_at=now,
    )
    db.add(fin)
    db.flush()

    resp_body = {
        "analysis_id": str(an.public_id),
        "analysis_finalization_id": str(fin.public_id),
        "status": "published",
        "published_findings_count": len(publishable),
        "excluded_findings_count": excluded_count,
        "finalized_at": fin.finalized_at.isoformat() if fin.finalized_at else None,
        "disclaimer": DISCLAIMER_TEXT,
    }
    save_idempotency(
        db,
        workspace_id=ws.id,
        idempotency_key=idempotency_key,
        method="POST",
        path=f"/api/v1/analyses/{an.public_id}/finalize",
        request_hash=req_hash,
        response_status=200,
        response_body=resp_body,
    )
    db.commit()
    return JSONResponse(content=resp_body, status_code=status.HTTP_200_OK)


@router.post("/analyses/{analysis_id}/withdraw")
def withdraw_analysis(analysis_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """게시된 분석 결과를 철회 상태로 전환하고 withdrawn_at 시각을 기록한다."""
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    fin = db.scalars(
        select(AnalysisFinalization)
        .where(AnalysisFinalization.analysis_id == an.id, AnalysisFinalization.status == "published")
        .order_by(AnalysisFinalization.id.desc())
        .limit(1)
    ).first()
    if fin is None:
        raise ProblemError(
            status=409,
            code="not_published",
            detail="철회할 게시 확정 결과가 없습니다.",
        )

    now = db.execute(select(func.now())).scalar_one()
    fin.status = "withdrawn"
    fin.withdrawn_at = now
    db.commit()

    return {
        "analysis_id": str(an.public_id),
        "analysis_finalization_id": str(fin.public_id),
        "status": fin.status,
        "withdrawn_at": fin.withdrawn_at.isoformat() if fin.withdrawn_at else None,
    }


@router.get("/analyses/{analysis_id}/messages")
def list_analysis_messages(analysis_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    rows = db.scalars(
        select(AnalysisMessage)
        .where(AnalysisMessage.analysis_id == an.id)
        .order_by(AnalysisMessage.id)
    ).all()
    return {
        "analysis_id": str(an.public_id),
        "messages": [
            {
                "message_id": str(m.public_id),
                "role": m.role,
                "content": m.content,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in rows
        ],
    }


@router.post("/analyses/{analysis_id}/messages")
def post_analysis_message(
    analysis_id: str,
    body: FollowupMessageRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """검증된 결과·근거와 검색기를 바탕으로 후속 대화 응답을 생성한다."""
    s = get_settings()
    ws = get_or_create_workspace(db, slug=s.default_workspace_slug)
    an = _get_analysis_or_404(db, ws.id, analysis_id)

    user_text = body.content.strip()
    if not user_text:
        raise ProblemError(status=422, code="empty_message", detail="질문 내용을 입력하세요.")

    provider = body.provider or (an.input_data or {}).get("provider") or "qwen"
    if provider == "gemini" and s.provider_config_errors("gemini"):
        raise ProblemError(
            status=400,
            code="gemini_not_configured",
            detail="Gemini 사용을 위한 API 키 또는 모델이 설정되지 않았습니다.",
        )

    run = _latest_run(db, an.id)
    findings_context: list[str] = []
    if run is not None:
        for f in _build_findings_payload(db, run):
            verified_quotes = [
                f"{c['document_title']}({c['path']}): \"{c['quote']}\""
                for c in f["citations"]
                if c["verification_status"] == "verified"
            ]
            findings_context.append(
                f"- [{f['issue_code']}] {f['conclusion']} | 검증된 인용: {', '.join(verified_quotes) or '없음'}"
            )

    hits = LegalRetriever(db).search_ordered([user_text], limit_per_tier=3)
    search_context = [
        f"- [{h.source_type}:{h.source_id}] {h.title} ({h.path}): {h.text[:400]}"
        for h in hits
    ]

    user_msg = AnalysisMessage(analysis_id=an.id, role="user", content=user_text)
    db.add(user_msg)
    db.flush()

    system_prompt = (
        "당신은 한국어 약관 분석 후속 대화 어시스턴트입니다. "
        "검증된 분석 결과와 검색된 법령·판례 근거 범위 안에서만 답변하고, 법률 자문이나 적법성 보증으로 단정하지 마세요. "
        '반드시 다음 JSON 형식으로만 응답하세요: {"answer": "답변 내용"}'
    )
    user_prompt = (
        f"[기존 분석 요약]\n" + ("\n".join(findings_context) or "없음") + "\n\n"
        f"[추가 검색 근거]\n" + ("\n".join(search_context) or "없음") + "\n\n"
        f"[사용자 후속 질문]\n{user_text}"
    )

    try:
        adapter = create_adapter(provider)
        resp = adapter.generate_json(
            purpose="followup_message",
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            session=db,
            run_id=run.id if run else None,
        )
    except ModelBudgetExceeded as exc:
        db.rollback()
        raise ProblemError(status=429, code="model_budget_exceeded", detail=str(exc))
    except ModelCallError as exc:
        db.rollback()
        raise ProblemError(status=502, code=exc.code, detail=exc.message)

    answer = str((resp.parsed_json or {}).get("answer") or "근거를 바탕으로 추가 확인이 필요합니다.").strip()
    assistant_msg = AnalysisMessage(analysis_id=an.id, role="assistant", content=answer)
    db.add(assistant_msg)
    db.commit()

    return {
        "analysis_id": str(an.public_id),
        "user_message": {
            "message_id": str(user_msg.public_id),
            "role": user_msg.role,
            "content": user_msg.content,
            "created_at": user_msg.created_at.isoformat() if user_msg.created_at else None,
        },
        "assistant_message": {
            "message_id": str(assistant_msg.public_id),
            "role": assistant_msg.role,
            "content": assistant_msg.content,
            "created_at": assistant_msg.created_at.isoformat() if assistant_msg.created_at else None,
        },
    }
