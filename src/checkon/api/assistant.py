"""Document and question HTTP router for the v1.2 assistant."""

import base64
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from checkon.ai.citation_verifier import verify_quote
from checkon.ai.contradiction_auditor import (
    detect_cross_clause_contradictions,
    merge_contradiction_pairs,
    verify_revised_contract_consistency,
)
from checkon.ai.contract_exporter import (
    apply_contract_revisions,
    build_revised_contract_docx,
    build_revised_contract_pdf_with_report,
)
from checkon.ai.contract_reviewer import (
    DOC_DOMAIN_QUERY_HINTS,
    DOC_EASYLAW_DOMAINS,
    DOC_LAW_TITLE_HINTS,
    build_guide_legal_bases,
    build_legality_assessment,
    build_perspective_summary,
    build_role_choices,
    build_role_focus_points,
    extract_contract_clauses,
    extract_must_follow_items,
    persist_clause_reviews,
    review_clauses_with_db,
    role_label_ko,
    sync_checkpoint_from_guides,
)
from checkon.ai.document_structure import prepare_document as _prepare_document
from checkon.ai.document_structure import scan_blocks
from checkon.ai.gemini_adapter import GeminiAdapter
from checkon.ai.playbook_engine import load_effective_playbook, run_unified_playbook_audit
from checkon.ai.qwen_adapter import QwenAdapter, get_ollama_installed_tags
from checkon.ai.retriever import LegalRetriever, format_legal_path
from checkon.api.assistant_logic import (
    FIELDS,
    PRIORITY,
    ROLE_NAMES,
    choose_options,
    encode,
    ensure_turn_analysis,
    expand_entities,
    guess_document as _guess_document,
    infer_easylaw_domains,
    load_document,
    refine as _refine,
    requested_perspective,
    resolve_doc_type_chain,
    resolve_role_overlay,
    resolve_schema,
    role_codes,
    rows,
    summarize as _summarize,
)
from checkon.db import get_db, sanitize_pg_text
from checkon.errors import ProblemError
from checkon.issue_discovery.cache import cache_get, cache_put, seed_version
from checkon.issue_discovery.service import (
    get_ui_config,
    infer_domain_3stage,
    issue_fallback_payload,
    run_issue_discovery,
)
from checkon.settings import DISCLAIMER, get_settings

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])


def refine(*args, **kwargs):
    kwargs.setdefault("adapter_cls", QwenAdapter)
    return _refine(*args, **kwargs)


def guess_document(*args, **kwargs):
    kwargs.setdefault("adapter_cls", QwenAdapter)
    return _guess_document(*args, **kwargs)


def summarize(*args, **kwargs):
    kwargs.setdefault("adapter_cls", QwenAdapter)
    return _summarize(*args, **kwargs)


def prepare_document(document, signals, *, adapter_cls=QwenAdapter):
    return _prepare_document(
        document,
        signals,
        classifier=lambda packet, sigs: guess_document(packet, sigs, adapter_cls=adapter_cls),
    )


_DOC_TYPE_DEFAULT_PURPOSE: dict[str, str] = {
    "contract.lease": "deposit_return",
    "contract.lease.housing": "deposit_return",
    "contract.lease.commercial": "deposit_return",
    "contract.employment": "severance",
    "contract.loan": "loan_repayment",
    "terms.service": "terms_review",
    "terms.consumer_life": "consumer_terms_review",
    "terms.insurance": "insurance_terms_review",
    "contract.service": "service_contract_review",
    "contract.sale": "sale_contract_review",
    "contract.nda": "nda_review",
    "contract.franchise_agency": "franchise_review",
    "contract.ip_creative": "ip_creative_review",
    "contract.invest_partner": "invest_review",
    "contract.settlement": "settlement_review",
}


_DEPRECATED_GEMINI_MODELS = {"gemini-2.5-flash-lite", "gemini-2.5-flash"}


def _consistency_header(report: dict[str, Any]) -> str:
    encoded = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(encoded).decode("ascii")


def _bind_adapter_model(base_cls, model_name: str):
    class _BoundAdapter(base_cls):  # type: ignore[misc,valid-type]
        provider = getattr(base_cls, "provider", "qwen")

        def __init__(self, **kwargs):
            kwargs.setdefault("model", model_name)
            super().__init__(**kwargs)

    return _BoundAdapter


def _build_available_models() -> dict[str, object]:
    """Return user-selectable local Qwen and configured Gemini model options without secrets."""
    s = get_settings()
    qwen_ok = not bool(s.provider_config_errors("qwen"))
    gemini_ok = not bool(s.provider_config_errors("gemini"))
    installed_tags = set(get_ollama_installed_tags(s.qwen_base_url)) if qwen_ok else set()
    models: list[dict[str, object]] = [
        {
            "id": f"qwen:{s.qwen_model}",
            "provider": "qwen",
            "model": s.qwen_model,
            "label": f"로컬 Qwen ({s.qwen_model})",
            "description": "PC 로컬 실행 · 계약서 원문 외부 미전송 (기본 모델)",
            "available": qwen_ok,
            "requires_external_api": False,
            "deprecated": False,
        }
    ]
    fast_local_tag = "qwen2.5:7b-instruct-q4_k_m"
    if fast_local_tag in installed_tags and s.qwen_model != fast_local_tag:
        models.append({
            "id": f"qwen:{fast_local_tag}",
            "provider": "qwen",
            "model": fast_local_tag,
            "label": "로컬 Qwen 경량 고속 (qwen2.5:7b)",
            "description": "PC 로컬 실행 · 경량 7B 2배속 고속 추론 (원문 외부 미전송)",
            "available": qwen_ok,
            "requires_external_api": False,
            "deprecated": False,
        })
    configured_gemini = (s.gemini_model or "").strip()
    if configured_gemini in _DEPRECATED_GEMINI_MODELS:
        models.append({
            "id": "gemini:gemini-3.5-flash-lite",
            "provider": "gemini",
            "model": "gemini-3.5-flash-lite",
            "label": "Google Gemini (gemini-3.5-flash-lite · 권장)",
            "description": f"초고속 클라우드 요약 (.env {configured_gemini} 대체 최신 호환 모델)",
            "available": gemini_ok,
            "requires_external_api": True,
            "deprecated": False,
        })
        models.append({
            "id": f"gemini:{configured_gemini}",
            "provider": "gemini",
            "model": configured_gemini,
            "label": f"Google Gemini ({configured_gemini} · .env 설정)",
            "description": "환경파일 등록 모델 (Google 신규 API에서는 3.5-flash-lite로 대체 안내될 수 있음)",
            "available": gemini_ok,
            "requires_external_api": True,
            "deprecated": True,
        })
    else:
        gem_model = configured_gemini or "gemini-3.5-flash-lite"
        models.append({
            "id": f"gemini:{gem_model}",
            "provider": "gemini",
            "model": gem_model,
            "label": f"Google Gemini ({gem_model})",
            "description": "초고속 클라우드 요약 · API 키로 외부 전송 분석" if gemini_ok else "APP_GEMINI_API_KEY / APP_GEMINI_MODEL 미설정",
            "available": gemini_ok,
            "requires_external_api": True,
            "deprecated": False,
        })
        if gemini_ok and gem_model != "gemini-3.5-flash-lite":
            models.append({
                "id": "gemini:gemini-3.5-flash-lite",
                "provider": "gemini",
                "model": "gemini-3.5-flash-lite",
                "label": "Google Gemini (gemini-3.5-flash-lite · 고속)",
                "description": "초고속 클라우드 요약 · 경량 최신 모델",
                "available": True,
                "requires_external_api": True,
                "deprecated": False,
            })
    default_provider = s.ai_default_provider or "qwen"
    default_model = s.qwen_model if default_provider == "qwen" else (configured_gemini or "gemini-3.5-flash-lite")
    return {
        "default_provider": default_provider,
        "default_model": default_model,
        "models": models,
    }


def _resolve_model_adapter(ai_provider: str | None, ai_model: str | None):
    s = get_settings()
    provider = (ai_provider or s.ai_default_provider or "qwen").strip().lower()
    if provider not in {"qwen", "gemini"}:
        raise ProblemError(status=422, code="unsupported_provider", detail="지원하지 않는 AI 공급자입니다.")
    if provider == "gemini":
        errors = s.provider_config_errors("gemini")
        if errors:
            raise ProblemError(status=422, code="gemini_not_configured", detail=" ".join(errors))
        model_name = (ai_model or s.gemini_model).strip()
        if not model_name or any(ch.isspace() for ch in model_name):
            raise ProblemError(status=422, code="invalid_gemini_model", detail="유효한 Gemini 모델명을 선택하세요.")
        if model_name == s.gemini_model:
            return "gemini", model_name, GeminiAdapter
        return "gemini", model_name, _bind_adapter_model(GeminiAdapter, model_name)
    model_name = (ai_model or s.qwen_model).strip()
    if not model_name or model_name == s.qwen_model:
        return "qwen", s.qwen_model, QwenAdapter
    return "qwen", model_name, _bind_adapter_model(QwenAdapter, model_name)


class Turn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    session_id: UUID | None = None
    artifact_id: UUID | None = None
    document_text: str | None = Field(default=None, max_length=1_500_000)
    corrections: dict[str, str] = Field(default_factory=dict)
    dont_know: bool = False
    clarify_response: bool = False
    select_role: bool = False
    document_type_hint: str | None = None
    life_domain_code: str | None = None
    domain_code: str | None = None
    ai_provider: Literal["qwen", "gemini"] | None = None
    ai_model: str | None = Field(default=None, max_length=100)


class FeedbackRequest(BaseModel):
    match_id: int = Field(ge=1)
    kind: str = Field(pattern=r"^(helpful|not_relevant|incorrect)$")


class ExportRevisionItem(BaseModel):
    menu_label: str = Field(default="조항 수정", max_length=120)
    original_text: str = Field(default="", max_length=8000)
    extra_originals: list[str] = Field(default_factory=list)
    revised_text: str = Field(default="", max_length=8000)
    legal_basis: str = Field(default="", max_length=500)
    contradiction_note: str = Field(default="", max_length=400)


class ExportAdditionItem(BaseModel):
    menu_label: str = Field(default="누락 보완 항목", max_length=120)
    value: str = Field(default="", max_length=2000)
    example: str = Field(default="", max_length=2000)
    legal_basis: str = Field(default="", max_length=500)


class ExportCautionItem(BaseModel):
    menu_label: str = Field(default="이행·기한 안내", max_length=120)
    action_text: str = Field(default="", max_length=500)
    deadline_or_condition: str = Field(default="", max_length=160)
    reason: str = Field(default="", max_length=1000)
    checked: bool = False
    legal_basis: str = Field(default="", max_length=500)


class ExportPdfRequest(BaseModel):
    session_id: UUID | None = None
    artifact_id: UUID | None = None
    document_text: str | None = Field(default=None, max_length=1_500_000)
    doc_type_id: str | None = Field(default=None, max_length=80)
    doc_type_name: str = Field(default="계약서", max_length=120)
    role_label: str = Field(default="", max_length=80)
    revisions: list[ExportRevisionItem] = Field(default_factory=list)
    additions: list[ExportAdditionItem] = Field(default_factory=list)
    cautions: list[ExportCautionItem] = Field(default_factory=list)
    summary_rows: list[dict[str, Any]] = Field(default_factory=list)
    include_diff_table: bool = True
    include_tracked_copy: bool = True
    export_mode: Literal["auto", "standard_template", "preserve_original"] = "auto"


@router.get("/config")
def get_assistant_config(db: Session = Depends(get_db)):
    """Return D53 life domains, situation example chips, UI labels, and service promise."""
    return get_ui_config(db)


@router.get("/models")
def get_assistant_models():
    """Return available AI providers/models and default selection without secrets."""
    return _build_available_models()


@router.post("/feedback")
def post_card_feedback(body: FeedbackRequest, db: Session = Depends(get_db)):
    if not db.scalar(text("SELECT to_regclass('card_feedback') IS NOT NULL")):
        raise ProblemError(status=503, code="feedback_unavailable", detail="피드백 저장 경로가 준비되지 않았습니다.")
    exists = db.scalar(text("SELECT id FROM issue_matches WHERE id=:id"), {"id": body.match_id})
    if not exists:
        raise ProblemError(status=404, code="match_not_found", detail="대상 쟁점 카드를 찾을 수 없습니다.")
    fb_id = db.scalar(
        text("INSERT INTO card_feedback(match_id, kind) VALUES (:mid, :k) RETURNING id"),
        {"mid": body.match_id, "k": body.kind},
    )
    db.commit()
    return {"feedback_id": int(fb_id), "match_id": body.match_id, "kind": body.kind}


def _resolve_export_context(body: ExportPdfRequest, db: Session) -> dict[str, Any]:
    """Load session document text, source artifact path, doc_type_id, and effective playbook rules."""
    doc_text = (body.document_text or "").strip()
    resolved_artifact_id = str(body.artifact_id) if body.artifact_id is not None else ""
    doc_type_id = (body.doc_type_id or "").strip() or None
    role_code = "both"

    if body.session_id is not None:
        sess_row = rows(
            db,
            "SELECT document_text, document_evidence, document_type_id, role FROM session_schema_state "
            "WHERE session_id=:sid AND last_active_at > now() - interval '30 days' LIMIT 1",
            sid=body.session_id,
        ).first()
        if sess_row:
            if not doc_text:
                doc_text = str(sess_row["document_text"] or "").strip()
            if not resolved_artifact_id and isinstance(sess_row["document_evidence"], dict):
                resolved_artifact_id = str(sess_row["document_evidence"].get("source_artifact_id") or "").strip()
            if not doc_type_id and sess_row["document_type_id"]:
                doc_type_id = str(sess_row["document_type_id"]).strip()
            if sess_row["role"]:
                role_code = str(sess_row["role"]).strip()

    source_file_path: Path | None = None
    if resolved_artifact_id:
        art_row = rows(
            db,
            "SELECT storage_path FROM artifacts WHERE public_id=CAST(:aid AS uuid) LIMIT 1",
            aid=resolved_artifact_id,
        ).first()
        if art_row and art_row["storage_path"]:
            candidate = Path(str(art_row["storage_path"]))
            if candidate.is_file():
                source_file_path = candidate

    if not doc_text:
        raise ProblemError(
            status=422,
            code="missing_document_text",
            detail="PDF로 생성할 원본 계약서 텍스트를 찾을 수 없습니다.",
        )

    export_revisions = []
    for item in body.revisions:
        dumped = item.model_dump()
        cnote = str(dumped.pop("contradiction_note", "") or "").strip()
        if cnote:
            base_lb = str(dumped.get("legal_basis") or "").strip()
            dumped["legal_basis"] = f"{base_lb} | {cnote}" if base_lb and base_lb != "-" else cnote
        export_revisions.append(dumped)

    playbook_rules: list[dict[str, Any]] = []
    effective_dt = doc_type_id
    try:
        pb = load_effective_playbook(db, doc_type_id or "common", role=role_code, document=doc_text[:4000])
        playbook_rules = list(pb.get("rules") or ())
        if not effective_dt:
            effective_dt = str(pb.get("effective_doc_type_id") or "") or None
    except Exception:
        playbook_rules = []

    return {
        "doc_text": doc_text,
        "source_file_path": source_file_path,
        "doc_type_id": effective_dt,
        "role": role_code,
        "export_revisions": export_revisions,
        "export_additions": [item.model_dump() for item in body.additions],
        "export_cautions": [item.model_dump() for item in body.cautions],
        "playbook_rules": playbook_rules,
    }


@router.post("/verify-draft")
def verify_revised_draft(body: ExportPdfRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Run post-rewrite conflict & residual risk audit across modified/added and surviving contract clauses."""
    ctx = _resolve_export_context(body, db)
    applied = apply_contract_revisions(
        ctx["doc_text"],
        revisions=ctx["export_revisions"],
        additions=ctx["export_additions"],
    )
    report = verify_revised_contract_consistency(
        applied["revised_document"],
        tracked_items=applied["tracked_items"],
        doc_type_id=ctx["doc_type_id"],
        role=ctx["role"],
        playbook_rules=ctx["playbook_rules"],
    )
    tracked = applied["tracked_items"]
    report["tracked_summary"] = {
        "kept": sum(1 for x in tracked if x.get("status") == "kept"),
        "modified": sum(1 for x in tracked if x.get("status") == "modified"),
        "deleted": sum(1 for x in tracked if x.get("status") == "deleted"),
        "added": sum(1 for x in tracked if x.get("status") == "added"),
    }
    return report


@router.post("/export-docx")
def export_revised_contract_docx(body: ExportPdfRequest, db: Session = Depends(get_db)):
    """Generate editable Method-A Korean standard contract .docx populated with surviving, revised, and added terms."""
    ctx = _resolve_export_context(body, db)
    docx_bytes, meta = build_revised_contract_docx(
        ctx["doc_text"],
        doc_type_id=ctx["doc_type_id"],
        doc_type_name=body.doc_type_name or "계약서",
        revisions=ctx["export_revisions"],
        additions=ctx["export_additions"],
        summary_rows=body.summary_rows,
        playbook_rules=ctx["playbook_rules"],
    )
    safe_name = quote("checkon_표준양식_수정계약서.docx")
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": (
                f'attachment; filename="standard_revised_contract.docx"; filename*=UTF-8\'\'{safe_name}'
            ),
            "X-Checkon-Consistency": _consistency_header(meta["consistency"]),
            "Cache-Control": "no-store",
        },
    )


@router.post("/export-pdf")
def export_revised_contract_pdf(body: ExportPdfRequest, db: Session = Depends(get_db)):
    """Generate a single A4 Korean contract PDF (Method A standard template / original overlay + Tracked Check-Copy + Appendix)."""
    ctx = _resolve_export_context(body, db)
    pdf_bytes, consistency = build_revised_contract_pdf_with_report(
        ctx["doc_text"],
        doc_type_name=body.doc_type_name or "계약서",
        doc_type_id=ctx["doc_type_id"],
        role_label=body.role_label or "",
        revisions=ctx["export_revisions"],
        additions=ctx["export_additions"],
        cautions=ctx["export_cautions"],
        summary_rows=body.summary_rows,
        playbook_rules=ctx["playbook_rules"],
        include_diff_table=body.include_diff_table,
        include_tracked_copy=body.include_tracked_copy,
        export_mode=body.export_mode,
        source_file_path=ctx["source_file_path"],
    )
    safe_name = quote("checkon_수정_계약서_초안.pdf")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="revised_contract_draft.pdf"; filename*=UTF-8\'\'{safe_name}'
            ),
            "X-Checkon-Consistency": _consistency_header(consistency),
            "Cache-Control": "no-store",
        },
    )


def _serialize_packet_summaries(packets: list[dict]) -> list[dict]:
    return [
        {
            "type": packet["type"],
            "blocks": [
                {key: block[key] for key in ("kind", "title", "number", "categories", "note")}
                for block in packet["blocks"]
            ],
        }
        for packet in packets
    ]


def _resolve_auto_purpose(
    db: Session,
    doc_type: str | None,
    offered_purposes: dict[str, dict],
) -> str:
    chain = resolve_doc_type_chain(db, doc_type) or ([doc_type] if doc_type else [])
    schema_purpose = None
    matched_dt = doc_type or ""
    for dt in chain:
        schema_purpose = rows(
            db,
            "SELECT purpose_code FROM analysis_schemas WHERE document_type_id=:dt "
            "ORDER BY CASE WHEN purpose_code='common_info' THEN 1 ELSE 0 END LIMIT 1",
            dt=dt,
        ).first()
        if schema_purpose:
            matched_dt = dt
            break
    auto_purpose = (
        next((p for p, info in offered_purposes.items() if info.get("domain_type_id") in chain), None)
        or next((_DOC_TYPE_DEFAULT_PURPOSE[dt] for dt in chain if dt in _DOC_TYPE_DEFAULT_PURPOSE), None)
        or (schema_purpose["purpose_code"] if schema_purpose else None)
        or "risk_review"
    )
    if schema_purpose and not rows(
        db,
        "SELECT 1 FROM analysis_schemas WHERE document_type_id=:dt AND purpose_code=:p LIMIT 1",
        dt=matched_dt,
        p=auto_purpose,
    ).first():
        auto_purpose = schema_purpose["purpose_code"]
    return auto_purpose


def _persist_turn_state(
    db: Session,
    *,
    metadata: dict,
    state: dict,
    document: str | None,
    original_question: str,
    keywords: list[str],
    ignored: dict,
    search_question: str,
    history: list,
) -> None:
    document_clean = sanitize_pg_text(document) if document is not None else None
    db.execute(
        text("""INSERT INTO routing_decisions
            (session_id,turn_no,predicted_type,predicted_purpose,predicted_role,confidence,evidence,
             fallback_level,refiner_retries)
            VALUES (:sid,:turn,:hint,:purpose,:role,:confidence,CAST(:evidence AS jsonb),:level,:retries)"""),
        metadata,
    )
    db.execute(
        text("""UPDATE session_schema_state SET
            purpose_code=:current_purpose, role=:current_role, document_type_id=:hint,
            document_hash=:hash, document_text=:document, document_evidence=CAST(:evidence AS jsonb),
            question=:question, keywords=CAST(:keywords AS jsonb), filled_by=CAST(:filled AS jsonb),
            recent_turns=CAST(:history AS jsonb), ignored_fields=CAST(:ignored AS jsonb),
            refined_question=:refined_question, document_quality=:quality,
            asked_fields=CAST(:asked AS jsonb), turn_no=:turn, last_active_at=:now WHERE session_id=:sid"""),
        {
            **metadata,
            "current_purpose": state["purpose_code"],
            "current_role": state["role"],
            "hash": state["document_hash"],
            "document": document_clean,
            "question": sanitize_pg_text(original_question),
            "keywords": encode(keywords),
            "filled": encode(state["filled_by"]),
            "asked": encode(state["asked_fields"]),
            "ignored": encode(ignored),
            "refined_question": sanitize_pg_text(search_question),
            "quality": state["document_quality"],
            "history": encode(history),
            "now": datetime.now(timezone.utc),
        },
    )


def _build_source_preview(db: Session, artifact_id: UUID | str | None) -> dict | None:
    if not artifact_id:
        return None
    art_row = rows(
        db,
        "SELECT public_id, original_filename, media_type, storage_path FROM artifacts WHERE public_id=CAST(:aid AS uuid) LIMIT 1",
        aid=str(artifact_id),
    ).first()
    if not art_row or not art_row["storage_path"]:
        return None
    src_path = Path(art_row["storage_path"])
    ext = src_path.suffix.lower()
    kind = "image" if ext in {".png", ".jpg", ".jpeg"} else ("pdf" if ext == ".pdf" else "text")
    page_files = sorted(src_path.parent.glob("source_*.*"))
    page_count = len(page_files) if page_files else 1
    if kind == "pdf" and src_path.is_file():
        try:
            import pymupdf
            with pymupdf.open(src_path) as doc:
                page_count = max(1, min(len(doc), 50))
        except Exception:
            page_count = 1
        page_urls = [
            f"/api/v1/uploads/{art_row['public_id']}/preview?page={i}&render=png"
            for i in range(1, page_count + 1)
        ]
    else:
        page_urls = [
            f"/api/v1/uploads/{art_row['public_id']}/preview?page={i}"
            for i in range(1, page_count + 1)
        ]
    return {
        "artifact_id": str(art_row["public_id"]),
        "filename": str(art_row["original_filename"] or "원본 문서"),
        "media_type": str(art_row["media_type"] or "application/octet-stream"),
        "kind": kind,
        "preview_url": f"/api/v1/uploads/{art_row['public_id']}/preview",
        "page_urls": page_urls,
    }


def _iter_turn_events(request: Turn, db: Session):
    question = request.question.strip()
    if not question:
        raise ProblemError(status=422, code="empty_question", detail="질문 내용을 입력하세요.")
    selected_provider, selected_model, selected_adapter_cls = _resolve_model_adapter(
        request.ai_provider,
        request.ai_model,
    )
    use_default_qwen = (selected_provider == "qwen" and selected_model == get_settings().qwen_model)
    session_id = request.session_id or uuid4()
    if request.session_id is None:
        db.execute(text("INSERT INTO session_schema_state (session_id) VALUES (:sid)"), {"sid": session_id})
    state_row = rows(
        db,
        """SELECT * FROM session_schema_state WHERE session_id=:sid
           AND last_active_at > now() - interval '30 days' FOR UPDATE""",
        sid=session_id,
    ).first()
    if state_row is None:
        raise ProblemError(status=404, code="session_expired", detail="새 세션에서 다시 시작하세요.")
    state = dict(state_row)
    old_route = tuple(state[field] for field in FIELDS)
    turn = state["turn_no"] + 1
    purposes = {item["code"]: item for item in rows(db, "SELECT * FROM analysis_purposes ORDER BY code")}
    types = {item["code"]: item for item in rows(db, "SELECT * FROM document_types ORDER BY code")}
    aliases = {code: f"contract.{code}" for code in ("lease", "employment", "loan") if f"contract.{code}" in types}
    offered_types = {code: item for code, item in types.items() if code not in aliases}
    offered_purposes = {
        code: item for code, item in purposes.items() if code != "loan_repayment" or "repayment" not in purposes
    }
    allowed = {"purpose_code": purposes, "role": role_codes(types), "document_type_id": types}
    if any(field not in allowed or value not in allowed[field] for field, value in request.corrections.items()):
        raise ProblemError(status=422, code="invalid_correction", detail="등록된 목적, 유형 또는 역할을 선택하세요.")

    def update(field, value, source, evidence, *, explicit=False):
        if value is not None and value not in allowed[field]:
            return
        previous = state["filled_by"].get(field, "default")
        if (not explicit and PRIORITY[source] < PRIORITY[previous]) or (state[field] == value and previous == source):
            return
        db.execute(
            text("""INSERT INTO schema_history
                (session_id,field_name,old_value,new_value,filled_by,evidence)
                VALUES (:sid,:field,:old,:new,:source,:evidence)"""),
            {"sid": session_id, "field": field, "old": state[field], "new": value, "source": source, "evidence": evidence},
        )
        state[field] = value
        state["filled_by"][field] = source

    policies = list(rows(db, "SELECT * FROM clarify_policies ORDER BY priority_order"))
    policy_by_field = {policy["field_name"]: policy for policy in policies}
    signals = [item for item in rows(db, "SELECT * FROM document_type_signals") if item["document_type_id"] not in aliases]
    entities = list(rows(db, "SELECT * FROM legal_entities"))
    ignored = state["ignored_fields"]
    previous_event = rows(
        db, "SELECT fields FROM clarify_events WHERE session_id=:sid AND turn_no=:turn", sid=session_id, turn=turn - 1
    ).first()
    previous_card = previous_event["fields"] if previous_event else []

    def use_fallback(field):
        update(field, policy_by_field[field]["fallback_value"], "default", None)
        if field not in state["asked_fields"]:
            state["asked_fields"].append(field)

    document, document_quality = load_document(db, request)
    document_hash = hashlib.sha256(document.encode()).hexdigest() if document else state["document_hash"]
    has_new_document = bool(document and document_hash != state["document_hash"])
    if document:
        yield ("progress", {"percent": 24, "step": "parse", "label": "문서 유형 분류 및 조항 구조 분리 중…"})
        state["document_text"] = document
        state["document_hash"] = document_hash
        state["document_quality"] = document_quality
    document = state["document_text"]
    l1_key = {"sid": session_id, "document": document_hash or "", "purpose": "", "role": ""}
    prepared = {"packets": []}
    l1_hit = False
    if document:
        prepared = cache_get(db, l1_key, 1, "document-structure-v1")
        l1_hit = prepared is not None
        if prepared is None:
            prepared = prepare_document(document, signals, adapter_cls=selected_adapter_cls)
            cache_put(db, l1_key, 1, "document-structure-v1", prepared)
    if has_new_document:
        primary = max(prepared["packets"], key=lambda packet: packet["confidence"])
        detected_type = aliases.get(primary["type"], primary["type"])
        if detected_type in {None, "common", "contract"} and request.document_type_hint in offered_types:
            detected_type = aliases.get(request.document_type_hint, request.document_type_hint)
        state["document_evidence"] = {
            "confidence": primary["confidence"],
            "signals": primary["signals"],
            **({"source_artifact_id": str(request.artifact_id)} if request.artifact_id else {}),
        }
        update("document_type_id", detected_type, "llm", ", ".join(primary["signals"]))
        if "purpose_code" not in request.corrections:
            auto_purpose = _resolve_auto_purpose(db, detected_type, offered_purposes)
            if auto_purpose in purposes:
                update("purpose_code", auto_purpose, "llm", ", ".join(primary["signals"]) or (detected_type or "document"))
        valid_roles = set((types.get(detected_type) or {}).get("opposite_role") or ()) | {"both"}
        if state.get("role") and state["role"] not in valid_roles and "role" not in request.corrections:
            state["role"] = None
            state["filled_by"].pop("role", None)
    elif document and state["filled_by"].get("purpose_code") in (None, "default") and "purpose_code" not in request.corrections:
        doc_key = aliases.get(state["document_type_id"], state["document_type_id"]) or ""
        auto_purpose = _resolve_auto_purpose(db, doc_key, offered_purposes)
        if auto_purpose in offered_purposes:
            update("purpose_code", auto_purpose, "llm", doc_key or "document")
    previous_domain = state["document_type_id"]
    if previous_domain in {None, "common", "contract"}:
        previous_domain = purposes.get(state["purpose_code"], {}).get("domain_type_id")
    perspective = None
    if state["question"] and not (
        has_new_document or request.corrections or request.dont_know or request.clarify_response
    ):
        perspective = requested_perspective(question, types.get(aliases.get(previous_domain, previous_domain)))
        if perspective:
            update("role", perspective, "user_passive", question)
    metadata_only = bool(state["question"] and (request.corrections or request.dont_know or perspective))
    # Skip general Q&A question_refiner whenever reviewing a document (Python classifier + rules handle routing directly)
    skip_refine_for_doc = bool(document)
    original_question = state["question"] if metadata_only else question
    history = state["recent_turns"]
    refined, retries = (
        (None, 0) if (metadata_only or skip_refine_for_doc)
        else (
            refine(question, state, offered_purposes, offered_types, history)
            if use_default_qwen
            else refine(question, state, offered_purposes, offered_types, history, adapter_cls=selected_adapter_cls)
        )
    )
    keywords = state["keywords"] if metadata_only else []
    previous_choices = choose_options(
        previous_card, offered_purposes, offered_types, aliases.get(previous_domain, previous_domain),
        state["question"] or "", signals,
    )
    if request.clarify_response and request.corrections and any(
        field in previous_card
        and value not in previous_choices.get(field, [])
        and not (field == "role" and value == "both")
        for field, value in request.corrections.items()
    ):
        raise ProblemError(status=422, code="invalid_clarify_option", detail="카드에 표시된 선택지를 골라 주세요.")
    matched = {}
    if request.clarify_response and previous_card and not metadata_only:
        normalized = question.casefold()
        labels = {
            "purpose_code": {code: [item["label"], *item["keywords"]] for code, item in purposes.items()},
            "document_type_id": {code: [item["name"]] for code, item in types.items()},
            "role": {code: [code, *ROLE_NAMES.get(code, ())] for code in allowed["role"]},
        }
        model_values = {
            "purpose_code": refined.purpose_code if refined else None,
            "document_type_id": refined.document_hint if refined else None,
            "role": refined.role if refined and refined.role_confidence >= 0.6 else None,
        }
        for field in previous_card:
            matches = [
                code for code in previous_choices[field]
                if any(keyword.casefold() in normalized for keyword in labels[field][code] if keyword)
            ]
            if len(matches) == 1:
                matched[field] = matches[0]
            elif model_values[field] in previous_choices[field]:
                matched[field] = model_values[field]
            else:
                use_fallback(field)
    if refined:
        keywords = [word[:100] for word in refined.keywords]
        if "purpose_code" not in previous_card or not request.clarify_response:
            if refined.purpose_code != "common_info":
                update("purpose_code", refined.purpose_code, "llm", question)
        if refined.role and refined.role_confidence >= 0.6 and (
            "role" not in previous_card or not request.clarify_response
        ):
            update("role", refined.role, "llm", question)
        if refined.document_hint and not document and (
            "document_type_id" not in previous_card or not request.clarify_response
        ):
            update("document_type_id", refined.document_hint, "llm", question)
        for field, value in refined.schema_updates.items():
            evidence = refined.update_evidence.get(field, "").strip()
            if (
                field in FIELDS and evidence and evidence in question
                and (not request.clarify_response or field not in previous_card)
                and (field != "role" or refined.role_confidence >= 0.6)
            ):
                update(field, value, "user_passive", evidence)
    elif not metadata_only and (not request.clarify_response or "purpose_code" not in previous_card):
        expanded = {
            item["related_purpose"] for item in entities
            if any(term.casefold() in question.casefold() for term in (item["canonical"], *item["synonyms"]) if term)
        }
        matches = [
            (sum(keyword in question for keyword in item["keywords"]), code)
            for code, item in offered_purposes.items()
        ]
        matches = [(score + (code in expanded), code) for score, code in matches]
        if matches:
            score, code = max(matches)
            if score:
                update("purpose_code", code, "llm", question)

    for field, value in {**matched, **request.corrections}.items():
        update(field, value, "user_answer", value, explicit=field == "role" and field in request.corrections)
    if previous_card:
        answer_type = (
            "dontknow" if request.dont_know else
            "option" if request.clarify_response and request.corrections else
            "free_text" if request.clarify_response else "ignored"
        )
        db.execute(
            text("UPDATE clarify_events SET answer_type=:answer WHERE session_id=:sid AND turn_no=:turn"),
            {"sid": session_id, "turn": turn - 1, "answer": answer_type},
        )
        for field in previous_card:
            if request.dont_know:
                use_fallback(field)
                ignored.pop(field, None)
            elif answer_type == "ignored" and not state[field]:
                ignored[field] = ignored.get(field, 0) + 1
                if ignored[field] >= 2:
                    use_fallback(field)
            else:
                ignored.pop(field, None)

    purpose = state["purpose_code"] or "common_info"
    role = state["role"] or "both"
    hint = aliases.get(state["document_type_id"], state["document_type_id"])
    domain = purposes.get(purpose, {}).get("domain_type_id")
    effective_domain = hint if hint not in {None, "common", "contract"} else domain
    schema, fallback = resolve_schema(db, bool(document), hint, purpose, domain)
    clauses = extract_contract_clauses(document, prepared["packets"]) if document else []
    role_choices = build_role_choices(document, effective_domain or hint, types) if document else []
    doc_type_name = (types.get(effective_domain or hint or "") or {}).get("name") or "약관·계약서"
    document_overview = (
        {
            "document_type_id": effective_domain or hint,
            "document_type_name": doc_type_name,
            "clause_count": len(clauses),
            "clause_titles": [c["title"] for c in clauses[:20]],
            "signals": (state["document_evidence"] or {}).get("signals") or [],
            "party_labels": [choice["label"] for choice in role_choices if choice["code"] != "both"],
        }
        if document
        else None
    )

    role_explicit_now = (
        ("role" in request.corrections)
        or ("role" in matched)
        or bool(perspective)
        or bool(refined and refined.role and refined.role_confidence >= 0.6)
        or (not has_new_document and state["filled_by"].get("role") in ("user_answer", "user_passive"))
    )
    if document and request.select_role and not role_explicit_now and not request.dont_know:
        search_question = (
            (state["refined_question"] or original_question) if metadata_only
            else refined.refined_question if refined else original_question
        )
        db.execute(
            text("INSERT INTO clarify_events (session_id,turn_no,fields) VALUES (:sid,:turn,:fields)"),
            {"sid": session_id, "turn": turn, "fields": ["role"]},
        )
        metadata = {
            "purpose": purpose, "role": role, "hint": hint, "level": fallback, "retries": retries,
            "confidence": (state["document_evidence"] or {}).get("confidence"),
            "evidence": encode(state["document_evidence"]), "sid": session_id, "turn": turn,
        }
        _persist_turn_state(
            db,
            metadata=metadata,
            state=state,
            document=document,
            original_question=original_question,
            keywords=keywords,
            ignored=ignored,
            search_question=search_question,
            history=history,
        )
        understood_domain = infer_domain_3stage(
            db,
            combined_text="\n".join(p for p in (original_question, document) if p),
            document_type_id=hint,
            effective_domain=effective_domain,
            explicit_life_domain=request.life_domain_code,
            explicit_domain_code=request.domain_code,
        )
        db.commit()
        yield ("progress", {"percent": 100, "step": "done", "label": "문서 유형 및 역할 후보 파악 완료"})
        yield ("result", {
            "stage": "select_role",
            "session_id": session_id,
            "turn_no": turn,
            "mode": "document",
            "ai_model": {"provider": selected_provider, "model": selected_model},
            "document_overview": document_overview,
            "role_choices": role_choices,
            "role_focus_points": [],
            "document_summary": None,
            "must_follow_items": [],
            "guide_legal_bases": [],
            "contradiction_pairs": [],
            "legality_assessment": None,
            "clause_reviews": [],
            "answer": f"입력하신 문서를 {doc_type_name}({len(clauses)}개 조항)로 파악했습니다. 어느 계약 입장에서 요약하고 법적 쟁점을 검토할까요?",
            "claims": [],
            "sections": ["요약"],
            "citations": [],
            "risks": [],
            "packets": _serialize_packet_summaries(prepared["packets"]),
            "quality_note": None,
            "question_mode_note": None,
            "document_mode_note": None,
            "unconfirmed_facts": None,
            "consultation_note": None,
            "disclaimer": DISCLAIMER,
            "understood": {"purpose_code": purpose, "role": role, "document_type_id": hint, **understood_domain},
            "routing": {
                "purpose_code": purpose, "role": role, "document_type_id": hint,
                "confidence": metadata["confidence"], "evidence": state["document_evidence"],
                "fallback_level": fallback, "schema_type": schema.get("document_type_id"),
            },
            "missing_fields": ["role"],
            "cache_hit": False,
            "cache_levels": {"l1": l1_hit, "l2": False, "l3": False},
            "reanalysis": False,
            "clarify": {"role": [c["code"] for c in role_choices]},
            "options": {
                "purpose_code": {code: item["label"] for code, item in offered_purposes.items()},
                "role": sorted(allowed["role"]),
                "document_type_id": {code: item["name"] for code, item in offered_types.items()},
            },
        })
        return
    overlay = (
        resolve_role_overlay(
            db,
            (hint, schema.get("document_type_id")),
            schema.get("purpose_code"),
            role,
        )
        if (document and schema)
        else {}
    )

    search_question = (
        (state["refined_question"] or original_question) if metadata_only
        else refined.refined_question if refined else original_question
    )
    keywords = expand_entities(search_question, keywords, entities)
    cache_key = {**l1_key, "purpose": purpose, "role": role, "ai_provider": selected_provider, "ai_model": selected_model}
    cache_key["document"] += ":" + hashlib.sha256(
        encode([hint, search_question, keywords, state["document_quality"]]).encode()
    ).hexdigest()
    version = seed_version(db)
    answer_version = f"{version}:structured-sections-v31-open-semantic-guard"
    cached = cache_get(db, cache_key, 3, answer_version)
    l2_hit = False
    summary_segment_ids: list[int] = []
    if cached is None:
        yield ("progress", {"percent": 40, "step": "legal_lookup", "label": "관계 법령 근거 대조 중…"})
        shared_retriever = LegalRetriever(db)
        l2_key = {**cache_key, "role": ""}
        l2_version = version + ":clean-paths-v5-no-easylaw"
        l2 = cache_get(db, l2_key, 2, l2_version)
        l2_hit = l2 is not None
        if l2 is None:
            doc_easylaw = DOC_EASYLAW_DOMAINS.get(effective_domain or hint or "", ()) if document else ()
            easylaw_domains = doc_easylaw or infer_easylaw_domains(search_question, keywords, effective_domain)
            doc_queries = (
                list(dict.fromkeys([doc_type_name, *DOC_DOMAIN_QUERY_HINTS.get(effective_domain or hint or "", [])]))[:4]
                if document
                else [*keywords, search_question]
            )
            hits = shared_retriever.search_ordered(
                doc_queries,
                limit_per_tier=2 if document else 3,
                include_prec=not bool(document),
                include_easylaw=not bool(document),
                easylaw_limit=0 if document else 5,
                domain_hints=easylaw_domains,
                strict_easylaw_domain=bool(document and doc_easylaw),
                law_title_hints=DOC_LAW_TITLE_HINTS.get(
                    effective_domain or hint or "",
                    ("약관의 규제에 관한 법률", "민법") if document else (),
                ),
                exclude_criminal=bool(document),
            )
            citations = []
            summary_segment_ids = []
            for hit in hits:
                if document and hit.source_type == "easylaw":
                    continue
                verified = verify_quote(hit.segment_id, hit.text.strip()[:240], hit.text)
                if verified.verification_status == "verified":
                    citations.append({
                        "title": hit.title,
                        "path": format_legal_path(hit.path, hit.heading),
                        "quote": verified.quote,
                        "source_type": hit.source_type,
                        "source_url": hit.source_url,
                    })
                    if hit.source_type == "law":
                        summary_segment_ids.append(int(hit.segment_id))
            base_risks = []
            for index, packet in enumerate(prepared["packets"]):
                packet_schema = (
                    schema if index == 0 and len(prepared["packets"]) == 1
                    else resolve_schema(db, True, aliases.get(packet["type"], packet["type"]), purpose, domain)[0]
                )
                base_risks.extend(scan_blocks(packet["blocks"], packet_schema.get("risk_patterns", [])))
            l2 = {"citations": citations, "base_risks": base_risks[:30], "summary_segment_ids": summary_segment_ids}
            cache_put(db, l2_key, 2, l2_version, l2)
        citations = l2["citations"]
        summary_segment_ids = l2.get("summary_segment_ids", [])
        overlay_risks = []
        for packet in prepared["packets"]:
            packet_overlay = overlay
            if len(prepared["packets"]) > 1 and role != "both":
                packet_type = aliases.get(packet["type"], packet["type"])
                packet_schema, _ = resolve_schema(db, True, packet_type, purpose, domain)
                packet_overlay = resolve_role_overlay(
                    db,
                    (packet_type, packet_schema.get("document_type_id")),
                    packet_schema.get("purpose_code"),
                    role,
                )
            overlay_risks.extend(scan_blocks(packet["blocks"], packet_overlay.get("extra_risk_patterns", [])))
        role_pair = next(
            iter(types.get(effective_domain, {}).get("opposite_role", {}).items()),
            ("질문자 입장", "상대방 입장"),
        )
        # Document mode skips slow generic Q&A summarize()/semantic_review() LLMs; Stage 3~6 panels + 1 concise summary LLM handle everything
        if document:
            answer, claims = ("", [])
        elif use_default_qwen:
            answer, claims = summarize(
                original_question, citations, schema, overlay, role, False, role_pair,
                role_change=bool(l2_hit and metadata_only and role != "both" and state["role"] != old_route[1]),
            )
        else:
            answer, claims = summarize(
                original_question, citations, schema, overlay, role, False, role_pair,
                role_change=bool(l2_hit and metadata_only and role != "both" and state["role"] != old_route[1]),
                adapter_cls=selected_adapter_cls,
            )
        risks = (l2["base_risks"] + overlay_risks)[:30]
        if state["document_quality"] == "low":
            risks = [{**risk, "match": ""} for risk in risks]
        role_focus_points = (
            build_role_focus_points(
                effective_domain or hint,
                doc_type_name,
                role,
                schema=schema,
                overlay=overlay,
            )
            if document else []
        )
        domain_all_patterns = list(schema.get("risk_patterns", []))
        if document and (effective_domain or hint):
            for pat_dt in resolve_doc_type_chain(db, effective_domain or hint):
                for pat_row in rows(
                    db,
                    "SELECT risk_patterns FROM analysis_schemas WHERE document_type_id=:dt",
                    dt=pat_dt,
                ).all():
                    for pat_item in (pat_row["risk_patterns"] or ()):
                        if pat_item not in domain_all_patterns:
                            domain_all_patterns.append(pat_item)
        if document and role == "both" and (effective_domain or hint):
            for ov_dt in resolve_doc_type_chain(db, effective_domain or hint):
                for ov_row in rows(
                    db,
                    "SELECT extra_risk_patterns FROM role_overlays WHERE document_type_id=:dt",
                    dt=ov_dt,
                ).all():
                    for pat_item in (ov_row["extra_risk_patterns"] or ()):
                        if pat_item not in domain_all_patterns:
                            domain_all_patterns.append(pat_item)
        effective_playbook = (
            load_effective_playbook(db, effective_domain or hint, role=role, document=document)
            if document
            else {"effective_doc_type_id": effective_domain or hint, "rules": [], "slots": [], "templates": [], "rules_by_code": {}}
        )
        effective_review_doc_type = str(effective_playbook.get("effective_doc_type_id") or effective_domain or hint or "")
        for pb_rule in effective_playbook.get("rules") or ():
            if pb_rule.get("fallback_regex"):
                pat_item = {
                    "level": pb_rule.get("severity") or "warn",
                    "desc": pb_rule.get("topic_title") or pb_rule.get("action_title"),
                    "pattern": pb_rule["fallback_regex"],
                }
                if pat_item not in domain_all_patterns:
                    domain_all_patterns.append(pat_item)
        if document:
            yield ("progress", {"percent": 58, "step": "summary_ai", "label": "수치 교차검증 및 표준 Playbook 기준 정밀 분석 중…"})
        document_summary = (
            build_perspective_summary(
                document, clauses, role=role, doc_type_name=doc_type_name,
                doc_type_id=effective_review_doc_type or effective_domain or hint,
                overlay=overlay, risk_patterns=domain_all_patterns,
                adapter_cls=selected_adapter_cls, enable_llm=bool(citations or request.clarify_response),
                db_session=db,
            )
            if document else None
        )
        if document and document_summary and not answer:
            answer = str(document_summary.get("plain_summary") or document_summary.get("overview") or "")
        llm_ok = bool(document_summary and document_summary.get("generation_mode") == "llm_grounded")
        det_contra = (
            detect_cross_clause_contradictions(
                clauses,
                doc_type_id=effective_review_doc_type or effective_domain or hint,
                role=role,
            )
            if document
            else {"pairs": [], "by_clause": {}}
        )
        if document:
            yield ("progress", {"percent": 74, "step": "clause_review", "label": "표준 Playbook·조항 모순 및 독소 조항 전수 감사 중…"})
        playbook_findings = (
            run_unified_playbook_audit(
                clauses,
                role_label=role_label_ko(role),
                doc_type_name=doc_type_name,
                playbook=effective_playbook,
                adapter_cls=selected_adapter_cls,
                det_contra=det_contra,
                db_session=db,
            )
            if (document and llm_ok) else None
        )
        must_follow_items = (
            extract_must_follow_items(
                document, clauses, role, doc_type_name=doc_type_name,
                summary_box=(document_summary or {}).get("summary_box"),
                playbook=effective_playbook,
                playbook_findings=playbook_findings,
                det_contra=det_contra,
                adapter_cls=selected_adapter_cls,
                enable_llm=llm_ok,
                db_session=db,
            )
            if document else []
        )
        if document and document_summary and must_follow_items:
            sync_checkpoint_from_guides(document_summary, must_follow_items)
        guide_legal_bases = (
            build_guide_legal_bases(
                db, must_follow_items, doc_type_id=effective_review_doc_type or effective_domain or hint, retriever=shared_retriever,
            )
            if document else []
        )
        clause_reviews = (
            review_clauses_with_db(
                db, clauses, role=role, doc_type_id=effective_review_doc_type or effective_domain or hint,
                schema_patterns=domain_all_patterns,
                overlay_patterns=overlay.get("extra_risk_patterns", []),
                playbook=effective_playbook,
                playbook_findings=playbook_findings or (),
                det_contra=det_contra,
                adapter_cls=selected_adapter_cls,
                enable_llm=llm_ok,
                retriever=shared_retriever,
            )
            if document else []
        )
        contradiction_pairs = (
            merge_contradiction_pairs(clauses, must_follow_items, clause_reviews, det_contra)
            if document
            else []
        )
        legality_assessment = (
            build_legality_assessment(
                clause_reviews,
                role_label=role_label_ko(role),
                contradiction_pairs=contradiction_pairs,
            )
            if document else None
        )
        result = {
            "answer": answer,
            "claims": claims,
            "role_focus_points": role_focus_points,
            "document_summary": document_summary,
            "must_follow_items": must_follow_items,
            "guide_legal_bases": guide_legal_bases,
            "contradiction_pairs": contradiction_pairs,
            "legality_assessment": legality_assessment,
            "clause_reviews": clause_reviews,
            "sections": ["공통 요약", *role_pair, "양쪽 공통 주의"] if role == "both" else ["요약"],
            "citations": citations,
            "risks": risks,
            "quality_note": (
                "OCR로 읽은 조항은 원문과 대조해 주세요. 아래 법령 근거를 우선 확인하세요."
                if state["document_quality"] == "low" else None
            ),
            "packets": _serialize_packet_summaries(prepared["packets"]),
            "question_mode_note": (
                "관련 기준과 적용 조건을 함께 확인해 주세요."
                if not document and schema.get("question_mode_note") else None
            ),
            "document_mode_note": None,
            "unconfirmed_facts": None if document else "계약 내용과 구체적인 사실관계는 확인되지 않았습니다.",
            "consultation_note": (
                "이미 분쟁이 진행 중이라면 구체적인 대응과 기한은 법률 전문가에게 확인하세요."
                if any(word in original_question for word in ("소송", "분쟁", "고소", "소장", "내용증명")) else None
            ),
            "disclaimer": DISCLAIMER,
        }
        cache_put(db, cache_key, 3, answer_version, result)
    else:
        result = cached

    missing = [
        item["field_name"] for item in policies
        if not state[item["field_name"]] or state["filled_by"].get(item["field_name"]) == "default"
    ]
    if document:
        missing = [f for f in missing if f != "purpose_code"]
    ask = [field for field in missing if field not in state["asked_fields"]]
    ask = ["purpose_code", "role"] if ask and ask[0] == "purpose_code" and "role" in ask else ask[:1]
    if ask:
        db.execute(
            text("INSERT INTO clarify_events (session_id,turn_no,fields) VALUES (:sid,:turn,:fields)"),
            {"sid": session_id, "turn": turn, "fields": ask},
        )
    metadata = {
        "purpose": purpose, "role": role, "hint": hint, "level": fallback, "retries": retries,
        "confidence": (
            (state["document_evidence"] or {}).get("confidence") if document
            else refined.confidence if refined else None
        ),
        "evidence": encode(state["document_evidence"]), "sid": session_id, "turn": turn,
    }
    _persist_turn_state(
        db,
        metadata=metadata,
        state=state,
        document=document,
        original_question=original_question,
        keywords=keywords,
        ignored=ignored,
        search_question=search_question,
        history=history if metadata_only else [*history, {"question": question, "answer": result["answer"]}][-3:],
    )
    route_changed = old_route != tuple(state[field] for field in FIELDS) or has_new_document
    events = []
    if turn > 1 and old_route[1] != state["role"]:
        events.append("role_changed")
    if turn > 1 and route_changed and cached is None:
        events.append("reanalysis")
    if cached is not None:
        events.append("cache_hit")
    if l1_hit:
        events.append("l1_cache_hit")
    if l2_hit:
        events.append("l2_cache_hit")
    for event in events:
        db.execute(
            text("INSERT INTO pipeline_metrics_events (session_id,event_type) VALUES (:sid,:event)"),
            {"sid": session_id, "event": event},
        )

    db_flag = False
    if db.scalar(text("SELECT to_regclass('feature_flags') IS NOT NULL")):
        db_flag = bool(db.scalar(text("SELECT enabled FROM feature_flags WHERE key='issue_discovery_enabled'")))
    issue_enabled = get_settings().issue_discovery_enabled or db_flag
    issue_payload: dict = {}
    internal_analysis_id: int | None = None
    if issue_enabled:
        yield ("progress", {"percent": 90, "step": "assemble", "label": "쟁점 카드·수정 가이드 최종 조립 중…"})
        if get_settings().env == "production":
            issue_payload = issue_fallback_payload(reason="production_disabled")
        else:
            internal_analysis_id = ensure_turn_analysis(db, session_id, turn, original_question)
            issue_payload = run_issue_discovery(
                db,
                session_id=session_id,
                turn_no=turn,
                analysis_id=internal_analysis_id,
                question_text=original_question,
                document_text=document or "",
                document_quality=state["document_quality"] or "high",
                user_role=role,
                domain_hint=effective_domain,
                summary_segment_ids=summary_segment_ids,
                reuse_facts=metadata_only and not has_new_document,
                role_labels={code: ROLE_NAMES[code][0] for code in ROLE_NAMES},
                explicit_life_domain=request.life_domain_code,
                explicit_domain_code=request.domain_code,
            )
    if document and result.get("clause_reviews"):
        persist_clause_reviews(
            db,
            analysis_id=internal_analysis_id,
            session_id=session_id,
            document_hash=state["document_hash"] or "",
            evaluated_role=role,
            reviews=result["clause_reviews"],
        )
    understood_domain = issue_payload.pop("understood_domain", None) or infer_domain_3stage(
        db,
        combined_text="\n".join(p for p in (original_question, document or "") if p),
        document_type_id=hint,
        effective_domain=effective_domain,
        explicit_life_domain=request.life_domain_code,
        explicit_domain_code=request.domain_code,
    )
    effective_artifact_id = request.artifact_id or (
        (state.get("document_evidence") or {}).get("source_artifact_id")
        if isinstance(state.get("document_evidence"), dict)
        else None
    )
    source_preview = _build_source_preview(db, effective_artifact_id) if document else None

    db.commit()
    yield ("progress", {"percent": 100, "step": "done", "label": "계약서·법령 통합 검토가 완료되었습니다."})
    yield ("result", {
        **result,
        "stage": "reviewed" if document else "answer",
        "ai_model": {"provider": selected_provider, "model": selected_model},
        "document_text": document or None,
        "source_preview": source_preview,
        "document_overview": document_overview,
        "role_choices": role_choices,
        "session_id": session_id,
        "turn_no": turn,
        "mode": "document" if document else "question",
        **issue_payload,
        "understood": {"purpose_code": purpose, "role": role, "document_type_id": hint, **understood_domain},
        "routing": {
            "purpose_code": purpose, "role": role, "document_type_id": hint,
            "confidence": metadata["confidence"], "evidence": state["document_evidence"],
            "fallback_level": fallback, "schema_type": schema.get("document_type_id"),
        },
        "missing_fields": missing,
        "cache_hit": cached is not None,
        "cache_levels": {"l1": l1_hit, "l2": l2_hit, "l3": cached is not None},
        "reanalysis": turn > 1 and route_changed and cached is None,
        "clarify": choose_options(ask, offered_purposes, offered_types, effective_domain, original_question, signals),
        "options": {
            "purpose_code": {code: item["label"] for code, item in offered_purposes.items()},
            "role": sorted(allowed["role"]),
            "document_type_id": {code: item["name"] for code, item in offered_types.items()},
        },
    })


@router.post("/turns")
def create_turn(request: Turn, db: Session = Depends(get_db)):
    final_payload = None
    for event_type, payload in _iter_turn_events(request, db):
        if event_type == "result":
            final_payload = payload
    return final_payload


@router.post("/turns/stream")
def stream_turn(request: Turn, db: Session = Depends(get_db)):
    """Stream real-time step progress events followed by the final turn JSON over SSE."""
    def _event_stream():
        try:
            for event_type, payload in _iter_turn_events(request, db):
                encoded = json.dumps(jsonable_encoder(payload), ensure_ascii=False)
                yield f"event: {event_type}\ndata: {encoded}\n\n"
        except ProblemError as exc:
            err_payload = json.dumps(
                {"status": exc.status, "code": exc.code, "detail": exc.detail},
                ensure_ascii=False,
            )
            yield f"event: error\ndata: {err_payload}\n\n"
        except Exception as exc:
            err_payload = json.dumps(
                {"status": 500, "code": "stream_error", "detail": str(exc) or "분석 스트리밍 중 오류가 발생했습니다."},
                ensure_ascii=False,
            )
            yield f"event: error\ndata: {err_payload}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
