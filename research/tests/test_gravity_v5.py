"""Source seed and Easylaw collector tests using a disposable database or fixtures."""

import json
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from checkon.ai.retriever import LegalRetriever
from checkon.api.assistant import expand_entities
from checkon.ingest import easylaw, easylaw_fetch


def payload(items):
    return {"response": {"header": {"resultCode": "00"},
                         "body": {"totalCount": len(items), "items": {"item": items}}}}


def test_verified_api_retry_contract_and_normalization(tmp_path):
    requests = []
    ids = {"csmSeq": "3", "ccfNo": "1", "cciNo": "2", "cnpClsNo": "3"}

    def handle(request):
        assert request.headers["SERVICE-KEY"] == "test-public-example-key"
        assert "SERVICE-KEY" not in request.url.params
        requests.append(request)
        if len(requests) < 3:
            return httpx.Response(503)
        if request.url.path.endswith("getLifeInterrestRuleAreaClassList.do"):
            return httpx.Response(200, json=payload([{**ids, "cls": "CNPCLS", "srvYn": "Y"}]))
        assert request.url.params["getGbn"] == "1"
        body = payload([{**ids, "title": "보증금", "ov": "<p>첫 문단</p><p>둘째 문단</p>"}])
        body["ignored_echo"] = "test-public-example-key"
        return httpx.Response(200, json=body)

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        collector = easylaw_fetch.Collector(http, "test-public-example-key", tmp_path, pause=lambda _: None)
        entries, failures = easylaw_fetch.collect_area(collector, "3", "lease")
    assert len(requests) == 4
    assert not failures
    assert entries[0].source_id == "3:1:2:3"
    assert entries[0].sections[0].content == "첫 문단\n\n둘째 문단"
    assert not any(b"test-public-example-key" in path.read_bytes() for path in tmp_path.glob("*.json"))


def test_credentials_missing_stops_before_collection(monkeypatch):
    from pydantic import SecretStr
    from types import SimpleNamespace

    monkeypatch.setattr(easylaw_fetch, "get_settings", lambda: SimpleNamespace(easylaw_api_key=SecretStr("")))
    with pytest.raises(easylaw_fetch.FetchError, match="missing_easylaw_api"):
        easylaw_fetch.run()


def test_api_failure_does_not_echo_provider_error():
    with pytest.raises(easylaw_fetch.FetchError, match="api_30") as raised:
        easylaw_fetch.response_items({"response": {"header": {"resultCode": "30", "resultMsg": "private"}}})
    assert "private" not in str(raised.value)


def test_source_counts_and_purpose_mappings(db_session):
    db = db_session
    if not db.scalar(text("SELECT to_regclass('seed_v11_imported') IS NOT NULL")):
        pytest.skip("Install the Gravity v5 seeds first.")
    counts = db.execute(text("""SELECT
        (SELECT count(*) FROM document_types WHERE code='contract' OR code IN
            ('contract.lease','contract.employment','contract.loan')),
        (SELECT count(*) FROM document_type_signals WHERE document_type_id IN
            ('contract.lease','contract.employment','contract.loan')),
        (SELECT count(*) FROM analysis_purposes WHERE code<>'loan_repayment'),
        (SELECT count(*) FROM analysis_schemas WHERE document_type_id IN
            ('contract.lease','contract.employment','contract.loan','common')),
        (SELECT count(*) FROM role_overlays WHERE document_type_id LIKE 'contract.%'),
        (SELECT count(*) FROM clarify_policies), (SELECT count(*) FROM legal_entities)""")).one()
    assert tuple(counts) == (4, 45, 21, 13, 20, 3, 90)
    mapping = dict(db.execute(text("""SELECT code, domain_type_id FROM analysis_purposes
                                      WHERE code<>'loan_repayment'""")).all())
    for domain, purposes in {
        "lease": ("deposit_return", "lease_termination", "restoration"),
        "employment": ("severance", "wage_hours", "dismissal"),
        "loan": ("interest_overdue", "repayment", "recovery"),
    }.items():
        assert all(mapping[purpose] == "contract." + domain for purpose in purposes)
    assert mapping["risk_review"] is None and mapping["common_info"] is None
    assert db.scalar(text("""SELECT count(*) FROM analysis_schemas
        WHERE document_type_id IN ('contract.lease','contract.employment','contract.loan','common')
        AND question_reusable AND question_mode_note <> ''""")) == 13
    assert db.scalar(text("""SELECT count(*) FROM v_question_schema_resolver
        WHERE purpose_code='severance' AND document_type_id='contract.employment'""")) == 1
    assert db.scalar(text("SELECT count(*) FROM v_question_schema_resolver WHERE purpose_code='common_info'")) == 1


def test_full_snapshot_deactivates_and_rollback_restores(db_session, tmp_path, monkeypatch):
    db = db_session
    if not db.scalar(text("SELECT to_regclass('easylaw_ingest_changes') IS NOT NULL")):
        pytest.skip("Install the Gravity v5 ingest revision first.")
    monkeypatch.setattr(easylaw, "get_sessionmaker", lambda: sessionmaker(bind=db.get_bind()))
    export = tmp_path / "snapshot.json"

    def save(*entries):
        export.write_text(json.dumps([
            {"source_id": code, "title": code, "domain": "lease",
             "sections": [{"heading": code, "content": code}]} for code in entries
        ]), encoding="utf-8")

    save("baselineunique", "retainunique")
    easylaw.import_export(export)
    save("retainunique")
    run, changed = easylaw.import_export(export, complete_domains=frozenset({"lease"}))
    assert changed == 1
    assert not LegalRetriever(db).search_ordered(["baselineunique"], include_easylaw=True)
    assert easylaw.rollback_run(UUID(run)) == 1
    assert LegalRetriever(db).search_ordered(["baselineunique"], include_easylaw=True)


def test_alias_retrieval_on_same_six_queries(db_session, tmp_path, monkeypatch):
    db = db_session
    if not db.scalar(text("SELECT to_regclass('seed_legal_entities_imported') IS NOT NULL")):
        pytest.skip("Install the Gravity v5 terms first.")
    monkeypatch.setattr(easylaw, "get_sessionmaker", lambda: sessionmaker(bind=db.get_bind()))
    cases = [
        ("세입자", "임차인", "lease"), ("월세", "차임", "lease"),
        ("월급", "임금", "employment"), ("IRP", "개인형퇴직연금", "employment"),
        ("차주", "채무자", "loan"), ("대주", "채권자", "loan"),
    ]
    export = tmp_path / "alias.json"
    export.write_text(json.dumps([
        {"source_id": f"alias-{i}", "title": term, "domain": domain, "sections": [{"heading": term, "content": term}]}
        for i, (_, term, domain) in enumerate(cases)
    ]), encoding="utf-8")
    easylaw.import_export(export)
    entities = list(db.execute(text("SELECT * FROM legal_entities")).mappings())
    retriever = LegalRetriever(db)
    before, after = 0, 0
    for i, (query, _, _) in enumerate(cases):
        source_id = f"alias-{i}"
        before += any(hit.source_id == source_id for hit in retriever.search_ordered([query], include_easylaw=True))
        after += any(hit.source_id == source_id for hit in retriever.search_ordered(
            [*expand_entities(query, [], entities), query], include_easylaw=True,
        ))
    assert (before, after) == (0, 6)

