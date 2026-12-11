"""Tests for W11 D53 UI life domains, situation example chips, and 3-stage domain inference."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from checkon.api import assistant


@pytest.fixture
def d53_client(client, db_session, monkeypatch):
    if not db_session.scalar(text("SELECT to_regclass('ui_life_domains') IS NOT NULL")):
        pytest.skip("W11 D53 migration not applied in test DB.")
    monkeypatch.setattr(assistant, "refine", lambda *args: (None, 1))
    monkeypatch.setattr(assistant, "summarize", lambda *args, **kwargs: ("안내 요약입니다.", []))
    yield client, db_session


def test_assistant_config_returns_d53_six_domains_and_examples(d53_client):
    client, _ = d53_client
    res = client.get("/api/v1/assistant/config")
    assert res.status_code == 200
    body = res.json()
    codes = [item["code"] for item in body["life_domains"]]
    assert codes == [
        "home_housing",
        "home_work",
        "home_money",
        "home_consumer",
        "home_family",
        "home_document",
    ]
    assert body["life_domains"][-1]["entry_kind"] == "document"
    assert len(body["situation_examples"]) >= 6
    assert body["domain_confirm_threshold"] == 0.65
    assert "법률 자문" in body["service_promise"]["short"]


def test_assistant_3stage_domain_confirm_and_override(d53_client):
    client, _ = d53_client
    # Low-signal question -> confidence below threshold -> non-blocking confirm prompt
    r1 = client.post("/api/v1/assistant/turns", json={"question": "이거 어떻게 처리하나요?"})
    assert r1.status_code == 200
    u1 = r1.json()["understood"]
    assert u1["domain_code"] == "other"
    assert u1["life_domain_code"] is None
    assert u1["domain_confirm"]["needed"] is True

    # Strong housing signals -> home_housing
    r2 = client.post("/api/v1/assistant/turns", json={"question": "전세 임대차 계약 종료 후 보증금을 집주인이 주지 않아요."})
    assert r2.status_code == 200
    u2 = r2.json()["understood"]
    assert u2["domain_code"] == "real_estate"
    assert u2["life_domain_code"] == "home_housing"
    assert u2["domain_label"] == "집·임대차"
    assert u2["confidence"] >= 0.65
    assert u2["domain_confirm"]["needed"] is False

    # User explicit correction via life_domain_code override
    r3 = client.post("/api/v1/assistant/turns", json={"question": "수정", "life_domain_code": "home_work"})
    assert r3.status_code == 200
    u3 = r3.json()["understood"]
    assert u3["domain_code"] == "labor"
    assert u3["life_domain_code"] == "home_work"
    assert u3["domain_confirm"]["needed"] is False
