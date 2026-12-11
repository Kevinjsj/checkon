"""테스트 설정 및 공통 픽스처.

- 합성 픽스처(합성 XML, 합성 PDF, 합성 텍스트)만 사용한다.
- data/legal_raw는 절대 건드리지 않는다.
- 테스트 DB(paper_company_test)를 사용한다.
"""

from __future__ import annotations

import io
import os
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PageObject, PdfWriter
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from checkon.db import Base, get_db
from checkon.main import app
from checkon.models import Workspace
from checkon.settings import get_settings


@pytest.fixture(scope="session")
def test_engine():
    settings = get_settings()
    test_url = settings.test_database_url.get_secret_value().strip()
    if not test_url:
        # fallback to database_url with _test suffix
        base_url = settings.database_url.get_secret_value().strip()
        test_url = base_url.replace("/paper_company", "/paper_company_test")

    engine = create_engine(test_url, pool_pre_ping=True)
    # schema 준비 확인
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm;"))
        conn.execute(text("ALTER TABLE IF EXISTS legal_documents ADD COLUMN IF NOT EXISTS ingest_run_id UUID;"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_legal_documents_ingest_run_id ON legal_documents (ingest_run_id);"))
        conn.execute(text("ALTER TABLE IF EXISTS analysis_runs ADD COLUMN IF NOT EXISTS current_step VARCHAR(64);"))
        conn.execute(text("ALTER TABLE IF EXISTS analysis_runs ADD COLUMN IF NOT EXISTS model_name VARCHAR(100);"))
        conn.execute(text("ALTER TABLE IF EXISTS analysis_runs ADD COLUMN IF NOT EXISTS state JSONB;"))
        conn.execute(text("ALTER TABLE IF EXISTS analyses ADD COLUMN IF NOT EXISTS input_data JSONB;"))
        conn.execute(text(
            "ALTER TABLE IF EXISTS analysis_finalizations ADD COLUMN IF NOT EXISTS public_id UUID "
            "NOT NULL DEFAULT gen_random_uuid();"
        ))
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_analysis_finalizations_public_id "
            "ON analysis_finalizations (public_id);"
        ))
        conn.execute(text("ALTER TABLE IF EXISTS analysis_finalizations ADD COLUMN IF NOT EXISTS snapshot JSONB;"))
        conn.execute(text(
            "ALTER TABLE IF EXISTS analysis_finalizations ADD COLUMN IF NOT EXISTS withdrawn_at TIMESTAMPTZ;"
        ))
        conn.execute(text("ALTER TABLE IF EXISTS findings ADD COLUMN IF NOT EXISTS details JSONB;"))
        conn.execute(text("ALTER TABLE IF EXISTS citations ADD COLUMN IF NOT EXISTS quote TEXT;"))
        conn.execute(text(
            "ALTER TABLE IF EXISTS citations ADD COLUMN IF NOT EXISTS verification_status VARCHAR(16) "
            "NOT NULL DEFAULT 'pending';"
        ))
        conn.execute(text(
            "ALTER TABLE IF EXISTS search_chunks ADD COLUMN IF NOT EXISTS tsv tsvector "
            "GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED;"
        ))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_search_chunks_tsv ON search_chunks USING gin (tsv);"))
        conn.commit()
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(test_engine) -> Generator[Session, None, None]:
    SessionLocal = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    session = SessionLocal()

    # 기본 workspace 확인 및 생성
    ws = session.query(Workspace).filter_by(slug="local").first()
    if not ws:
        ws = Workspace(slug="local", name="Local Test Workspace")
        session.add(ws)
        session.commit()

    yield session

    session.close()
    # 테스트 데이터 정리
    with test_engine.connect() as conn:
        for tbl in reversed(Base.metadata.sorted_tables):
            if tbl.name != "workspaces":
                conn.execute(tbl.delete())
        conn.commit()


@pytest.fixture
def client(db_session: Session, test_engine, monkeypatch) -> Generator[TestClient, None, None]:
    from checkon import db as db_mod
    from checkon.api import uploads as uploads_mod

    test_factory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(db_mod, "get_sessionmaker", lambda: test_factory)
    monkeypatch.setattr(uploads_mod, "get_sessionmaker", lambda: test_factory)

    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        yield c
    app.dependency_overrides.clear()


# 합성 PDF 생성 픽스처
@pytest.fixture
def synthetic_text_pdf() -> bytes:
    """텍스트가 100자 이상 포함된 유효한 합성 PDF."""
    # reportlab 대신 pypdf의 기본 빈 페이지 및 텍스트 객체 또는 raw PDF 구문 활용
    # 최소한의 유효한 텍스트 PDF 바이트 생성
    # PDF 스트림에 BT /F1 12 Tf (Hello World 약관 본문...) ET 포함
    pdf_content = (
        b"%PDF-1.4\n"
        b"1 0 obj <</Type /Catalog /Pages 2 0 R>> endobj\n"
        b"2 0 obj <</Type /Pages /Kids [3 0 R] /Count 1>> endobj\n"
        b"3 0 obj <</Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources <</Font <</F1 5 0 R>>>>>> endobj\n"
        b"4 0 obj <</Length 180>> stream\n"
        b"BT\n"
        b"/F1 12 Tf\n"
        b"100 700 Td\n"
        b"(This is a synthetic legal terms and conditions document generated strictly for unit testing purposes. Article 1 General Provisions. All rights reserved. Minimum text requirement test.) Tj\n"
        b"ET\n"
        b"endstream\n"
        b"endobj\n"
        b"5 0 obj <</Type /Font /Subtype /Type1 /BaseFont /Helvetica>> endobj\n"
        b"xref\n"
        b"0 6\n"
        b"0000000000 65535 f \n"
        b"0000000009 00000 n \n"
        b"0000000058 00000 n \n"
        b"0000000115 00000 n \n"
        b"0000000244 00000 n \n"
        b"0000000475 00000 n \n"
        b"trailer <</Size 6 /Root 1 0 R>>\n"
        b"startxref\n"
        b"554\n"
        b"%%EOF\n"
    )
    return pdf_content


@pytest.fixture
def synthetic_empty_pdf() -> bytes:
    """텍스트가 없는 이미지/빈 페이지 합성 PDF."""
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture
def synthetic_encrypted_pdf() -> bytes:
    """암호가 설정된 합성 PDF."""
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret_pass")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()
