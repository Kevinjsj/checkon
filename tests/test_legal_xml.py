"""2. XML 파서 정상·깨진 입력 테스트."""

import pytest
from paper_company.ingest.legal_xml import LegalXmlError, parse_legal_xml


def test_parse_valid_law_xml():
    xml = """<?xml version="1.0" encoding="utf-8"?>
    <법령>
        <기본정보>
            <법령명_한글>약관의 규제에 관한 법률</법령명_한글>
        </기본정보>
        <조문>
            <조문단위 조문번호="1">제1조(목적)</조문단위>
        </조문>
    </법령>""".encode("utf-8")
    info = parse_legal_xml(xml)
    assert info.source_type == "law"
    assert info.title == "약관의 규제에 관한 법률"
    assert info.element_count > 1


def test_parse_valid_prec_xml():
    xml = """<?xml version="1.0" encoding="utf-8"?>
    <PrecService>
        <판례정보일련번호>123456</판례정보일련번호>
        <사건명>손해배상(기)</사건명>
        <판결요지>약관 조항은 신의성실의 원칙에 따라...</판결요지>
    </PrecService>""".encode("utf-8")
    info = parse_legal_xml(xml)
    assert info.source_type == "prec"
    assert info.title == "손해배상(기)"


def test_parse_empty_xml():
    with pytest.raises(LegalXmlError, match="empty_xml"):
        parse_legal_xml(b"   ")


def test_parse_malformed_xml():
    with pytest.raises(LegalXmlError, match="xml_parse_error"):
        parse_legal_xml("""<법령><unclosed></법령>""".encode("utf-8"))
