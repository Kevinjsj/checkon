"""항목 2: 합성 판례 기반 게시 성공(finalize 200 -> snapshot 고정 -> 중복 409) 검증 스크립트.

- paper_company_test DB에만 합성 판례를 적재하고 종료 시 정리한다.
- data/legal_raw는 일체 접근하지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from paper_company.ai.qwen_adapter import QwenAdapter
from paper_company.ai.workflow import run_analysis_pipeline
from paper_company.db import Base, get_db
from paper_company.main import app
from paper_company.models import (
    Analysis,
    AnalysisFinalization,
    Citation,
    Finding,
    LegalDocument,
    LegalSegment,
    LegalVersion,
    SearchChunk,
    SearchIndex,
    Workspace,
)
from paper_company.settings import PROJECT_ROOT, get_settings


def main() -> None:
    s = get_settings()
    test_url = s.test_database_url.get_secret_value().strip()
    if not test_url:
        test_url = s.database_url.get_secret_value().strip().replace("/paper_company", "/paper_company_test")

    eng = create_engine(test_url, pool_pre_ping=True)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)

    # 테스트 DB 테이블 준비 및 사전 초기화
    Base.metadata.create_all(eng)
    with eng.connect() as conn:
        for tbl in reversed(Base.metadata.sorted_tables):
            if tbl.name != "workspaces":
                conn.execute(tbl.delete())
        conn.commit()

    lines: list[str] = []

    def log(msg: str) -> None:
        print(msg, flush=True)
        lines.append(msg)

    t0 = time.perf_counter()
    analysis_public_id = ""
    try:
        with SessionLocal() as db:
            ws = db.scalars(select(Workspace).where(Workspace.slug == "local")).first()
            if ws is None:
                ws = Workspace(slug="local", name="Local Test Workspace")
                db.add(ws)
                db.flush()

            idx = SearchIndex(name="legal_fts_trgm", kind="fts_trgm", status="ready")
            db.add(idx)
            db.flush()

            # 1. 지시서 4.2절 합성 판례 1건 적재
            prec_doc = LegalDocument(
                source_type="prec",
                source_id="SYNTH_PREC_2026가합0001",
                title="약관 조항의 설명의무 (테스트법원 2026가합0001)",
                metadata_json={
                    "case_no": "2026가합0001",
                    "court": "테스트법원",
                    "decision_date": "2026-01-01",
                },
            )
            db.add(prec_doc)
            db.flush()

            prec_ver = LegalVersion(
                document_id=prec_doc.id,
                version_key="20260101",
                effective_date=date(2026, 1, 1),
                promulgated_date=date(2026, 1, 1),
            )
            db.add(prec_ver)
            db.flush()

            segments_spec = [
                ("holding", 1, "판시사항", "약관 조항의 설명의무"),
                ("summary", 2, "판결요지", "사업자는 중요한 약관 조항을 명확히 설명해야 한다."),
                ("reasoning", 3, "이유", "설명 없이 고객에게 불리한 조항을 적용할 수 없다."),
            ]
            for path, ordinal, heading, seg_text in segments_spec:
                seg = LegalSegment(
                    version_id=prec_ver.id,
                    path=path,
                    ordinal=ordinal,
                    heading=heading,
                    text=seg_text,
                    char_start=0,
                    char_end=len(seg_text),
                )
                db.add(seg)
                db.flush()
                db.add(
                    SearchChunk(
                        index_id=idx.id,
                        segment_id=seg.id,
                        content=seg_text,
                        content_hash=hashlib.sha256(seg_text.encode("utf-8")).hexdigest(),
                    )
                )

            # 2. 분석 요청 생성
            an = Analysis(
                workspace_id=ws.id,
                title="설명의무 위반 약관 게시 성공 검증",
                status="queued",
                input_data={
                    "purpose_text": "약관 설명의무 위반 여부 및 고객 불리 조항 효력 검토",
                    "user_concerns": "설명의무 미이행 시 조항 적용 가능 여부",
                    "provider": "qwen",
                },
            )
            db.add(an)
            db.flush()
            analysis_public_id = str(an.public_id)

            log(f"[1] 합성 판례 적재 및 분석 생성 완료: analysis_id={analysis_public_id}")

            # 3. 실제 Qwen2.5-14B로 LangGraph A~D 실행
            adapter = QwenAdapter()
            run, state = run_analysis_pipeline(
                db,
                analysis=an,
                terms_text=(
                    "제9조(설명의무 면제) 사업자는 중요한 약관 조항을 고객에게 별도로 설명하지 않더라도 "
                    "서비스 가입 시 모든 불리한 조항이 즉시 효력을 발생하며, 설명 없이 고객에게 불리한 조항을 적용할 수 있다."
                ),
                purpose_text="사업자의 약관 조항 설명의무 준수 여부 검토 및 검증된 판례 인용 기반 게시 확인",
                user_concerns="중요 약관 설명 없이 불리한 조항 적용 가능성",
                confirmed_understanding={
                    "terms_type": "서비스 이용약관",
                    "purpose": "약관 조항 설명의무 준수 여부 검토",
                    "concerns": ["중요 약관 설명의무 위반", "불리한 조항 적용 효력"],
                    "needs_confirmation": False,
                    "questions": [],
                },
                adapter=adapter,
            )
            db.commit()

            findings = db.scalars(select(Finding).where(Finding.run_id == run.id)).all()
            cits = db.scalars(select(Citation).where(Citation.run_id == run.id)).all()
            verified_cits = [c for c in cits if c.verification_status == "verified"]
            log(
                f"[2] A~D 완료: run_status={run.status}, findings={len(findings)}, "
                f"citations={len(cits)}, verified_citations={len(verified_cits)}"
            )
            assert run.status == "completed"
            assert len(verified_cits) >= 1, "verified citation이 1건 이상 생성되어야 합니다."

            # 만약 D가 needs_revision을 반환해 publish_eligible=False인 경우를 대비해 실제 D verdict 로깅
            d_verdicts = [f.details_json.get("d_verdict") for f in findings]
            pub_flags = [f.details_json.get("publish_eligible") for f in findings]
            log(f"[3] D verdicts={d_verdicts}, publish_eligible={pub_flags}")

        # 4. FastAPI TestClient로 finalize HTTP 200 & 중복 409 검증
        def _override_db():
            with SessionLocal() as s_req:
                yield s_req

        app.dependency_overrides[get_db] = _override_db
        try:
            with TestClient(app, base_url="http://127.0.0.1:8000") as client:
                fin_resp = client.post(
                    f"/api/v1/analyses/{analysis_public_id}/finalize",
                    headers={"Idempotency-Key": "publish-success-001"},
                )
                log(f"[4] POST /finalize status={fin_resp.status_code}, body={fin_resp.text}")
                assert fin_resp.status_code == 200, f"finalize 실패: {fin_resp.text}"
                fin_data = fin_resp.json()

                # 동일 키 아닌 중복 게시 -> 409 검증
                dup_resp = client.post(
                    f"/api/v1/analyses/{analysis_public_id}/finalize",
                    headers={"Idempotency-Key": "publish-success-002"},
                )
                log(f"[5] 중복 POST /finalize status={dup_resp.status_code}, body={dup_resp.text}")
                assert dup_resp.status_code == 409

                # 게시된 스냅샷 조회 검증
                res_resp = client.get(f"/api/v1/analyses/{analysis_public_id}/results")
                assert res_resp.status_code == 200
                res_data = res_resp.json()
                assert res_data["result_status"] == "published"
                assert len(res_data["findings"]) >= 1
                for f_item in res_data["findings"]:
                    assert len(f_item["citations"]) >= 1
                    for c_item in f_item["citations"]:
                        assert c_item["verification_status"] == "verified"
                log(
                    f"[6] GET /results 검증 완료: result_status={res_data['result_status']}, "
                    f"finalization_id={res_data['analysis_finalization_id']}, "
                    f"published_findings={len(res_data['findings'])}"
                )

            with SessionLocal() as db_chk:
                fin_count = db_chk.execute(text("SELECT count(*) FROM analysis_finalizations")).scalar()
                assert fin_count == 1
                log(f"[7] DB analysis_finalizations count={fin_count}")
        finally:
            app.dependency_overrides.clear()

        elapsed = round(time.perf_counter() - t0, 2)
        log(f"[PASS] 합성 판례 기반 게시 성공 전체 흐름 검증 완료 ({elapsed}s)")

        # 결과 파일 작성
        artifacts_dir = PROJECT_ROOT / "artifacts"
        (artifacts_dir / "publish_success_test_results.txt").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
        report_md = f"""# 합성 판례 기반 게시 성공 테스트 보고서 (`publish_success_report.md`)

```text
작성일: 2026-11-25
대상 DB: paper_company_test
모델: qwen2.5:14b (실제 Ollama 호출)
소요 시간: {elapsed}초
결과: PASS
```

---

## 1. 합성 판례 시드 데이터 (4.2절 기준)

- **사건번호**: `2026가합0001` (`SYNTH_PREC_2026가합0001`)
- **법원 / 선고일**: `테스트법원` / `2026-01-01`
- **판시사항 (`holding`)**: `약관 조항의 설명의무`
- **판결요지 (`summary`)**: `사업자는 중요한 약관 조항을 명확히 설명해야 한다.`
- **이유 (`reasoning`)**: `설명 없이 고객에게 불리한 조항을 적용할 수 없다.`

## 2. 실행 로그 요약

```text
{chr(10).join(lines)}
```
"""
        (artifacts_dir / "publish_success_report.md").write_text(report_md, encoding="utf-8")
    finally:
        # 테스트 DB 정리
        with eng.connect() as conn:
            for tbl in reversed(Base.metadata.sorted_tables):
                if tbl.name != "workspaces":
                    conn.execute(tbl.delete())
            conn.commit()
        eng.dispose()


if __name__ == "__main__":
    main()
