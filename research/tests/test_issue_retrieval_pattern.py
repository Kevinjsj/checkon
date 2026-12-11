import json

from checkon.ai.retriever import judge_hits, scoped_hits
from checkon.issue_discovery.engine import adapt_patterns


def test_scope_filters_before_relevance():
    rows = [
        {"segment_id": 1, "source_type": "law", "is_active": True, "search_tier": 1,
         "domain_codes": ["labor"], "text": "임금 지급 의무"},
        {"segment_id": 2, "source_type": "law", "is_active": False, "search_tier": 1,
         "domain_codes": ["labor"], "text": "임금 지급"},
        {"segment_id": 3, "source_type": "easylaw", "is_active": True, "search_tier": 1,
         "domain_codes": ["labor"], "text": "임금 지급"},
    ]
    assert [hit["segment_id"] for hit in scoped_hits(rows, domains={"labor"}, terms=["임금"],
                                                       enabled_sources={"law"}, limit=5)] == ["1"]


def test_pdf_scope_is_excluded_even_if_source_is_enabled():
    rows = [{"segment_id": 3, "source_type": "easylaw", "collection_method": "pdf",
             "is_active": True, "search_tier": 1, "domain_codes": ["labor"], "text": "임금 지급"},
            {"segment_id": 4, "source_type": "easylaw", "collection_method": "api",
             "is_active": True, "search_tier": 1, "domain_codes": ["labor"], "text": "임금 지급"}]
    hits = scoped_hits(rows, domains={"labor"}, terms=["임금"],
                       enabled_sources={"easylaw"}, limit=5)
    assert [hit["segment_id"] for hit in hits] == ["4"]


def test_relevance_requires_exact_quote_and_respects_budget():
    calls = []
    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"response": json.dumps({"verdict": "yes", "evidence": "없는 근거"})}
    class Client:
        async def post(self, path, json):
            calls.append((path, json))
            return Response()
    async def run():
        return await judge_hits("임금을 받지 못했다", [{"segment_id": 1, "text": "임금을 지급한다"},
                                                {"segment_id": 2, "text": "근로자"}],
                               max_calls=1, client=Client())
    coroutine = run()
    try:
        coroutine.send(None)
    except StopIteration as completed:
        result = completed.value
    assert result == [{"segment_id": "1", "verdict": "no", "reason": "invalid_evidence"}]
    assert len(calls) == 1


def test_pattern_requires_document_and_verified_citation():
    findings = [{"pattern_id": 2, "basis_segment_id": 8, "artifact_id": 5, "char_start": 0,
                 "char_end": 10, "citation_status": "verified"},
                {"pattern_id": 3, "basis_segment_id": 8, "artifact_id": 5, "char_start": 12,
                 "char_end": 20, "citation_status": "verified"},
                {"pattern_id": 4, "basis_segment_id": 9, "artifact_id": 5, "char_start": 0,
                 "char_end": 10, "citation_status": "rejected"}]
    assert adapt_patterns(findings, has_document=False) == ()
    output = adapt_patterns(findings, has_document=True)
    assert len(output) == 1 and output[0]["grade"] == "B"
    assert len(output[0]["doc_refs"]) == 2
