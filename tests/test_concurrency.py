"""6. 낙관적 잠금 충돌 테스트."""

import pytest
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from paper_company.models import Artifact, Workspace


def test_optimistic_locking_conflict(test_engine, db_session: Session):
    # 두 개의 독립된 세션으로 동시 수정 시도
    with Session(test_engine) as sess1, Session(test_engine) as sess2:
        ws = sess1.query(Workspace).filter_by(slug="local").first()
        if not ws:
            ws = Workspace(slug="local", name="Local Workspace")
            sess1.add(ws)
            sess1.commit()
            ws = sess1.query(Workspace).filter_by(slug="local").first()
        art = Artifact(
            workspace_id=ws.id,
            sha256="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            original_filename="sample.txt",
            media_type="text/plain",
            size_bytes=100,
            storage_path="/tmp/sample.txt",
            extraction_status="pending",
        )
        sess1.add(art)
        sess1.commit()
        art_id = art.id

        # 세션 1과 세션 2가 같은 버전(version=1)의 레코드를 로드
        item1 = sess1.get(Artifact, art_id)
        item2 = sess2.get(Artifact, art_id)

        # 세션 1이 먼저 수정 및 커밋 (version -> 2)
        item1.extraction_status = "completed"
        sess1.commit()

        # 세션 2가 예전 version=1을 기준으로 수정 및 커밋 시도 -> StaleDataError 충돌 발생!
        item2.extraction_status = "failed"
        with pytest.raises(StaleDataError):
            sess2.commit()
