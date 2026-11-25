"""법령·판례 XML 최소 파서 (형식 검증용).

2단계 전체 파싱 전, 원천 XML이 읽히는지와 기본 식별 정보만 확인한다.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass


class LegalXmlError(ValueError):
    pass


@dataclass(frozen=True)
class LegalXmlInfo:
    root_tag: str
    source_type: str  # law | prec | unknown
    title: str | None
    element_count: int


_TITLE_TAGS = {
    "law": ("법령명_한글", "법령명한글", "법령명"),
    "prec": ("사건명",),
}


def _first_text(root: ET.Element, tags: tuple[str, ...]) -> str | None:
    for tag in tags:
        node = root.find(f".//{tag}")
        if node is not None and (node.text or "").strip():
            return node.text.strip()
    return None


def parse_legal_xml(data: bytes) -> LegalXmlInfo:
    if not data or not data.strip():
        raise LegalXmlError("empty_xml")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise LegalXmlError(f"xml_parse_error: line {exc.position[0]}") from None

    tag = root.tag
    if tag in ("법령", "Law") or root.find(".//기본정보") is not None:
        source = "law"
    elif tag in ("PrecService", "판례") or root.find(".//판례정보일련번호") is not None:
        source = "prec"
    else:
        source = "unknown"
    count = sum(1 for _ in root.iter())
    if count <= 1 and not (root.text or "").strip():
        raise LegalXmlError("xml_root_empty")
    return LegalXmlInfo(tag, source, _first_text(root, _TITLE_TAGS.get(source, ())), count)

