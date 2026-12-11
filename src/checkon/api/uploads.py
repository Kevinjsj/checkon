"""파일 업로드 API.

POST /api/v1/uploads
- 허용: .txt, 텍스트 PDF (최대 10MB, 최대 200페이지)
- 멱등성 (Idempotency-Key)
- 중복 파일(SHA-256) 재사용
- 비동기 처리: 202 Accepted + 작업 선점 큐(jobs) 등록
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from checkon.db import get_db, get_sessionmaker, sanitize_pg_text
from checkon.errors import ProblemError, problem_response
from checkon.ingest.extract import (
    UploadRejected,
    _normalize_ocr_korean,
    extract_text,
    sanitize_filename,
    validate_upload,
)
from checkon.models import (
    Analysis,
    AnalysisInput,
    ApiIdempotency,
    Artifact,
    Job,
    Workspace,
)
from checkon.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["uploads"])


def get_or_create_workspace(db: Session, slug: str = "local") -> Workspace:
    ws = db.scalars(select(Workspace).where(Workspace.slug == slug)).first()
    if ws is None:
        ws = Workspace(slug=slug, name="Local Workspace")
        db.add(ws)
        db.flush()
    return ws


def _persist_extracted_text(
    artifact: Artifact,
    analysis: Analysis | None,
    job: Job,
    *,
    text_body: str,
    ext_status: str,
    ext_error: str | None,
    ext_message: str | None,
    page_count: int | None,
) -> None:
    text_body = sanitize_pg_text(text_body)
    stored_parent = Path(artifact.storage_path).parent
    final_path = stored_parent / "extracted.txt"
    tmp_path = stored_parent / f"extracted.{uuid.uuid4().hex}.tmp"
    if ext_status != "failed":
        tmp_path.write_text(text_body, encoding="utf-8")
        os.replace(tmp_path, final_path)
        artifact.extracted_text_path = str(final_path)
    artifact.extraction_status = ext_status
    artifact.extraction_error = ext_error
    artifact.extraction_message = ext_message
    artifact.page_count = page_count if page_count is not None else artifact.page_count
    artifact.extracted_chars = len(text_body) if ext_status != "failed" else 0
    extracted_ok = ext_status in ("completed", "partial")
    if analysis is not None:
        analysis.status = "extracted" if extracted_ok else "failed"
    job.status = "completed" if extracted_ok else "failed"
    job.last_error = ext_error if not extracted_ok else None
    job.last_error_message = ext_message if not extracted_ok else None
    job.result = {
        "artifact_id": str(artifact.public_id),
        "extraction_status": artifact.extraction_status,
        "extracted_chars": artifact.extracted_chars or 0,
        "page_count": artifact.page_count,
    }


def _update_job_progress(job_id: int, progress_payload: dict[str, Any]) -> None:
    with get_sessionmaker()() as prog_db:
        job = prog_db.get(Job, job_id)
        if job is not None and job.status in ("queued", "running"):
            job.status = "running"
            job.result = progress_payload
            prog_db.commit()


def _run_extract_single_bg(
    artifact_id: int,
    analysis_id: int,
    job_id: int,
    extension: str,
    *,
    prefer_vision: bool = False,
    vision_model: str | None = None,
) -> None:
    settings = get_settings()
    with get_sessionmaker()() as db:
        artifact = db.get(Artifact, artifact_id)
        analysis = db.get(Analysis, analysis_id)
        job = db.get(Job, job_id)
        if not artifact or not job:
            return
        job.status = "running"
        db.commit()
        data = Path(artifact.storage_path).read_bytes()

    res = extract_text(
        data,
        extension,
        settings.max_pdf_pages,
        settings.min_extracted_chars,
        progress_cb=lambda done, total: _update_job_progress(
            job_id, {"stage": "ocr", "done_pages": done, "total_pages": total}
        ),
        prefer_vision=prefer_vision,
        vision_model=vision_model,
    )

    with get_sessionmaker()() as db:
        artifact = db.get(Artifact, artifact_id)
        analysis = db.get(Analysis, analysis_id)
        job = db.get(Job, job_id)
        if not artifact or not job:
            return
        _persist_extracted_text(
            artifact,
            analysis,
            job,
            text_body=res.text,
            ext_status=res.status,
            ext_error=res.error,
            ext_message=res.message,
            page_count=res.page_count,
        )
        job.finished_at = db.execute(select(func.now())).scalar_one()
        db.commit()


_PAGE_FOOTER_NUMBER_RES = (
    re.compile(r"^[-–—]\s*(\d{1,3})\s*[-–—]$"),
    re.compile(r"^(\d{1,3})\s*/\s*\d{1,3}\s*(?:쪽|페이지|p\.?)?$", re.IGNORECASE),
    re.compile(r"^(?:page|p\.?|페이지)\s*(\d{1,3})(?:\s*/\s*\d{1,3})?$", re.IGNORECASE),
    re.compile(r"^(\d{1,3})\s*(?:쪽|페이지)$"),
    re.compile(r"^[^\n]{2,45}\s*[|｜ㅣ]\s*(\d{1,2})\s*$"),
    re.compile(r"^(?!.*\d{4}\s*년)(?!.*\d+\s*(?:원|%|층|호|조|일))[^\n]{2,45}\s+(\d{1,2})\s*$"),
    re.compile(r"^(\d{1,2})$"),
)


def _extract_page_signals(orig_idx: int, text: str, total_pages: int) -> dict[str, Any]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    head = lines[:10]
    tail = lines[-15:] if len(lines) > 15 else lines
    head_text = "\n".join(head)
    head_top4 = "\n".join(head[:4])
    tail_text = "\n".join(tail)

    is_continuation_head = bool(
        re.search(r"^\s*계속(?:\s*[|｜ㅣ]|\s+서명|\s+특약|\s+조항|\s|$)|계속\s*[|｜ㅣ]\s*(?:서명|체결|본문)", head_top4, re.MULTILINE)
    )
    has_title = (not is_continuation_head) and any(
        len(ln) <= 38
        and not ln.startswith("계속")
        and re.search(r"(?:계약서|약정서|차용증|합의서|동의서|이용\s*약관|약관|확인서|지불\s*각서|각서)\s*(?:\([^)]{1,28}\))?\s*$", ln)
        for ln in head[:5]
    )
    has_preamble = bool(
        re.search(
            r"(?:1\.\s*당사자|당사자의\s*표시|계약\s*주체|계약을\s*체결한다|약정을\s*체결한다|\(이하\s*[“\"']|제\s*1\s*조\b)",
            head_text,
        )
    )

    art_nums = [int(m.group(1)) for m in re.finditer(r"(?m)^\s*제\s*(\d{1,3})\s*조\b", text)]
    sec_nums = [int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d{1,2})\.\s+\S", text) if 1 <= int(m.group(1)) <= 30]

    has_closing = bool(
        re.search(
            r"(?:서명\s*[:·]|날인|\(인\)|\(서명\)|서명란은|위와\s*같이\s*(?:체결|차용|합의)|이를\s*증명하기|계속\s*[|｜ㅣ]?\s*서명|서명\s*및\s*체결|각\s*\d+부씩\s*보관)",
            text,
        )
    )
    is_closing_only = bool((is_continuation_head or has_closing) and not art_nums and not sec_nums and not has_preamble)
    is_front = bool((has_title or has_preamble) and not is_continuation_head and not is_closing_only)

    explicit_page: int | None = None
    # Check bottom footer lines first, then top header lines so printed page numbers aren't masked
    candidates = lines[-3:] + lines[:2]
    max_sane = max(total_pages + 5, 50)
    for ln in candidates:
        for pat in _PAGE_FOOTER_NUMBER_RES:
            m = pat.match(ln)
            if m:
                num = int(m.group(1))
                if 1 <= num <= max_sane:
                    explicit_page = num
                    break
        if explicit_page is not None:
            break

    return {
        "orig_idx": orig_idx,
        "is_front": is_front,
        "has_title": has_title,
        "has_preamble": has_preamble,
        "art_nums": art_nums,
        "min_art": min(art_nums) if art_nums else None,
        "sec_nums": sec_nums,
        "min_sec": min(sec_nums) if sec_nums else None,
        "explicit_page": explicit_page,
        "is_closing_only": is_closing_only,
    }


def sort_contract_pages(entries: list[tuple[int, str]]) -> list[int]:
    """Order multi-page uploaded contract chunks logically (title/preamble -> articles 1..N -> closing/signature)."""
    if len(entries) <= 1:
        return [idx for idx, _ in entries]

    sigs = [_extract_page_signals(orig_idx, text, len(entries)) for orig_idx, text in entries]
    use_articles = sum(1 for s in sigs if s["min_art"] is not None) >= 2
    use_sections = (not use_articles) and sum(1 for s in sigs if s["min_sec"] is not None) >= 2

    def _key(sig: dict[str, Any]) -> tuple[int, int, int, int]:
        if sig["is_front"]:
            bucket = 0
        elif sig["is_closing_only"]:
            bucket = 2
        else:
            bucket = 1

        if use_articles:
            struct_no = sig["min_art"] if sig["min_art"] is not None else (0 if bucket == 0 else 9999)
        elif use_sections:
            struct_no = sig["min_sec"] if sig["min_sec"] is not None else (0 if bucket == 0 else 9999)
        else:
            struct_no = 0

        exp_no = sig["explicit_page"] if sig["explicit_page"] is not None else 9999
        if bucket == 0:
            return (0, 0 if sig["has_title"] else 1, struct_no, sig["orig_idx"])
        if bucket == 2:
            return (2, exp_no, sig["orig_idx"], 0)
        return (1, struct_no, exp_no, sig["orig_idx"])

    ordered = sorted(sigs, key=_key)
    return [int(s["orig_idx"]) for s in ordered]


def _reorder_batch_preview_files(batch_items: list[tuple[Path, str, int | None]], perm: list[int]) -> None:
    """Align on-disk source_00N preview files with logical sorted page order so UI preview matches."""
    if len(batch_items) != len(perm) or perm == list(range(len(batch_items))):
        return
    if any((pg or 1) > 1 for _, _, pg in batch_items):
        return
    # Ensure all paths live inside same artifact directory
    dirs = {p.parent for p, _, _ in batch_items}
    if len(dirs) != 1:
        return
    base_dir = next(iter(dirs))
    staged: list[tuple[Path, Path]] = []
    try:
        for new_idx, old_idx in enumerate(perm, 1):
            old_path, ext, _ = batch_items[old_idx]
            if not old_path.is_file():
                return
            tmp_path = base_dir / f"_tmp_sort_{new_idx:03d}{ext}"
            final_path = base_dir / f"source_{new_idx:03d}{ext}"
            old_path.rename(tmp_path)
            staged.append((tmp_path, final_path))
        for tmp_path, final_path in staged:
            tmp_path.rename(final_path)
    except Exception:
        pass


def _extract_batch_files(
    batch_items: list[tuple[Path, str, int | None]],
    job_id: int | None,
    *,
    max_pages: int,
    min_chars: int,
    prefer_vision: bool = False,
    vision_model: str | None = None,
) -> tuple[str, str, str | None, str | None, int]:
    total_files = len(batch_items)
    ordered_texts: list[str] = [""] * total_files
    total_pages = 0
    has_ocr_low = False

    def _run_one(item: tuple[Path, str, int | None]):
        path_obj, ext, known_pages = item
        return (
            extract_text(
                path_obj.read_bytes(),
                ext,
                max_pages,
                min_chars,
                prefer_vision=prefer_vision,
                vision_model=vision_model,
            ),
            known_pages,
        )

    if total_files <= 1:
        for idx, item in enumerate(batch_items):
            res, known_pages = _run_one(item)
            total_pages += res.page_count or known_pages or 1
            if res.status == "failed":
                continue
            if res.error == "ocr_low_quality":
                has_ocr_low = True
            if res.text.strip():
                ordered_texts[idx] = res.text.strip()
    else:
        workers = min(4, max(2, os.cpu_count() or 2), total_files)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_run_one, item): idx for idx, item in enumerate(batch_items)}
            done_cnt = 0
            for fut in as_completed(futs):
                idx = futs[fut]
                done_cnt += 1
                if job_id is not None:
                    _update_job_progress(
                        job_id, {"stage": "batch_extract", "done_files": done_cnt, "total_files": total_files}
                    )
                res, known_pages = fut.result()
                total_pages += res.page_count or known_pages or 1
                if res.status == "failed":
                    continue
                if res.error == "ocr_low_quality":
                    has_ocr_low = True
                if res.text.strip():
                    ordered_texts[idx] = res.text.strip()

    non_empty = [(idx, txt) for idx, txt in enumerate(ordered_texts) if txt]
    if len(non_empty) >= 2:
        sorted_indices = sort_contract_pages(non_empty)
        texts = [ordered_texts[idx] for idx in sorted_indices]
        if len(non_empty) == total_files:
            _reorder_batch_preview_files(batch_items, sorted_indices)
    else:
        texts = [txt for _, txt in non_empty]
    merged = "\n\n".join(texts)
    if not merged.strip():
        return ("failed", "", "batch_no_text", "업로드된 파일들에서 텍스트를 추출하지 못했습니다.", total_pages)
    if has_ocr_low:
        return ("partial", merged, "ocr_low_quality", "OCR로 읽은 내용은 원문과 대조해 주세요.", total_pages)
    if len(merged.strip()) < min_chars:
        return ("partial", merged, "text_too_short", f"추출된 텍스트가 {min_chars}자 미만입니다.", total_pages)
    return ("completed", merged, None, None, total_pages)


def _run_extract_batch_bg(
    artifact_id: int,
    analysis_id: int,
    job_id: int,
    batch_items: list[tuple[str, str, int | None]],
    *,
    prefer_vision: bool = False,
    vision_model: str | None = None,
) -> None:
    settings = get_settings()
    st_status, text_body, st_err, st_msg, total_pages = _extract_batch_files(
        [(Path(p), ext, pg) for p, ext, pg in batch_items],
        job_id,
        max_pages=settings.max_pdf_pages,
        min_chars=settings.min_extracted_chars,
        prefer_vision=prefer_vision,
        vision_model=vision_model,
    )
    with get_sessionmaker()() as db:
        artifact = db.get(Artifact, artifact_id)
        analysis = db.get(Analysis, analysis_id)
        job = db.get(Job, job_id)
        if not artifact or not job:
            return
        _persist_extracted_text(
            artifact,
            analysis,
            job,
            text_body=text_body,
            ext_status=st_status,
            ext_error=st_err,
            ext_message=st_msg,
            page_count=total_pages,
        )
        job.finished_at = db.execute(select(func.now())).scalar_one()
        db.commit()


@router.post("/uploads", status_code=status.HTTP_202_ACCEPTED)
async def upload_file(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile,
    sync: bool = Query(default=False),
    background: bool = Query(default=False),
    ai_provider: str | None = Query(default=None),
    ai_model: str | None = Query(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    settings = get_settings()
    prefer_vision = (ai_provider or "").strip().lower() == "gemini"
    vision_model = (ai_model or "").strip() or None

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
        stored_file_path.chmod(0o444)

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

    resp_status = status.HTTP_202_ACCEPTED
    resp_body: dict[str, Any] = {
        "analysis_id": str(analysis.public_id),
        "job_id": str(job.public_id),
        "status": "queued",
        "status_url": f"/api/v1/jobs/{job.public_id}",
    }

    upgrade_stale_ocr = bool(
        prefer_vision
        and artifact.extraction_error == "ocr_low_quality"
        and (val.extension in {".png", ".jpg", ".jpeg"} or val.extension == ".pdf")
    )
    if sync:
        if (
            artifact.extraction_status not in ("completed", "partial")
            or not artifact.extracted_text_path
            or upgrade_stale_ocr
        ):
            res = extract_text(
                content,
                val.extension,
                settings.max_pdf_pages,
                settings.min_extracted_chars,
                prefer_vision=prefer_vision,
                vision_model=vision_model,
            )
            _persist_extracted_text(
                artifact,
                analysis,
                job,
                text_body=res.text,
                ext_status=res.status,
                ext_error=res.error,
                ext_message=res.message,
                page_count=res.page_count,
            )
        else:
            cached_raw = Path(artifact.extracted_text_path).read_text(encoding="utf-8")
            _persist_extracted_text(
                artifact,
                analysis,
                job,
                text_body=_normalize_ocr_korean(cached_raw),
                ext_status=artifact.extraction_status,
                ext_error=artifact.extraction_error,
                ext_message=artifact.extraction_message,
                page_count=artifact.page_count,
            )

        extracted_ok = artifact.extraction_status in ("completed", "partial")
        resp_status = status.HTTP_200_OK
        resp_body.update({
            "status": job.status,
            "artifact_id": str(artifact.public_id),
            "extraction_status": artifact.extraction_status,
            "extracted_chars": artifact.extracted_chars or 0,
            "error_message": artifact.extraction_message if not extracted_ok else None,
        })
    elif background:
        if (
            artifact.extraction_status in ("completed", "partial")
            and artifact.extracted_text_path
            and not upgrade_stale_ocr
        ):
            analysis.status = "extracted"
            job.status = "completed"
            job.result = {
                "artifact_id": str(artifact.public_id),
                "extraction_status": artifact.extraction_status,
                "extracted_chars": artifact.extracted_chars or 0,
                "page_count": artifact.page_count,
            }
            resp_status = status.HTTP_200_OK
            resp_body.update({
                "status": "completed",
                "artifact_id": str(artifact.public_id),
                "extraction_status": artifact.extraction_status,
                "extracted_chars": artifact.extracted_chars or 0,
                "error_message": None,
            })
        else:
            background_tasks.add_task(
                _run_extract_single_bg,
                artifact.id,
                analysis.id,
                job.id,
                val.extension,
                prefer_vision=prefer_vision,
                vision_model=vision_model,
            )

    # 멱등성 키 기록 (background 진행 중 202만 제외, 기존 202/200 idempotency는 그대로 유지)
    if idempotency_key and (not background or resp_status == status.HTTP_200_OK):
        idem = ApiIdempotency(
            workspace_id=ws.id,
            idempotency_key=idempotency_key,
            method="POST",
            path="/api/v1/uploads",
            request_hash=req_hash,
            status="completed",
            response_status=resp_status,
            response_body=resp_body,
            job_id=job.id,
        )
        db.add(idem)

    db.commit()

    return JSONResponse(content=resp_body, status_code=resp_status)


@router.post("/uploads/batch", status_code=status.HTTP_202_ACCEPTED)
async def upload_files_batch(
    background_tasks: BackgroundTasks,
    files: list[UploadFile],
    sync: bool = Query(default=False),
    ai_provider: str | None = Query(default=None),
    ai_model: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """여러 페이지 이미지(.png/.jpg) 또는 계약 문서를 순서대로 합쳐 단일 분석 Artifact로 생성한다."""
    prefer_vision = (ai_provider or "").strip().lower() == "gemini"
    vision_model = (ai_model or "").strip() or None
    if not files:
        raise ProblemError(status=422, code="empty_files", detail="업로드할 파일을 1개 이상 선택하세요.")
    if len(files) > 50:
        raise ProblemError(status=422, code="too_many_files", detail="한 번에 최대 50개 파일까지 합쳐서 올릴 수 있습니다.")

    settings = get_settings()
    ws = get_or_create_workspace(db, slug=settings.default_workspace_slug)

    validated_parts: list[tuple[bytes, str, int | None]] = []
    combined_hash = hashlib.sha256()
    total_bytes = 0
    total_pages = 0
    first_safe = sanitize_filename(files[0].filename or "batch_upload")

    for idx, up in enumerate(files, 1):
        content = await up.read()
        raw_name = up.filename or f"page_{idx}"
        try:
            val = validate_upload(
                filename=raw_name,
                declared_type=up.content_type,
                data=content,
                max_bytes=settings.max_upload_bytes,
                max_pages=settings.max_pdf_pages,
            )
        except UploadRejected as exc:
            raise ProblemError(status=exc.status, code=exc.code, detail=exc.detail)
        total_bytes += len(content)
        if total_bytes > settings.max_upload_bytes * 2:
            raise ProblemError(
                status=413,
                code="file_too_large",
                detail=f"배치 전체 용량은 최대 {(settings.max_upload_bytes * 2) // (1024 * 1024)}MB입니다.",
            )
        total_pages += val.page_count or 1
        combined_hash.update(hashlib.sha256(content).digest())
        validated_parts.append((content, val.extension, val.page_count))

    batch_sha256 = combined_hash.hexdigest()
    existing_art = db.scalars(
        select(Artifact).where(
            Artifact.workspace_id == ws.id,
            Artifact.sha256 == batch_sha256,
        )
    ).first()

    art_uuid = existing_art.public_id if existing_art is not None else uuid.uuid4()
    storage_dir = (
        Path(existing_art.storage_path).parent
        if (existing_art is not None and existing_art.storage_path)
        else Path(settings.uploads_dir) / ws.slug / str(art_uuid)
    )
    storage_dir.mkdir(parents=True, exist_ok=True)
    for stale in storage_dir.glob("source_*.*"):
        stale.unlink(missing_ok=True)

    saved_items: list[tuple[str, str, int | None]] = []
    for idx, (content, ext, known_pages) in enumerate(validated_parts, 1):
        part_path = storage_dir / f"source_{idx:03d}{ext}"
        part_path.write_bytes(content)
        saved_items.append((str(part_path), ext, known_pages))

    batch_title = f"{first_safe} 외 {len(files) - 1}건" if len(files) > 1 else first_safe
    if existing_art is not None:
        artifact = existing_art
        artifact.original_filename = batch_title
        artifact.size_bytes = total_bytes
        artifact.page_count = total_pages
        artifact.storage_path = saved_items[0][0]
    else:
        artifact = Artifact(
            public_id=art_uuid,
            workspace_id=ws.id,
            sha256=batch_sha256,
            original_filename=batch_title,
            media_type="text/plain",
            size_bytes=total_bytes,
            page_count=total_pages,
            storage_path=saved_items[0][0],
            extraction_status="pending",
        )
        db.add(artifact)
    db.flush()

    analysis = Analysis(workspace_id=ws.id, title=batch_title, status="queued")
    db.add(analysis)
    db.flush()

    db.add(AnalysisInput(workspace_id=ws.id, analysis_id=analysis.id, artifact_id=artifact.id, role="terms"))
    job = Job(
        workspace_id=ws.id,
        analysis_id=analysis.id,
        kind="extract_text",
        status="queued",
        payload={"artifact_id": artifact.id, "analysis_id": analysis.id, "batch_count": len(files)},
    )
    db.add(job)
    db.flush()

    resp_status = status.HTTP_202_ACCEPTED
    resp_body: dict[str, Any] = {
        "analysis_id": str(analysis.public_id),
        "job_id": str(job.public_id),
        "status": "queued",
        "status_url": f"/api/v1/jobs/{job.public_id}",
    }

    if sync:
        st_status, text_body, st_err, st_msg, pages = _extract_batch_files(
            [(Path(p), ext, pg) for p, ext, pg in saved_items],
            None,
            max_pages=settings.max_pdf_pages,
            min_chars=settings.min_extracted_chars,
            prefer_vision=prefer_vision,
            vision_model=vision_model,
        )
        _persist_extracted_text(
            artifact,
            analysis,
            job,
            text_body=text_body,
            ext_status=st_status,
            ext_error=st_err,
            ext_message=st_msg,
            page_count=pages,
        )
        extracted_ok = artifact.extraction_status in ("completed", "partial")
        resp_status = status.HTTP_200_OK
        resp_body.update({
            "status": job.status,
            "artifact_id": str(artifact.public_id),
            "extraction_status": artifact.extraction_status,
            "extracted_chars": artifact.extracted_chars or 0,
            "error_message": artifact.extraction_message if not extracted_ok else None,
        })
    else:
        background_tasks.add_task(
            _run_extract_batch_bg,
            artifact.id,
            analysis.id,
            job.id,
            saved_items,
            prefer_vision=prefer_vision,
            vision_model=vision_model,
        )

    db.commit()
    return JSONResponse(content=resp_body, status_code=resp_status)


@router.get("/uploads/{artifact_id}/preview")
def preview_uploaded_file(
    artifact_id: uuid.UUID,
    page: int = Query(default=1, ge=1, le=50),
    render: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    """Serve stored original image/PDF/text inline for side-by-side original document inspection."""
    settings = get_settings()
    ws = get_or_create_workspace(db, slug=settings.default_workspace_slug)
    artifact = db.scalar(
        select(Artifact).where(Artifact.public_id == artifact_id, Artifact.workspace_id == ws.id)
    )
    if artifact is None or not artifact.storage_path:
        raise ProblemError(status=404, code="artifact_not_found", detail="원본 문서를 찾을 수 없습니다.")
    target = Path(artifact.storage_path)
    if page > 1 and target.suffix.lower() != ".pdf":
        paged = sorted(target.parent.glob(f"source_{page:03d}.*"))
        if paged:
            target = paged[0]
    if not target.is_file():
        raise ProblemError(status=404, code="artifact_file_missing", detail="원본 파일이 존재하지 않습니다.")
    if render == "png" and target.suffix.lower() == ".pdf":
        import pymupdf
        with pymupdf.open(target) as doc:
            idx = max(0, min(page - 1, len(doc) - 1))
            png_bytes = doc[idx].get_pixmap(dpi=150).tobytes("png")
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Content-Disposition": "inline", "Cache-Control": "private, max-age=3600"},
        )
    guessed = mimetypes.guess_type(str(target))[0]
    media_type = guessed or artifact.media_type or "application/octet-stream"
    return FileResponse(
        path=target,
        media_type=media_type,
        content_disposition_type="inline",
    )

