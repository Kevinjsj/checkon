"""Integrated design R3: deterministic publication gate regression."""

import pytest

from checkon.ai.citation_verifier import gate_sentence
from checkon.ai.document_structure import split_blocks, split_packets

EVIDENCE = [
    {"title": "민법", "path": "제5조의2 제2항", "quote": "기간 3개월, 보증금 1,000원, 비율 5%, 통지는 2회.",
     "source_type": "law"},
    {"title": "대법원 2023다12345 판결", "path": "2023. 5. 2.", "quote": "상대방에게 통지한다.",
     "source_type": "prec"},
    {"title": "계약 해설", "path": "반환", "quote": "반환 절차를 확인하세요.", "source_type": "easylaw"},
]


@pytest.mark.parametrize("claim", [
    "제6조에 따릅니다. [R1]", "제5조의3 제2항에 따릅니다. [R1]",
    "제5조의2 제3항에 따릅니다. [R1]", "제5조의2 제2항 제1호에 따릅니다. [R1]",
    "제5조에 따릅니다. [R2]", "형법을 확인하세요. [R1]", "「근로기준법」을 확인하세요. [R1]",
    "2023다12346 판결을 확인하세요. [R2]", "2022다12345 판결을 확인하세요. [R2]",
    "2023다12345 판결을 확인하세요. [R1]", "선고일은 2023년 5월 3일입니다. [R2]",
    "기간은 90일입니다. [R1]", "기간은 4개월입니다. [R1]", "기간은 3일입니다. [R1]",
    "금액은 1001원입니다. [R1]", "금액은 1만원입니다. [R1]", "금액은 -1,000원입니다. [R1]",
    "비율은 6%입니다. [R1]", "비율은 5%p입니다. [R1]", "통지는 3회입니다. [R1]",
    "법령상 반환 절차를 확인하세요. [R3]", "기간은 3개월입니다.", "기간은 3개월입니다. [R0]",
    "기간은 3개월입니다. [R1] [R4]", "기간은 3개월입니다. 반환하세요. [R1]",
])
def test_unsupported_claim_is_blocked(claim):
    assert gate_sentence(claim, EVIDENCE) is None


@pytest.mark.parametrize("claim", [
    "민법 제5조의2 제2항을 확인하세요. [R1]", "기간은 3개월이고 비용은 1000원입니다. [R1]",
    "비율은 5퍼센트입니다. [R1]", "2023다12345 판결의 선고일은 2023년 5월 2일입니다. [R2]",
    "반환 절차를 확인할 수 있습니다. [R3]",
])
def test_supported_claim_is_kept(claim):
    assert gate_sentence(claim, EVIDENCE)["status"] == "verified"


def test_express_title_boundary_and_article_index():
    document = "임대차계약서\n제1조(기간) 내용\n제3조(해지) 내용\n특약사항\n제1조(보증금) 내용"
    packets = split_packets(document, set())
    assert len(packets) == 2 and packets[1][1]
    blocks = split_blocks(packets[0][0])
    assert blocks[0]["kind"] == "header"
    assert blocks[1]["categories"] == ["duration"]
    assert blocks[2]["note"]

