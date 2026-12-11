"""판례 XML 정밀 파서 및 판시사항·판결요지·이유 구간 분할기."""

from __future__ import annotations

import datetime
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any


class PrecParseError(ValueError):
    pass


@dataclass
class ParsedPrecSegment:
    path: str
    ordinal: int
    heading: str | None
    text: str
    char_start: int = 0
    char_end: int = 0


@dataclass
class ParsedPrec:
    prec_id: str
    version_key: str
    title: str
    case_number: str | None
    court_name: str | None
    decision_date: datetime.date | None
    case_type: str | None
    judgment_type: str | None
    metadata: dict[str, Any]
    segments: list[ParsedPrecSegment]
    full_text: str


def parse_date(date_str: str | None) -> datetime.date | None:
    if not date_str:
        return None
    cleaned = re.sub(r"[^\d]", "", date_str.strip())
    if len(cleaned) == 8:
        try:
            return datetime.date(int(cleaned[:4]), int(cleaned[4:6]), int(cleaned[6:8]))
        except ValueError:
            return None
    return None


def clean_text(text: str | None) -> str:
    if not text:
        return ""
    t = re.sub(r"(?i)<br\s*/?>", "\n", text)
    t = html.unescape(t)
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    return t.strip()


# 판례 본문 내 대표적인 구조 마커
_BODY_SECTION_PATTERNS = [
    (r"【주\s*문】", "order", "【주문】"),
    (r"【청구취지(?:\s*및\s*항소취지)?】", "claims", "【청구취지】"),
    (r"【이\s*유】", "reason", "【이유】"),
    (r"【판단】", "judgment", "【판단】"),
]


def _split_body_sections(body_text: str, start_ordinal: int) -> list[tuple[str, str, str]]:
    """판례내용에서 주문/청구취지/이유 등의 구조를 감지하여 분할."""
    # 정규식 패턴을 결합하여 위치 탐색
    matches: list[tuple[int, int, str, str]] = []
    for pat, path_key, heading_title in _BODY_SECTION_PATTERNS:
        for m in re.finditer(pat, body_text):
            matches.append((m.start(), m.end(), path_key, heading_title))
    
    if not matches:
        return [("body", "【판례내용】", body_text)]

    matches.sort(key=lambda x: x[0])
    
    sections: list[tuple[str, str, str]] = []
    
    # 첫 마커 이전의 서두 내용(당사자 표시 등)
    if matches[0][0] > 0:
        intro_text = body_text[:matches[0][0]].strip()
        if intro_text:
            sections.append(("parties", "【당사자표시】", intro_text))

    for idx, (m_start, m_end, path_key, heading_title) in enumerate(matches):
        next_start = matches[idx + 1][0] if idx + 1 < len(matches) else len(body_text)
        sec_text = body_text[m_end:next_start].strip()
        if sec_text:
            sections.append((path_key, heading_title, sec_text))

    return sections if sections else [("body", "【판례내용】", body_text)]


def parse_prec_xml(xml_bytes: bytes, file_path: str = "") -> ParsedPrec:
    if not xml_bytes or not xml_bytes.strip():
        raise PrecParseError("empty_xml")

    try:
        xml_text = xml_bytes.decode("utf-8")
    except UnicodeDecodeError:
        try:
            xml_text = xml_bytes.decode("cp949")
        except UnicodeDecodeError:
            xml_text = xml_bytes.decode("euc-kr", errors="replace")

    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except ET.ParseError as e:
        raise PrecParseError(f"malformed_xml: {e}") from None

    if root.tag not in ("PrecService", "판례", "prec"):
        if root.find(".//판례정보일련번호") is None and root.find(".//사건번호") is None:
            raise PrecParseError(f"invalid_root_tag: {root.tag}")

    prec_id = (root.findtext(".//판례정보일련번호") or "").strip()
    title = clean_text(root.findtext(".//사건명"))
    case_number = clean_text(root.findtext(".//사건번호"))
    court_name = clean_text(root.findtext(".//법원명"))
    decision_date = parse_date(root.findtext(".//선고일자"))
    case_type = clean_text(root.findtext(".//사건종류명"))
    judgment_type = clean_text(root.findtext(".//판결유형"))

    if not prec_id:
        if case_number:
            prec_id = re.sub(r"[^\w]", "", case_number)
        else:
            raise PrecParseError("missing_prec_id")

    if not title:
        title = case_number or f"판례_{prec_id}"

    date_str = decision_date.strftime("%Y%m%d") if decision_date else "00000000"
    version_key = f"{prec_id}_{date_str}"

    metadata: dict[str, Any] = {
        "prec_id": prec_id,
        "case_number": case_number,
        "court_name": court_name,
        "decision_date": date_str if decision_date else None,
        "case_type": case_type,
        "judgment_type": judgment_type,
        "file_path": file_path,
    }

    raw_sections: list[tuple[str, str, str]] = []

    # 1. 판시사항
    holding = clean_text(root.findtext(".//판시사항"))
    if holding:
        raw_sections.append(("holding", "【판시사항】", holding))

    # 2. 판결요지
    summary = clean_text(root.findtext(".//판결요지"))
    if summary:
        raw_sections.append(("summary", "【판결요지】", summary))

    # 3. 참조조문
    ref_statutes = clean_text(root.findtext(".//참조조문"))
    if ref_statutes:
        raw_sections.append(("ref_statutes", "【참조조문】", ref_statutes))

    # 4. 참조판례
    ref_precs = clean_text(root.findtext(".//참조판례"))
    if ref_precs:
        raw_sections.append(("ref_precedents", "【참조판례】", ref_precs))

    # 5. 판례내용 / 본문
    body = clean_text(root.findtext(".//판례내용") or root.findtext(".//판례본문") or root.findtext(".//이유"))
    if body:
        body_sections = _split_body_sections(body, len(raw_sections))
        raw_sections.extend(body_sections)

    if not raw_sections:
        # 주요 태그가 없으면 전체 텍스트 추출
        fallback_text = clean_text(" ".join(root.itertext()))
        if not fallback_text:
            raise PrecParseError("empty_body_text")
        raw_sections.append(("body", "【판례전문】", fallback_text))

    # 오프셋 및 전체 텍스트 계산 (버전 내 path 유일성 보장)
    full_text_parts = []
    current_offset = 0
    final_segments: list[ParsedPrecSegment] = []
    seen_paths: dict[str, int] = {}

    for ord_idx, (path_key, heading_title, sec_text) in enumerate(raw_sections):
        s_text = sec_text.strip()
        if not s_text:
            continue
        start = current_offset
        end = start + len(s_text)

        if path_key in seen_paths:
            seen_paths[path_key] += 1
            u_path = f"{path_key}_{seen_paths[path_key]}"
        else:
            seen_paths[path_key] = 1
            u_path = path_key

        final_segments.append(ParsedPrecSegment(
            path=u_path,
            ordinal=ord_idx,
            heading=heading_title,
            text=s_text,
            char_start=start,
            char_end=end,
        ))
        full_text_parts.append(s_text)
        current_offset = end + 2

    full_text = "\n\n".join(full_text_parts)

    return ParsedPrec(
        prec_id=prec_id,
        version_key=version_key,
        title=title,
        case_number=case_number,
        court_name=court_name,
        decision_date=decision_date,
        case_type=case_type,
        judgment_type=judgment_type,
        metadata=metadata,
        segments=final_segments,
        full_text=full_text,
    )

