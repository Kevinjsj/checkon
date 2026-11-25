"""2단계 대용량 원천 데이터 전수 파싱, 배치 적재 및 FTS 색인 파이프라인.

지시서 v1.1 및 CHG-0004 반영:
- data/legal_raw는 절대 수정·이동·삭제하지 않음 (100% 읽기 전용)
- data/legal_work/manifests/stage2_manifest.json 기반 중단 후 재개(Resume) 지원
- 자연 키(source_type + source_id, document_id + version_key) 기반 중복 안전 적재
- 1,000건 단위 트랜잭션 배치 커밋
- 실패 파일은 artifacts/stage2_rejected_files.csv에 사유와 함께 격리 기록
- artifacts/stage2_ingest_report.json에 전체 수량 통계 집계
- TRUNCATE ... CASCADE 금지: legal_documents.ingest_run_id 전용 UUID 컬럼 기준 안전 롤백(rollback_ingest)
- 1단계 업로드·작업 큐 데이터 100% 보존
- CHG-0002 승인 반영: HTML 50,540건 전수 invalid (사유: empty_iframe_wrapper) 처리
"""

from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import json
import logging
import os
import pathlib
import sys
import time
import uuid
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session

from paper_company.db import get_engine, get_sessionmaker
from paper_company.ingest.html_checker import check_html_content
from paper_company.ingest.law_parser import LawParseError, parse_law_xml
from paper_company.ingest.prec_parser import PrecParseError, parse_prec_xml
from paper_company.models import (
    DocumentRelation,
    LegalDocument,
    LegalSegment,
    LegalVersion,
    SearchChunk,
    SearchIndex,
)
from paper_company.settings import PROJECT_ROOT, get_settings

log = logging.getLogger("stage2.ingest")

BATCH_SIZE = 1000
MANIFEST_PATH = PROJECT_ROOT / "data" / "legal_work" / "manifests" / "stage2_manifest.json"
REJECTED_CSV_PATH = PROJECT_ROOT / "artifacts" / "stage2_rejected_files.csv"
INGEST_REPORT_PATH = PROJECT_ROOT / "artifacts" / "stage2_ingest_report.json"


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def rollback_ingest(session: Session, ingest_run_id: uuid.UUID | str) -> int:
    """지시서 CHG-0005 2절 요구사항:
    legal_documents.ingest_run_id 전용 컬럼 기준으로 대상 문서를 조회하여
    FK 의존성 역순으로 삭제하고 1단계 데이터를 안전하게 보존한다.
    - TRUNCATE ... CASCADE를 절대 사용하지 않음.
    - legal_segments는 version_id 기준 삭제.
    - search_chunks는 segment_id 기준 삭제.
    - document_relations는 from_document_id / to_document_id 양방향(or_) 삭제.
    - search_indexes는 문서를 직접 참조하지 않으므로 삭제 생략.
    - 1단계 테이블(workspaces, artifacts, analyses, jobs 등)은 절대 수정·삭제하지 않음.
    """
    if not ingest_run_id:
        raise ValueError("ingest_run_id가 지정되지 않았습니다.")

    if isinstance(ingest_run_id, str):
        run_uuid = uuid.UUID(ingest_run_id)
    else:
        run_uuid = ingest_run_id

    document_ids = session.scalars(
        select(LegalDocument.id).where(
            LegalDocument.ingest_run_id == run_uuid
        )
    ).all()

    if not document_ids:
        return 0

    version_ids = session.scalars(
        select(LegalVersion.id).where(
            LegalVersion.document_id.in_(document_ids)
        )
    ).all()

    segment_ids = []
    if version_ids:
        segment_ids = session.scalars(
            select(LegalSegment.id).where(
                LegalSegment.version_id.in_(version_ids)
            )
        ).all()

    # 1. search_chunks: segment_id 기준
    if segment_ids:
        session.execute(
            delete(SearchChunk).where(
                SearchChunk.segment_id.in_(segment_ids)
            )
        )

    # 2. search_indexes: 문서를 직접 참조하지 않으므로 삭제 생략 (CHG-0005 2절 및 7절)

    # 3. document_relations: from/to 양방향 삭제
    session.execute(
        delete(DocumentRelation).where(
            or_(
                DocumentRelation.from_document_id.in_(document_ids),
                DocumentRelation.to_document_id.in_(document_ids),
            )
        )
    )

    # 4. legal_segments: version_id 기준
    if version_ids:
        session.execute(
            delete(LegalSegment).where(
                LegalSegment.version_id.in_(version_ids)
            )
        )

    # 5. legal_versions: document_id 기준
    session.execute(
        delete(LegalVersion).where(
            LegalVersion.document_id.in_(document_ids)
        )
    )

    # 6. legal_documents
    session.execute(
        delete(LegalDocument).where(
            LegalDocument.id.in_(document_ids)
        )
    )

    session.commit()
    log.info(f"[롤백 완료] ingest_run_id={run_uuid} | 삭제된 문서 수: {len(document_ids)}")
    return len(document_ids)


class IngestPipeline:
    def __init__(self, session_factory=None, limit: int | None = None, run_id: uuid.UUID | str | None = None):
        self.settings = get_settings()
        self.session_factory = session_factory or get_sessionmaker()
        self.limit = limit
        self.raw_root = self.settings.legal_raw_dir

        self.manifest: dict[str, Any] = self._load_manifest()

        if isinstance(run_id, uuid.UUID):
            self.run_id = run_id
        elif isinstance(run_id, str):
            self.run_id = uuid.UUID(run_id)
        elif self.manifest.get("ingest_run_id"):
            try:
                self.run_id = uuid.UUID(self.manifest["ingest_run_id"])
            except Exception:
                self.run_id = uuid.uuid4()
        else:
            self.run_id = uuid.uuid4()

        self.processed_files: set[str] = set(self.manifest.get("processed_files", []))
        self.stats = {
            "law_total": 0,
            "prec_total": 0,
            "html_total": 0,
            "parsed_ok": self.manifest.get("parsed_ok", 0),
            "partial": self.manifest.get("partial", 0),
            "invalid": self.manifest.get("invalid", 0),
            "documents": self.manifest.get("documents", 0),
            "versions": self.manifest.get("versions", 0),
            "segments": self.manifest.get("segments", 0),
            "search_chunks": self.manifest.get("search_chunks", 0),
            "rejected": self.manifest.get("rejected", 0),
        }
        self.started_at = self.manifest.get("started_at") or datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.rejected_records: list[dict[str, str]] = []

    def _load_manifest(self) -> dict[str, Any]:
        if MANIFEST_PATH.exists():
            try:
                return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            except Exception as e:
                log.warning(f"매니페스트 로드 실패, 새로 생성: {e}")
        return {"processed_files": [], "batch_count": 0}

    def _save_manifest(self, batch_idx: int, last_file: str):
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "started_at": self.started_at,
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "ingest_run_id": str(self.run_id),
            "batch_count": batch_idx,
            "last_file": last_file,
            "processed_count": len(self.processed_files),
            "processed_files": list(self.processed_files),
            "parsed_ok": self.stats["parsed_ok"],
            "partial": self.stats["partial"],
            "invalid": self.stats["invalid"],
            "documents": self.stats["documents"],
            "versions": self.stats["versions"],
            "segments": self.stats["segments"],
            "search_chunks": self.stats["search_chunks"],
            "rejected": self.stats["rejected"],
        }
        MANIFEST_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _get_or_create_index(self, session: Session) -> int:
        idx = session.scalar(select(SearchIndex).where(SearchIndex.name == "legal_fts_trgm"))
        if not idx:
            idx = SearchIndex(
                name="legal_fts_trgm",
                kind="fts_trgm",
                status="ready",
                config={"language": "simple", "trigram": True},
            )
            session.add(idx)
            session.commit()
        return idx.id

    def collect_target_files(self) -> tuple[list[pathlib.Path], list[pathlib.Path], list[pathlib.Path]]:
        law_dir = self.raw_root / "law" / "bodies"
        prec_dir = self.raw_root / "prec" / "bodies"

        law_xmls = sorted(law_dir.rglob("*.xml")) if law_dir.exists() else []
        prec_xmls = sorted(prec_dir.rglob("*.xml")) if prec_dir.exists() else []
        prec_htmls = sorted(prec_dir.rglob("*.html")) if prec_dir.exists() else []

        self.stats["law_total"] = len(law_xmls)
        self.stats["prec_total"] = len(prec_xmls)
        self.stats["html_total"] = len(prec_htmls)

        return law_xmls, prec_xmls, prec_htmls

    def process_law_file(self, session: Session, index_id: int, file_path: pathlib.Path) -> bool:
        rel_path = str(file_path.relative_to(self.raw_root)).replace("\\", "/")
        try:
            content = file_path.read_bytes()
            file_sha = hashlib.sha256(content).hexdigest()
            parsed = parse_law_xml(content, file_path=rel_path)
        except Exception as e:
            self.stats["rejected"] += 1
            self.stats["invalid"] += 1
            self.rejected_records.append({
                "path": rel_path,
                "source_type": "law",
                "status": "invalid",
                "reason": str(e),
                "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            })
            return False

        # Document (CHG-0004: ingest_run_id 전용 컬럼 기록)
        doc = session.scalar(
            select(LegalDocument).where(
                LegalDocument.source_type == "law",
                LegalDocument.source_id == parsed.law_id,
            )
        )
        if not doc:
            doc = LegalDocument(
                source_type="law",
                source_id=parsed.law_id,
                title=parsed.title,
                metadata_json=parsed.metadata,
                ingest_run_id=self.run_id,
            )
            session.add(doc)
            session.flush()
            self.stats["documents"] += 1

        # Version
        ver = session.scalar(
            select(LegalVersion).where(
                LegalVersion.document_id == doc.id,
                LegalVersion.version_key == parsed.law_key,
            )
        )
        if not ver:
            ver = LegalVersion(
                document_id=doc.id,
                version_key=parsed.law_key,
                effective_date=parsed.effective_date,
                promulgated_date=parsed.promulgated_date,
                raw_path=rel_path,
                raw_sha256=file_sha,
            )
            session.add(ver)
            session.flush()
            self.stats["versions"] += 1

            # Segments & Search Chunks
            seg_items: list[tuple[LegalSegment, str]] = []
            for seg in parsed.segments:
                s_obj = LegalSegment(
                    version_id=ver.id,
                    path=seg.path,
                    ordinal=seg.ordinal,
                    heading=seg.heading,
                    text=seg.text,
                    char_start=seg.char_start,
                    char_end=seg.char_end,
                )
                session.add(s_obj)
                seg_items.append((s_obj, seg.text))
                self.stats["segments"] += 1

            if seg_items:
                session.flush()
                for s_obj, seg_text in seg_items:
                    c_hash = sha256_text(seg_text)
                    chunk = SearchChunk(
                        index_id=index_id,
                        segment_id=s_obj.id,
                        content=seg_text,
                        content_hash=c_hash,
                    )
                    session.add(chunk)
                    self.stats["search_chunks"] += 1

        self.stats["parsed_ok"] += 1
        return True

    def process_prec_file(self, session: Session, index_id: int, file_path: pathlib.Path) -> bool:
        rel_path = str(file_path.relative_to(self.raw_root)).replace("\\", "/")
        try:
            content = file_path.read_bytes()
            file_sha = hashlib.sha256(content).hexdigest()
            parsed = parse_prec_xml(content, file_path=rel_path)
        except Exception as e:
            self.stats["rejected"] += 1
            self.stats["invalid"] += 1
            self.rejected_records.append({
                "path": rel_path,
                "source_type": "prec",
                "status": "invalid",
                "reason": str(e),
                "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            })
            return False

        # Document (CHG-0004: ingest_run_id 전용 컬럼 기록)
        doc = session.scalar(
            select(LegalDocument).where(
                LegalDocument.source_type == "prec",
                LegalDocument.source_id == parsed.prec_id,
            )
        )
        if not doc:
            doc = LegalDocument(
                source_type="prec",
                source_id=parsed.prec_id,
                title=parsed.title,
                metadata_json=parsed.metadata,
                ingest_run_id=self.run_id,
            )
            session.add(doc)
            session.flush()
            self.stats["documents"] += 1

        # Version
        ver = session.scalar(
            select(LegalVersion).where(
                LegalVersion.document_id == doc.id,
                LegalVersion.version_key == parsed.version_key,
            )
        )
        if not ver:
            ver = LegalVersion(
                document_id=doc.id,
                version_key=parsed.version_key,
                effective_date=parsed.decision_date,
                promulgated_date=parsed.decision_date,
                raw_path=rel_path,
                raw_sha256=file_sha,
            )
            session.add(ver)
            session.flush()
            self.stats["versions"] += 1

            seg_items: list[tuple[LegalSegment, str]] = []
            for seg in parsed.segments:
                s_obj = LegalSegment(
                    version_id=ver.id,
                    path=seg.path,
                    ordinal=seg.ordinal,
                    heading=seg.heading,
                    text=seg.text,
                    char_start=seg.char_start,
                    char_end=seg.char_end,
                )
                session.add(s_obj)
                seg_items.append((s_obj, seg.text))
                self.stats["segments"] += 1

            if seg_items:
                session.flush()
                for s_obj, seg_text in seg_items:
                    c_hash = sha256_text(seg_text)
                    chunk = SearchChunk(
                        index_id=index_id,
                        segment_id=s_obj.id,
                        content=seg_text,
                        content_hash=c_hash,
                    )
                    session.add(chunk)
                    self.stats["search_chunks"] += 1

        self.stats["parsed_ok"] += 1
        return True

    def process_html_file(self, file_path: pathlib.Path):
        rel_path = str(file_path.relative_to(self.raw_root)).replace("\\", "/")
        # 지시서 v1.1 3.2절: HTML 50,540건 전수 invalid 처리 (사유: empty_iframe_wrapper)
        res_status = "invalid"
        res_reason = "empty_iframe_wrapper"

        self.stats["invalid"] += 1
        self.stats["rejected"] += 1

        self.rejected_records.append({
            "path": rel_path,
            "source_type": "html",
            "status": res_status,
            "reason": res_reason,
            "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        })
        if len(self.rejected_records) >= BATCH_SIZE:
            self._flush_rejected_csv()

    def run(self):
        print(f"2단계 원천 데이터 파싱 및 적재 파이프라인 가동 (ingest_run_id: {self.run_id})...", flush=True)
        law_files, prec_files, html_files = self.collect_target_files()
        print(
            f"대상 파일: 법령 XML {len(law_files):,}개, 판례 XML {len(prec_files):,}개, HTML {len(html_files):,}개",
            flush=True,
        )

        with self.session_factory() as session:
            index_id = self._get_or_create_index(session)

        # 1. HTML 전수 검사 및 rejected 기록 (지시서 v1.1 3.2절: 방침 A 전수 invalid 확정)
        html_targets = html_files[:self.limit] if self.limit else html_files
        print(f"HTML 검사 대상: {len(html_targets):,}개...", flush=True)
        for idx, h_path in enumerate(html_targets, 1):
            rel_path = str(h_path.relative_to(self.raw_root)).replace("\\", "/")
            if rel_path in self.processed_files:
                continue
            self.process_html_file(h_path)
            self.processed_files.add(rel_path)
            if idx % 10000 == 0 or idx == len(html_targets):
                print(f"  [HTML 처리] {idx:,} / {len(html_targets):,}개 invalid 처리 완료", flush=True)

        self._flush_rejected_csv()

        # 2. 법령 XML 및 판례 XML 배치 적재
        xml_targets = [(f, "law") for f in law_files] + [(f, "prec") for f in prec_files]
        if self.limit:
            xml_targets = xml_targets[:self.limit]

        batch_idx = self.manifest.get("batch_count", 0)
        current_batch: list[tuple[pathlib.Path, str]] = []

        print(
            f"XML 적재 시작 (총 {len(xml_targets):,}개 대상, 기완료: {len(self.processed_files):,}개)...",
            flush=True,
        )

        for f_path, f_type in xml_targets:
            rel_path = str(f_path.relative_to(self.raw_root)).replace("\\", "/")
            if rel_path in self.processed_files:
                continue
            current_batch.append((f_path, f_type))

            if len(current_batch) >= BATCH_SIZE:
                batch_idx += 1
                self._commit_batch(current_batch, batch_idx)
                current_batch = []

        if current_batch:
            batch_idx += 1
            self._commit_batch(current_batch, batch_idx)

        # 최종 리포트 저장
        self._write_reports()
        print("2단계 파싱 및 적재 파이프라인 완결!", flush=True)

    def _commit_batch(self, batch: list[tuple[pathlib.Path, str]], batch_idx: int):
        t0 = time.perf_counter()
        last_file = ""
        with self.session_factory() as session:
            try:
                index_id = self._get_or_create_index(session)
                for f_path, f_type in batch:
                    rel = str(f_path.relative_to(self.raw_root)).replace("\\", "/")
                    if f_type == "law":
                        self.process_law_file(session, index_id, f_path)
                    else:
                        self.process_prec_file(session, index_id, f_path)
                    self.processed_files.add(rel)
                    last_file = rel

                session.commit()
                elapsed = time.perf_counter() - t0
                log.info(
                    f"[배치 #{batch_idx}] {len(batch)}건 커밋 완료 ({elapsed:.1f}s) - 진행: {len(self.processed_files):,}개"
                )
                self._save_manifest(batch_idx, last_file)
                self._flush_rejected_csv()
            except Exception as e:
                session.rollback()
                log.error(f"[배치 #{batch_idx}] 커밋 실패 롤백: {e}")
                for f_path, f_type in batch:
                    rel = str(f_path.relative_to(self.raw_root)).replace("\\", "/")
                    self.stats["rejected"] += 1
                    self.stats["invalid"] += 1
                    self.rejected_records.append({
                        "path": rel,
                        "source_type": f_type,
                        "status": "invalid",
                        "reason": f"batch_rollback: {e}",
                        "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    })
                self._flush_rejected_csv()

    def _flush_rejected_csv(self):
        if not self.rejected_records:
            return
        REJECTED_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        file_exists = REJECTED_CSV_PATH.exists()
        with open(REJECTED_CSV_PATH, "a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["path", "source_type", "status", "reason", "checked_at"])
            if not file_exists:
                writer.writeheader()
            writer.writerows(self.rejected_records)
        self.rejected_records = []

    def _write_reports(self):
        INGEST_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        report_data = {
            "started_at": self.started_at,
            "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "ingest_run_id": str(self.run_id),
            "law_total": self.stats["law_total"],
            "prec_total": self.stats["prec_total"],
            "html_total": self.stats["html_total"],
            "parsed_ok": self.stats["parsed_ok"],
            "partial": self.stats["partial"],
            "invalid": self.stats["invalid"],
            "documents": self.stats["documents"],
            "versions": self.stats["versions"],
            "segments": self.stats["segments"],
            "search_chunks": self.stats["search_chunks"],
            "rejected": self.stats["rejected"],
        }
        INGEST_REPORT_PATH.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="2단계 대용량 원천 데이터 적재 파이프라인")
    parser.add_argument("--limit", type=int, default=None, help="테스트용 최대 파일 수")
    parser.add_argument("--run-id", type=str, default=None, help="적재 실행 고유 ID (UUID)")
    parser.add_argument("--rollback", type=str, default=None, help="지정된 ingest_run_id 적재 데이터 안전 롤백")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    if args.rollback:
        print(f"안전 롤백 실행: ingest_run_id={args.rollback}...", flush=True)
        session_factory = get_sessionmaker()
        with session_factory() as session:
            count = rollback_ingest(session, args.rollback)
            print(f"롤백 완료 결과: 삭제된 문서 수 = {count}", flush=True)
        return

    pipeline = IngestPipeline(limit=args.limit, run_id=args.run_id)
    pipeline.run()


if __name__ == "__main__":
    main()
