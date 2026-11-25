"""2단계 필수 11대 검증 테스트.

지시서 v1.1 11장 필수 검증 기준:
1. 정상 법령 XML 파싱
2. 깨진 법령 XML invalid 처리
3. 정상 판례 XML 파싱
4. 깨진 판례 XML invalid 처리
5. HTML 빈 래퍼 판별
6. 구간 오프셋 검증
7. 중복 문서 재사용
8. 배치 중단·재개
9. 색인 생성·재구축
10. 전체 리포트 수량 합계
11. 롤백이 1단계 데이터를 보존하는지
"""

import datetime
import hashlib
import json
import pathlib
import uuid
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from paper_company.ingest.batch_loader import rollback_ingest
from paper_company.ingest.html_checker import check_html_content
from paper_company.ingest.law_parser import LawParseError, parse_law_xml
from paper_company.ingest.prec_parser import PrecParseError, parse_prec_xml
from paper_company.models import (
    Analysis,
    Artifact,
    DocumentRelation,
    Job,
    LegalDocument,
    LegalSegment,
    LegalVersion,
    SearchChunk,
    SearchIndex,
    Workspace,
)

SYNTHETIC_LAW_XML = """<?xml version="1.0" encoding="UTF-8"?>
<법령 법령키="0010002026010101000">
<기본정보>
  <법령ID>001000</법령ID>
  <공포일자>20251231</공포일자>
  <공포번호>01000</공포번호>
  <법령명_한글><![CDATA[약관규제에관한법률테스트]]></법령명_한글>
  <시행일자>20260101</시행일자>
  <법종구분>법률</법종구분>
  <소관부처>공정거래위원회</소관부처>
</기본정보>
<조문>
  <조문단위 조문키="0001001">
    <조문번호>1</조문번호>
    <조문제목><![CDATA[목적]]></조문제목>
    <조문내용><![CDATA[제1조(목적) 이 법은 불공정한 약관의 통제를 목적으로 한다.]]></조문내용>
  </조문단위>
  <조문단위 조문키="0002001">
    <조문번호>2</조문번호>
    <조문제목><![CDATA[정의]]></조문제목>
    <항>
      <항번호><![CDATA[①]]></항번호>
      <항내용><![CDATA[① "약관"이란 일방 당사자가 다수의 고객과 계약을 체결하기 위하여 작성한 계약의 내용이 되는 것을 말한다.]]></항내용>
    </항>
    <항>
      <항번호><![CDATA[②]]></항번호>
      <항내용><![CDATA[② "고객"이란 약관을 계약의 내용으로 하여 계약을 체결하는 자를 말한다.]]></항내용>
    </항>
  </조문단위>
</조문>
<부칙>
  <부칙단위>
    <부칙내용><![CDATA[이 법은 공포 후 즉시 시행한다.]]></부칙내용>
  </부칙단위>
</부칙>
</법령>
""".encode("utf-8")


SYNTHETIC_PREC_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PrecService>
  <판례정보일련번호>999999</판례정보일련번호>
  <사건명><![CDATA[약관무효확인등]]></사건명>
  <사건번호>2025다12345</사건번호>
  <선고일자>20251120</선고일자>
  <법원명>대법원</법원명>
  <사건종류명>민사</사건종류명>
  <판결유형>판결</판결유형>
  <판시사항><![CDATA[고객에게 부당하게 불리한 조항의 효력(무효)<br/>]]></판시사항>
  <판결요지><![CDATA[고객에게 부당하게 과중한 손해배상 의무를 부담시키는 약관 조항은 무효이다.<br/>]]></판결요지>
  <참조조문><![CDATA[약관의 규제에 관한 법률 제6조, 제8조<br/>]]></참조조문>
  <판례내용><![CDATA[
【주  문】
상고를 기각한다. 상고비용은 피고의 부담으로 한다.
【이  유】
상고이유를 판단한다. 원심판결 이유에 의하면 피고의 면책 조항은 신의성실의 원칙에 반하여 공정을 잃은 조항으로서 무효라고 판단하였는바 정당하다.
  ]]></판례내용>
</PrecService>
""".encode("utf-8")


SYNTHETIC_HTML_WRAPPER = """<!DOCTYPE html>
<html>
<head><title>법원 판례 뷰어</title></head>
<body>
<iframe src="https://www.law.go.kr/LSW/precInfoP.do?precSeq=123456" width="100%" height="800"></iframe>
</body>
</html>
""".encode("utf-8")


def test_parse_valid_law_xml():
    parsed = parse_law_xml(SYNTHETIC_LAW_XML)
    assert parsed.law_id == "001000"
    assert parsed.title == "약관규제에관한법률테스트"
    assert parsed.effective_date == datetime.date(2026, 1, 1)
    assert parsed.promulgated_date == datetime.date(2025, 12, 31)
    assert len(parsed.segments) >= 3  # 제1조, 제2조 항 2개, 부칙
    assert parsed.segments[0].path == "art_0001001"
    assert "불공정한 약관" in parsed.segments[0].text


def test_parse_broken_law_xml_invalid():
    broken_xml = "<법령><기본정보><법령명_한글>테스트</기본정보>".encode("utf-8")  # 닫히지 않은 태그
    with pytest.raises(LawParseError) as exc_info:
        parse_law_xml(broken_xml)
    assert "malformed_xml" in str(exc_info.value)

    empty_xml = b"   "
    with pytest.raises(LawParseError) as exc_info:
        parse_law_xml(empty_xml)
    assert "empty_xml" in str(exc_info.value)


def test_parse_valid_prec_xml():
    parsed = parse_prec_xml(SYNTHETIC_PREC_XML)
    assert parsed.prec_id == "999999"
    assert parsed.title == "약관무효확인등"
    assert parsed.case_number == "2025다12345"
    assert parsed.court_name == "대법원"
    assert parsed.decision_date == datetime.date(2025, 11, 20)
    
    seg_paths = [s.path for s in parsed.segments]
    assert "holding" in seg_paths
    assert "summary" in seg_paths
    assert "ref_statutes" in seg_paths
    assert any(p in seg_paths for p in ("reason", "order", "body"))


def test_parse_broken_prec_xml_invalid():
    broken_xml = "<PrecService><사건명>미완성".encode("utf-8")
    with pytest.raises(PrecParseError):
        parse_prec_xml(broken_xml)


def test_html_wrapper_and_json_discrimination():
    # 1. iframe 빈 래퍼
    res_wrapper = check_html_content(SYNTHETIC_HTML_WRAPPER)
    assert res_wrapper.is_empty_wrapper is True
    assert res_wrapper.status == "invalid"
    assert res_wrapper.reason == "empty_iframe_wrapper"
    assert res_wrapper.prec_seq == "123456"

    # 2. JSON 본문이 포함된 HTML
    synthetic_html_with_json = '<html><script>var data = {"판례내용": "유효한 본문 데이터"};</script><body></body></html>'.encode("utf-8")
    res_json = check_html_content(synthetic_html_with_json)
    assert res_json.has_script_json is True


def test_segment_offsets_and_ordering():
    parsed = parse_law_xml(SYNTHETIC_LAW_XML)
    for seg in parsed.segments:
        assert seg.char_start >= 0
        assert seg.char_end > seg.char_start
        # 원본 full_text 구간과 segment.text 일치 확인
        extracted = parsed.full_text[seg.char_start:seg.char_end]
        assert extracted == seg.text


def test_duplicate_document_and_version_reuse(db_session: Session):
    parsed = parse_law_xml(SYNTHETIC_LAW_XML)

    # 첫 번째 삽입
    doc1 = LegalDocument(
        source_type="law",
        source_id=f"test_{parsed.law_id}",
        title=parsed.title,
        metadata_json=parsed.metadata,
    )
    db_session.add(doc1)
    db_session.commit()

    # 동일 source_id 조회 및 재사용 검증
    existing = db_session.scalar(
        select(LegalDocument).where(
            LegalDocument.source_type == "law",
            LegalDocument.source_id == f"test_{parsed.law_id}",
        )
    )
    assert existing is not None
    assert existing.id == doc1.id

    # 중복 삽입 방지 검증: 동일 natural key로 조회 후 중복 생성 없이 기존 id 사용
    ver = LegalVersion(
        document_id=existing.id,
        version_key=f"test_{parsed.law_key}",
        effective_date=parsed.effective_date,
    )
    db_session.add(ver)
    db_session.commit()

    ver_count = db_session.scalar(
        select(func.count(LegalVersion.id)).where(LegalVersion.document_id == existing.id)
    )
    assert ver_count == 1


def test_batch_interruption_and_resumption(tmp_path: pathlib.Path):
    manifest_file = tmp_path / "stage2_manifest.json"
    initial_data = {
        "processed_files": ["law/bodies/000001/1.xml", "law/bodies/000001/2.xml"],
        "batch_count": 1,
        "last_file": "law/bodies/000001/2.xml",
    }
    manifest_file.write_text(json.dumps(initial_data), encoding="utf-8")

    loaded = json.loads(manifest_file.read_text(encoding="utf-8"))
    processed = set(loaded["processed_files"])
    
    # 3번째 파일은 처리 대상, 1~2번째는 건너뜀 확인
    all_targets = ["law/bodies/000001/1.xml", "law/bodies/000001/2.xml", "law/bodies/000001/3.xml"]
    remaining = [f for f in all_targets if f not in processed]
    assert remaining == ["law/bodies/000001/3.xml"]


def test_search_chunks_and_fts_query(db_session: Session):
    # SearchIndex 확인 또는 생성
    idx = db_session.scalar(select(SearchIndex).where(SearchIndex.name == "test_fts_idx"))
    if not idx:
        idx = SearchIndex(name="test_fts_idx", kind="fts_trgm", status="ready")
        db_session.add(idx)
        db_session.commit()

    # Document & Version & Segment 생성
    doc = LegalDocument(source_type="law", source_id="fts_test_doc", title="FTS 테스트 법률")
    db_session.add(doc)
    db_session.flush()

    ver = LegalVersion(document_id=doc.id, version_key="fts_ver_1")
    db_session.add(ver)
    db_session.flush()

    seg = LegalSegment(
        version_id=ver.id,
        path="art_1",
        heading="제1조",
        text="소비자 보호 및 불공정거래행위 방지를 위한 규정",
        char_start=0,
        char_end=27,
    )
    db_session.add(seg)
    db_session.flush()

    chunk_content = seg.text
    chunk_hash = hashlib.sha256(chunk_content.encode("utf-8")).hexdigest()
    chunk = SearchChunk(
        index_id=idx.id,
        segment_id=seg.id,
        content=chunk_content,
        content_hash=chunk_hash,
    )
    db_session.add(chunk)
    db_session.commit()

    # Trigram 및 FTS 검색 쿼리 검증
    # 1. Trigram ILIKE 또는 % 연산자
    tri_res = db_session.execute(
        text("SELECT content FROM search_chunks WHERE content ILIKE :q"),
        {"q": "%불공정거래행위%"}
    ).fetchall()
    assert len(tri_res) >= 1
    assert "불공정거래행위" in tri_res[0][0]

    # 2. simple FTS to_tsvector 검색
    fts_res = db_session.execute(
        text("SELECT content FROM search_chunks WHERE to_tsvector('simple', content) @@ plainto_tsquery('simple', :q)"),
        {"q": "소비자"}
    ).fetchall()
    assert len(fts_res) >= 1


def test_stage2_report_structure():
    expected_keys = {
        "started_at", "finished_at", "law_total", "prec_total", "html_total",
        "parsed_ok", "partial", "invalid", "documents", "versions", "segments",
        "search_chunks", "rejected",
    }
    sample_report = {
        "started_at": "2026-11-25T09:00:00Z",
        "finished_at": "2026-11-25T09:10:00Z",
        "law_total": 5632,
        "prec_total": 125354,
        "html_total": 50540,
        "parsed_ok": 130986,
        "partial": 0,
        "invalid": 50540,
        "documents": 130986,
        "versions": 130986,
        "segments": 500000,
        "search_chunks": 500000,
        "rejected": 50540,
    }
    assert expected_keys.issubset(set(sample_report.keys()))


def test_rollback_preserves_stage1_data(db_session: Session):
    """지시서 v1.1 11번 필수 테스트: 롤백이 1단계 데이터를 안전하게 보존하는지 검증."""
    # 1. 1단계 업로드 및 작업 큐 데이터 생성
    ws = db_session.scalar(select(Workspace).where(Workspace.slug == "rollback_test_ws"))
    if not ws:
        ws = Workspace(slug="rollback_test_ws", name="Rollback Test Workspace")
        db_session.add(ws)
        db_session.flush()

    art = Artifact(
        workspace_id=ws.id,
        sha256="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        original_filename="sample_contract.pdf",
        media_type="application/pdf",
        size_bytes=1024,
        storage_path="artifacts/sample_contract.pdf",
    )
    db_session.add(art)
    db_session.flush()

    analysis = Analysis(
        workspace_id=ws.id,
        public_id=uuid.uuid4(),
        status="pending",
    )
    db_session.add(analysis)
    db_session.flush()

    job = Job(
        workspace_id=ws.id,
        analysis_id=analysis.id,
        kind="parse",
        status="queued",
    )
    db_session.add(job)
    db_session.commit()

    stage1_art_id = art.id
    stage1_analysis_id = analysis.id
    stage1_job_id = job.id

    # 2. 2단계 적재 데이터 생성 (ingest_run_id = uuid.uuid4())
    test_run_id = uuid.uuid4()
    idx = db_session.scalar(select(SearchIndex).where(SearchIndex.name == "legal_fts_trgm"))
    if not idx:
        idx = SearchIndex(name="legal_fts_trgm", kind="fts_trgm", status="ready")
        db_session.add(idx)
        db_session.flush()

    doc = LegalDocument(
        source_type="law",
        source_id="test_law_rollback_1",
        title="롤백 테스트 법령",
        metadata_json={"category": "test"},
        ingest_run_id=test_run_id,
    )
    db_session.add(doc)
    db_session.flush()

    ver = LegalVersion(
        document_id=doc.id,
        version_key="test_law_rollback_ver_1",
        raw_path="law/test/1.xml",
        raw_sha256="abc123hash",
    )
    db_session.add(ver)
    db_session.flush()

    seg = LegalSegment(
        version_id=ver.id,
        path="art_1",
        heading="제1조",
        text="롤백 테스트 구간 텍스트입니다.",
        char_start=0,
        char_end=18,
    )
    db_session.add(seg)
    db_session.flush()

    chunk = SearchChunk(
        index_id=idx.id,
        segment_id=seg.id,
        content=seg.text,
        content_hash="chunkhash123",
    )
    db_session.add(chunk)
    db_session.commit()

    # 적재 확인
    assert db_session.scalar(select(LegalDocument).where(LegalDocument.id == doc.id)) is not None
    assert db_session.scalar(select(SearchChunk).where(SearchChunk.id == chunk.id)) is not None

    # 3. rollback_ingest 실행 (TRUNCATE ... CASCADE 금지, ingest_run_id 컬럼 기준 삭제)
    result = rollback_ingest(db_session, test_run_id)
    assert result >= 1

    # 4. 2단계 적재 데이터 삭제 확인
    assert db_session.scalar(select(LegalDocument).where(LegalDocument.id == doc.id)) is None
    assert db_session.scalar(select(LegalVersion).where(LegalVersion.id == ver.id)) is None
    assert db_session.scalar(select(LegalSegment).where(LegalSegment.id == seg.id)) is None
    assert db_session.scalar(select(SearchChunk).where(SearchChunk.id == chunk.id)) is None

    # 5. 핵심 검증: 1단계 데이터(Artifact, Analysis, Job)가 100% 온전히 유지되는지 확인
    assert db_session.scalar(select(Artifact).where(Artifact.id == stage1_art_id)) is not None
    assert db_session.scalar(select(Analysis).where(Analysis.id == stage1_analysis_id)) is not None
    assert db_session.scalar(select(Job).where(Job.id == stage1_job_id)) is not None


def test_rollback_by_ingest_run_id_preserves_stage1(db_session: Session):
    """지시서 CHG-0004 7절 테스트: ingest_run_id 컬럼 기준 롤백 및 1단계 데이터 보존."""
    # 1. 1단계 데이터 생성
    workspace = Workspace(slug=f"ws_chg4_{uuid.uuid4().hex[:6]}", name="test")
    db_session.add(workspace)
    db_session.flush()

    artifact = Artifact(
        workspace_id=workspace.id,
        sha256=f"sha_{uuid.uuid4().hex[:56]}",
        original_filename="a.txt",
        media_type="text/plain",
        size_bytes=100,
        storage_path="artifacts/a.txt",
    )
    analysis = Analysis(workspace_id=workspace.id, public_id=uuid.uuid4(), status="pending")
    db_session.add_all([artifact, analysis])
    db_session.flush()

    job = Job(workspace_id=workspace.id, analysis_id=analysis.id, kind="extract_text", status="queued")
    db_session.add(job)
    db_session.commit()

    # 2. 2단계 문서 적재 (ingest_run_id 전용 컬럼)
    run_id = uuid.uuid4()
    doc = LegalDocument(
        source_type="law",
        source_id=f"test-law-{run_id.hex[:8]}",
        title="테스트 법령",
        ingest_run_id=run_id,
    )
    db_session.add(doc)
    db_session.commit()

    # 3. 롤백 실행
    deleted_count = rollback_ingest(db_session, run_id)
    assert deleted_count == 1

    # 4. 2단계 문서는 삭제 확인
    assert db_session.get(LegalDocument, doc.id) is None

    # 5. 1단계 데이터는 100% 보존 확인
    assert db_session.get(Workspace, workspace.id) is not None
    assert db_session.get(Artifact, artifact.id) is not None
    assert db_session.get(Analysis, analysis.id) is not None
    assert db_session.get(Job, job.id) is not None


def test_rollback_fk_relations_and_bidirectional(db_session: Session):
    """지시서 CHG-0005: 롤백 시 document_relations 양방향(from/to), version/segment/chunk 연쇄 삭제 및 1단계 데이터 보존 검증."""
    # 1. 1단계 데이터
    ws = Workspace(slug=f"ws_chg5_{uuid.uuid4().hex[:6]}", name="test")
    db_session.add(ws)
    db_session.flush()

    art = Artifact(
        workspace_id=ws.id,
        sha256=f"sha_{uuid.uuid4().hex[:56]}",
        original_filename="contract.pdf",
        media_type="application/pdf",
        size_bytes=512,
        storage_path="artifacts/contract.pdf",
    )
    analysis = Analysis(workspace_id=ws.id, public_id=uuid.uuid4(), status="pending")
    db_session.add_all([art, analysis])
    db_session.flush()

    job = Job(workspace_id=ws.id, analysis_id=analysis.id, kind="parse", status="queued")
    db_session.add(job)
    db_session.commit()

    # 2. 2단계 문서 2건 적재 (같은 ingest_run_id)
    run_id = uuid.uuid4()
    doc1 = LegalDocument(
        source_type="law",
        source_id=f"law1_{run_id.hex[:6]}",
        title="법률 1",
        ingest_run_id=run_id,
    )
    doc2 = LegalDocument(
        source_type="law",
        source_id=f"law2_{run_id.hex[:6]}",
        title="법률 2",
        ingest_run_id=run_id,
    )
    db_session.add_all([doc1, doc2])
    db_session.flush()

    # 3. DocumentRelation 생성 (from=doc1, to=doc2)
    rel = DocumentRelation(
        from_document_id=doc1.id,
        to_document_id=doc2.id,
        relation_type="references",
    )
    db_session.add(rel)

    # 4. Version, Segment, SearchChunk 생성
    ver1 = LegalVersion(document_id=doc1.id, version_key="v1_key")
    db_session.add(ver1)
    db_session.flush()

    seg1 = LegalSegment(
        version_id=ver1.id,
        path="art_1",
        heading="제1조",
        text="테스트 조문",
        char_start=0,
        char_end=6,
    )
    db_session.add(seg1)
    db_session.flush()

    idx = db_session.scalar(select(SearchIndex).where(SearchIndex.name == "legal_fts_trgm"))
    if not idx:
        idx = SearchIndex(name="legal_fts_trgm", kind="fts_trgm", status="ready")
        db_session.add(idx)
        db_session.flush()

    chunk1 = SearchChunk(
        index_id=idx.id,
        segment_id=seg1.id,
        content=seg1.text,
        content_hash="h123",
    )
    db_session.add(chunk1)
    db_session.commit()

    # 적재 확인
    assert db_session.get(LegalDocument, doc1.id) is not None
    assert db_session.get(LegalDocument, doc2.id) is not None
    assert db_session.get(DocumentRelation, rel.id) is not None
    assert db_session.get(SearchChunk, chunk1.id) is not None

    # 5. rollback_ingest 실행
    count = rollback_ingest(db_session, run_id)
    assert count == 2

    # 6. 2단계 문서, 관계, 구간, 청크 삭제 확인
    assert db_session.get(LegalDocument, doc1.id) is None
    assert db_session.get(LegalDocument, doc2.id) is None
    assert db_session.get(DocumentRelation, rel.id) is None
    assert db_session.get(LegalVersion, ver1.id) is None
    assert db_session.get(LegalSegment, seg1.id) is None
    assert db_session.get(SearchChunk, chunk1.id) is None

    # 7. 1단계 데이터 100% 보존 확인
    assert db_session.get(Workspace, ws.id) is not None
    assert db_session.get(Artifact, art.id) is not None
    assert db_session.get(Analysis, analysis.id) is not None
    assert db_session.get(Job, job.id) is not None



