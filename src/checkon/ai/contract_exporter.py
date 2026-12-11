"""수정·보완 반영 계약서 최종본 및 부록(주의사항·변경 대비표·법적 근거) PDF 생성기.

원본 계약서 입력 형태에 따라 최적 경로로 **단일 인쇄용 A4 PDF**를 생성한다:
1. 디지털 PDF(.pdf): PyMuPDF로 원본 페이지·표·레이아웃 위에서 수정 조항 위치만 덮어쓰기 후 별지·부록 병합
2. 워드 문서(.docx): 원본 XML 문단·표 셀 직접 수정 후 LibreOffice(headless)로 PDF 변환 + 별지·부록 병합
3. 이미지(.png/.jpg)·스캔 PDF·텍스트·기타(.hwpx/.txt): 제목/안내 구분, 당사자 표, 조건 표, 2단 서명란을 복원해 정갈한 A4 PDF 조판 + 부록 첨부
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Mapping, Sequence
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import pymupdf
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from checkon.ai.contradiction_auditor import verify_revised_contract_consistency
from checkon.ai.standard_docx_templates import (
    build_combined_clean_and_tracked_docx,
    build_standard_clean_docx,
    build_tracked_changes_docx,
    convert_docx_bytes_to_pdf,
)

_FONT_REGULAR_NAME = "CHECKON_KR"
_FONT_BOLD_NAME = "CHECKON_KR_BOLD"
_FONTS_REGISTERED = False

_LEADING_STRUCT_PREFIX_RE = re.compile(
    r"^((?:"
    r"제\s*\d+\s*조(?:\s*\([^)\n]+\))?\s*(?:\(\d+\))?|"
    r"\d+\)\s*[^:\n]{1,28}:|"
    r"\(\d+\)\s*[^:\n]{1,28}:|"
    r"[①-⑮]\s*[^:\n]{1,28}:|"
    r"\d+\)|"
    r"\(\d+\)|"
    r"[①-⑮]|"
    r"[^|\n]{1,26}\s*[|｜ㅣ]|"
    r"[|｜ㅣ]"
    r")\s*)"
)

_NEXT_CLAUSE_BOUNDARY_RE = re.compile(r"\n|(?=(?:제\s*\d+\s*조\b|\d+\)\s*[^0-9]|\(\d+\)\s*|[①-⑮]))")

_SIGNATURE_BLOCK_START_RE = re.compile(
    r"^(?:"
    r"(?:위와\s*같이|이를\s*증명하기\s*위하|본\s*계약(?:의|서)?\s*(?:성립|체결)을\s*증명|당사자는\s*(?:위|본)\s*계약|계약\s*당사자는\s*위)|"
    r"(?:계속\s+서명\s+및\s+체결)|"
    r"(?:작성\s*일자|계약\s*일자)\s*[:·]|"
    r"서명\s*[:·]\s*[_]+|"
    r"\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일\s*$|"
    r"(?:제\s*\d+\s*동업자|동업자|채권자|채무자|대여인|차용인|매도인|매수인|임대인|임차인|사용자|근로자|위탁자|수급인|수탁자|갑|을)"
    r"(?:\s*\([^)\n]{1,14}\))?\s*(?:[:·|｜ㅣ]|\s+(?:성명|상호|대표|주소)|\s+[^\n]{2,40}(?:주식회사|스튜디오|대표|/|\(?\s*(?:서명|인)\s*\)?)|$)"
    r")"
)

_SECTION_HEADING_RE = re.compile(r"^(?:제\s*\d+\s*조(?:\s*\([^)]+\))?|\d+\.\s+\S.{1,45}|특약\s*사항|부\s*칙)$")

_TOP_METADATA_NOTE_RE = re.compile(
    r"(?:테스트용|가상\s*정보|가상\s*사례|예시용|견본|작성\s*예시|"
    r"(?:^|[\s·/|(])샘플(?:\s*문서|\s*데이터|\s*양식|\s*예시|\s*사례|$|[\s·/|)])|"
    r"위법·불공정\s*조항\s*예시|실제\s*체결\s*금지|실제\s*계약에\s*사용하지\s*마세요|"
    r"테스트용이며\s*실제\s*서명이\s*아니다)"
)
_TOP_METADATA_STRIP_INLINE_RE = re.compile(r"\s*[-·/|]?\s*(?:테스트용\s*[·\s]*가상\s*정보|가상\s*사례\s*[·\s]*테스트용(?:\s*문서)?|테스트용|가상\s*정보)\s*")
_CONTRACT_TITLE_RE = re.compile(
    r"(?:계약서|약정서|차용증|합의서|동의서|이용\s*약관|약관|확인서|지불\s*각서|각서)\s*(?:\([^)]{1,28}\))?\s*$"
)
_CLAUSE_HANGING_RE = re.compile(r"^(?:[①-⑮]|\d+\)|\(\d+\)|[가-하]\.)\s+")

_PAREN_QUALIFIER_RE = re.compile(r"^\([^)\n]{1,18}\)$")
_STANDALONE_PARTY_KEY_RE = re.compile(
    r"^(성\s*명|이\s*름|상\s*호(?:\([^)]+\))?|대표자|법인명|사업자\s*등록번호|주민\s*등록번호|생년월일|연락처|전화번호|이메일|사업장\s*주소|소재지|주\s*소)\s*[:·]?\s*$"
)
_TABLE_LABEL_BLOCKLIST_RE = re.compile(
    r"(?:\d{4}\s*년|\d{1,3}(?:,\d{3})*\s*원|\d+\s*%|"
    r"^(?:제\s*\d+\s*조|\d+\)|\(\d+\)|[①-⑮]|\d{1,2}\.\s+|[•▪◦●○*-]|위와\s*같이|이를\s*증명))"
)

_PARTY_ROLE_HEADER_RE = re.compile(
    r"^(?:제\s*\d+\s*동업자|동업자|사용자|근로자|채권자|채무자|대여인|차용인|매도인|매수인|임대인|임차인|위탁자|수급인|수탁자|발주자|도급인|갑|을|병)"
    r"(?:\s*\([^)\n]{1,16}\))?\s*(?:[:·]\s*)?$"
)
_PARTY_KV_RE = re.compile(
    r"^(성\s*명|이\s*름|상\s*호(?:\([^)]+\))?|대표자|법인명|사업자\s*등록번호|주민\s*등록번호|생년월일|연락처|전화번호|이메일|사업장\s*주소|소재지|주\s*소)\s*[:·]?\s*(.+)$"
)
_NUMBERED_KV_RE = re.compile(r"^(\d{1,2}\.\s*[^:\n]{1,24}?)\s*:\s*(.*)$")


def _find_font_paths() -> tuple[Path | None, Path | None]:
    font_candidates = [
        (Path("C:/Windows/Fonts/malgun.ttf"), Path("C:/Windows/Fonts/malgunbd.ttf")),
        (Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"), Path("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf")),
    ]
    for reg_path, bold_path in font_candidates:
        if reg_path.is_file():
            return reg_path, bold_path if bold_path.is_file() else reg_path
    return None, None


def _ensure_korean_fonts() -> tuple[str, str]:
    """Register Malgun Gothic (or compatible Korean TTF) once for crisp ReportLab output."""
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return _FONT_REGULAR_NAME, _FONT_BOLD_NAME

    reg_path, bold_path = _find_font_paths()
    if reg_path is not None:
        pdfmetrics.registerFont(TTFont(_FONT_REGULAR_NAME, str(reg_path)))
        pdfmetrics.registerFont(TTFont(_FONT_BOLD_NAME, str(bold_path or reg_path)))
        _FONTS_REGISTERED = True
        return _FONT_REGULAR_NAME, _FONT_BOLD_NAME

    return "Helvetica", "Helvetica-Bold"


def _find_libreoffice_binary() -> str | None:
    """Locate LibreOffice soffice executable if installed on host."""
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for cand in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice",
        "/usr/bin/libreoffice",
    ):
        if Path(cand).is_file():
            return cand
    return None


def _find_flexible_span(document: str, snippet: str, start_pos: int = 0) -> tuple[int, int] | None:
    """Locate original snippet inside document from start_pos even when OCR spaces/newlines differ."""
    raw = re.sub(r"\.\.\.$|…$", "", snippet.strip()).strip()
    if len(raw) < 4:
        return None
    sub = document[start_pos:]
    idx = sub.find(raw)
    if idx != -1:
        return (start_pos + idx, start_pos + idx + len(raw))

    chars: list[str] = []
    indices: list[int] = []
    for offset, ch in enumerate(sub):
        if not ch.isspace():
            chars.append(ch)
            indices.append(start_pos + offset)
    target = re.sub(r"\s+", "", raw)
    if len(target) < 4:
        return None
    hit = "".join(chars).find(target)
    if hit == -1:
        return None
    return (indices[hit], indices[hit + len(target) - 1] + 1)


def _expand_span_cleanly(document: str, span: tuple[int, int], original_snippet: str) -> tuple[tuple[int, int], str]:
    """Preserve leading table-key or clause prefix and prevent truncated sentence tails."""
    start, end = span
    line_start = document.rfind("\n", 0, start) + 1
    line_end = document.find("\n", end)
    if line_end == -1:
        line_end = len(document)

    matched_text = document[start:end]
    prefix = ""
    m_lead = _LEADING_STRUCT_PREFIX_RE.match(matched_text)
    if m_lead:
        prefix = m_lead.group(1)

    tail = document[end:line_end]
    stripped_orig = original_snippet.strip()
    was_truncated = stripped_orig.endswith(("...", "…"))
    before_on_line = document[line_start:start]
    is_numbered_clause = bool(re.match(r"^\s*(?:\d+\)|\(\d+\)|[①-⑮]|제\s*\d+\s*조)", document[line_start:end]))
    prev_line_start = document.rfind("\n", 0, max(0, line_start - 1)) + 1
    prev_line = document[prev_line_start:max(0, line_start - 1)].strip()
    in_label_value_cell = (not before_on_line.strip()) and (2 <= len(prev_line) <= 16) and not prev_line.endswith((".", "다", "요"))
    if tail:
        m_boundary = _NEXT_CLAUSE_BOUNDARY_RE.search(tail)
        tail_seg = tail[: m_boundary.start()] if m_boundary else tail
        is_pipe_row = bool(re.search(r"[|｜ㅣ]", before_on_line) or re.search(r"[|｜ㅣ]", matched_text))
        ends_mid_sentence = bool(matched_text.rstrip()) and not matched_text.rstrip().endswith(("다.", ".", "요.", "함.", "음."))
        if is_pipe_row or was_truncated or ((is_numbered_clause or in_label_value_cell or ends_mid_sentence) and len(tail_seg.strip()) <= 260):
            end = end + len(tail_seg)

    # Absorb wrapped/multi-sentence continuation lines belonging to the same numbered clause or table value cell
    if is_numbered_clause or in_label_value_cell or not document[start:end].rstrip().endswith(("다.", ".", "요.")):
        probe = end
        absorbed_lines = 0
        while probe < len(document) and document[probe] == "\n" and absorbed_lines < 4:
            nxt_end = document.find("\n", probe + 1)
            if nxt_end == -1:
                nxt_end = len(document)
            nxt_line = document[probe + 1 : nxt_end].strip()
            if not nxt_line:
                break
            if (
                _SECTION_HEADING_RE.match(nxt_line)
                or _SIGNATURE_BLOCK_START_RE.match(nxt_line)
                or _PARTY_ROLE_HEADER_RE.match(nxt_line)
                or _CLAUSE_HANGING_RE.match(nxt_line)
                or re.match(r"^(?:제\s*\d+\s*조|\d{1,2}\.\s+\S|[•▪◦●○*-])", nxt_line)
                or (len(nxt_line) <= 16 and not nxt_line.endswith((".", "다", "요")))
            ):
                break
            if len(nxt_line) > 220:
                break
            end = nxt_end
            probe = nxt_end
            absorbed_lines += 1

    return (start, end), prefix


def _candidate_list_for_revision(orig: str, extra_origs: Sequence[str] = ()) -> list[str]:
    seen_clean: list[str] = []
    for raw in ([orig] if orig else []) + list(extra_origs):
        c = str(raw or "").strip()
        if len(c) >= 4 and c not in seen_clean:
            seen_clean.append(c)
        m_pipe = re.match(r"^[^|\n]{1,30}\s*[|｜ㅣ]\s*(.+)$", c)
        if m_pipe and len(m_pipe.group(1).strip()) >= 16:
            body_only = m_pipe.group(1).strip()
            if body_only not in seen_clean:
                seen_clean.append(body_only)
        m_colon = re.match(r"^(?:\d+\)|\(\d+\)|[①-⑮]|제\s*\d+\s*조[^:\n]{0,20})\s*[^:\n]{0,28}:\s*(.+)$", c)
        if m_colon and len(m_colon.group(1).strip()) >= 16:
            body_only = m_colon.group(1).strip()
            if body_only not in seen_clean:
                seen_clean.append(body_only)
        m_num_prefix = re.match(r"^(?:[①-⑮]|\d+\)|\(\d+\))\s+(.+)$", c)
        if m_num_prefix and len(m_num_prefix.group(1).strip()) >= 14:
            body_only = m_num_prefix.group(1).strip()
            if body_only not in seen_clean:
                seen_clean.append(body_only)
    seen_clean.sort(key=len, reverse=True)
    return seen_clean


def _replace_all_occurrences(
    rebuilt: str,
    candidates: Sequence[str],
    revised: str,
) -> tuple[str, int]:
    """Replace all non-overlapping matches of candidates cleanly without inline system markers."""
    seen_clean = _candidate_list_for_revision("", candidates)
    replaced_ranges: list[tuple[int, int]] = []
    replacements_done = 0

    for cand in seen_clean:
        pos = 0
        while pos < len(rebuilt):
            span = _find_flexible_span(rebuilt, cand, start_pos=pos)
            if span is None:
                break
            if any(not (span[1] <= r0 or span[0] >= r1) for r0, r1 in replaced_ranges):
                pos = span[1]
                continue
            full_span, prefix = _expand_span_cleanly(rebuilt, span, cand)
            replacement = f"{prefix}{revised}" if prefix else revised
            current_slice = rebuilt[full_span[0]:full_span[1]].strip()
            if current_slice == replacement.strip():
                replaced_ranges.append(full_span)
                pos = full_span[1]
                continue
            delta = len(replacement) - (full_span[1] - full_span[0])
            rebuilt = f"{rebuilt[:full_span[0]]}{replacement}{rebuilt[full_span[1]:]}"
            new_end = full_span[0] + len(replacement)
            shifted: list[tuple[int, int]] = []
            for r0, r1 in replaced_ranges:
                if r0 >= full_span[1]:
                    shifted.append((r0 + delta, r1 + delta))
                else:
                    shifted.append((r0, r1))
            shifted.append((full_span[0], new_end))
            replaced_ranges = shifted
            replacements_done += 1
            pos = new_end

    return rebuilt, replacements_done


def _next_article_number(document: str) -> int:
    nums = [int(m.group(1)) for m in re.finditer(r"제\s*(\d{1,3})\s*조", document)]
    return (max(nums) + 1) if nums else 1


def _next_numeric_section(document: str) -> int | None:
    nums = [int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d{1,2})\.\s+\S", document)]
    return (max(nums) + 1) if nums else None


def _josa_eun_neun(word: str) -> str:
    """Attach grammatically natural Korean topic particle 은/는."""
    w = word.strip()
    if not w:
        return ""
    ch = w[-1]
    if "가" <= ch <= "힣":
        return f"{w}{'은' if (ord(ch) - 0xAC00) % 28 != 0 else '는'}"
    return f"{w}은(는)"


def _josa_euro(word: str) -> str:
    """Attach grammatically natural Korean directional particle 으로/로 (ㄹ 받침 -> 로)."""
    w = word.strip()
    if not w:
        return "으로"
    ch = w[-1]
    if "가" <= ch <= "힣":
        jong = (ord(ch) - 0xAC00) % 28
        return "로" if jong in {0, 8} else "으로"
    return "으로"


def _strip_particle_artifacts(text: str) -> str:
    cleaned = text.replace("은(는)", "은").replace("이(가)", "이").replace("을(를)", "을")
    cleaned = re.sub(r"([가-힣])\(으\)로", lambda m: f"{m.group(1)}{_josa_euro(m.group(1))}", cleaned)
    return cleaned.strip()


def _clean_addition_clause(menu: str, value: str, example: str) -> tuple[str, bool]:
    """Build clean formal contract sentence for a missing clause; returns (text, used_placeholder)."""
    raw_val = _strip_particle_artifacts(value)
    if raw_val:
        if raw_val.endswith(("다.", "다", ".")):
            return raw_val, False
        prefix = "" if raw_val.startswith(menu) else f"{_josa_eun_neun(menu)} "
        suffix = " 정한다." if re.search(r"(?:으로|로)$", raw_val) else f"{_josa_euro(raw_val)} 정한다."
        return f"{prefix}{raw_val}{suffix}", False

    clean_ex = _strip_particle_artifacts(re.sub(r"^(?:예시?\s*[:·)]\s*)", "", example.strip()).strip())
    if clean_ex:
        if not clean_ex.endswith(("다.", "다", ".")):
            prefix = "" if clean_ex.startswith(menu) else f"{_josa_eun_neun(menu)} "
            suffix = " 정한다." if re.search(r"(?:으로|로|이내)$", clean_ex) else " 기준에 따른다."
            if clean_ex.endswith("이내"):
                suffix = "로 정한다."
            clean_ex = f"{prefix}{clean_ex}{suffix}"
        has_blank = ("OO" in clean_ex) or ("__" in clean_ex) or ("미정" in clean_ex)
        return clean_ex, has_blank

    return f"{menu}에 관한 구체적 사항은 당사자 간 서면 합의에 따라 정한다.", True


def _insert_before_signature_block(document: str, supplemental_lines: list[str]) -> str:
    """Insert supplemental clauses strictly after the last contract clause and right before closing/signatures."""
    if not supplemental_lines:
        return document
    lines = document.splitlines()
    last_clause_idx = -1
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if re.match(r"^(?:제\s*\d+\s*조|\d{1,2}\.\s+\S|\d+\)\s+|\(\d+\)\s+|[①-⑮]\s*)", s):
            last_clause_idx = idx

    cutoff = max(int(len(lines) * 0.45), last_clause_idx + 1)
    insert_idx: int | None = None
    for idx in range(cutoff, len(lines)):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        if _SIGNATURE_BLOCK_START_RE.match(stripped):
            insert_idx = idx
            break

    block = "\n".join(supplemental_lines)
    if insert_idx is None:
        return f"{document.rstrip()}\n\n{block}"

    before = "\n".join(lines[:insert_idx]).rstrip()
    after = "\n".join(lines[insert_idx:]).lstrip("\n")
    return f"{before}\n\n{block}\n\n{after}"


def _has_signature_block(document: str) -> bool:
    """Detect whether the document already ends with party signatures or seals."""
    tail = "\n".join(document.splitlines()[-18:])
    if re.search(r"\(\s*서명\s*\)|\(\s*인\s*\)|서명\s*[:·]\s*[_]+|서명\s*\(\s*또는\s*날인\s*\)|서명\s*또는\s*날인|날인", tail):
        return True
    party_hits = len(
        re.findall(
            r"(?m)^\s*(?:제\s*\d+\s*동업자|동업자|채권자|채무자|대여인|차용인|매도인|매수인|임대인|임차인|사용자|근로자|위탁자|수급인|갑|을)\b",
            tail,
        )
    )
    return party_hits >= 2


def _build_supplemental_block(
    document: str,
    unmatched_revisions: Sequence[Mapping[str, str]],
    additions: Sequence[Mapping[str, Any]],
) -> tuple[list[str], list[dict[str, str]], list[str]]:
    """Format supplemental additions / unmatched revisions cleanly and emit diff_rows."""
    supplemental_lines: list[str] = []
    extra_diff_rows: list[dict[str, str]] = []
    placeholder_menus: list[str] = []
    if not unmatched_revisions and not additions:
        return supplemental_lines, extra_diff_rows, placeholder_menus

    has_article_fmt = bool(re.search(r"제\s*\d+\s*조", document))
    next_num = _next_numeric_section(document)
    if not has_article_fmt and next_num is not None:
        supplemental_lines.append(f"{next_num}. 추가 보완 특약")
        sub_fmt = lambda n, label, body: f"{n}) {label}: {body}"
    else:
        next_art = _next_article_number(document)
        supplemental_lines.append(f"제{next_art}조 (추가 보완 특약)")
        sub_fmt = lambda n, label, body: f"({n}) {label}: {body}"

    item_no = 1
    for ur in unmatched_revisions:
        supplemental_lines.append(sub_fmt(item_no, ur["menu_label"], ur["revised_text"]))
        extra_diff_rows.append({
            "kind": "수정 특약",
            "menu_label": ur["menu_label"],
            "original_text": ur["original_text"],
            "revised_text": ur["revised_text"],
            "legal_basis": ur["legal_basis"],
        })
        item_no += 1
    for add in additions:
        menu = str(add.get("menu_label") or "누락 보완").strip()
        val = str(add.get("value") or "").strip()
        ex = str(add.get("example") or "").strip()
        basis = str(add.get("legal_basis") or "").strip()
        clause_body, used_placeholder = _clean_addition_clause(menu, val, ex)
        if used_placeholder:
            placeholder_menus.append(menu)
        supplemental_lines.append(sub_fmt(item_no, menu, clause_body))
        extra_diff_rows.append({
            "kind": "누락 보완",
            "menu_label": menu,
            "original_text": "원본 내 미기재",
            "revised_text": clause_body,
            "legal_basis": basis or "-",
        })
        item_no += 1

    return supplemental_lines, extra_diff_rows, placeholder_menus


_DELETE_INSTRUCTION_RE = re.compile(
    r"^(?:\[삭제\]|삭제(?:\s*권고|\s*요청|\s*바람)?|조항\s*(?:전면\s*)?삭제)$"
)


def _is_deletion_instruction(text: str) -> bool:
    return bool(_DELETE_INSTRUCTION_RE.match((text or "").strip()))


def _build_tracked_items_from_original(
    original_document: str,
    replacement_records: Sequence[Mapping[str, Any]],
    supplemental_diff_rows: Sequence[Mapping[str, str]],
) -> list[dict[str, str]]:
    """Build ordered contract timeline classifying every original unit as kept/modified/deleted plus added items."""
    text = (original_document or "").strip()
    if not text:
        return [
            {
                "status": "added",
                "menu_label": str(sr.get("menu_label") or ""),
                "original_text": "",
                "revised_text": str(sr.get("revised_text") or ""),
                "legal_basis": str(sr.get("legal_basis") or ""),
            }
            for sr in supplemental_diff_rows
            if str(sr.get("revised_text") or "").strip()
        ]

    # Locate exact non-overlapping spans inside original document
    spans: list[tuple[int, int, dict[str, Any]]] = []
    for rec in replacement_records:
        cands = list(rec.get("candidates") or ())
        rev_text = str(rec.get("revised_text") or "").strip()
        is_del = bool(rec.get("is_deleted"))
        menu = str(rec.get("menu_label") or "").strip()
        basis = str(rec.get("legal_basis") or "").strip()
        for cand in _candidate_list_for_revision("", cands):
            pos = 0
            while pos < len(text):
                sp = _find_flexible_span(text, cand, start_pos=pos)
                if sp is None:
                    break
                if any(not (sp[1] <= s0 or sp[0] >= s1) for s0, s1, _ in spans):
                    pos = sp[1]
                    continue
                full_sp, prefix = _expand_span_cleanly(text, sp, cand)
                if any(not (full_sp[1] <= s0 or full_sp[0] >= s1) for s0, s1, _ in spans):
                    pos = sp[1]
                    continue
                orig_slice = text[full_sp[0]:full_sp[1]].strip()
                rev_full = "" if is_del else (f"{prefix}{rev_text}" if prefix and not rev_text.startswith(prefix.strip()) else rev_text)
                spans.append((
                    full_sp[0],
                    full_sp[1],
                    {
                        "status": "deleted" if is_del else "modified",
                        "menu_label": menu,
                        "original_text": orig_slice,
                        "revised_text": rev_full,
                        "legal_basis": basis,
                    },
                ))
                pos = full_sp[1]

    spans.sort(key=lambda x: x[0])
    tracked: list[dict[str, str]] = []

    def _emit_kept_chunk(chunk_str: str) -> None:
        for raw_ln in chunk_str.splitlines():
            s = raw_ln.strip()
            if not s or _TOP_METADATA_NOTE_RE.search(s) or re.match(r"^\d{1,2}$", s):
                continue
            tracked.append({
                "status": "kept",
                "menu_label": "",
                "original_text": s,
                "revised_text": s,
                "legal_basis": "",
            })

    cursor = 0
    for s0, s1, meta in spans:
        if s0 > cursor:
            _emit_kept_chunk(text[cursor:s0])
        tracked.append(meta)
        cursor = max(cursor, s1)
    if cursor < len(text):
        _emit_kept_chunk(text[cursor:])

    # Append supplemented/added clauses right before signatures
    insert_pos = len(tracked)
    for idx in range(max(0, len(tracked) - 10), len(tracked)):
        if _SIGNATURE_BLOCK_START_RE.match(tracked[idx].get("original_text") or ""):
            insert_pos = idx
            break

    added_entries = [
        {
            "status": "added",
            "menu_label": str(sr.get("menu_label") or ""),
            "original_text": "",
            "revised_text": str(sr.get("revised_text") or ""),
            "legal_basis": str(sr.get("legal_basis") or ""),
        }
        for sr in supplemental_diff_rows
        if str(sr.get("revised_text") or "").strip()
    ]
    if added_entries:
        tracked = [*tracked[:insert_pos], *added_entries, *tracked[insert_pos:]]
    return tracked


def apply_contract_revisions(
    document_text: str,
    revisions: Sequence[Mapping[str, Any]] = (),
    additions: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Apply clean all-occurrence replacements, deletions, pre-signature supplements, and build tracked_items."""
    rebuilt = document_text.strip()
    diff_rows: list[dict[str, str]] = []
    unmatched_revisions: list[dict[str, str]] = []
    replacement_records: list[dict[str, Any]] = []
    replaced_count = 0

    replaced_clauses_origs: list[str] = []

    for rev in revisions:
        menu = str(rev.get("menu_label") or "조항 수정").strip()
        orig = str(rev.get("original_text") or "").strip()
        extra_origs = [str(x).strip() for x in (rev.get("extra_originals") or ()) if str(x).strip()]
        revised = str(rev.get("revised_text") or "").strip()
        basis = str(rev.get("legal_basis") or "").strip()
        if not revised:
            continue

        is_del = _is_deletion_instruction(revised)
        target_replacement = "" if is_del else revised
        candidates = ([orig] if orig else []) + extra_origs
        rebuilt, hits = _replace_all_occurrences(rebuilt, candidates, target_replacement)
        if hits > 0:
            replaced_count += 1
            raw_orig_disp = orig or (extra_origs[0] if extra_origs else "-")
            clean_orig_disp = re.sub(r"^[|｜ㅣ]\s*", "", raw_orig_disp).strip() or raw_orig_disp
            replaced_clauses_origs.extend(candidates)
            replacement_records.append({
                "candidates": candidates,
                "revised_text": revised,
                "is_deleted": is_del,
                "menu_label": menu,
                "legal_basis": basis or "-",
            })
            diff_rows.append({
                "kind": "삭제 반영" if is_del else "수정 반영",
                "menu_label": menu,
                "original_text": clean_orig_disp,
                "revised_text": "[조항 삭제]" if is_del else revised,
                "legal_basis": basis or "-",
            })
        elif not is_del:
            already_covered = any(
                (len(c) >= 16 and any(c[:24] in rc or rc[:24] in c for rc in replaced_clauses_origs))
                for c in candidates
            )
            if already_covered:
                diff_rows.append({
                    "kind": "통합 반영",
                    "menu_label": menu,
                    "original_text": orig or "-",
                    "revised_text": revised,
                    "legal_basis": basis or "-",
                })
            else:
                unmatched_revisions.append({
                    "menu_label": menu,
                    "revised_text": revised,
                    "original_text": orig or "원문 내 해당 조항 미특정 (추가 특약 편제)",
                    "legal_basis": basis or "-",
                })

    supplemental_lines, sup_diff_rows, placeholder_menus = _build_supplemental_block(
        rebuilt, unmatched_revisions, additions
    )
    diff_rows.extend(sup_diff_rows)
    if supplemental_lines:
        rebuilt = _insert_before_signature_block(rebuilt, supplemental_lines)

    tracked_items = _build_tracked_items_from_original(document_text, replacement_records, sup_diff_rows)
    return {
        "revised_document": rebuilt,
        "diff_rows": diff_rows,
        "tracked_items": tracked_items,
        "replaced_count": replaced_count,
        "added_count": len(unmatched_revisions) + len(additions),
        "placeholder_menus": placeholder_menus,
    }


def _safe_para_html(text: str) -> str:
    return escape(text).replace("\n", "<br/>")


def _split_pipe_cells(line: str) -> list[str] | None:
    """Detect structured pipe-delimited table rows (e.g. '항목 | 내용')."""
    if not re.search(r"[|｜]|\s+ㅣ\s+", line):
        return None
    parts = [p.strip() for p in re.split(r"\s*(?:[|｜]|\s+ㅣ\s+)\s*", line.strip())]
    if len(parts) < 2 or not any(parts):
        return None
    if len(parts[0]) > 42:
        return None
    return parts


def _consume_party_block_table(lines: list[str], start: int, styles: Mapping[str, ParagraphStyle]) -> tuple[Table | None, int]:
    """Group party definitions (inline or split-line OCR keys/values) into a side-by-side 2-column form table."""
    n = len(lines)
    groups: list[tuple[str, list[tuple[str, str]]]] = []
    idx = start
    while idx < n:
        line = lines[idx].strip()
        if not line:
            idx += 1
            continue
        if _PARTY_ROLE_HEADER_RE.match(line) and not _PARTY_KV_RE.match(line):
            title = line.rstrip(":")
            if idx + 1 < n and _PAREN_QUALIFIER_RE.match(lines[idx + 1].strip()):
                title = f"{title} {lines[idx + 1].strip()}"
                idx += 1
            groups.append((title, []))
            idx += 1
            continue
        if groups and len(groups[-1][1]) < 6:
            m_kv = _PARTY_KV_RE.match(line)
            if m_kv:
                groups[-1][1].append((m_kv.group(1).strip(), m_kv.group(2).strip()))
                idx += 1
                continue
            m_key_only = _STANDALONE_PARTY_KEY_RE.match(line)
            if m_key_only and idx + 1 < n:
                nxt_val = lines[idx + 1].strip()
                if nxt_val and not _PARTY_ROLE_HEADER_RE.match(nxt_val) and not _SECTION_HEADING_RE.match(nxt_val):
                    groups[-1][1].append((m_key_only.group(1).strip(), nxt_val))
                    idx += 2
                    continue
        break

    if len(groups) < 2 or sum(len(kv) for _, kv in groups) < 2:
        return None, start

    # Build balanced 2-column table (supports 2 main parties cleanly; extra parties stack cleanly as additional row pairs)
    row_cells: list[list[Any]] = []
    for p_idx in range(0, len(groups), 2):
        pair = groups[p_idx : p_idx + 2]
        hdr_row = []
        body_row = []
        for title, kvs in pair:
            hdr_row.append(Paragraph(_safe_para_html(title), styles["tbl_key"]))
            kv_lines = [f"<b>{escape(k)}</b>: {escape(v)}" for k, v in kvs] or ["-"]
            body_row.append(Paragraph("<br/>".join(kv_lines), styles["tbl_val"]))
        while len(hdr_row) < 2:
            hdr_row.append(Paragraph("", styles["tbl_key"]))
            body_row.append(Paragraph("", styles["tbl_val"]))
        row_cells.append(hdr_row)
        row_cells.append(body_row)

    tbl = Table(row_cells, colWidths=[89 * mm, 89 * mm])
    style_cmds: list[Any] = [
        ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#475569")),
        ("INNERGRID", (0, 0), (-1, -1), 0.45, colors.HexColor("#cbd5e1")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#94a3b8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
    ]
    for r_i in range(0, len(row_cells), 2):
        style_cmds.append(("BACKGROUND", (0, r_i), (-1, r_i), colors.HexColor("#f1f5f9")))
    tbl.setStyle(TableStyle(style_cmds))
    return tbl, idx


def _consume_numbered_kv_table(lines: list[str], start: int, styles: Mapping[str, ParagraphStyle]) -> tuple[Table | None, int]:
    """Group consecutive '2. 계약일 : ...' + '• ...' condition rows into a crisp 2-column contract grid."""
    n = len(lines)
    rows_collected: list[tuple[str, list[str]]] = []
    idx = start
    while idx < n:
        s = lines[idx].strip()
        if not s:
            # Look ahead past single blank line only if next non-empty matches another numbered kv
            k = idx + 1
            while k < n and not lines[k].strip():
                k += 1
            if k < n and _NUMBERED_KV_RE.match(lines[k].strip()):
                idx = k
                continue
            break
        if _split_pipe_cells(s) is not None or _SIGNATURE_BLOCK_START_RE.match(s):
            break
        m_num = _NUMBERED_KV_RE.match(s)
        if not m_num:
            break
        label = m_num.group(1).strip()
        first_val = m_num.group(2).strip()
        val_lines: list[str] = [first_val] if first_val else []
        j = idx + 1
        while j < n:
            nxt = lines[j].strip()
            if not nxt:
                break
            if _NUMBERED_KV_RE.match(nxt) or _SECTION_HEADING_RE.match(nxt) or _SIGNATURE_BLOCK_START_RE.match(nxt):
                break
            if nxt.startswith(("•", "-", "·", "*", "◦")):
                val_lines.append(nxt)
                j += 1
            else:
                break
        rows_collected.append((label, val_lines or ["-"]))
        idx = j

    if len(rows_collected) < 3:
        return None, start

    tbl_data = [
        [
            Paragraph(_safe_para_html(lbl), styles["tbl_key"]),
            Paragraph(_safe_para_html("\n".join(vals)), styles["tbl_val"]),
        ]
        for lbl, vals in rows_collected
    ]
    tbl = Table(tbl_data, colWidths=[40 * mm, 138 * mm])
    tbl.setStyle(TableStyle([
        ("LINEABOVE", (0, 0), (-1, 0), 0.85, colors.HexColor("#334155")),
        ("LINEBELOW", (0, -1), (-1, -1), 0.85, colors.HexColor("#334155")),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("LINEBEFORE", (0, 0), (0, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("LINEAFTER", (-1, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f8fafc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 3.8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.8),
    ]))
    return tbl, idx


def _looks_like_table_label(line: str) -> bool:
    """Detect short OCR table-row field headers (e.g. '차용원금', '이자', '원금 변제기', '작성일 및 교부일')."""
    s = line.strip()
    if not (2 <= len(s) <= 16):
        return False
    if s.endswith((".", "다", "함", "음", "요", "?", "!")):
        return False
    if _TABLE_LABEL_BLOCKLIST_RE.search(s):
        return False
    if _PARTY_ROLE_HEADER_RE.match(s) or _SIGNATURE_BLOCK_START_RE.match(s) or _SECTION_HEADING_RE.match(s):
        return False
    return True


def _consume_label_value_block_table(lines: list[str], start: int, styles: Mapping[str, ParagraphStyle]) -> tuple[Table | None, int]:
    """Group consecutive OCR split-line 'Label\\nValue' table rows into a bordered 2-column form table."""
    n = len(lines)
    pairs: list[tuple[str, list[str]]] = []
    idx = start
    while idx < n:
        s = lines[idx].strip()
        if not s:
            k = idx + 1
            while k < n and not lines[k].strip():
                k += 1
            if k < n and _looks_like_table_label(lines[k].strip()):
                idx = k
                continue
            break
        if not _looks_like_table_label(s):
            break

        j = idx + 1
        while j < n and not lines[j].strip():
            j += 1
        if j >= n:
            break
        first_val = lines[j].strip()
        if _SECTION_HEADING_RE.match(first_val) or _PARTY_ROLE_HEADER_RE.match(first_val) or _looks_like_table_label(first_val):
            break
        if _SIGNATURE_BLOCK_START_RE.match(first_val) and not re.match(r"^\d{4}\s*년\s*\d{1,2}\s*월", first_val):
            break

        val_lines = [first_val]
        j += 1
        while j < n:
            nxt = lines[j].strip()
            if not nxt:
                break
            if (
                _SECTION_HEADING_RE.match(nxt)
                or _PARTY_ROLE_HEADER_RE.match(nxt)
                or _looks_like_table_label(nxt)
                or _CLAUSE_HANGING_RE.match(nxt)
                or (_SIGNATURE_BLOCK_START_RE.match(nxt) and not re.match(r"^\d{4}\s*년", nxt))
            ):
                break
            val_lines.append(nxt)
            j += 1

        pairs.append((s.rstrip(":"), val_lines))
        idx = j

    if len(pairs) < 2:
        return None, start

    tbl_data = [
        [
            Paragraph(_safe_para_html(lbl), styles["tbl_key"]),
            Paragraph(_safe_para_html("\n".join(vals)), styles["tbl_val"]),
        ]
        for lbl, vals in pairs
    ]
    tbl = Table(tbl_data, colWidths=[40 * mm, 138 * mm])
    tbl.setStyle(TableStyle([
        ("LINEABOVE", (0, 0), (-1, 0), 0.85, colors.HexColor("#334155")),
        ("LINEBELOW", (0, -1), (-1, -1), 0.85, colors.HexColor("#334155")),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("LINEBEFORE", (0, 0), (0, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("LINEAFTER", (-1, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f8fafc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 4.0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.0),
    ]))
    return tbl, idx


def _consume_side_by_side_signatures(lines: list[str], start: int, styles: Mapping[str, ParagraphStyle]) -> tuple[KeepTogether | None, int]:
    """Render stacked closing party blocks ('사용자 ... 서명' / '근로자 ... 서명') side-by-side."""
    n = len(lines)
    if start < int(n * 0.45):
        return None, start
    groups: list[list[str]] = []
    idx = start
    while idx < n:
        s = lines[idx].strip()
        if not s:
            idx += 1
            continue
        is_party = bool(_PARTY_ROLE_HEADER_RE.match(s)) or bool(
            re.match(r"^(?:제\s*\d+\s*동업자|동업자|채권자|채무자|대여인|차용인|매도인|매수인|임대인|임차인|사용자|근로자|갑|을)\b", s)
        )
        if is_party and (
            _PARTY_ROLE_HEADER_RE.match(s)
            or any(tag in s for tag in ("(서명)", "(인)", "성명", "대표", "주식회사", "/"))
        ):
            groups.append([s])
            idx += 1
            continue
        if groups:
            groups[-1].append(s)
            idx += 1
            continue
        break

    if len(groups) != 2 or idx < n:
        return None, start

    def _sig_parts(group_lines: list[str]) -> tuple[str, str, str]:
        role_hdr = group_lines[0]
        detail_lines: list[str] = []
        sign_line = "서명 (또는 날인)"
        for k, ln in enumerate(group_lines[1:], 1):
            if k == 1 and _PAREN_QUALIFIER_RE.match(ln):
                role_hdr = f"{role_hdr} {ln}"
                continue
            if re.search(r"서명|날인|\(인\)", ln):
                sign_line = re.sub(r"[:：\s_]+$", "", ln).strip() or "서명 (또는 날인)"
            else:
                m_kv = _PARTY_KV_RE.match(ln)
                if m_kv:
                    detail_lines.append(f"<b>{escape(m_kv.group(1).strip())}</b>: {escape(m_kv.group(2).strip())}")
                else:
                    detail_lines.append(escape(ln))
        return escape(role_hdr), "<br/>".join(detail_lines) or "&nbsp;", escape(sign_line)

    l_hdr, l_body, l_sign = _sig_parts(groups[0])
    r_hdr, r_body, r_sign = _sig_parts(groups[1])

    sig_tbl = Table(
        [
            [Paragraph(l_hdr, styles["tbl_key"]), Paragraph(r_hdr, styles["tbl_key"])],
            [Paragraph(l_body, styles["tbl_val"]), Paragraph(r_body, styles["tbl_val"])],
            [Paragraph(f"{l_sign}:  ____________________", styles["sig_line"]), Paragraph(f"{r_sign}:  ____________________", styles["sig_line"])],
        ],
        colWidths=[89 * mm, 89 * mm],
    )
    sig_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#475569")),
        ("LINEBEFORE", (1, 0), (1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#94a3b8")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("BACKGROUND", (0, 1), (-1, -1), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, 0), 4),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("TOPPADDING", (0, 1), (-1, 1), 5),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 4),
        ("TOPPADDING", (0, 2), (-1, 2), 6),
        ("BOTTOMPADDING", (0, 2), (-1, 2), 6),
    ]))
    return KeepTogether([Spacer(1, 2.5 * mm), sig_tbl]), idx


def _render_contract_story(
    revised_text: str,
    styles: Mapping[str, ParagraphStyle],
) -> list[Any]:
    """Parse contract text into centered title, structured form tables, clauses, and 2-col signatures."""
    story: list[Any] = []
    lines = revised_text.splitlines()
    n = len(lines)
    i = 0

    # Strip dummy/test metadata notes (e.g. '테스트용·가상 정보') and promote true contract title
    while i < n and not lines[i].strip():
        i += 1

    seen_title_clean = ""
    look = i
    for _ in range(4):
        while look < n and not lines[look].strip():
            look += 1
        if look >= n:
            break
        cand = lines[look].strip()
        if _split_pipe_cells(cand) is not None or _SECTION_HEADING_RE.match(cand) or len(cand) > 40:
            break
        # Drop pure test/dummy label lines such as '테스트용·가상 정보'
        if _TOP_METADATA_NOTE_RE.search(cand) and not _CONTRACT_TITLE_RE.search(cand):
            look += 1
            i = look
            continue
        cleaned_title = _TOP_METADATA_STRIP_INLINE_RE.sub("", cand).strip() or cand
        seen_title_clean = cleaned_title
        story.append(Paragraph(_safe_para_html(cleaned_title), styles["doc_title"]))
        look += 1
        if look < n and re.match(r"^\([^)]{2,40}\)$", lines[look].strip()):
            sub_cand = _TOP_METADATA_STRIP_INLINE_RE.sub("", lines[look].strip()).strip()
            sub_cand = re.sub(r"^\(\s*[-·]?\s*\)$", "", sub_cand).strip()
            if sub_cand and not _TOP_METADATA_NOTE_RE.search(sub_cand):
                story.append(Paragraph(_safe_para_html(sub_cand), styles["doc_subtitle"]))
            look += 1
        story.append(Spacer(1, 2.5 * mm))
        story.append(HRFlowable(width="100%", thickness=1.1, color=colors.HexColor("#1e293b")))
        story.append(Spacer(1, 4.5 * mm))
        i = look
        break

    while i < n:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped:
            story.append(Spacer(1, 1.8 * mm))
            i += 1
            continue

        # 1. Pipe-delimited rows -> bordered table
        cells = _split_pipe_cells(stripped)
        if cells is not None:
            raw_rows: list[list[str]] = [cells]
            j = i + 1
            while j < n:
                nxt = lines[j].strip()
                nxt_cells = _split_pipe_cells(nxt) if nxt else None
                if nxt_cells is not None:
                    raw_rows.append(nxt_cells)
                    j += 1
                else:
                    break
            max_cols = max(len(r) for r in raw_rows)
            filtered_rows = [
                r for r in raw_rows
                if not (
                    re.match(r"^(?:계속\s*[|｜ㅣ]?\s*서명\s*및\s*체결|서명\s*및\s*체결)$", " ".join(r).strip())
                    or (_TOP_METADATA_NOTE_RE.search(" ".join(r)) and not re.search(r"성명|상호|대표|주소|기간|금액", " ".join(r)))
                )
            ]
            if not filtered_rows:
                i = j
                continue
            norm_rows: list[list[Any]] = []
            for r in filtered_rows:
                padded = r + [""] * (max_cols - len(r))
                norm_rows.append([
                    Paragraph(
                        _safe_para_html(padded[c]),
                        styles["tbl_key"] if c == 0 and max_cols == 2 else styles["tbl_val"],
                    )
                    for c in range(max_cols)
                ])
            col_widths = [42 * mm, 136 * mm] if max_cols == 2 else [(178.0 / max_cols) * mm] * max_cols
            tbl = Table(norm_rows, colWidths=col_widths)
            tbl_style: list[Any] = [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#94a3b8")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
            ]
            if max_cols == 2:
                tbl_style.append(("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f8fafc")))
            tbl.setStyle(TableStyle(tbl_style))
            story.append(tbl)
            story.append(Spacer(1, 2.5 * mm))
            i = j
            continue

        # 2. OCR side-by-side signature blocks at end of document
        sig_block, sig_next = _consume_side_by_side_signatures(lines, i, styles)
        if sig_block is not None:
            story.append(sig_block)
            i = sig_next
            continue

        # 3. OCR two-party definition block (e.g. '사용자 (회사)' / '근로자')
        party_tbl, party_next = _consume_party_block_table(lines, i, styles)
        if party_tbl is not None:
            story.append(party_tbl)
            story.append(Spacer(1, 2.5 * mm))
            i = party_next
            continue

        # 4. Consecutive numbered key: value condition rows -> structured 2-column grid
        kv_tbl, kv_next = _consume_numbered_kv_table(lines, i, styles)
        if kv_tbl is not None:
            story.append(kv_tbl)
            story.append(Spacer(1, 2.5 * mm))
            i = kv_next
            continue

        # 4b. OCR split-line label/value tables (e.g. '차용원금\n금 일천만 원정...')
        lv_tbl, lv_next = _consume_label_value_block_table(lines, i, styles)
        if lv_tbl is not None:
            story.append(lv_tbl)
            story.append(Spacer(1, 2.5 * mm))
            i = lv_next
            continue

        # 5. Section / Article headings
        if _SECTION_HEADING_RE.match(stripped) and len(stripped) <= 65:
            story.append(Paragraph(_safe_para_html(stripped), styles["heading"]))
            i += 1
            continue

        # 6. Centered closing date line near end
        if i >= int(n * 0.45) and re.match(r"^\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일\s*$", stripped):
            story.append(Spacer(1, 2.5 * mm))
            story.append(Paragraph(_safe_para_html(stripped), styles["centered"]))
            story.append(Spacer(1, 2.5 * mm))
            i += 1
            continue

        # Skip stray test/dummy notice, standalone page numbers, running headers, or review memos
        if re.match(r"^\d{1,2}$", stripped):
            i += 1
            continue
        if _TOP_METADATA_NOTE_RE.search(stripped) and len(stripped) <= 140 and not re.search(r"^(?:제\s*\d+\s*동업자|동업자|채권자|채무자|사용자|근로자|임대인|임차인|매도인|매수인)\b", stripped):
            i += 1
            continue
        if re.match(r"^(?:검토\s*메모\s*:.*|계속(?:\s*[|｜ㅣ]?\s*서명\s*및\s*체결)?|서명\s*및\s*체결)$", stripped):
            i += 1
            continue
        if seen_title_clean and i >= int(n * 0.45) and stripped == seen_title_clean:
            i += 1
            continue

        para_style = styles["clause"] if _CLAUSE_HANGING_RE.match(stripped) else styles["body"]
        story.append(Paragraph(_safe_para_html(stripped), para_style))
        i += 1

    # Add generic signature grid ONLY if the document itself does not already include signatures
    if not _has_signature_block(revised_text):
        story.append(Spacer(1, 5 * mm))
        sig_tbl = Table(
            [
                [Paragraph("<b>당사자 확인 및 서명·날인</b>", styles["tbl_key"]), Paragraph("", styles["tbl_val"])],
                [
                    Paragraph("갑 (채권자·매도인·임대인·사용자): ________________ (서명 또는 인)", styles["tbl_val"]),
                    Paragraph("을 (채무자·매수인·임차인·근로자): ________________ (서명 또는 인)", styles["tbl_val"]),
                ],
            ],
            colWidths=[89 * mm, 89 * mm],
        )
        sig_tbl.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#94a3b8")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
            ("SPAN", (0, 0), (1, 0)),
            ("PADDING", (0, 0), (-1, -1), 7),
        ]))
        story.append(sig_tbl)

    return story


def _default_reportlab_styles(font_reg: str, font_bold: str) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()["Normal"]
    return {
        "doc_title": ParagraphStyle("CKDocTitle", parent=base, fontName=font_bold, fontSize=17.5, leading=22, alignment=TA_CENTER, textColor=colors.HexColor("#0f172a")),
        "doc_subtitle": ParagraphStyle("CKDocSub", parent=base, fontName=font_reg, fontSize=8.8, leading=12, alignment=TA_CENTER, textColor=colors.HexColor("#475569")),
        "heading": ParagraphStyle("CKHeading", parent=base, fontName=font_bold, fontSize=10.2, leading=14, spaceBefore=5.5, spaceAfter=2.5, keepWithNext=True, textColor=colors.HexColor("#0f172a")),
        "body": ParagraphStyle("CKBody", parent=base, fontName=font_reg, fontSize=9.3, leading=13.8, spaceAfter=2.2, textColor=colors.HexColor("#111827")),
        "clause": ParagraphStyle("CKClause", parent=base, fontName=font_reg, fontSize=9.3, leading=13.8, leftIndent=13, firstLineIndent=-13, spaceAfter=2.8, textColor=colors.HexColor("#111827")),
        "centered": ParagraphStyle("CKCentered", parent=base, fontName=font_reg, fontSize=9.3, leading=13.5, alignment=TA_CENTER, textColor=colors.HexColor("#111827")),
        "tbl_key": ParagraphStyle("CKTblKey", parent=base, fontName=font_bold, fontSize=8.8, leading=12.4, alignment=TA_LEFT, textColor=colors.HexColor("#1e293b")),
        "tbl_val": ParagraphStyle("CKTblVal", parent=base, fontName=font_reg, fontSize=8.8, leading=12.8, alignment=TA_LEFT, textColor=colors.HexColor("#111827")),
        "sig_line": ParagraphStyle("CKSigLine", parent=base, fontName=font_reg, fontSize=8.6, leading=12, alignment=TA_LEFT, textColor=colors.HexColor("#334155")),
        "app_title": ParagraphStyle("CKAppTitle", parent=base, fontName=font_bold, fontSize=13.5, leading=18, textColor=colors.HexColor("#0f172a")),
        "app_sub": ParagraphStyle("CKAppSub", parent=base, fontName=font_reg, fontSize=9.0, leading=13, textColor=colors.HexColor("#475569")),
        "app_sec": ParagraphStyle("CKAppSec", parent=base, fontName=font_bold, fontSize=10.5, leading=15, spaceBefore=7, spaceAfter=4, textColor=colors.HexColor("#1e3a8a")),
        "notice": ParagraphStyle("CKNotice", parent=base, fontName=font_reg, fontSize=8.5, leading=12.5, textColor=colors.HexColor("#7c2d12")),
        "cell": ParagraphStyle("CKCell", parent=base, fontName=font_reg, fontSize=8.2, leading=11.8, textColor=colors.HexColor("#1e293b")),
        "cell_hdr": ParagraphStyle("CKCellHdr", parent=base, fontName=font_bold, fontSize=8.4, leading=12, textColor=colors.white),
    }


def _build_appendix_flowables(
    *,
    doc_type_name: str,
    role_label: str,
    diff_rows: Sequence[Mapping[str, str]],
    cautions: Sequence[Mapping[str, Any]],
    placeholder_menus: Sequence[str],
    styles: Mapping[str, ParagraphStyle],
) -> list[Any]:
    story: list[Any] = [
        Paragraph("부록. CHECKON 검토 주의사항 · 변경 전·후 대비표 및 법적 근거", styles["app_title"]),
    ]
    meta_parts = [f"대상 문서: {doc_type_name}", f"반영 내역 {len(diff_rows)}건"]
    if role_label:
        meta_parts.insert(1, f"검토 입장: {role_label}")
    story.append(Paragraph(_safe_para_html(" · ".join(meta_parts)), styles["app_sub"]))
    story.append(Spacer(1, 3 * mm))

    notice_tbl = Table(
        [[Paragraph(
            _safe_para_html(
                "※ 본 부록은 CHECKON 검토 결과에 따른 참고 자료이며 법률 자문이나 적법성 보증이 아닙니다. "
                "앞면의 수정 계약서 최종본을 인쇄·날인하기 전 아래 주의사항과 당사자 간 합의 조건을 최종 확인하시기 바랍니다."
            ),
            styles["notice"],
        )]],
        colWidths=[178 * mm],
    )
    notice_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fff7ed")),
        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#fdba74")),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(notice_tbl)
    story.append(Spacer(1, 4 * mm))

    if cautions or placeholder_menus:
        story.append(Paragraph("1. 서명 전 주의사항 및 이행·기한 확인 체크리스트", styles["app_sec"]))
        caution_rows: list[list[Any]] = [[
            Paragraph("확인 항목 / 상태", styles["cell_hdr"]),
            Paragraph("확인·이행 사항", styles["cell_hdr"]),
            Paragraph("주의 사유 및 관련 근거", styles["cell_hdr"]),
        ]]
        if placeholder_menus:
            caution_rows.append([
                Paragraph(_safe_para_html("미입력 보완 항목\n[기재 확인 필요]"), styles["cell"]),
                Paragraph(
                    _safe_para_html(
                        f"보완 특약({', '.join(placeholder_menus)})에 예시 표기(OO 등)가 남아 있는 경우 서명 전 구체적 일자·수치를 확정해 기입하세요."
                    ),
                    styles["cell"],
                ),
                Paragraph("당사자 합의 확정 필요", styles["cell"]),
            ])
        for c in cautions:
            label = str(c.get("menu_label") or "확인 사항").strip()
            cond = str(c.get("deadline_or_condition") or "").strip()
            status_tag = "확인 완료" if c.get("checked") else "서명 전 확인"
            head_txt = f"{label}" + (f"\n({cond})" if cond else "") + f"\n[{status_tag}]"
            action = str(c.get("action_text") or "").strip()
            reason = str(c.get("reason") or "").strip()
            basis = str(c.get("legal_basis") or "").strip()
            reason_full = f"{reason}" + (f"\n근거: {basis}" if basis else "")
            caution_rows.append([
                Paragraph(_safe_para_html(head_txt), styles["cell"]),
                Paragraph(_safe_para_html(action or "-"), styles["cell"]),
                Paragraph(_safe_para_html(reason_full or "-"), styles["cell"]),
            ])
        caution_tbl = Table(caution_rows, colWidths=[38 * mm, 70 * mm, 70 * mm], repeatRows=1)
        caution_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(caution_tbl)
        story.append(Spacer(1, 5 * mm))

    if diff_rows:
        sec_no = "2. " if (cautions or placeholder_menus) else "1. "
        story.append(Paragraph(f"{sec_no}조항 변경 전·후 대비표 및 법적 근거", styles["app_sec"]))
        table_data: list[list[Any]] = [[
            Paragraph("항목 (구분)", styles["cell_hdr"]),
            Paragraph("기존 원문", styles["cell_hdr"]),
            Paragraph("수정·보완 반영 내용", styles["cell_hdr"]),
            Paragraph("법적 근거", styles["cell_hdr"]),
        ]]
        for row in diff_rows:
            table_data.append([
                Paragraph(_safe_para_html(f"[{row['kind']}]\n{row['menu_label']}"), styles["cell"]),
                Paragraph(_safe_para_html(row["original_text"][:500]), styles["cell"]),
                Paragraph(_safe_para_html(row["revised_text"][:500]), styles["cell"]),
                Paragraph(_safe_para_html(row["legal_basis"][:240]), styles["cell"]),
            ])
        diff_tbl = Table(table_data, colWidths=[28 * mm, 50 * mm, 58 * mm, 42 * mm], repeatRows=1)
        diff_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("PADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(diff_tbl)

    return story


def _render_flowables_pdf(story: list[Any], title: str, font_reg: str) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=13 * mm,
        bottomMargin=14 * mm,
        title=title,
    )

    def _draw_footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont(font_reg, 8)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawCentredString(A4[0] / 2, 10 * mm, f"- {doc_obj.page} -")
        canvas.restoreState()

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buf.getvalue()


def _merge_supplement_and_appendix(
    base_pdf_bytes: bytes,
    *,
    doc_type_name: str,
    role_label: str,
    supplemental_lines: list[str],
    diff_rows: list[dict[str, str]],
    cautions: Sequence[Mapping[str, Any]],
    placeholder_menus: list[str],
    include_diff_table: bool,
    font_reg: str,
    styles: Mapping[str, ParagraphStyle],
) -> bytes:
    """Append optional supplemental-clauses rider page + appendix onto an existing PDF."""
    out_doc = pymupdf.open(stream=base_pdf_bytes, filetype="pdf")
    extra_story: list[Any] = []
    if supplemental_lines:
        extra_story.append(Paragraph("추가 보완 특약 별지", styles["heading"]))
        extra_story.append(Spacer(1, 2 * mm))
        for ln in supplemental_lines[1:]:
            extra_story.append(Paragraph(_safe_para_html(ln), styles["body"]))
        extra_story.append(Spacer(1, 5 * mm))

    has_appendix = include_diff_table and bool(diff_rows or cautions or placeholder_menus)
    if has_appendix:
        if extra_story:
            extra_story.append(PageBreak())
        extra_story.extend(
            _build_appendix_flowables(
                doc_type_name=doc_type_name,
                role_label=role_label,
                diff_rows=diff_rows,
                cautions=cautions,
                placeholder_menus=placeholder_menus,
                styles=styles,
            )
        )

    if extra_story:
        extra_pdf = _render_flowables_pdf(extra_story, f"{doc_type_name} 부록", font_reg)
        extra_doc = pymupdf.open(stream=extra_pdf, filetype="pdf")
        out_doc.insert_pdf(extra_doc)

    return out_doc.tobytes(garbage=3, deflate=True)


def _find_pdf_phrase_rects(page: pymupdf.Page, phrase: str) -> list[pymupdf.Rect]:
    """Locate a sentence on a PDF page, handling line-wrapped clauses via start/end anchor span."""
    clean = re.sub(r"\s+", " ", phrase).strip()
    if len(clean) < 6:
        return []
    hits = page.search_for(clean)
    if hits:
        return hits
    # Fallback: match start anchor and end anchor of long wrapped clauses on this page
    if len(clean) >= 24:
        head_anchor = clean[:18].strip()
        tail_anchor = clean[-16:].strip()
        head_hits = page.search_for(head_anchor)
        tail_hits = page.search_for(tail_anchor)
        if head_hits and tail_hits:
            h0 = head_hits[0]
            best_tail = min(
                (t for t in tail_hits if t.y1 >= h0.y0 - 2),
                key=lambda t: abs(t.y0 - h0.y0),
                default=None,
            )
            if best_tail is not None and (best_tail.y1 - h0.y0) <= 140:
                x0 = min(h0.x0, best_tail.x0)
                x1 = max(max(h0.x1, best_tail.x1), page.rect.width - 42)
                return [pymupdf.Rect(x0, h0.y0 - 1, x1, best_tail.y1 + 1)]
    return []


def _export_native_pdf_overlay(
    source_file_path: Path,
    *,
    doc_type_name: str,
    role_label: str,
    revisions: Sequence[Mapping[str, Any]],
    additions: Sequence[Mapping[str, Any]],
    cautions: Sequence[Mapping[str, Any]],
    include_diff_table: bool,
    font_reg: str,
    styles: Mapping[str, ParagraphStyle],
) -> bytes | None:
    """Replace offending clauses in-place on digital PDF while preserving exact original layout."""
    try:
        doc = pymupdf.open(str(source_file_path))
    except Exception:
        return None
    if len(doc) == 0:
        return None
    total_chars = sum(len((p.get_text() or "").strip()) for p in doc)
    if total_chars < 40:
        return None  # Pure scanned PDF -> fall back to high-fidelity layout reconstruction

    reg_path, _ = _find_font_paths()
    fontname = "helv"
    fontfile = str(reg_path) if reg_path else None
    if fontfile:
        fontname = "CHECKON_KR_OV"

    diff_rows: list[dict[str, str]] = []
    unmatched: list[dict[str, str]] = []
    full_doc_text = "\n".join(p.get_text() or "" for p in doc)

    for rev in revisions:
        menu = str(rev.get("menu_label") or "조항 수정").strip()
        orig = str(rev.get("original_text") or "").strip()
        extra_origs = [str(x).strip() for x in (rev.get("extra_originals") or ()) if str(x).strip()]
        revised = str(rev.get("revised_text") or "").strip()
        basis = str(rev.get("legal_basis") or "").strip()
        if not revised:
            continue

        cands = _candidate_list_for_revision(orig, extra_origs)
        matched_any = False
        for page in doc:
            if fontfile:
                page.insert_font(fontname=fontname, fontfile=fontfile)
            page_boxes: list[pymupdf.Rect] = []
            for cand in cands:
                # Strip pipe key prefix when searching inside PDF visual cells
                search_cand = re.sub(r"^[^|\n]{1,28}\s*[|｜ㅣ]\s*", "", cand).strip() or cand
                rects = _find_pdf_phrase_rects(page, search_cand)
                if rects:
                    u = rects[0]
                    for r in rects[1:]:
                        u |= r
                    page_boxes.append(u)
                    break
            if not page_boxes:
                continue

            for box in page_boxes:
                matched_any = True
                redact_box = pymupdf.Rect(box.x0 - 1, box.y0 - 1, min(page.rect.width - 28, max(box.x1 + 10, box.x0 + 260)), box.y1 + 2)
                page.add_redact_annot(redact_box, fill=(1, 1, 1))
                page.apply_redactions()

                placed = False
                for fs in (9.2, 8.5, 8.0, 7.4, 6.8):
                    rc = page.insert_textbox(
                        pymupdf.Rect(redact_box.x0, redact_box.y0, redact_box.x1, redact_box.y1 + 18),
                        revised,
                        fontname=fontname,
                        fontfile=fontfile,
                        fontsize=fs,
                        color=(0.07, 0.09, 0.15),
                        align=0,
                    )
                    if rc >= 0:
                        placed = True
                        break
                if not placed:
                    page.insert_textbox(
                        pymupdf.Rect(redact_box.x0, redact_box.y0, page.rect.width - 24, redact_box.y1 + 28),
                        revised,
                        fontname=fontname,
                        fontfile=fontfile,
                        fontsize=6.5,
                        color=(0.07, 0.09, 0.15),
                        align=0,
                    )

        if matched_any:
            clean_orig = re.sub(r"^[|｜ㅣ]\s*", "", orig or (extra_origs[0] if extra_origs else "-")).strip()
            diff_rows.append({
                "kind": "수정 반영",
                "menu_label": menu,
                "original_text": clean_orig or "-",
                "revised_text": revised,
                "legal_basis": basis or "-",
            })
        else:
            unmatched.append({
                "menu_label": menu,
                "revised_text": revised,
                "original_text": orig or "원문 내 해당 조항 미특정 (추가 특약 편제)",
                "legal_basis": basis or "-",
            })

    supplemental_lines, sup_diffs, placeholder_menus = _build_supplemental_block(
        full_doc_text, unmatched, additions
    )
    diff_rows.extend(sup_diffs)
    return _merge_supplement_and_appendix(
        doc.tobytes(garbage=3, deflate=True),
        doc_type_name=doc_type_name,
        role_label=role_label,
        supplemental_lines=supplemental_lines,
        diff_rows=diff_rows,
        cautions=cautions,
        placeholder_menus=placeholder_menus,
        include_diff_table=include_diff_table,
        font_reg=font_reg,
        styles=styles,
    )


def _patch_docx_xml_paragraphs(
    xml_bytes: bytes,
    revision_specs: list[tuple[dict[str, str], list[str], str]],
    matched_indices: set[int],
) -> bytes:
    """Replace matched clauses cleanly inside DOCX paragraph <w:t> runs while keeping table & font styles."""
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    ET.register_namespace("w", w_ns)
    root = ET.fromstring(xml_bytes)

    for p_el in root.iter(f"{{{w_ns}}}p"):
        t_els = list(p_el.iter(f"{{{w_ns}}}t"))
        if not t_els:
            continue
        para_text = "".join(t.text or "" for t in t_els)
        if len(para_text.strip()) < 4:
            continue

        updated = para_text
        para_changed = False
        for idx, (_meta, cands, revised) in enumerate(revision_specs):
            after, hits = _replace_all_occurrences(updated, cands, revised)
            if hits > 0:
                updated = after
                para_changed = True
                matched_indices.add(idx)

        if para_changed:
            t_els[0].text = updated
            t_els[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            for extra_t in t_els[1:]:
                extra_t.text = ""

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _export_native_docx_via_libreoffice(
    source_file_path: Path,
    *,
    document_text: str,
    doc_type_name: str,
    role_label: str,
    revisions: Sequence[Mapping[str, Any]],
    additions: Sequence[Mapping[str, Any]],
    cautions: Sequence[Mapping[str, Any]],
    include_diff_table: bool,
    font_reg: str,
    styles: Mapping[str, ParagraphStyle],
) -> bytes | None:
    """Modify DOCX XML directly (preserving exact Word forms/tables) and convert to PDF via LibreOffice."""
    soffice = _find_libreoffice_binary()
    if not soffice:
        return None

    revision_specs: list[tuple[dict[str, str], list[str], str]] = []
    for rev in revisions:
        menu = str(rev.get("menu_label") or "조항 수정").strip()
        orig = str(rev.get("original_text") or "").strip()
        extra_origs = [str(x).strip() for x in (rev.get("extra_originals") or ()) if str(x).strip()]
        revised = str(rev.get("revised_text") or "").strip()
        basis = str(rev.get("legal_basis") or "").strip()
        if not revised:
            continue
        cands = _candidate_list_for_revision(orig, extra_origs)
        revision_specs.append((
            {
                "menu_label": menu,
                "original_text": re.sub(r"^[|｜ㅣ]\s*", "", orig or (extra_origs[0] if extra_origs else "-")).strip(),
                "revised_text": revised,
                "legal_basis": basis or "-",
            },
            cands,
            revised,
        ))

    matched_indices: set[int] = set()
    with tempfile.TemporaryDirectory(prefix="checkon_docx_") as tmpdir:
        tmp_path = Path(tmpdir)
        mod_docx = tmp_path / "modified.docx"
        profile_dir = tmp_path / "lo_profile"
        profile_dir.mkdir(exist_ok=True)

        with zipfile.ZipFile(source_file_path, "r") as zin, zipfile.ZipFile(mod_docx, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "word/document.xml" or (
                    item.filename.startswith(("word/header", "word/footer")) and item.filename.endswith(".xml")
                ):
                    data = _patch_docx_xml_paragraphs(data, revision_specs, matched_indices)
                zout.writestr(item, data)

        try:
            proc = subprocess.run(
                [
                    soffice,
                    "--headless",
                    "--norestore",
                    "--nofirststartwizard",
                    "--nodefault",
                    "--nolockcheck",
                    f"-env:UserInstallation={profile_dir.as_uri()}",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(tmp_path),
                    str(mod_docx),
                ],
                capture_output=True,
                text=True,
                timeout=45,
            )
        except Exception:
            return None

        converted_pdf = tmp_path / "modified.pdf"
        if proc.returncode != 0 or not converted_pdf.is_file():
            return None
        base_pdf_bytes = converted_pdf.read_bytes()

    diff_rows: list[dict[str, str]] = []
    unmatched: list[dict[str, str]] = []
    for idx, (meta, _cands, revised) in enumerate(revision_specs):
        if idx in matched_indices:
            diff_rows.append({"kind": "수정 반영", **meta})
        else:
            unmatched.append({
                "menu_label": meta["menu_label"],
                "revised_text": revised,
                "original_text": meta["original_text"] or "원문 내 해당 조항 미특정 (추가 특약 편제)",
                "legal_basis": meta["legal_basis"],
            })

    supplemental_lines, sup_diffs, placeholder_menus = _build_supplemental_block(
        document_text, unmatched, additions
    )
    diff_rows.extend(sup_diffs)
    return _merge_supplement_and_appendix(
        base_pdf_bytes,
        doc_type_name=doc_type_name,
        role_label=role_label,
        supplemental_lines=supplemental_lines,
        diff_rows=diff_rows,
        cautions=cautions,
        placeholder_menus=placeholder_menus,
        include_diff_table=include_diff_table,
        font_reg=font_reg,
        styles=styles,
    )


def _build_tracked_reportlab_fallback(
    tracked_items: Sequence[Mapping[str, Any]],
    *,
    doc_type_name: str,
    consistency_report: Mapping[str, Any] | None,
    styles: Mapping[str, ParagraphStyle],
) -> list[Any]:
    """Compact ReportLab fallback when LibreOffice is absent for tracked-changes section."""
    story: list[Any] = [
        Paragraph("기존 계약서 대비 변경·삭제·추가 체크표시 확인본", styles["app_title"]),
        Spacer(1, 2 * mm),
    ]
    if consistency_report:
        c_cnt = int(consistency_report.get("conflict_count") or 0)
        msg = (
            "✓ [작성 후 상충 검증 통과] 수정·추가 조항과 기존 유지 문항 간 모순이 발견되지 않았습니다."
            if c_cnt == 0
            else f"⚠ [작성 후 상충·잔여 위험 점검] 확인 필요 {c_cnt}건"
        )
        story.append(Paragraph(_safe_para_html(msg), styles["body"]))
        for cf in (consistency_report.get("conflicts") or ())[:5]:
            story.append(Paragraph(_safe_para_html(f"• {cf.get('conflict_label')}: {cf.get('summary_ko')}"), styles["cell"]))
        story.append(Spacer(1, 3 * mm))

    badge_map = {"kept": "[유지 ✓]", "modified": "[수정 →]", "deleted": "[삭제 ×]", "added": "[추가 +]"}
    rows_tbl: list[list[Any]] = [[Paragraph("구분", styles["cell_hdr"]), Paragraph("내용 및 변경 내역", styles["cell_hdr"])]]
    for it in tracked_items:
        st = str(it.get("status") or "kept")
        badge = badge_map.get(st, "[☑ 유지]")
        body = (
            f"기존: {it.get('original_text', '')}\n변경: {it.get('revised_text', '')}"
            if st == "modified"
            else (it.get("revised_text") or it.get("original_text") or "")
        )
        rows_tbl.append([Paragraph(_safe_para_html(badge), styles["cell"]), Paragraph(_safe_para_html(str(body)[:500]), styles["cell"])])
    tbl = Table(rows_tbl, colWidths=[28 * mm, 150 * mm], repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("GRID", (0, 0), (-1, -1), 0.45, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("PADDING", (0, 0), (-1, -1), 4.5),
    ]))
    story.append(tbl)
    return story


def _attach_tracked_and_appendix(
    base_pdf_bytes: bytes,
    *,
    doc_type_name: str,
    role_label: str,
    tracked_items: Sequence[Mapping[str, Any]],
    diff_rows: list[dict[str, str]],
    cautions: Sequence[Mapping[str, Any]],
    placeholder_menus: list[str],
    include_tracked_copy: bool,
    include_diff_table: bool,
    consistency_report: Mapping[str, Any] | None,
    font_reg: str,
    styles: Mapping[str, ParagraphStyle],
) -> bytes:
    """Append Tracked-Changes annotated copy ([유지/수정/삭제/추가]) and appendix onto finalized clean PDF."""
    out_doc = pymupdf.open(stream=base_pdf_bytes, filetype="pdf")
    soffice = _find_libreoffice_binary()

    if include_tracked_copy and tracked_items:
        tracked_pdf_bytes: bytes | None = None
        if soffice:
            tracked_docx = build_tracked_changes_docx(
                tracked_items,
                doc_type_name=doc_type_name,
                consistency_report=consistency_report,
            )
            tracked_pdf_bytes = convert_docx_bytes_to_pdf(tracked_docx, soffice)
        if not tracked_pdf_bytes:
            fallback_story = _build_tracked_reportlab_fallback(
                tracked_items,
                doc_type_name=doc_type_name,
                consistency_report=consistency_report,
                styles=styles,
            )
            tracked_pdf_bytes = _render_flowables_pdf(fallback_story, f"{doc_type_name} 변경 체크표시본", font_reg)
        out_doc.insert_pdf(pymupdf.open(stream=tracked_pdf_bytes, filetype="pdf"))

    has_appendix = include_diff_table and bool(diff_rows or cautions or placeholder_menus)
    if has_appendix:
        app_story = _build_appendix_flowables(
            doc_type_name=doc_type_name,
            role_label=role_label,
            diff_rows=diff_rows,
            cautions=cautions,
            placeholder_menus=placeholder_menus,
            styles=styles,
        )
        app_pdf = _render_flowables_pdf(app_story, f"{doc_type_name} 부록", font_reg)
        out_doc.insert_pdf(pymupdf.open(stream=app_pdf, filetype="pdf"))

    return out_doc.tobytes(garbage=3, deflate=True)


def build_revised_contract_docx(
    document_text: str,
    *,
    doc_type_id: str | None = None,
    doc_type_name: str = "계약서",
    revisions: Sequence[Mapping[str, Any]] = (),
    additions: Sequence[Mapping[str, Any]] = (),
    summary_rows: Sequence[Mapping[str, Any]] = (),
    playbook_rules: Sequence[Mapping[str, Any]] = (),
) -> tuple[bytes, dict[str, Any]]:
    """Build standard family .docx draft and run post-rewrite consistency verification."""
    applied = apply_contract_revisions(document_text, revisions=revisions, additions=additions)
    consistency = verify_revised_contract_consistency(
        applied["revised_document"],
        tracked_items=applied["tracked_items"],
        doc_type_id=doc_type_id,
        playbook_rules=playbook_rules,
    )
    consistency["tracked_summary"] = _tracked_counts(applied["tracked_items"])
    docx_bytes = build_standard_clean_docx(
        applied["revised_document"],
        doc_type_id=doc_type_id,
        doc_type_name=doc_type_name,
        summary_rows=summary_rows,
    )
    return docx_bytes, {
        "applied": applied,
        "consistency": consistency,
    }


def _tracked_counts(tracked_items: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        "kept": sum(1 for x in tracked_items if x.get("status") == "kept"),
        "modified": sum(1 for x in tracked_items if x.get("status") == "modified"),
        "deleted": sum(1 for x in tracked_items if x.get("status") == "deleted"),
        "added": sum(1 for x in tracked_items if x.get("status") == "added"),
    }


def build_revised_contract_pdf_with_report(
    document_text: str,
    *,
    doc_type_name: str = "계약서",
    doc_type_id: str | None = None,
    role_label: str = "",
    revisions: Sequence[Mapping[str, Any]] = (),
    additions: Sequence[Mapping[str, Any]] = (),
    cautions: Sequence[Mapping[str, Any]] = (),
    summary_rows: Sequence[Mapping[str, Any]] = (),
    playbook_rules: Sequence[Mapping[str, Any]] = (),
    include_diff_table: bool = True,
    include_tracked_copy: bool = True,
    export_mode: str = "auto",
    source_file_path: Path | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Render single A4 PDF (Method A standard template / original overlay + Tracked Check-Copy + Appendix) and return report."""
    font_reg, font_bold = _ensure_korean_fonts()
    styles = _default_reportlab_styles(font_reg, font_bold)

    applied = apply_contract_revisions(document_text, revisions=revisions, additions=additions)
    revised_text: str = applied["revised_document"]
    diff_rows: list[dict[str, str]] = applied["diff_rows"]
    tracked_items: list[dict[str, str]] = applied["tracked_items"]
    placeholder_menus: list[str] = applied["placeholder_menus"]
    consistency = verify_revised_contract_consistency(
        revised_text,
        tracked_items=tracked_items,
        doc_type_id=doc_type_id,
        playbook_rules=playbook_rules,
    )
    consistency["tracked_summary"] = _tracked_counts(tracked_items)

    if export_mode != "standard_template" and source_file_path is not None and source_file_path.is_file():
        ext = source_file_path.suffix.lower()
        if ext == ".pdf":
            pdf_out = _export_native_pdf_overlay(
                source_file_path,
                doc_type_name=doc_type_name,
                role_label=role_label,
                revisions=revisions,
                additions=additions,
                cautions=cautions,
                include_diff_table=False,
                font_reg=font_reg,
                styles=styles,
            )
            if pdf_out is not None:
                return _attach_tracked_and_appendix(
                    pdf_out,
                    doc_type_name=doc_type_name,
                    role_label=role_label,
                    tracked_items=tracked_items,
                    diff_rows=diff_rows,
                    cautions=cautions,
                    placeholder_menus=placeholder_menus,
                    include_tracked_copy=include_tracked_copy,
                    include_diff_table=include_diff_table,
                    consistency_report=consistency,
                    font_reg=font_reg,
                    styles=styles,
                ), consistency
        elif ext == ".docx":
            docx_out = _export_native_docx_via_libreoffice(
                source_file_path,
                document_text=document_text,
                doc_type_name=doc_type_name,
                role_label=role_label,
                revisions=revisions,
                additions=additions,
                cautions=cautions,
                include_diff_table=False,
                font_reg=font_reg,
                styles=styles,
            )
            if docx_out is not None:
                return _attach_tracked_and_appendix(
                    docx_out,
                    doc_type_name=doc_type_name,
                    role_label=role_label,
                    tracked_items=tracked_items,
                    diff_rows=diff_rows,
                    cautions=cautions,
                    placeholder_menus=placeholder_menus,
                    include_tracked_copy=include_tracked_copy,
                    include_diff_table=include_diff_table,
                    consistency_report=consistency,
                    font_reg=font_reg,
                    styles=styles,
                ), consistency

    # Method A (default for PNG/JPG/HWPX/text or export_mode='standard_template'):
    # Combine clean contract + Tracked Check-Copy into ONE DOCX -> single LibreOffice pass (~2x faster!)
    soffice = _find_libreoffice_binary()
    if soffice:
        if include_tracked_copy and tracked_items:
            combined_docx = build_combined_clean_and_tracked_docx(
                revised_text,
                tracked_items,
                doc_type_id=doc_type_id,
                doc_type_name=doc_type_name,
                summary_rows=summary_rows,
                consistency_report=consistency,
            )
            combined_pdf = convert_docx_bytes_to_pdf(combined_docx, soffice)
            if combined_pdf:
                return _attach_tracked_and_appendix(
                    combined_pdf,
                    doc_type_name=doc_type_name,
                    role_label=role_label,
                    tracked_items=tracked_items,
                    diff_rows=diff_rows,
                    cautions=cautions,
                    placeholder_menus=placeholder_menus,
                    include_tracked_copy=False,  # already bundled in single LibreOffice conversion
                    include_diff_table=include_diff_table,
                    consistency_report=consistency,
                    font_reg=font_reg,
                    styles=styles,
                ), consistency

        clean_docx = build_standard_clean_docx(
            revised_text,
            doc_type_id=doc_type_id,
            doc_type_name=doc_type_name,
            summary_rows=summary_rows,
        )
        clean_pdf_bytes = convert_docx_bytes_to_pdf(clean_docx, soffice)
    else:
        clean_pdf_bytes = None

    if not clean_pdf_bytes:
        story: list[Any] = _render_contract_story(revised_text, styles)
        clean_pdf_bytes = _render_flowables_pdf(story, f"{doc_type_name} 수정본 (CHECKON)", font_reg)

    return _attach_tracked_and_appendix(
        clean_pdf_bytes,
        doc_type_name=doc_type_name,
        role_label=role_label,
        tracked_items=tracked_items,
        diff_rows=diff_rows,
        cautions=cautions,
        placeholder_menus=placeholder_menus,
        include_tracked_copy=include_tracked_copy,
        include_diff_table=include_diff_table,
        consistency_report=consistency,
        font_reg=font_reg,
        styles=styles,
    ), consistency


def build_revised_contract_pdf(
    document_text: str,
    *,
    doc_type_name: str = "계약서",
    doc_type_id: str | None = None,
    role_label: str = "",
    revisions: Sequence[Mapping[str, Any]] = (),
    additions: Sequence[Mapping[str, Any]] = (),
    cautions: Sequence[Mapping[str, Any]] = (),
    summary_rows: Sequence[Mapping[str, Any]] = (),
    playbook_rules: Sequence[Mapping[str, Any]] = (),
    include_diff_table: bool = True,
    include_tracked_copy: bool = True,
    export_mode: str = "auto",
    source_file_path: Path | None = None,
) -> bytes:
    """Render single A4 PDF: Clean contract (Method A standard DOCX template or original overlay) + Tracked Check-Copy + Appendix."""
    pdf_bytes, _report = build_revised_contract_pdf_with_report(
        document_text,
        doc_type_name=doc_type_name,
        doc_type_id=doc_type_id,
        role_label=role_label,
        revisions=revisions,
        additions=additions,
        cautions=cautions,
        summary_rows=summary_rows,
        playbook_rules=playbook_rules,
        include_diff_table=include_diff_table,
        include_tracked_copy=include_tracked_copy,
        export_mode=export_mode,
        source_file_path=source_file_path,
    )
    return pdf_bytes
