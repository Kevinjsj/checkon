"""법령 XML 정밀 파서 및 조문·항·호·목 구간 분할기."""

from __future__ import annotations

import datetime
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class LawParseError(ValueError):
    pass


@dataclass
class ParsedSegment:
    path: str
    ordinal: int
    heading: str | None
    text: str
    char_start: int = 0
    char_end: int = 0


@dataclass
class ParsedLaw:
    law_id: str
    law_key: str
    title: str
    promulgated_date: datetime.date | None
    effective_date: datetime.date | None
    promulgation_no: str | None
    law_type: str | None
    department: str | None
    metadata: dict[str, Any]
    segments: list[ParsedSegment]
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
    # HTML 엔티티 및 줄바꿈 정리
    t = re.sub(r"(?i)<br\s*/?>", "\n", text)
    t = html.unescape(t)
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    return t.strip()


def parse_law_xml(xml_bytes: bytes, file_path: str = "") -> ParsedLaw:
    if not xml_bytes or not xml_bytes.strip():
        raise LawParseError("empty_xml")

    # 인코딩 처리: UTF-8 시도 후 CP949 / EUC-KR 폴백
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
        raise LawParseError(f"malformed_xml: {e}") from None

    if root.tag not in ("법령", "Law"):
        # 다른 태그라도 내부에 법령 정보가 있으면 허용
        if root.find(".//기본정보") is None and root.find(".//법령ID") is None:
            raise LawParseError(f"invalid_root_tag: {root.tag}")

    law_key = (root.attrib.get("법령키") or "").strip()
    law_id = (root.findtext(".//기본정보/법령ID") or root.findtext(".//법령ID") or "").strip()
    title = (
        root.findtext(".//기본정보/법령명_한글")
        or root.findtext(".//기본정보/법령명한글")
        or root.findtext(".//법령명_한글")
        or root.findtext(".//법령명")
        or ""
    ).strip()

    if not title:
        raise LawParseError("missing_law_title")

    # 기본정보 메타데이터
    promulgated_date = parse_date(root.findtext(".//기본정보/공포일자") or root.findtext(".//공포일자"))
    effective_date = parse_date(root.findtext(".//기본정보/시행일자") or root.findtext(".//시행일자"))
    promulgation_no = (root.findtext(".//기본정보/공포번호") or "").strip() or None
    law_type = (root.findtext(".//기본정보/법종구분") or "").strip() or None
    department = (root.findtext(".//기본정보/소관부처") or "").strip() or None

    if not law_key:
        # 법령키가 없으면 법령ID + 시행일자로 생성
        eff_str = effective_date.strftime("%Y%m%d") if effective_date else "00000000"
        law_key = f"{law_id}_{eff_str}"

    if not law_id:
        law_id = law_key

    metadata: dict[str, Any] = {
        "law_id": law_id,
        "law_key": law_key,
        "title": title,
        "promulgation_no": promulgation_no,
        "law_type": law_type,
        "department": department,
        "file_path": file_path,
    }

    # 조문 파싱
    raw_segments: list[ParsedSegment] = []
    ordinal = 0

    articles = root.findall(".//조문/조문단위") or root.findall(".//조문단위")
    for art in articles:
        art_no = (art.findtext("조문번호") or "").strip()
        art_key = (art.attrib.get("조문키") or art_no).strip()
        art_title = clean_text(art.findtext("조문제목"))
        art_content = clean_text(art.findtext("조문내용"))

        heading = f"제{art_no}조({art_title})" if art_title else (f"제{art_no}조" if art_no else None)
        
        paragraphs = art.findall("항")
        if paragraphs:
            # 항이 있는 경우
            # 조문내용에 항 이전 본문이 있으면 조문 단위 먼저 추가
            if art_content and not any(p.findtext("항내용") and art_content.startswith(clean_text(p.findtext("항내용"))[:20]) for p in paragraphs):
                raw_segments.append(ParsedSegment(
                    path=f"art_{art_key or art_no}",
                    ordinal=ordinal,
                    heading=heading,
                    text=art_content,
                ))
                ordinal += 1

            for p_idx, p in enumerate(paragraphs, 1):
                p_no = clean_text(p.findtext("항번호")) or str(p_idx)
                p_content = clean_text(p.findtext("항내용"))
                if not p_content:
                    continue
                p_path = f"art_{art_key or art_no}_p_{p_no.strip('①②③④⑤⑥⑦⑧⑨⑩()') or p_idx}"
                raw_segments.append(ParsedSegment(
                    path=p_path,
                    ordinal=ordinal,
                    heading=heading,
                    text=p_content,
                ))
                ordinal += 1
        else:
            # 항 없이 조문내용만 있는 경우
            if art_content:
                raw_segments.append(ParsedSegment(
                    path=f"art_{art_key or art_no or ordinal}",
                    ordinal=ordinal,
                    heading=heading,
                    text=art_content,
                ))
                ordinal += 1

    # 부칙 파싱
    addenda = root.findall(".//부칙/부칙단위") or root.findall(".//부칙단위")
    for add_idx, add in enumerate(addenda, 1):
        add_content = clean_text(add.findtext("부칙내용"))
        if add_content:
            raw_segments.append(ParsedSegment(
                path=f"addendum_{add_idx}",
                ordinal=ordinal,
                heading="부칙",
                text=add_content,
            ))
            ordinal += 1

    if not raw_segments:
        # 조문이 없으면 전체 텍스트를 단일 구간으로 생성
        body_text = clean_text(" ".join(root.itertext()))
        if not body_text:
            raise LawParseError("empty_body_text")
        raw_segments.append(ParsedSegment(
            path="body",
            ordinal=0,
            heading=title,
            text=body_text,
        ))

    # 오프셋 및 전체 텍스트 정규화 (버전 내 path 유일성 보장)
    full_text_parts = []
    current_offset = 0
    final_segments: list[ParsedSegment] = []
    seen_paths: dict[str, int] = {}

    for seg in raw_segments:
        seg_text = seg.text.strip()
        if not seg_text:
            continue
        start = current_offset
        end = start + len(seg_text)

        base_path = seg.path
        if base_path in seen_paths:
            seen_paths[base_path] += 1
            u_path = f"{base_path}_{seen_paths[base_path]}"
        else:
            seen_paths[base_path] = 1
            u_path = base_path

        final_segments.append(ParsedSegment(
            path=u_path,
            ordinal=seg.ordinal,
            heading=seg.heading,
            text=seg_text,
            char_start=start,
            char_end=end,
        ))
        full_text_parts.append(seg_text)
        current_offset = end + 2  # 줄바꿈 2개 간격

    full_text = "\n\n".join(full_text_parts)

    return ParsedLaw(
        law_id=law_id,
        law_key=law_key,
        title=title,
        promulgated_date=promulgated_date,
        effective_date=effective_date,
        promulgation_no=promulgation_no,
        law_type=law_type,
        department=department,
        metadata=metadata,
        segments=final_segments,
        full_text=full_text,
    )

