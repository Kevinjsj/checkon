"""Smoke checks for integrated design paths in a migrated test database."""

import io
from datetime import timedelta
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from checkon.ai.retriever import LegalRetriever
from checkon.api import assistant
from checkon.ingest import easylaw
from checkon.ingest.extract import extract_text

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture
def migrated(client, db_session, monkeypatch):
    if not db_session.scalar(text("SELECT to_regclass('legal_entities') IS NOT NULL")):
        pytest.skip("Apply the integrated migrations to the dedicated test database first.")
    monkeypatch.setattr(assistant, "refine", lambda *args: (None, 1))
    yield client, db_session


def send(client, **body):
    response = client.post("/api/v1/assistant/turns", json={"question": "도와줘", **body})
    assert response.status_code == 200, response.json()
    return response.json()


def test_ignore_twice_and_anonymize(migrated):
    client, db = migrated
    first = send(client)
    assert (first["routing"]["purpose_code"], first["routing"]["role"], first["routing"]["fallback_level"]) == (
        "common_info", "both", 3,
    )
    sid = first["session_id"]
    second = send(client, session_id=sid, question="다른 질문")
    third = send(client, session_id=sid, question="추가 질문")
    assert second["clarify"].keys() == {"role", "purpose_code"}
    assert "purpose_code" not in third["clarify"] and "role" not in third["clarify"]
    fourth = send(client, session_id=sid, question="퇴직금이 궁금해요")
    assert fourth["routing"]["schema_type"] == "contract.employment"
    assert fourth["routing"]["fallback_level"] == 2
    db.execute(text("UPDATE session_schema_state SET last_active_at=now()-:age WHERE session_id=:sid"),
               {"sid": sid, "age": timedelta(days=31)})
    assert db.scalar(text("SELECT purge_expired_sessions()")) >= 1
    assert db.scalar(text("SELECT count(*) FROM analysis_cache WHERE session_id=:sid"), {"sid": sid}) == 0
    assert db.scalar(text("""SELECT count(*) FROM clarify_events
        WHERE session_hash=encode(sha256(CAST(:sid AS text)::bytea),'hex') AND session_id IS NULL"""),
        {"sid": sid}) >= 2
    db.rollback()


def test_document_switch_role_cache_and_seed_update(migrated, monkeypatch):
    client, db = migrated
    first = send(client, question="보증금을 돌려받고 싶어요")
    sid = first["session_id"]
    document = "임대차계약서\n제1조(보증금) 보증금은 몰수한다. 대상을 인도한다.\n특약사항\n제1조 원상회복"
    second = send(client, session_id=sid, question="보증금 반환", document_text=document)
    assert second["mode"] == "document"
    assert len(second["packets"]) == 2
    assert second["routing"]["fallback_level"] == 0
    scans = []
    original = assistant.scan_blocks

    def count_scans(blocks, patterns):
        scans.append(patterns)
        return original(blocks, patterns)

    monkeypatch.setattr(assistant, "scan_blocks", count_scans)
    landlord = send(client, session_id=sid, corrections={"role": "landlord"})
    assert landlord["routing"]["role"] == "landlord" and landlord["reanalysis"]
    base = db.scalar(text("""SELECT risk_patterns FROM analysis_schemas
        WHERE document_type_id='contract.lease' AND purpose_code='deposit_return'"""))
    assert any(scans) and all(pattern not in base for group in scans for pattern in group)
    monkeypatch.setattr(assistant, "refine", lambda *args: pytest.fail("A perspective switch must reuse the question"))
    tenant = send(client, session_id=sid, question="세입자 입장에서는?")
    assert tenant["routing"]["role"] == "tenant" and tenant["cache_levels"]["l1"]
    switched = send(client, session_id=sid, question="집주인 입장에서는?")
    assert switched["routing"]["role"] == "landlord" and switched["cache_levels"]["l3"]
    again = send(client, session_id=sid, corrections={"role": "both"})
    assert again["cache_hit"] and again["routing"]["role"] == "both"
    db.execute(text("""UPDATE analysis_schemas SET prompt_template=prompt_template
        WHERE document_type_id='contract.lease' AND purpose_code='deposit_return'"""))
    changed = send(client, session_id=sid, corrections={"role": "both"})
    assert not changed["cache_hit"]


def test_hwpx_preserves_paragraphs():
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("Contents/section0.xml", """<section xmlns:p="http://www.hancom.co.kr/hwpml/2011/paragraph">
            <p:p><p:t>제1조 목적</p:t></p:p><p:p><p:t>제2조 기간</p:t></p:p></section>""")
    result = extract_text(data.getvalue(), ".hwpx", min_chars=0)
    assert result.status == "completed"
    assert result.text == "제1조 목적\n제2조 기간"


def test_new_document_type_configured_only_in_db(migrated):
    client, db = migrated
    db.execute(text("""INSERT INTO document_types (code,name) VALUES ('synthetic_doc','합성 유형')"""))
    db.execute(text("""INSERT INTO document_type_signals VALUES
        ('synthetic_doc','title','합성시험계약서',1)"""))
    db.execute(text("""INSERT INTO analysis_schemas (document_type_id,purpose_code)
        VALUES ('synthetic_doc','common_info')"""))
    sid = None
    try:
        result = send(client, document_text="합성시험계약서\n제1조 시험 조항")
        sid = result["session_id"]
        assert result["routing"]["schema_type"] == "synthetic_doc"
        assert result["routing"]["fallback_level"] == 0
    finally:
        db.rollback()
        if sid:
            db.execute(text("DELETE FROM session_schema_state WHERE session_id=:sid"), {"sid": sid})
        db.execute(text("DELETE FROM analysis_schemas WHERE document_type_id='synthetic_doc'"))
        db.execute(text("DELETE FROM document_types WHERE code='synthetic_doc'"))
        db.commit()


def test_all_blocked_does_not_retry_generation(monkeypatch):
    calls = []

    def generate_json(*, purpose, **_):
        calls.append(purpose)
        return SimpleNamespace(parsed_json={
            "요약": [{"text": "기간은 90일입니다.", "references": ["[R1]"]}],
        })

    monkeypatch.setattr(assistant, "QwenAdapter", lambda **_: SimpleNamespace(generate_json=generate_json))
    summary, claims = assistant.summarize(
        "기간은?", [{"title": "민법", "path": "제1조", "quote": "기간은 3개월입니다.", "source_type": "law"}],
        {}, {}, "tenant", False, ("tenant", "landlord"),
    )
    assert summary and claims == []
    assert calls == ["legal_assistant_answer"]


def test_both_perspectives_are_grounded_separately(monkeypatch):
    def adapter(**options):
        def generate_json(*, purpose, **_):
            if purpose == "legal_semantic_review":
                return SimpleNamespace(parsed_json={"supported": [1, 2]})
            sections = options["response_schema"]["required"]
            assert sections == ["공통 요약", "tenant", "landlord", "양쪽 공통 주의"]
            return SimpleNamespace(parsed_json={
                "tenant": [{"text": "임차인은 보증금 반환 조건을 확인할 수 있습니다.", "references": ["[R1]"]}],
                "landlord": [
                    {"text": "임대인은 보증금 반환 조건을 확인할 수 있습니다.", "references": ["[R1]"]},
                    {"text": "임대인은 보증금을 90일 뒤에 반환합니다.", "references": ["[R1]"]},
                ],
            })
        return SimpleNamespace(generate_json=generate_json)

    monkeypatch.setattr(assistant, "QwenAdapter", adapter)
    _, claims = assistant.summarize(
        "보증금 반환 조건은?",
        [{"title": "합성 해설", "path": "반환 조건", "quote": "임차인과 임대인은 보증금 반환 조건을 확인합니다.",
          "source_type": "easylaw"}],
        {}, {}, "both", False, ("tenant", "landlord"),
    )
    assert [(claim["section"], claim["status"]) for claim in claims] == [
        ("tenant", "verified"), ("landlord", "verified"),
    ]


def test_easylaw_import_and_active_version(migrated, tmp_path, monkeypatch):
    _, db = migrated
    monkeypatch.setattr(easylaw, "get_sessionmaker", lambda: sessionmaker(bind=db.get_bind()))
    export = tmp_path / "easylaw.json"
    export.write_text("""[{"source_id":"sample","title":"합성 해설","domain":"lease",
        "sections":[{"heading":"보증금","content":"임대차 보증금 설명"}]}]""", encoding="utf-8")
    assert easylaw.import_export(export)[1] == 1
    assert easylaw.import_export(export)[1] == 0
    assert LegalRetriever(db).search_ordered(["보증금"], include_easylaw=True)[0].source_type == "easylaw"
    export.write_text(export.read_text(encoding="utf-8").replace("보증금 설명", "대금 설명"), encoding="utf-8")
    assert easylaw.import_export(export)[1] == 1
    assert not LegalRetriever(db).search_ordered(["보증금"], include_easylaw=True)


def test_seed_dependent_clarification_and_overlays(migrated):
    client, _ = migrated
    first = send(client)
    sid = first["session_id"]
    skipped = send(client, session_id=sid, dont_know=True, clarify_response=True)
    assert "role" not in skipped["clarify"] and "purpose_code" not in skipped["clarify"]
    captured = send(client, session_id=sid, question="퇴직금 받을 수 있나?")
    assert captured["routing"]["purpose_code"] == "severance"
    assert captured["routing"]["fallback_level"] == 2 and not captured["risks"]

    lease = send(client, question="확인 부탁해", corrections={"document_type_id": "contract.lease"})
    free = send(client, session_id=lease["session_id"], question="보증금", clarify_response=True)
    assert free["routing"]["purpose_code"] == "deposit_return"

    worker = send(client, question="퇴직금을 검토해 주세요.",
                  document_text="근로계약서\n제1조 퇴직금 분할 지급 조항")
    assert worker["routing"]["role"] == "both"
    employee = send(client, session_id=worker["session_id"], corrections={"role": "employee"})
    assert "퇴직금 분할·중간정산 조항" in {risk["label"] for risk in employee["risks"]}

    common = send(client, question="위험한 조항 점검해줘")
    assert common["routing"]["purpose_code"] == "risk_review"
    assert common["routing"]["fallback_level"] == 3 and "document_type_id" in common["missing_fields"]

