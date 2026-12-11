"""Perspective-based contract/terms summarization and DB-grounded clause-by-clause review."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from checkon.ai.citation_verifier import verify_quote
from checkon.ai.contract_domain_rules import (  # noqa: F401
    CATEGORY_LABELS,
    CATEGORY_LAW_HINTS,
    DOC_DOMAIN_QUERY_HINTS,
    DOC_EASYLAW_DOMAINS,
    DOC_LAW_TITLE_HINTS,
    DOC_SUMMARY_SPECS,
    ROLE_DISPLAY,
    ROLE_TYPE_FOCUS,
    UNIVERSAL_TOXIC_PATTERNS,
    _ACTION_GUIDE_SPECS,
    _ARTICLE_HEADING_PREFIX_RE,
    _CLAUSE_TITLE_PREFIX_RE,
    _CLAUSE_TOPIC_QUERY_MAP,
    _CRIMINAL_PRECEDENT_NOISE_RE,
    _DEADLINE_RE,
    _DEFAULT_LAW_TITLE_HINTS,
    _DEFAULT_SUMMARY_SPECS,
    _DOC_EASYLAW_RULES,
    _EASYLAW_TITLE_NOISE_RE,
    _EASYLAW_TOPIC_STOPWORDS,
    _INTRO_BOILERPLATE_RE,
    _LEGAL_TERM_GLOSSARY,
    _LIST_ITEM_PREFIX_RE,
    _MISSING_SUPPLEMENT_SPECS,
    _MUST_FOLLOW_LABELS,
    _NEGATIVE_ADVANTAGE_BLOCKER_RE,
    _OBLIGATION_RE,
    _OPPOSITE_ROLE_MARKERS,
    _OWN_ROLE_MARKERS,
    _PARTY_MARKERS,
    _POSITIVE_ADVANTAGE_HINTS,
    _PROHIBITION_RE,
    _ROLE_PARTY_REGEXES,
    _SLOT_PROSE_HEADING_RE,
    _STANDALONE_ARTICLE_TITLE_RE,
)
from checkon.ai.contract_math_auditor import audit_contract_math
from checkon.ai.contradiction_auditor import (
    CONTRADICTION_TYPE_LABELS,
    detect_cross_clause_contradictions,
    merge_contradiction_pairs,
)
from checkon.ai.playbook_engine import is_plausible_open_semantic_finding
from checkon.ai.qwen_adapter import ModelBudgetExceeded, ModelCallError, QwenAdapter, extract_json_object
from checkon.ai.retriever import LegalRetriever, extract_explicit_article_refs, format_legal_path
from checkon.db import sanitize_pg_json, sanitize_pg_text


def role_label_ko(role_code: str) -> str:
    return ROLE_DISPLAY.get(role_code, (role_code, ""))[0]


_FAMILY_ALIASES: dict[str, str] = {
    "lease": "contract.lease",
    "employment": "contract.employment",
    "loan": "contract.loan",
}


def _resolve_family_entry(doc_type_id: str | None, mapping: Mapping[Any, Any]) -> Any:
    """Resolve exact sub-profile (e.g. 'contract.lease.housing') or fall back up to its family ('contract.lease')."""
    code = doc_type_id or ""
    if code in mapping:
        return mapping[code]
    code = _FAMILY_ALIASES.get(code, code)
    while code:
        if code in mapping:
            return mapping[code]
        code = code.rsplit(".", 1)[0] if "." in code else ""
    return None


def build_role_choices(
    document: str,
    doc_type_id: str | None,
    types_by_code: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Build selectable contract party perspectives from document_types and document text."""
    dtype = types_by_code.get(doc_type_id or "") or types_by_code.get("contract") or {}
    opposite = dict(dtype.get("opposite_role") or {})
    default_role = str(dtype.get("default_role") or "")
    ordered_codes: list[str] = ["both"]
    if default_role and default_role != "both" and default_role in opposite:
        ordered_codes.append(default_role)
    for key in opposite:
        if key not in ordered_codes and key != "both":
            ordered_codes.append(key)
    if len(ordered_codes) == 1:
        ordered_codes.extend(["consumer", "provider"])

    head_text = document[:4000]
    detected_markers = [pair for pair in _PARTY_MARKERS if all(tok in head_text for tok in pair)]
    choices: list[dict[str, str]] = []
    party_idx = 0
    for code in ordered_codes:
        base_label, desc = ROLE_DISPLAY.get(code, (code, "해당 당사자 관점에서 문서를 요약하고 법적 쟁점을 검토합니다."))
        hint = ""
        if code != "both":
            if detected_markers and party_idx < 2:
                pair = detected_markers[0]
                hint = f" (문서 표기: '{pair[0] if party_idx == 0 else pair[1]}')"
            party_idx += 1
        choices.append({
            "code": code,
            "label": f"{base_label}{hint}",
            "description": desc,
        })
    return choices


_CIRCLED_ITEM_RE = re.compile(r"(?=[①②③④⑤⑥⑦⑧⑨⑩])")


def _infer_subclause_categories(text: str, base_categories: Sequence[str]) -> list[str]:
    cats = [str(c) for c in base_categories if c != "other"]
    if any(k in text for k in ("임금", "급여", "수당", "보증금", "대금", "보상", "원")):
        if "payments" not in cats:
            cats.append("payments")
    if any(k in text for k in ("위약", "배상", "공제", "벌금")):
        if "penalties" not in cats:
            cats.append("penalties")
    if any(k in text for k in ("퇴사", "해지", "해제", "해고", "취업")):
        if "termination" not in cats:
            cats.append("termination")
    if any(k in text for k in ("일", "시간", "휴가", "기간", "년", "개월")):
        if "duration" not in cats:
            cats.append("duration")
    return cats or ["other"]


_SUBSTANTIVE_RULE_RE = re.compile(
    r"(?:한다|된다|않는다|없다|지급|공제|위약|배상|상실|면책|해지|해제|이자|연체|원금|임금|수당|보증금|휴가|보험|교부|금지|책임|의무|기한|통지|반환|환불|청구|\d+\s*(?:원|%|일|개월|년|시간))"
)
_METADATA_ONLY_RE = re.compile(
    r"^(?:\(?대여인\)?|\(?차주\)?|\(?채권자\)?|\(?채무자\)?|\(?사용자\)?|\(?근로자\)?|\(?임대인\)?|\(?임차인\)?|\d+\.\s*(?:당사자|차용금의\s*내용|계약\s*당사자|임대차\s*목적물)).{0,35}$"
)


def _is_noise_or_metadata_block(block_text: str, kind: str) -> bool:
    if kind == "signature" and len(block_text) < 40:
        return True
    compact = re.sub(r"\s+", " ", block_text).strip()
    ko_chars = len(re.findall(r"[가-힣]", compact))
    en_words = len(re.findall(r"[A-Za-z]{3,}", compact))
    # Allow substantive non-Korean documents (e.g. English PDFs/terms)
    if ko_chars == 0 and en_words >= 4 and len(compact) >= 35:
        return False
    # Skip tiny OCR fragments like "채므", "aa 성명 | oll] 서울특"
    if ko_chars < 6 and not re.search(r"\d[\d,]*\s*(?:원|%)", compact):
        return True
    # Skip garbled bracket/pipe OCR lines with few Korean chars
    junk_symbols = len(re.findall(r"[|\]\[{}]", compact))
    if junk_symbols >= 2 and ko_chars < 12 and not _SUBSTANTIVE_RULE_RE.search(compact):
        return True
    # Skip bare section titles or name/address metadata rows with no legal rule/amount
    if len(compact) < 45 and not _SUBSTANTIVE_RULE_RE.search(compact):
        return True
    if _METADATA_ONLY_RE.match(compact) and not re.search(r"(?:원|%|한다|금지|공제|위약|상실|면책|지급|배상)", compact):
        return True
    return False


def _make_clean_clause_title(block_text: str, number: Any, title_raw: str, kind: str, pkt_idx: int, fallback_idx: int) -> str:
    if number:
        clean_raw = re.sub(r"\s*\([^)]*\)", "", title_raw).strip()[:18]
        return f"제{number}조" + (f" {clean_raw}" if clean_raw else "")
    first_line = re.sub(r"\s+", " ", block_text.splitlines()[0]).strip()
    # Numbered item like "3) 기한의 이익 상실: ..." or "8. 임금: ..."
    m_num = re.match(r"^(\d+)\s*[.)]\s*([가-힣A-Za-z0-9·\s]{2,18}?)(?:\s*[:\-]|$)", first_line)
    if m_num:
        return f"{m_num.group(1)}항 {m_num.group(2).strip()}"
    # Colon-labeled item like "실제 지급액: ..." or "원금 변제기: ..."
    m_colon = re.match(r"^([가-힣A-Za-z0-9·\s]{2,16}?)\s*[:·]\s*", first_line)
    if m_colon:
        return m_colon.group(1).strip()
    # Known clause keyword heading
    for kw, label in (
        ("기한의 이익 상실", "기한이익 상실"),
        ("실제 지급액", "실제 지급액"),
        ("차용원금", "차용원금"),
        ("원금 변제기", "원금 변제기"),
        ("연체이자", "연체이자"),
        ("이자 연", "이자 조항"),
        ("이자율", "이자 조항"),
        ("특약사항", "특약사항"),
        ("보상하지 아니하는", "면책 조항"),
        ("계약 전 알릴", "계약 전 알릴 의무"),
    ):
        if kw in first_line[:24]:
            return label
    if kind == "header":
        return f"계약 서문"
    clean_t = (title_raw or first_line).strip()
    clean_t = re.sub(r"\s*\([^)]*$", "", clean_t).strip()
    if len(clean_t) > 18:
        cut = clean_t[:18].rsplit(" ", 1)[0]
        clean_t = cut if len(cut) >= 6 else clean_t[:18]
    return clean_t or f"조항 {fallback_idx}"


def extract_contract_clauses(document: str, packets: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Flatten prepared document packets/blocks into indexed substantive clauses with clean titles."""
    clauses: list[dict[str, Any]] = []
    search_cursor = 0
    for pkt_idx, packet in enumerate(packets, 1):
        pkt_type = str(packet.get("type") or "common")
        for block in packet.get("blocks") or []:
            block_text = str(block.get("text") or "").strip()
            if not block_text:
                continue
            kind = str(block.get("kind") or "paragraph")
            if _is_noise_or_metadata_block(block_text, kind):
                continue
            idx_pos = document.find(block_text, search_cursor)
            if idx_pos == -1:
                idx_pos = document.find(block_text)
            if idx_pos != -1:
                char_start = idx_pos
                char_end = idx_pos + len(block_text)
                search_cursor = char_end
            else:
                char_start = 0
                char_end = min(len(document), len(block_text))
            number = block.get("number")
            title_raw = str(block.get("title") or "").strip()
            base_cats = list(block.get("categories") or ["other"])

            # Split bundled circled-number clauses (e.g. 특약사항 ①~⑤) so each item is reviewed individually
            circled_parts = [p.strip() for p in _CIRCLED_ITEM_RE.split(block_text) if p.strip()]
            sub_items = [p for p in circled_parts if p[0] in "①②③④⑤⑥⑦⑧⑨⑩"]
            if len(sub_items) >= 2:
                header_label = title_raw or ("특약사항" if "특약" in block_text else "세부 조항")
                sub_cursor = char_start
                for sub_text in sub_items:
                    marker = sub_text[0]
                    sub_pos = document.find(sub_text, sub_cursor)
                    if sub_pos == -1:
                        sub_pos = char_start
                    sub_end = sub_pos + len(sub_text)
                    sub_cursor = max(sub_cursor, sub_end)
                    prefix = "특약" if "특약" in header_label else header_label[:10]
                    clauses.append({
                        "clause_index": len(clauses) + 1,
                        "packet_type": pkt_type,
                        "kind": "special_item" if "특약" in header_label else kind,
                        "title": f"{prefix} {marker}",
                        "text": sub_text,
                        "categories": _infer_subclause_categories(sub_text, [*base_cats, "special"] if "특약" in header_label else base_cats),
                        "char_start": sub_pos,
                        "char_end": sub_end,
                        "note": block.get("note"),
                    })
                continue

            # Split unnumbered multi-line blocks while keeping soft-wrapped numbered/bulleted clauses intact
            raw_lines = [ln.strip() for ln in block_text.splitlines() if ln.strip()]
            grouped_lines: list[str] = []
            for ln in raw_lines:
                starts_new_item = bool(
                    re.match(r"^(?:\d+\)|\(\d+\)|[①-⑮]|\d{1,2}\.\s+|[•▪◦●○*-]\s+|위와\s*같이|이를\s*증명하기|작성일|\d{4}\s*년\s*\d{1,2}\s*월)", ln)
                )
                is_short_label = len(ln) <= 14 and not ln.endswith((".", "다", "다.", "요."))
                if grouped_lines and not starts_new_item and not is_short_label:
                    prev = grouped_lines[-1]
                    prev_is_numbered_clause = bool(re.match(r"^(?:\d+\)|\(\d+\)|[①-⑮])\s*", prev))
                    prev_unfinished = len(prev) >= 18 and not prev.endswith((".", "!", "?", "다", "요"))
                    if prev_unfinished or (prev_is_numbered_clause and len(ln) >= 14 and ":" not in ln[:16]):
                        grouped_lines[-1] = f"{prev} {ln}"
                        continue
                grouped_lines.append(ln)
            if not number and len(grouped_lines) >= 3:
                substantive_lines = [ln for ln in grouped_lines if not _is_noise_or_metadata_block(ln, "paragraph")]
                if len(substantive_lines) >= 2:
                    sub_cursor = char_start
                    for ln in substantive_lines:
                        sub_pos = document.find(ln, sub_cursor)
                        if sub_pos == -1:
                            # Soft-joined line: anchor on its first 24 chars
                            sub_pos = document.find(ln[:24], sub_cursor)
                        if sub_pos == -1:
                            sub_pos = char_start
                        sub_end = sub_pos + len(ln)
                        sub_cursor = max(sub_cursor, sub_end)
                        clauses.append({
                            "clause_index": len(clauses) + 1,
                            "packet_type": pkt_type,
                            "kind": "paragraph",
                            "title": _make_clean_clause_title(ln, None, "", "paragraph", pkt_idx, len(clauses) + 1),
                            "text": ln,
                            "categories": _infer_subclause_categories(ln, base_cats),
                            "char_start": sub_pos,
                            "char_end": sub_end,
                            "note": block.get("note"),
                        })
                    continue

            title = _make_clean_clause_title(block_text, number, title_raw, kind, pkt_idx, len(clauses) + 1)
            clauses.append({
                "clause_index": len(clauses) + 1,
                "packet_type": pkt_type,
                "kind": kind,
                "title": title,
                "text": block_text,
                "categories": base_cats,
                "char_start": char_start,
                "char_end": char_end,
                "note": block.get("note"),
            })
    return clauses


def _pattern_matches_doc_type(pat: Mapping[str, Any], doc_type_id: str | None) -> bool:
    """Return True when pattern has no domain restriction or matches doc_type_id hierarchy."""
    domains = pat.get("domains")
    if not domains or not doc_type_id or doc_type_id in ("common", "contract"):
        return True
    return any(doc_type_id == d or doc_type_id.startswith(f"{d}.") for d in domains)


def _compile_patterns(
    patterns: Sequence[Mapping[str, Any]],
    *,
    doc_type_id: str | None = None,
) -> list[tuple[dict[str, Any], re.Pattern[str]]]:
    compiled: list[tuple[dict[str, Any], re.Pattern[str]]] = []
    for pat in patterns:
        if not _pattern_matches_doc_type(pat, doc_type_id):
            continue
        raw_re = pat.get("regex") or pat.get("pattern")
        if not raw_re:
            continue
        try:
            compiled.append((dict(pat), re.compile(str(raw_re), re.DOTALL)))
        except re.error:
            continue
    return compiled


def _norm_ws(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _with_eul_reul(word: str) -> str:
    if not word:
        return word
    last = word[-1]
    if "가" <= last <= "힣":
        return word + ("을" if (ord(last) - 0xAC00) % 28 else "를")
    return word + "를"


def _normalize_ocr_text(value: str) -> str:
    """Fix recurring Korean OCR syllable confusions and strip isolated ASCII garbage before matching."""
    if not value:
        return value
    fixed = re.sub(r"휴계\s*시간", "휴게시간", value)
    fixed = re.sub(r"근로제(?=\s*(?:주소|성명|연락처|서명|\(이하|는|가|에게|의|와|과|\n|$))", "근로자", fixed)
    fixed = re.sub(r"(?:임데인|임대임)", "임대인", fixed)
    fixed = re.sub(r"(?:임처인|입차인)", "임차인", fixed)
    fixed = re.sub(r"(?:체무자|채무지)", "채무자", fixed)
    fixed = re.sub(r"(?:체권자|채권지)", "채권자", fixed)
    fixed = re.sub(
        r"(?<=[가-힣]\s)(?!(?:KRW|USD|EUR|VAT|NDA|API|SLA|KPI|B2B|B2C|PDF|TXT|PNG|JPG|AM|PM|MB|KB|GB|TB|km|cm|mm)\b)[A-Za-z]{1,4}\)?"
        r"(?=\s+(?:[가-힣]|[0-9])|\)|$)",
        "",
        fixed,
    )
    return re.sub(r" {2,}", " ", fixed)


def _clean_ocr_snippet(value: str, *, max_len: int = 72) -> str:
    cleaned = _normalize_ocr_text(value)
    cleaned = re.sub(r"\\(?=\d)", "₩", cleaned)
    # Fix OCR artifact where leading '₩' before thousands gets read as an extra '1' (e.g. 11000,000원 / 1100,000원)
    cleaned = re.sub(r"(?<!\d)1(?=(?:1\d{3}|[1-9]\d{2}),\d{3}(?:,\d{3})*\s*원)", "₩", cleaned)
    cleaned = re.sub(r"[*•]+", " · ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ·-:")
    cleaned = re.sub(
        r"^(?:\d+\.\s*)?(?:계약일|근로개시일|근무장소|업무내용|근로시간|휴게시간|주휴일|임금|지급일|연차유급휴가|사회보험|계약서\s*교부|차용원금|대여원금|실제\s*지급액|원금\s*변제기|변제기|상환\s*방식|약정\s*이자|연체\s*이자|보증금|월세|관리비)\s*[:·\-]?\s*",
        "",
        cleaned,
    ).strip(" ·-:")
    if len(cleaned) > max_len:
        cut = cleaned[:max_len].rsplit(" ", 1)[0]
        return (cut if len(cut) >= max_len // 2 else cleaned[:max_len]).rstrip(" ,·") + "…"
    return cleaned


def _extract_role_party_name(document: str, role: str) -> str | None:
    if role == "both":
        for role_a, role_b in (
            ("buyer", "seller"),
            ("tenant", "landlord"),
            ("employee", "employer"),
            ("borrower", "lender"),
            ("contractor", "client"),
            ("consumer", "provider"),
            ("recipient", "discloser"),
        ):
            name_a = _extract_role_party_name(document, role_a)
            name_b = _extract_role_party_name(document, role_b)
            if name_a and name_b and name_a != name_b:
                return f"{name_a} · {name_b}"
            if name_a or name_b:
                return name_a or name_b
        return None
    head = document if len(document) <= 3600 else f"{document[:1800]}\n{document[-1800:]}"
    for raw_re in _ROLE_PARTY_REGEXES.get(role, ()):
        m = re.search(raw_re, head)
        if m:
            candidate = re.sub(r"\s+", " ", m.group(1)).strip(" ·:|,\"'()")
            candidate = re.sub(
                r"^(?:(?:표준|부동산|주택|상가|금전|용역|매매|비밀유지)?\s*(?:근로|임대차|매매|차용|용역|위탁|비밀유지)?\s*(?:계약서|약정서)\s+)?",
                "",
                candidate,
            ).strip()
            candidate = re.sub(
                r"^(?:사용자|임대인|임차인|근로자|매도인|매수인|채권자|채무자|발주자|수급인|갑|을|과|와|및)\s+",
                "",
                candidate,
            ).strip()
            # Strip trailing Korean particle (e.g. "이예시는" -> "이예시", "김가상과" -> "김가상")
            if len(candidate) >= 4 and " " not in candidate and candidate[-1] in "은는이가과와":
                candidate = candidate[:-1]
            if (
                candidate
                and candidate not in {"성명", "대표자", "상호", "주소", "이하", "회사", "근로자", "사용자", "채무자", "채권자", "임차인", "임대인", "발주자", "수급인", "매도인", "매수인", "연락처"}
                and len(candidate) >= 2
            ):
                return candidate
    return None


def _reflow_clause_text(text: str) -> str:
    """Rejoin PDF soft-wrapped lines inside paragraphs so Korean words/sentences are not broken mid-word."""
    merged: list[str] = []
    prev_trailing_space = False
    for raw_line in text.splitlines():
        ends_space = raw_line.endswith(" ")
        line = raw_line.strip()
        if not line:
            if merged and merged[-1] != "":
                merged.append("")
            prev_trailing_space = False
            continue
        prev = merged[-1] if merged else ""
        prev_is_heading_or_kv = bool(
            _STANDALONE_ARTICLE_TITLE_RE.match(prev)
            or (len(prev) < 42 and re.match(r"^(?:\(\d+\)\s*)?[가-힣A-Za-z0-9/()·\s]{1,18}\s*[:：]", prev))
        )
        if (
            prev
            and not prev.endswith((".", "!", "?", ":", "："))
            and " | " not in prev
            and " | " not in line
            and not prev_is_heading_or_kv
            and not _SLOT_PROSE_HEADING_RE.match(line)
            and (
                len(prev) >= 28
                or re.match(r"^[가-힣]{1,3}(?:하지|한다|된다|이다|이며|이고|으나|으면|면서|에도|까지|에서|으로)\b", line)
            )
        ):
            joiner = " " if (prev_trailing_space or prev.endswith((",", ")", "]", "·"))) else ""
            merged[-1] = f"{prev}{joiner}{line}"
        else:
            merged.append(line)
        prev_trailing_space = ends_space
    return "\n".join(merged)


def _split_sentences_ko(text: str) -> list[str]:
    """Split a Korean legal paragraph into complete sentences without breaking abbreviations/numbers."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[가-힣A-Za-z0-9(①-⑩])", cleaned)
    return [p.strip() for p in parts if p.strip()]


def _format_atomic_slot_summary(slot_key: str, candidate: str, clause_text: str = "") -> str:
    """Normalize a matched sentence/clause into a complete, non-truncated summary_box display value."""
    text = _LIST_ITEM_PREFIX_RE.sub("", candidate).strip()
    sents = _split_sentences_ko(text)
    first_sent = sents[0] if sents else text

    if slot_key == "weekly_holiday":
        return re.sub(r"(요일)\d+$", r"\1", first_sent).strip()

    if slot_key == "work_hours":
        ctx = "\n".join(
            ln for ln in (clause_text or text).splitlines()
            if not re.search(r"휴게\s*시간|휴계\s*시간|점심\s*시간", ln)
        )
        m_sched = re.search(
            r"((?:월(?:요일)?\s*~\s*[금토일](?:요일)?\s*,?\s*)?(?:오전|오후)?\s*\d{1,2}\s*(?::|시)\s*\d{0,2}\s*(?:분)?\s*(?:~|부터|-)\s*(?:오전|오후)?\s*\d{1,2}\s*(?::|시)\s*\d{0,2}\s*(?:분|까지)?)",
            ctx,
        )
        m_daily = re.search(r"(?:1일|일)\s*(?:근로시간\s*[:·]?\s*)?(\d+\s*시간)", ctx)
        m_weekly = re.search(r"(?:주당?|1주)\s*(?:근로시간\s*[:·]?\s*)?(\d+\s*시간)", ctx)
        dur_parts: list[str] = []
        if m_daily:
            dur_parts.append(f"1일 {m_daily.group(1)}")
        if m_weekly:
            dur_parts.append(f"주 {m_weekly.group(1)}")
        sched_str = re.sub(r"\s+", " ", m_sched.group(1)).strip(" ,") if m_sched else ""
        if sched_str and dur_parts:
            return f"{sched_str} ({', '.join(dur_parts)})"
        if sched_str:
            return sched_str
        return first_sent

    if slot_key == "term":
        range_m = re.search(
            r"(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)\s*(?:부터|~|-)\s*(\d{4}년\s*\d{1,2}월\s*\d{1,2}일(?:\s*\([^)]+\))?)",
            first_sent,
        )
        if range_m:
            base = f"{range_m.group(1)} ~ {range_m.group(2)}"
            if re.search(r"기간\s*연장[^\n.]{0,20}서면\s*합의", clause_text or text):
                return f"{base} (만료 전 서면 합의 연장)"
            return base

    if slot_key == "payment":
        clean_p = re.sub(r"(?:으로|로)\s*한다\.?$", "", first_sent).strip()
        full_ctx = clause_text or text
        has_defer = re.search(r"지급을\s*유예|전액을\s*보류|대금을\s*감액", full_ctx)
        if has_defer and len(clean_p) <= 45:
            return f"{clean_p} · 지급 유예·감액 단서 포함"
        return clean_p

    if slot_key == "inspect":
        if len(first_sent) <= 85:
            return first_sent

    if slot_key == "ip":
        if len(first_sent) <= 130:
            return first_sent

    if slot_key in {"restoration", "maintenance", "scope"} and len(first_sent) <= 120:
        return first_sent

    # Default: preserve complete sentence(s) rather than slicing mid-word
    if len(first_sent) <= 130:
        return first_sent
    return first_sent


_SHELL_INTRO_RE = re.compile(r"(?:다음과\s*같다|아래와\s*같다|다음\s*각호와\s*같다|별지에\s*따른다)\.?$")


def _sanitize_slot_candidate(raw_val: str, *, slot_key: str = "", clause_text: str = "") -> str | None:
    stripped = _LIST_ITEM_PREFIX_RE.sub("", raw_val.strip())
    cleaned = re.sub(r"^(?:[,.)·\-:ㅣ|@©®\s]+|(?:은|는|이|가|을|를|에|의|로|으로|과|와|하여|하며|되고)\s+)", "", stripped).strip()
    cleaned = _clean_ocr_snippet(cleaned, max_len=160)
    # Reject dangling heading, shell intro boilerplate, or mid-sentence fragments
    if not cleaned or len(cleaned) < 2:
        return None
    if _SHELL_INTRO_RE.search(cleaned):
        return None
    # Reject unmatched closing parenthesis appearing before any '(' (e.g. "인도)한다.")
    if re.search(r"^[^(]*\)", cleaned):
        return None
    if cleaned.startswith((",", ".", ")", "및 ", "또는 ", "하여 ", "하며 ", "종료된 때", "과정에서 ")):
        return None
    if slot_key:
        cleaned = _format_atomic_slot_summary(slot_key, cleaned, clause_text=clause_text)
    return cleaned


def _extract_slot_value(
    document: str,
    clauses: Sequence[Mapping[str, Any]],
    spec: Mapping[str, Any],
    *,
    role: str = "both",
) -> tuple[str | None, str]:
    """Extract clean atomic field value for one schema slot; returns (value_or_none, status)."""
    slot_key = str(spec.get("key") or "")
    party_role = str(spec.get("party_role") or "")
    if party_role:
        party_only = _extract_role_party_name(document, party_role)
        if party_only:
            return (party_only, "ok")
    if slot_key == "parties":
        party_only = _extract_role_party_name(document, role)
        if party_only:
            return (party_only, "ok")

    if spec.get("is_special_slot"):
        special_clauses = [
            c for c in clauses
            if "특약" in str(c.get("title") or "") or c.get("kind") == "special_item" or "special" in (c.get("categories") or ())
        ]
        if special_clauses:
            return (f"특약 {len(special_clauses)}건 포함", "attention")
        if re.search(r"특\s*약\s*사\s*항", document):
            return ("특약사항 기재 확인", "attention")
        return ("없음", "ok")

    exclude_re = re.compile(str(spec["exclude_re"])) if spec.get("exclude_re") else None
    norm_doc = _normalize_ocr_text(document)
    reflowed_doc = _reflow_clause_text(norm_doc)
    doc_lines = [line.strip() for line in reflowed_doc.splitlines() if line.strip()]
    for raw_pat in spec.get("patterns") or ():
        pat = re.compile(str(raw_pat))
        for clause in clauses:
            if clause.get("kind") == "special_item" or "특약" in str(clause.get("title") or ""):
                continue
            reflowed_clause = _reflow_clause_text(_normalize_ocr_text(str(clause.get("text") or "")))
            # Search cell-by-cell then sentence-by-sentence per paragraph so columns/soft-wrapped lines stay clean
            for para in reflowed_clause.splitlines():
                if _INTRO_BOILERPLATE_RE.search(para):
                    continue
                body_para = _ARTICLE_HEADING_PREFIX_RE.sub("", para).strip()
                if not body_para:
                    continue
                segments = [cell.strip() for cell in body_para.split(" | ") if cell.strip()] if " | " in body_para else []
                units = [*segments, *(_split_sentences_ko(body_para) or [body_para])]
                for unit in units:
                    unit_clean = _LIST_ITEM_PREFIX_RE.sub("", unit).strip()
                    if not unit_clean:
                        continue
                    m = pat.search(unit_clean)
                    if m and (not exclude_re or not exclude_re.search(unit_clean)):
                        extracted = m.group(1) if m.lastindex else m.group(0)
                        ctx_text = reflowed_doc if slot_key == "work_hours" else reflowed_clause
                        cand = _sanitize_slot_candidate(
                            extracted,
                            slot_key=slot_key,
                            clause_text=ctx_text,
                        )
                        if cand:
                            return (cand, "ok")
        for idx, line in enumerate(doc_lines):
            if _INTRO_BOILERPLATE_RE.search(line):
                continue
            if line[0] in "①②③④⑤⑥⑦⑧⑨⑩" and exclude_re and exclude_re.search(line):
                continue
            body_line = _ARTICLE_HEADING_PREFIX_RE.sub("", line).strip()
            if not body_line:
                continue
            segments = [cell.strip() for cell in body_line.split(" | ") if cell.strip()] if " | " in body_line else []
            units = [*segments, *(_split_sentences_ko(body_line) or [body_line])]
            for unit in units:
                unit_clean = _LIST_ITEM_PREFIX_RE.sub("", unit).strip()
                if not unit_clean:
                    continue
                m = pat.search(unit_clean)
                if m and (not exclude_re or not exclude_re.search(unit_clean)):
                    extracted = m.group(1) if m.lastindex else m.group(0)
                    ctx_text = (
                        "\n".join(doc_lines[max(0, idx - 1) : min(len(doc_lines), idx + 4)])
                        if slot_key == "work_hours"
                        else body_line
                    )
                    cand = _sanitize_slot_candidate(extracted, slot_key=slot_key, clause_text=ctx_text)
                    if cand:
                        return (cand, "ok")
    return (None, "missing")


def build_doc_summary_box(
    document: str,
    clauses: Sequence[Mapping[str, Any]],
    *,
    doc_type_id: str | None,
    doc_type_name: str,
    role: str,
) -> dict[str, Any]:
    """Build one structured key-value summary box per (doc_type_id, role), highlighting missing items."""
    role_short = re.sub(r"\s*\([^)]*\)", "", role_label_ko(role)).strip()
    specs = _resolve_family_entry(doc_type_id, DOC_SUMMARY_SPECS) or _DEFAULT_SUMMARY_SPECS
    rows: list[dict[str, Any]] = []
    missing_count = 0
    for spec in specs:
        val, status = _extract_slot_value(document, clauses, spec, role=role)
        slot_k = str(spec.get("key") or "")
        # Jeonse contracts legitimately have no monthly rent; avoid false "missing" alarm
        if slot_k == "rent" and status == "missing" and "전세" in document[:600]:
            val, status = ("없음 (전세 계약)", "ok")
        # Apartments / multi-unit housing manage fees directly via management office, not lease agreement
        elif slot_k == "maintenance" and status == "missing" and re.search(
            r"아파트|공동\s*주택|관리\s*사무소|관리\s*주체|단지|오피스텔",
            document[:1400],
        ):
            val, status = ("관리사무소 별도 정산 (공동주택 · 장기수선충당금 정산 확인)", "reference")
        # Unsecured personal loans without collateral/guarantor mention are normal reference items
        elif slot_k == "collateral" and status == "missing" and not re.search(r"담보|근저당|저당|질권", document):
            val, status = ("기재 없음 (무담보 신용 거래 시 정상)", "reference")
        elif slot_k == "guarantee" and status == "missing" and not re.search(r"보증인|연대\s*보증", document):
            val, status = ("기재 없음 (보증인 없음 시 정상)", "reference")
        if status == "missing":
            missing_count += 1
        priority = role in (spec.get("priority_roles") or ()) or role == "both"
        rows.append({
            "key": slot_k,
            "label": str(spec["label"]),
            "value": val,
            "status": status,
            "example": str(spec.get("example") or "예: 해당 항목 조건 명시"),
            "missing_notice": str(spec.get("example") or "예: 해당 항목 조건 명시") if status == "missing" else None,
            "role_note": "",
            "priority": priority,
        })

    rows.sort(key=lambda r: (0 if r["status"] == "missing" else 1))
    missing_alert = (
        f"필수 확인 항목 중 {missing_count}건이 기재되어 있지 않습니다. 예시를 참고해 서명 전 확인하세요."
        if missing_count > 0
        else None
    )
    box_title = (
        f"{doc_type_name} 핵심 요약표"
        if role == "both"
        else f"{doc_type_name} · {role_short} 핵심 요약표"
    )
    return {
        "title": box_title,
        "doc_type_id": doc_type_id,
        "role": role,
        "missing_count": missing_count,
        "missing_alert": missing_alert,
        "rows": rows,
    }


def _extract_deterministic_key_terms(summary_box: Mapping[str, Any]) -> list[dict[str, str]]:
    """Build clean key_terms slice from structured summary_box rows for API compatibility."""
    picked: list[dict[str, str]] = []
    for row in summary_box.get("rows") or ():
        picked.append({
            "label": str(row["label"]),
            "value": str(row["value"] or row.get("missing_notice") or "미기재"),
            "clause_title": "필수 항목 요약",
        })
    return picked[:6]


def _format_checkpoint_burden(clause_title: str, clause_text: str, desc: str, match_str: str) -> dict[str, str]:
    """Map a burden/toxic finding to crisp `menu : content (legal_basis)` CHECKPOINT format."""
    # Never fold `desc` into matching text: doing so leaks unrelated domain terms (e.g. '임금'/'퇴직') onto non-employment clauses.
    focus = f"{clause_title} {match_str}"
    combined = f"{clause_title} {clause_text}"
    # 1. Pre-deducted fee / advance interest (선이자·취급비 공제)
    if re.search(r"선이자|취급비|사전\s*공제|원금에서\s*미리", combined):
        amt = re.search(r"[0-9,]+\s*원", clause_text)
        amt_str = f"취급비 {amt.group()} 원금 사전 공제" if amt else _clean_ocr_snippet(match_str, max_len=36)
        return {
            "menu_label": "실제 지급액",
            "title": amt_str,
            "legal_basis": "이자제한법 제4조 간주이자 · 합산 시 최고 연 20% 초과 위험",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": f"{amt_str} (이자제한법 제4조 간주이자 · 최고 연 20% 초과 위험)",
        }
    # 2. Unilateral fee deduction / payment withholding / no late interest (용역 대금 보류·감액)
    if re.search(r"대금을?\s*(?:일방적으로\s*)?감액|대금\s*전액을?\s*보류|지연손해금은\s*지급하지\s*않|지급을\s*유예", combined):
        return {
            "menu_label": "용역 대금",
            "title": "일방 대금 감액·지급 보류 및 지연손해금 배제",
            "legal_basis": "약관규제법·하도급법 불공정 대금 결정·지급지연 금지",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "일방 대금 감액·보류",
        }
    # 3. Interest rate cap check (약정·연체 이자율)
    if re.search(r"이자|이율|연체|지연손해금", combined) and not re.search(r"기한\s*이익|기한의\s*이익", combined):
        rate_m = re.search(r"(?:연|월)\s*\d+(?:\.\d+)?\s*%", clause_text)
        rate_str = rate_m.group() if rate_m else _clean_ocr_snippet(match_str, max_len=28)
        return {
            "menu_label": "약정 이자율",
            "title": f"이자율 {rate_str}",
            "legal_basis": "법정 최고이자율 연 20% 상한 · 선이자·연체이자 합산 기준",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": f"이자율 {rate_str} (법정 최고이자율 연 20% 상한)",
        }
    # 3. Acceleration / loss of term benefit (기한이익 상실)
    if re.search(r"기한\s*이익|기한의\s*이익", combined):
        short_m = re.search(r"(?:단\s*하루|1일|1회|즉시)[^\n]{0,20}", clause_text)
        detail = _clean_ocr_snippet(short_m.group(), max_len=32) if short_m else "단기 연체 시 전액 즉시 상환"
        return {
            "menu_label": "기한이익 상실",
            "title": detail,
            "legal_basis": "채무자 기한이익 과도 박탈 · 신의칙/약관규제법 제11조",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": detail,
        }
    # 4. Overtime/night/holiday allowance waiver (연장·야간·휴일 수당)
    if re.search(r"연장|야간|휴일|시간외", combined) and re.search(r"수당|가산|보상", combined):
        return {
            "menu_label": "임금·수당",
            "title": "연장·야간·휴일 별도 수당 청구 불가",
            "legal_basis": "근로기준법 제56조 가산임금 강행규정 위반",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "연장·야간·휴일 별도 수당 청구 불가",
        }
    # 5. Annual leave / severance waiver (연차·퇴직금)
    if re.search(r"연차|유급휴가|퇴직금", combined):
        menu = "퇴직금" if "퇴직금" in combined else "연차휴가"
        basis = "근로자퇴직급여보장법 위반 무효" if menu == "퇴직금" else "근로기준법 제60조 강행규정 위반 무효"
        return {
            "menu_label": menu,
            "title": f"{menu} 사용·금전보상 청구 포기",
            "legal_basis": basis,
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": f"{menu} 사용·금전보상 청구 포기",
        }
    # 6. Wage deduction / liquidated penalty (임금 공제·위약금)
    if re.search(r"위약금|위약벌|공제|차감", combined) and re.search(r"임금|급여|퇴사|퇴직", combined):
        amt = re.search(r"[0-9,]+\s*원", clause_text)
        amt_s = f"임금 {amt.group()} 위약금 공제" if amt else "퇴사 시 임금 공제·위약금 약정"
        return {
            "menu_label": "임금·위약금",
            "title": amt_s,
            "legal_basis": "근로기준법 제20조 위약예정·제43조 임금전액불 위반",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": amt_s,
        }
    # 7. Unilateral change without consent (일방 변경 — exclude NDA standard confidentiality phrases)
    if re.search(r"근로|근무장소|업무내용|임금|대금|보증금|임차인", combined) and re.search(r"동의\s*없이", focus):
        return {
            "menu_label": "근무조건·임금",
            "title": "근로자 동의 없이 근무장소·업무·임금 일방 변경",
            "legal_basis": "근로기준법 제4조 대등결정·불이익 변경 금지",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "근로자 동의 없는 일방 변경",
        }
    # 8. Post-termination non-compete penalty (경업금지)
    if re.search(r"동종|경업|전직|취업\s*금지", combined):
        amt = re.search(r"[0-9,]+\s*원", clause_text)
        detail = f"퇴사 후 동종업계 취업 금지 (위반 시 {amt.group()} 배상)" if amt else "퇴사 후 동종업계 취업·전직 제한"
        return {
            "menu_label": "경업금지 특약",
            "title": detail,
            "legal_basis": "헌법상 직업선택의 자유·근로기준법 제20조 과도 제한 무효 소지",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": detail,
        }
    # 9. Universal structural traps (check IP before 권리·구제 금지 so 제7조 저작인격권 stays in IP)
    if re.search(r"지식재산권|저작인격권|기존\s*기술.{0,30}영구적|기존.{0,15}보유.{0,25}이전", focus) or re.search(r"지식재산권|저작인격권|기존\s*기술.{0,30}영구적|기존.{0,15}보유.{0,25}이전", combined):
        return {
            "menu_label": "지식재산권",
            "title": "대금·기여 무관 결과물·기존 지식재산권 무상·독점 이전 및 권리 포기",
            "legal_basis": "저작권법·약관규제법 상당한 대가 없는 권리귀속 불공정",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "지식재산권·기존권리 일방 귀속 및 포기",
        }
    if re.search(r"수사기관|감독기관|행정기관|구제를\s*신청|신고하지\s*않|법률상\s*권리|소송제기\s*금지", focus):
        return {
            "menu_label": "권리·구제 금지",
            "title": "법원·수사기관·행정기관 신고 및 법적 구제 청구 금지",
            "legal_basis": "헌법상 재판청구권·약관규제법 제14조(소송제기 금지 조항 무효)",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "기관 신고 및 법적 구제 청구 박탈",
        }
    if re.search(r"가져가거나\s*파기|반환·?\s*파기\s*확인", focus):
        return {
            "menu_label": "자료 반환·파기",
            "title": "합리적 사유 없는 자료·장비 무상 회수·파기 및 보상 청구 금지",
            "legal_basis": "민법상 재산권·불법행위 책임 및 약관규제법 제6조·제7조",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "자료·장비 무상 압수·파기 및 영구 보관 강제",
        }
    if re.search(r"개인\s*(?:계정|기기|저장매체|사적\s*자료)|개인\s*정보.{0,22}(?:무단|동의\s*없이|목적\s*외|임의로)|법령상\s*공개가\s*필요한\s*정보도\s*예외", focus) or re.search(r"개인\s*(?:계정|기기|저장매체|사적\s*자료)|개인\s*정보.{0,22}(?:무단|동의\s*없이|목적\s*외|임의로)|법령상\s*공개가\s*필요한\s*정보도\s*예외", combined):
        return {
            "menu_label": "비밀유지·사생활",
            "title": "개인 계정·기기·자료 무단 열람·수집 및 법령상 공개 예외 배제",
            "legal_basis": "개인정보 보호법 제15조·제16조 및 민법상 사생활·재산권 침해 위험",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "개인 계정·자료 무단 열람·수집",
        }
    if re.search(r"회계장부|단독으로\s*확정|이익분배금.{0,15}몰수", focus) or re.search(r"회계장부|단독으로\s*확정|이익분배금.{0,15}몰수", combined):
        return {
            "menu_label": "회계·정산",
            "title": "회계 비공개·단독 임의 정산 및 이익분배금 몰수",
            "legal_basis": "민법 제709조·제711조(회계검사·손익분배) 및 약관규제법 제6조·제10조",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "회계 비공개·단독 정산·이익 몰수",
        }
    if re.search(r"탈퇴|출자금\s*반환|손익과\s*채무를\s*무기한|시정기간.{0,12}보상\s*없이\s*해지|해지할\s*수\s*없으며|정산\s*또는\s*보상을\s*청구하지\s*않", focus) or re.search(r"탈퇴|출자금\s*반환|손익과\s*채무를\s*무기한|시정기간.{0,12}보상\s*없이\s*해지|해지할\s*수\s*없으며|정산\s*또는\s*보상을\s*청구하지\s*않", combined):
        return {
            "menu_label": "해지·보상",
            "title": "사유·통지·정산 없는 일방 해지·탈퇴 강제 및 출자금·기투입분 정산 금지",
            "legal_basis": "민법 제544조·제718조 및 약관규제법 제9조 계약 해지권·원상회복 제한 무효",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "일방 즉시 해지·탈퇴 및 정산 배제",
        }
    if re.search(r"위약벌|무제한\s*배상|직·?\s*간접·?\s*미래\s*손해|어떠한\s*경우에도\s*없|귀책\s*여부.{0,20}관계없이\s*배상|책임한도는\s*적용되지\s*않|대금에서.{0,25}일방적으로\s*공제", focus):
        return {
            "menu_label": "손해배상·책임",
            "title": "실제 손해 무관 거액 위약벌·무제한 배상 및 상대방 일방 면책",
            "legal_basis": "민법 제390조·제398조(부당 위약벌 감액) 및 약관규제법 제7조·제8조",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "과도한 위약벌·무제한 배상·일방 면책",
        }
    if re.search(r"면책|책임.{0,12}(?:없|배제|지지\s*않)", combined):
        return {
            "menu_label": "면책·책임제한",
            "title": "사업자 고의·중과실 책임 전면 배제",
            "legal_basis": "약관규제법 제7조 무효",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "사업자 고의·중과실 책임 배제",
        }
    if re.search(r"위약벌|무제한\s*배상|직·?\s*간접·?\s*미래\s*손해|어떠한\s*경우에도\s*없|귀책\s*여부.{0,20}관계없이\s*배상|책임한도는\s*적용되지\s*않|대금에서.{0,25}일방적으로\s*공제", combined):
        return {
            "menu_label": "손해배상·책임",
            "title": "실제 손해 무관 거액 위약벌·무제한 배상 및 상대방 일방 면책",
            "legal_basis": "민법 제390조·제398조(부당 위약벌 감액) 및 약관규제법 제7조·제8조",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "과도한 위약벌·무제한 배상·일방 면책",
        }
    if re.search(r"수사기관|감독기관|행정기관|구제를\s*신청|신고하지\s*않|법률상\s*권리", combined):
        return {
            "menu_label": "권리·구제 금지",
            "title": "법원·수사기관·행정기관 신고 및 법적 구제 청구 금지",
            "legal_basis": "헌법상 재판청구권·약관규제법 제14조(소송제기 금지 조항 무효)",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "기관 신고 및 법적 구제 청구 박탈",
        }
    if re.search(r"환불|청약\s*철회", combined):
        return {
            "menu_label": "청약철회·환불",
            "title": "환불·청약철회 제한 또는 불가",
            "legal_basis": "약관규제법 제9조·전자상거래법 제17조(7일) 확인",
            "clause_title": clause_title,
            "quote": _clean_ocr_snippet(match_str, max_len=64),
            "point": "환불·청약철회 제한",
        }
    clean_desc = re.sub(r"\s*\([^)]*\)", "", desc).strip()
    return {
        "menu_label": clause_title,
        "title": _clean_ocr_snippet(match_str, max_len=45) or clean_desc,
        "legal_basis": clean_desc,
        "clause_title": clause_title,
        "quote": _clean_ocr_snippet(match_str, max_len=64),
        "point": clean_desc,
    }


def _extract_rule_term_glossary(document: str, *, max_items: int = 4) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for kw, label, meaning in _LEGAL_TERM_GLOSSARY:
        if kw in document:
            found.append({"term": label, "meaning": meaning})
            if len(found) >= max_items:
                break
    return found


def _build_rule_plain_summary(
    doc_type_name: str,
    role_label: str,
    summary_box: Mapping[str, Any],
    rule_burdens: Sequence[Mapping[str, Any]],
    clause_count: int,
) -> str:
    rows = summary_box.get("rows") or ()
    filled = [
        f"{r['label']}({str(r['value'])[:26]})"
        for r in rows
        if r.get("status") in ("ok", "attention") and r.get("value") and r.get("key") != "special_rider"
    ][:3]
    short_role = re.sub(r"\s*\([^)]*\)", "", role_label).strip()
    lines = [
        f"• 이 문서는 총 **{clause_count}개 조항**으로 구성된 **{doc_type_name or '약관·계약서'}**입니다."
    ]
    if filled:
        lines.append(f"• 핵심 거래 조건: **{', '.join(filled)}**")
    missing_cnt = int(summary_box.get("missing_count") or 0)
    if missing_cnt > 0:
        lines.append(f"• **누락 보완:** 필수 항목 중 **{missing_cnt}건**이 문서에 명시되어 있지 않아 서명 전 보완이 필요합니다.")
    if rule_burdens:
        menus = ", ".join(str(b.get("menu_label") or b.get("title") or "") for b in rule_burdens[:3])
        lines.append(f"• **수정·주의 필요:** **{menus}** 부분은 법적 다툼 소지가 있어 서명 전 수정 확인이 권장됩니다.")
    else:
        lines.append("• **확인 안내:** 큰 위험 패턴은 보이지 않으나 요약표와 기한 조건을 실제 합의 내용과 대조해 보세요.")
    return "\n".join(lines)


def _select_digest_clauses(
    clauses: Sequence[Mapping[str, Any]],
    rule_burdens: Sequence[Mapping[str, Any]],
    *,
    char_budget: int = 5200,
) -> list[dict[str, str]]:
    """Compress even 200+ page contracts into key head + risk/special + tail clauses within LLM context."""
    burden_titles = {str(b.get("clause_title") or "") for b in rule_burdens}
    selected_idx: list[int] = []
    seen_idx: set[int] = set()

    def _add(i: int) -> None:
        if 0 <= i < len(clauses) and i not in seen_idx:
            seen_idx.add(i)
            selected_idx.append(i)

    for i in range(min(6, len(clauses))):
        _add(i)
    for i, c in enumerate(clauses):
        title = str(c.get("title") or "")
        text = str(c.get("text") or "")
        if title in burden_titles or "특약" in title or c.get("kind") == "special_item":
            _add(i)
        elif re.search(r"(?:대금|임금|이자|원금|계약기간|검수|지식재산권|보증금|해지|위약|손해배상|면책)", title + text[:80]):
            _add(i)
    for i in range(max(0, len(clauses) - 3), len(clauses)):
        _add(i)

    digest: list[dict[str, str]] = []
    used_chars = 0
    for i in sorted(selected_idx):
        c = clauses[i]
        snippet = str(c.get("text") or "")[:360]
        if used_chars + len(snippet) > char_budget and len(digest) >= 6:
            break
        used_chars += len(snippet)
        digest.append({"clause_title": str(c.get("title") or ""), "text": snippet})
    return digest


def _find_evidence_span(document: str, quote: str) -> tuple[int, int] | None:
    """Locate an exact or whitespace/table-delimiter-normalized substring span in document."""
    q_raw = quote.strip().strip("\"' ")
    if len(q_raw) < 2 or not document:
        return None
    exact = document.find(q_raw)
    if exact != -1:
        return (exact, exact + len(q_raw))

    def _compact_lookup(strip_re: str) -> tuple[int, int] | None:
        pat = re.compile(strip_re)
        chars: list[str] = []
        indices: list[int] = []
        for idx, ch in enumerate(document):
            if not pat.match(ch):
                chars.append(ch)
                indices.append(idx)
        target = pat.sub("", q_raw)
        if len(target) < 2:
            return None
        pos = "".join(chars).find(target)
        if pos == -1:
            return None
        return (indices[pos], indices[pos + len(target) - 1] + 1)

    return _compact_lookup(r"\s") or _compact_lookup(r"[\s:：·\-|]")


def _build_slot_context_lines(document: str, *, char_budget: int = 3600) -> list[str]:
    """Select header, key-value/table rows, condition lines, and bottom signature rows cleanly."""
    topic_re = re.compile(
        r"[:|ㅣ：]|당사자|원금|지급액|이자|연체|변제|상환|보증금|월세|관리비|목적물|소재지|계약기간|원상|임금|수당|근로시간|휴게|주휴|과업|대금|계약금|중도금|잔금|오억|삼억|검수|지식재산권|비밀|손해|해지|인도|명도|하자|매도인|매수인|성명"
    )
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in _reflow_clause_text(document).splitlines() if ln.strip()]
    picked: list[str] = []
    used = 0
    seen: set[str] = set()

    def _add(ln: str) -> None:
        nonlocal used
        if ln in seen:
            return
        snippet = ln[:200]
        if used + len(snippet) > char_budget and len(picked) >= 8:
            return
        seen.add(ln)
        picked.append(snippet)
        used += len(snippet)

    for ln in lines[:12]:
        _add(ln)
    for ln in lines[12:]:
        if topic_re.search(ln):
            _add(ln)
    # Always preserve bottom party/signature rows
    for ln in lines[-10:]:
        _add(ln)
    return picked


def _extract_summary_slots_with_ai(
    document: str,
    summary_box: dict[str, Any],
    *,
    role_label: str,
    doc_type_name: str,
    math_findings: Sequence[Mapping[str, Any]] = (),
    adapter_cls=QwenAdapter,
    db_session: Session | None = None,
) -> bool:
    """AI-First summary_box extraction & normalization backed by strict _find_evidence_span verification."""
    slots_ctx = [
        {
            "key": r["key"],
            "label": r["label"],
            "example": r.get("example") or "",
            "fallback_value": r["value"] if r["status"] != "missing" else None,
        }
        for r in (summary_box.get("rows") or ())
        if r.get("key") != "special_rider"
    ]
    valid_keys = {s["key"] for s in slots_ctx}
    if not valid_keys:
        return False

    slot_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["slot_fills"],
        "properties": {
            "slot_fills": {
                "type": "array",
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["key", "value", "evidence_quote"],
                    "properties": {
                        "key": {"type": "string", "minLength": 1, "maxLength": 40},
                        "value": {"type": "string", "minLength": 1, "maxLength": 110},
                        "evidence_quote": {"type": "string", "minLength": 2, "maxLength": 150},
                    },
                },
            },
        },
    }
    try:
        resp = adapter_cls(
            max_calls=1,
            max_retries=0,
            timeout_seconds=45,
            response_schema=slot_schema,
            max_output_tokens=600,
        ).generate_json(
            purpose="summary_slot_extractor",
            system_prompt=(
                f"당신은 '{doc_type_name}'({role_label}) 핵심 요약표의 모든 항목을 문서 원문에서 직접 찾아 깔끔한 명사구·핵심 수치로 정규화하는 추출기입니다. "
                "slots의 모든 항목을 점검하여 문서에 실제 근거가 있는 항목은 전부 slot_fills로 반환하세요(문서에 실제로 없는 항목은 제외). "
                "각 항목의 value는 '~다음과 같다' 같은 안내문이나 괄호/조사 파편을 제거하고 핵심 수치·날짜·이름·조건(예: party_giver '김가상', party_receiver '이예시', '총 500,000,000원 (계약금 5천만·중도 1.5억·잔금 3억)', '2027년 3월 1일까지 명도(인도)')으로 정돈하세요. "
                "evidence_quote에는 반드시 문서 원문에 있는 연속 구절을 그대로 복사해 넣으세요."
            ),
            user_prompt=json.dumps({
                "document_type": doc_type_name,
                "header_excerpt": _clean_ocr_snippet(document[:700], max_len=550),
                "key_lines": _build_slot_context_lines(document, char_budget=3600),
                "math_audit_notes": [f.get("detail") for f in math_findings[:4]],
                "slots": slots_ctx,
            }, ensure_ascii=False),
            session=db_session,
        )
        fills = (resp.parsed_json or {}).get("slot_fills") or []
    except (ModelBudgetExceeded, ModelCallError):
        fills = []

    merged = False
    if isinstance(fills, list):
        verified_map: dict[str, tuple[str, str, tuple[int, int]]] = {}
        for item in fills:
            if not isinstance(item, dict):
                continue
            k = str(item.get("key") or "")
            v = _sanitize_slot_candidate(str(item.get("value") or ""))
            raw_q = str(item.get("evidence_quote") or "")
            if k not in valid_keys or not v or v == "미기재":
                continue
            span = _find_evidence_span(document, raw_q) or _find_evidence_span(document, v)
            if span is None:
                continue
            matched_quote = re.sub(r"\s+", " ", document[span[0]:span[1]]).strip()[:120]
            verified_map[k] = (v, matched_quote, span)

        if verified_map:
            for row in summary_box["rows"]:
                if row["key"] in verified_map:
                    v, quote, span = verified_map[row["key"]]
                    if row["key"] == "work_hours":
                        existing = str(row.get("value") or "")
                        if re.search(r"\d{1,2}\s*[:시]", existing) and not re.search(r"\d{1,2}\s*[:시]", v):
                            v = existing
                        else:
                            v = _format_atomic_slot_summary("work_hours", v, clause_text=document)
                    elif row["key"] == "weekly_holiday":
                        v = _format_atomic_slot_summary("weekly_holiday", v, clause_text=document)
                    row["value"] = v
                    row["status"] = "ok"
                    row["missing_notice"] = None
                    row["evidence_quote"] = quote
                    row["evidence_span"] = [span[0], span[1]]
                    row["evidence_verified"] = True
            summary_box["rows"].sort(key=lambda r: (0 if r["status"] == "missing" else 1))
            rem_missing = sum(1 for r in summary_box["rows"] if r["status"] == "missing")
            summary_box["missing_count"] = rem_missing
            summary_box["missing_alert"] = (
                f"필수 확인 항목 중 {rem_missing}건이 기재되어 있지 않습니다. 예시를 참고해 서명 전 확인하세요."
                if rem_missing > 0
                else None
            )
            merged = True

    # Ensure already-populated regex slots carry span offsets when present in document
    for row in summary_box.get("rows") or ():
        if row.get("status") == "ok" and row.get("value") and not row.get("evidence_span"):
            span = _find_evidence_span(document, str(row["value"]))
            if span is not None:
                row["evidence_quote"] = re.sub(r"\s+", " ", document[span[0]:span[1]]).strip()[:120]
                row["evidence_span"] = [span[0], span[1]]
                row["evidence_verified"] = True
    return merged


def _build_checkpoint_supplements(summary_box: Mapping[str, Any]) -> list[dict[str, str]]:
    """Build CHECKPOINT '보완' items strictly from missing (unentered) summary_box items."""
    supplements: list[dict[str, str]] = []
    for row in summary_box.get("rows") or ():
        if not isinstance(row, Mapping) or row.get("status") != "missing":
            continue
        key = str(row.get("key") or "")
        label = str(row.get("label") or "필수 항목")
        mspec = _MISSING_SUPPLEMENT_SPECS.get(key) or {}
        example = str(row.get("example") or "").replace("예:", "").strip()
        supplements.append({
            "menu_label": label,
            "title": str(mspec.get("action") or f"{label} 조건 미기재 — 계약서 본문에 명시 필요"),
            "legal_basis": "계약서 내 미표기 필수 항목",
            "example": example,
        })
    return supplements


def sync_checkpoint_from_guides(
    document_summary: dict[str, Any] | None,
    must_follow_items: Sequence[Mapping[str, Any]],
) -> None:
    """Keep CHECKPOINT ('수정' / '보완') 1:1 synchronized with the unified action guide cards."""
    if not document_summary or not must_follow_items:
        return
    synced_burdens: list[dict[str, Any]] = []
    synced_supplements: list[dict[str, Any]] = []
    existing_burdens = {
        str(b.get("menu_label") or b.get("clause_title") or ""): dict(b)
        for b in (document_summary.get("role_burdens") or ())
        if isinstance(b, Mapping)
    }
    for idx, item in enumerate(must_follow_items):
        cat = str(item.get("category") or "")
        menu = str(item.get("clause_title") or "검토 항목")
        action = str(item.get("action_text") or "")
        conseq = str(item.get("consequence") or item.get("reason") or "")
        if cat == "prohibition":
            prev = existing_burdens.get(menu)
            if prev:
                prev["guide_index"] = idx
                prev["kind"] = cat
                synced_burdens.append(prev)
            else:
                synced_burdens.append({
                    "menu_label": menu,
                    "title": action or menu,
                    "legal_basis": conseq,
                    "clause_title": menu,
                    "quote": str(item.get("quote") or ""),
                    "point": action,
                    "guide_index": idx,
                    "kind": cat,
                })
        else:
            synced_supplements.append({
                "menu_label": menu,
                "title": action or menu,
                "legal_basis": "미기재 필수 항목" if cat == "missing_fill" else "이행·기한 확인 필요",
                "guide_index": idx,
                "kind": cat,
            })
    document_summary["role_burdens"] = synced_burdens
    document_summary["role_supplements"] = synced_supplements


def build_perspective_summary(
    document: str,
    clauses: Sequence[Mapping[str, Any]],
    *,
    role: str,
    doc_type_name: str,
    doc_type_id: str | None = None,
    overlay: Mapping[str, Any] | None = None,
    risk_patterns: Sequence[Mapping[str, Any]] = (),
    adapter_cls=QwenAdapter,
    enable_llm: bool = True,
    db_session: Session | None = None,
) -> dict[str, Any]:
    """Summarize the uploaded document specifically from the user's selected perspective."""
    role_label = role_label_ko(role)
    math_findings = audit_contract_math(document, doc_type_id)
    summary_box = build_doc_summary_box(
        document,
        clauses,
        doc_type_id=doc_type_id,
        doc_type_name=doc_type_name,
        role=role,
    )
    # Apply verified deterministic math summary for price when rule regex missed detailed breakdown
    for mf in math_findings:
        if mf.get("kind") == "price_sum_verified":
            for row in summary_box.get("rows") or ():
                if row.get("key") in ("price", "payment") and (row.get("status") == "missing" or len(str(row.get("value") or "")) < 22):
                    row["value"] = mf["detail"].replace("이 정확히 일치합니다.", "").replace("총 대금 ", "총 ").strip()
                    row["status"] = "ok"
                    row["missing_notice"] = None
            summary_box["rows"].sort(key=lambda r: (0 if r["status"] == "missing" else 1))
            rem_missing = sum(1 for r in summary_box["rows"] if r["status"] == "missing")
            summary_box["missing_count"] = rem_missing
            summary_box["missing_alert"] = (
                f"필수 확인 항목 중 {rem_missing}건이 기재되어 있지 않습니다. 예시를 참고해 서명 전 확인하세요."
                if rem_missing > 0
                else None
            )
    key_terms = _extract_deterministic_key_terms(summary_box)
    compiled = _compile_patterns(
        [*risk_patterns, *((overlay or {}).get("extra_risk_patterns") or ()), *UNIVERSAL_TOXIC_PATTERNS],
        doc_type_id=doc_type_id,
    )

    rule_burdens: list[dict[str, str]] = []
    rule_advantages: list[dict[str, str]] = []
    seen_burden_menus: set[str] = set()
    for mf in math_findings:
        if mf.get("severity") in ("critical", "warn") and mf["menu_label"] not in seen_burden_menus:
            seen_burden_menus.add(mf["menu_label"])
            rule_burdens.append({
                "menu_label": str(mf["menu_label"]),
                "title": str(mf["title"]),
                "legal_basis": str(mf["legal_basis"]),
                "clause_title": str(mf["menu_label"]),
                "quote": str(mf.get("quote") or ""),
                "point": str(mf["detail"]),
            })
        elif mf.get("severity") == "info" and len(rule_advantages) < 4:
            rule_advantages.append({
                "menu_label": str(mf["menu_label"]),
                "title": str(mf["title"]),
                "legal_basis": str(mf["legal_basis"]),
                "clause_title": str(mf["menu_label"]),
                "quote": str(mf.get("quote") or ""),
                "point": str(mf["detail"]),
            })
    for clause in clauses:
        ctext = str(clause["text"])
        best_match: tuple[int, str, str] | None = None
        for pat, regex in compiled:
            lvl = str(pat.get("level") or "warn")
            if lvl == "info":
                continue
            m = regex.search(ctext)
            if m:
                sev = 0 if lvl == "critical" else 1
                desc = str(pat.get("desc") or pat.get("label") or "유의 조항")
                if best_match is None or sev < best_match[0]:
                    best_match = (sev, desc, m.group())
        if best_match is not None:
            entry = _format_checkpoint_burden(str(clause["title"]), ctext, best_match[1], best_match[2])
            if entry["menu_label"] not in seen_burden_menus and len(rule_burdens) < 10:
                seen_burden_menus.add(entry["menu_label"])
                rule_burdens.append(entry)
        elif not _NEGATIVE_ADVANTAGE_BLOCKER_RE.search(ctext):
            for adv_title, pos_re, adv_point in _POSITIVE_ADVANTAGE_HINTS:
                m_pos = pos_re.search(ctext)
                if m_pos and len(rule_advantages) < 4:
                    menu_hint = "4대보험" if "보험" in adv_title else ("계약서 교부" if "교부" in adv_title else ("연차휴가" if "연차" in adv_title else clause["title"]))
                    rule_advantages.append({
                        "menu_label": menu_hint,
                        "title": adv_title,
                        "legal_basis": re.sub(r"\s*\([^)]*\)", "", adv_point).rstrip("."),
                        "clause_title": clause["title"],
                        "quote": _clean_ocr_snippet(m_pos.group(), max_len=64),
                        "point": adv_point,
                    })
                    break

    fallback_plain = _build_rule_plain_summary(doc_type_name, role_label, summary_box, rule_burdens, len(clauses))
    fallback_glossary = _extract_rule_term_glossary(document, max_items=4)

    if not clauses or not enable_llm:
        for row in summary_box.get("rows") or ():
            if row.get("status") == "ok" and row.get("value"):
                span = _find_evidence_span(document, str(row["value"]))
                if span is not None:
                    row["evidence_quote"] = re.sub(r"\s+", " ", document[span[0]:span[1]]).strip()[:120]
                    row["evidence_span"] = [span[0], span[1]]
                    row["evidence_verified"] = True
        return {
            "role": role,
            "role_label": role_label,
            "doc_type_name": doc_type_name,
            "overview": fallback_plain,
            "plain_summary": fallback_plain,
            "term_glossary": fallback_glossary,
            "key_terms": key_terms,
            "summary_box": summary_box,
            "role_advantages": [],
            "role_burdens": rule_burdens,
            "role_supplements": _build_checkpoint_supplements(summary_box),
            "generation_mode": "rule_fallback",
        }

    # Pipeline 1: dedicated lightweight slot extractor + span grounding
    # Skip redundant slot extraction on local Qwen when deterministic extraction already covered almost all slots
    is_local_qwen = getattr(adapter_cls, "provider", None) == "qwen"
    if (not is_local_qwen or int(summary_box.get("missing_count") or 0) > 2) and _extract_summary_slots_with_ai(
        document,
        summary_box,
        role_label=role_label,
        doc_type_name=doc_type_name,
        math_findings=math_findings,
        adapter_cls=adapter_cls,
        db_session=db_session,
    ):
        key_terms = _extract_deterministic_key_terms(summary_box)
        fallback_plain = _build_rule_plain_summary(doc_type_name, role_label, summary_box, rule_burdens, len(clauses))

    role_supplements = _build_checkpoint_supplements(summary_box)

    # Pipeline 2: focused adult plain-language summary + glossary (decoupled from slot extraction)
    response_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["plain_summary", "term_glossary"],
        "properties": {
            "plain_summary": {"type": "string", "minLength": 20, "maxLength": 650},
            "term_glossary": {
                "type": "array",
                "maxItems": 4,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["term", "meaning"],
                    "properties": {
                        "term": {"type": "string", "minLength": 2, "maxLength": 40},
                        "meaning": {"type": "string", "minLength": 6, "maxLength": 180},
                    },
                },
            },
        },
    }

    condensed = _select_digest_clauses(clauses, rule_burdens, char_budget=2100 if is_local_qwen else 3200)
    verified_slots = [
        {"label": r["label"], "value": r["value"] or "미기재"}
        for r in (summary_box.get("rows") or ())
    ]

    try:
        resp = adapter_cls(
            max_calls=1,
            max_retries=0,
            timeout_seconds=90 if is_local_qwen else 45,
            response_schema=response_schema,
            max_output_tokens=560 if is_local_qwen else 900,
        ).generate_json(
            purpose="contract_perspective_summary",
            system_prompt=(
                f"당신은 '{role_label}' 기준으로 계약서·약관 핵심 내용을 명료하게 요약하는 정리기입니다. "
                "1) plain_summary: 누가 무엇을 제공하고 얼마/언제 지급하는지, 핵심 기간과 가장 주의할 독소·위험 조항이 무엇인지 3~4개 항목으로 나누어 반드시 줄바꿈(\\n)으로 구분해 작성하세요(예: '• **계약 내용:** ...\\n• **금액·지급:** ...\\n• **기간·의무:** ...\\n• **주의 조항:** ...'). "
                "계약서상 중요한 금액, 날짜, 비율, 의무·위험 조건은 반드시 `**중요내용**` 볼드 표기로 강조하세요. 법률 자문·승소 단정은 금지합니다. "
                "2) term_glossary: 문서 본문에 실제로 나오는 핵심 법률·계약 용어 최대 4개를 일상 언어로 간결히 설명하세요."
            ),
            user_prompt=json.dumps({
                "role_label": role_label,
                "document_type": doc_type_name,
                "verified_summary_slots": verified_slots,
                "math_audit_findings": [
                    {"title": f["title"], "detail": f["detail"]}
                    for f in math_findings[:4]
                ],
                "clauses": condensed,
            }, ensure_ascii=False),
            session=db_session,
        )
        parsed = resp.parsed_json or {}
        plain = str(parsed.get("plain_summary") or "").strip()

        llm_glossary = [
            {"term": str(g.get("term") or "").strip(), "meaning": str(g.get("meaning") or "").strip()}
            for g in (parsed.get("term_glossary") or [])
            if isinstance(g, dict) and str(g.get("term") or "").strip() and str(g.get("meaning") or "").strip()
        ][:4]

        if plain:
            return {
                "role": role,
                "role_label": role_label,
                "doc_type_name": doc_type_name,
                "overview": plain,
                "plain_summary": plain,
                "term_glossary": llm_glossary or fallback_glossary,
                "key_terms": key_terms,
                "summary_box": summary_box,
                "role_advantages": [],
                "role_burdens": rule_burdens,
                "role_supplements": role_supplements,
                "generation_mode": "llm_grounded",
            }
    except (ModelBudgetExceeded, ModelCallError):
        pass

    return {
        "role": role,
        "role_label": role_label,
        "doc_type_name": doc_type_name,
        "overview": fallback_plain,
        "plain_summary": fallback_plain,
        "term_glossary": fallback_glossary,
        "key_terms": key_terms,
        "summary_box": summary_box,
        "role_advantages": [],
        "role_burdens": rule_burdens,
        "role_supplements": role_supplements,
        "generation_mode": "rule_fallback",
    }


def _clause_queries(clause: Mapping[str, Any], doc_type_id: str | None) -> list[str]:
    queries: list[str] = []
    body = str(clause.get("text") or "")
    raw_title = str(clause.get("title") or "")
    combined = f"{raw_title} {body[:260]}"
    for pat, mapped_q in _CLAUSE_TOPIC_QUERY_MAP:
        if re.search(pat, combined) and mapped_q not in queries:
            queries.append(mapped_q)
    for cat in clause.get("categories") or ():
        for hint in CATEGORY_LAW_HINTS.get(cat, []):
            if hint not in queries:
                queries.append(hint)
    for hint in DOC_DOMAIN_QUERY_HINTS.get(doc_type_id or "", []):
        if hint not in queries:
            queries.append(hint)
    title_clean = _CLAUSE_TITLE_PREFIX_RE.sub("", raw_title).strip()
    title_clean = re.sub(r"제\s*\d+\s*조(?:\s*의\s*\d+)?|[()\[\]]", " ", title_clean).strip()
    is_fragment = (
        "." in title_clean
        or title_clean.count(" ") >= 3
        or bool(re.search(r"(?:않는다|한다|정하는|있으며|경우에는|이행한다|시는|하지|씩|이며|이고|하여|된다|이다)\.?$", title_clean))
        or (len(title_clean) >= 7 and bool(re.search(r"(?:은|는|이|가|을|를|에)$", title_clean)))
    )
    if (
        title_clean
        and 2 <= len(title_clean) <= 14
        and not is_fragment
        and not re.search(r"[A-Za-z0-9]{4,}", title_clean)
        and title_clean not in queries
    ):
        queries.insert(0, title_clean)
    return queries[:3]


def _is_relevant_easylaw_hit(
    hit: Any,
    *,
    doc_type_id: str | None,
    menu_label: str,
    topic_queries: Sequence[str],
) -> bool:
    """Strictly verify an easylaw segment's title/heading clearly matches the contract domain and specific topic."""
    title = str(getattr(hit, "title", "") or "")
    heading = str(getattr(hit, "heading", "") or "")
    body = str(getattr(hit, "text", "") or "")[:400]
    combined = f"{title}\n{heading}\n{body}"
    title_scope = f"{title} {heading}"

    if _EASYLAW_TITLE_NOISE_RE.search(title) and not _EASYLAW_TITLE_NOISE_RE.search(menu_label + " ".join(topic_queries)):
        return False

    rule = _DOC_EASYLAW_RULES.get(doc_type_id or "")
    if rule:
        required_re, blocker_re = rule
        if blocker_re and blocker_re.search(combined):
            return False
        if not required_re.search(combined):
            return False

    # Require concrete menu/topic term directly in easylaw title/heading (never casual body keyword matches)
    tokens: list[str] = []
    for src in (menu_label, *topic_queries):
        for tok in re.findall(r"[가-힣]{2,12}", str(src or "")):
            if tok not in _EASYLAW_TOPIC_STOPWORDS and tok not in tokens:
                tokens.append(tok)
    if not tokens:
        return False

    expanded = list(tokens)
    joined = " ".join(tokens)
    if any(t in ("계약기간", "기간") for t in tokens):
        expanded.extend(["갱신", "존속기간", "임대차기간", "만료", "계약갱신"])
    if "월세" in tokens:
        expanded.extend(["차임", "차임액", "월세"])
    if "관리비" in tokens:
        expanded.extend(["관리비", "사용료"])
    if "지급액" in joined or "원금" in joined:
        expanded.extend(["선이자", "차용", "대여", "초과이자", "금전채무"])
    if "기한이익" in "".join(tokens):
        expanded.extend(["기한", "상환", "연체", "해지", "해제", "이자"])
    if "원상복구" in tokens or "원상회복" in tokens:
        expanded.extend(["원상회복", "원상복구", "수선", "명도"])
    if "용역" in tokens or "대금" in tokens:
        expanded.extend(["대금", "보수", "용역", "하도급", "도급"])
    if "지식재산권" in tokens or "저작권" in tokens:
        expanded.extend(["저작권", "지식재산권", "특허"])

    # Deduplicate and exclude overly generic 2-char domain nouns when checking title relevance
    title_tokens = [t for t in dict.fromkeys(expanded) if t not in {"주택", "임대차", "임차인", "임대인", "계약서", "사용자", "근로자"}]
    if not title_tokens:
        title_tokens = tokens
    return any(tok in title_scope for tok in title_tokens)


def _collect_verified_legal_refs(
    retriever: LegalRetriever,
    queries: Sequence[str],
    *,
    doc_type_id: str | None,
    menu_label: str = "",
    topic_queries: Sequence[str] = (),
    verify_topic_on_explicit: bool = False,
    max_refs: int = 3,
) -> list[dict[str, Any]]:
    """Query DB legal_segments (verified statutory law only; excludes easylaw/precedents/addenda)."""
    law_hints = _resolve_family_entry(doc_type_id, DOC_LAW_TITLE_HINTS) or _DEFAULT_LAW_TITLE_HINTS
    explicit_refs = extract_explicit_article_refs(
        [*topic_queries, *queries], law_title_hints=law_hints
    )
    expected_pairs = [
        (t or "", f"art_{art_no:04d}{sub_no:02d}")
        for t, art_no, sub_no in explicit_refs
    ]
    expected_prefixes = {pfx for _, pfx in expected_pairs}
    hits = retriever.search_ordered(
        queries,
        limit_per_tier=max(3, max_refs),
        include_prec=False,
        include_easylaw=False,
        law_title_hints=law_hints,
        exclude_criminal=True,
    )
    verified: list[dict[str, Any]] = []
    counts_by_type: dict[str, int] = {"law": 0}
    limits_by_type: dict[str, int] = {"law": 3}

    topic_toks: list[str] = []
    if verify_topic_on_explicit and menu_label:
        for t in re.findall(r"[가-힣]{2,10}", menu_label):
            if t in {"조항", "항목", "규정", "특약", "계약", "사용자", "근로자", "임대인", "임차인"}:
                continue
            topic_toks.append(t)
            if t.endswith("시간") and len(t) >= 4:
                topic_toks.append(t[:-2])
        topic_toks = list(dict.fromkeys(topic_toks))

    # First pass strictly obeys explicit (statute_title, article_no) when specified
    filtered_hits: list[Any] = []
    if expected_pairs:
        raw_filtered = [
            h for h in hits
            if h.source_type == "law"
            and any(
                (h.path or "").startswith(pfx) and (not exp_t or exp_t in (h.title or ""))
                for exp_t, pfx in expected_pairs
            )
            and "시행규칙" not in (h.title or "")
        ]
        filtered_hits = (
            [h for h in raw_filtered if any(tok in f"{getattr(h, 'heading', '')} {h.text}" for tok in topic_toks)]
            if topic_toks
            else raw_filtered
        )
    if topic_toks:
        topical_hits = [
            h for h in hits
            if any(tok in f"{getattr(h, 'heading', '')} {h.text}" for tok in topic_toks)
        ]
        candidate_hits = filtered_hits or topical_hits
    else:
        candidate_hits = filtered_hits or hits

    for hit in candidate_hits:
        stype = hit.source_type
        if stype != "law":
            continue
        if counts_by_type.get(stype, 0) >= limits_by_type.get(stype, 2):
            continue
        txt = hit.text.strip()
        path_raw = (hit.path or "").lower()
        if "부칙" in hit.title or "부칙" in path_raw or "addendum" in path_raw or "운영계획규칙" in hit.title:
            continue
        if expected_prefixes and "시행규칙" in hit.title:
            continue
        # Skip title-only heading rows without actual statutory sentences
        if len(txt) < 28 or txt == (hit.heading or "").strip():
            continue
        vc = verify_quote(hit.segment_id, txt[:220], hit.text)
        if vc.verification_status != "verified":
            continue
        verified.append({
            "segment_id": hit.segment_id,
            "source_type": stype,
            "title": hit.title,
            "path": format_legal_path(hit.path, getattr(hit, "heading", None)),
            "quote": vc.quote,
            "source_url": hit.source_url,
            "verification_status": vc.verification_status,
        })
        counts_by_type[stype] = counts_by_type.get(stype, 0) + 1
        if len(verified) >= max_refs:
            break
    return verified


def review_clauses_with_db(
    db: Session,
    clauses: Sequence[Mapping[str, Any]],
    *,
    role: str,
    doc_type_id: str | None,
    schema_patterns: Sequence[Mapping[str, Any]] = (),
    overlay_patterns: Sequence[Mapping[str, Any]] = (),
    playbook: Mapping[str, Any] | None = None,
    playbook_findings: Sequence[Mapping[str, Any]] = (),
    det_contra: Mapping[str, Any] | None = None,
    adapter_cls=QwenAdapter,
    enable_llm: bool = True,
    retriever: LegalRetriever | None = None,
) -> list[dict[str, Any]]:
    """Review every extracted clause against DB Playbook baselines, Full-Context AI findings, pattern rules, and legal_segments."""
    if not clauses:
        return []

    role_label = role_label_ko(role)
    playbook_regex_patterns = [
        {"level": r.get("severity") or "warn", "desc": r.get("topic_title") or r.get("action_title"), "pattern": r["fallback_regex"]}
        for r in ((playbook or {}).get("rules") or ())
        if r.get("fallback_regex")
    ]
    compiled_schema = _compile_patterns(
        [*playbook_regex_patterns, *schema_patterns, *UNIVERSAL_TOXIC_PATTERNS],
        doc_type_id=doc_type_id,
    )
    compiled_overlay = _compile_patterns(overlay_patterns)
    retriever = retriever or LegalRetriever(db)
    query_cache: dict[tuple[str, ...], list[dict[str, Any]]] = {}

    findings_by_clause: dict[int, list[Mapping[str, Any]]] = {}
    for pf in playbook_findings:
        cidx_f = int(pf.get("clause_index") or 0)
        if cidx_f > 0:
            findings_by_clause.setdefault(cidx_f, []).append(pf)
    if det_contra is None:
        det_contra = detect_cross_clause_contradictions(clauses, doc_type_id=doc_type_id, role=role)
    det_by_clause: Mapping[int, Mapping[str, Any]] = det_contra.get("by_clause") or {}
    clause_by_idx_map = {int(c.get("clause_index") or 0): c for c in clauses}

    preliminary: list[dict[str, Any]] = []
    for clause in clauses:
        cidx = int(clause["clause_index"])
        body = str(clause["text"])
        matched_descs: list[tuple[str, str]] = []
        for pat, regex in (*compiled_schema, *compiled_overlay):
            if regex.search(body):
                lvl = str(pat.get("level") or "warn")
                if lvl == "info":
                    continue
                desc = str(pat.get("desc") or pat.get("label") or "확인 필요 조항")
                matched_descs.append((lvl, desc))

        ai_hits = findings_by_clause.get(cidx, [])
        det_hit = det_by_clause.get(cidx)
        pre_verified_refs: list[dict[str, Any]] = []
        primary_rule_id: int | None = None
        primary_origin: str | None = None
        contradicts_idx: int | None = None
        contradiction_type: str | None = None
        contradicts_title: str | None = None
        contradicts_quote: str | None = None
        for hit in ai_hits:
            sev_h = "critical" if hit.get("severity") == "critical" else "warn"
            matched_descs.append((sev_h, str(hit.get("reason") or hit.get("action_text") or "확인 필요 조항")))
            if primary_rule_id is None and hit.get("playbook_rule_id") is not None:
                primary_rule_id = int(hit["playbook_rule_id"])
            if primary_origin is None and hit.get("finding_origin"):
                primary_origin = str(hit["finding_origin"])
            if contradicts_idx is None and hit.get("contradicts_clause_index") is not None:
                contradicts_idx = int(hit["contradicts_clause_index"])
                contradiction_type = str(hit.get("contradiction_type") or "direct_conflict")
                contradicts_title = hit.get("contradicts_clause_title")
                contradicts_quote = hit.get("contradicts_quote")
            for vr in (hit.get("verified_legal_refs") or ()):
                if vr not in pre_verified_refs:
                    pre_verified_refs.append(dict(vr))

        if det_hit:
            if contradicts_idx is None:
                contradicts_idx = int(det_hit["contradicts_clause_index"])
                contradiction_type = str(det_hit["contradiction_type"])
                contradicts_title = str(det_hit["contradicts_clause_title"])
                contradicts_quote = str(det_hit["contradicts_quote"])
            if primary_origin is None:
                primary_origin = "contradiction"
            if not any("모순" in d or "충돌" in d for _, d in matched_descs):
                matched_descs.append(("critical", str(det_hit["summary_ko"])))

        if contradicts_idx and not contradicts_title and contradicts_idx in clause_by_idx_map:
            target_c = clause_by_idx_map[contradicts_idx]
            contradicts_title = str(target_c.get("title") or f"조항 {contradicts_idx}")
            contradicts_quote = str(target_c.get("text") or "")[:200]

        has_critical = any(lvl == "critical" for lvl, _ in matched_descs)
        has_warn = any(lvl in ("warn", "review") for lvl, _ in matched_descs)
        burden_cats = {"penalties", "termination", "interest", "special", "disputes"}
        needs_db_refs = has_critical or has_warn or any(c in burden_cats for c in clause["categories"])
        if pre_verified_refs:
            evidence_refs = pre_verified_refs[:3]
        elif needs_db_refs:
            q_list = _clause_queries(clause, doc_type_id)
            if ai_hits:
                for q_ai in (ai_hits[0].get("legal_queries") or ()):
                    q_s = str(q_ai).strip()
                    if q_s and q_s not in q_list:
                        q_list.insert(0, q_s)
                q_list = q_list[:4]
            q_key = tuple(q_list)
            if q_key not in query_cache:
                query_cache[q_key] = _collect_verified_legal_refs(
                    retriever, q_list, doc_type_id=doc_type_id, max_refs=3
                )
            evidence_refs = query_cache[q_key]
        else:
            evidence_refs = []

        if has_critical:
            verdict = "risk_high"
            summary_ko = "; ".join(dict.fromkeys(desc for _, desc in matched_descs))
            revision_hint = (
                str(ai_hits[0].get("recommended_text") or ai_hits[0].get("action_text") or "").strip()
                if ai_hits
                else f"{role_label} 관점에서 강행규정 위반 또는 불공정 무효 소지를 점검하고 예외·상한 기준을 명시하는 방안을 검토하세요."
            )
            if primary_origin is None:
                primary_origin = "fallback_regex"
        elif has_warn or (bool(matched_descs) and any(c in burden_cats for c in clause["categories"])):
            verdict = "caution"
            summary_ko = "; ".join(dict.fromkeys(desc for _, desc in matched_descs))
            revision_hint = (
                str(ai_hits[0].get("recommended_text") or ai_hits[0].get("action_text") or "").strip()
                if ai_hits
                else (
                    "당사자 일방에게 과도하게 치우치거나 기준이 모호하지 않도록 기한·한도·통지 절차를 구체화하세요."
                    if role == "both"
                    else f"{role_label} 입장에서 기준이 모호하거나 과도하지 않도록 기한·한도·통지 절차를 구체화하세요."
                )
            )
            if primary_origin is None:
                primary_origin = "fallback_regex"
        elif any(c in burden_cats for c in clause["categories"]):
            verdict = "caution"
            cat_str = ", ".join(CATEGORY_LABELS.get(c, c) for c in clause["categories"])
            summary_ko = f"{cat_str} 관련 조항으로, {role_label} 입장에서 책임 범위와 적용 예외를 확인해야 합니다."
            revision_hint = "실제 적용 금액·비율·기한이 당사자 간 합의 내용과 일치하는지 확인하세요."
        else:
            verdict = "clear"
            summary_ko = "법령·금지 패턴 특이사항 없음"
            revision_hint = None

        evidence_summary = (
            " · ".join(
                f"{ev['title']} {ev['path']}".strip()
                for ev in evidence_refs[:2]
            )
            if evidence_refs
            else "표준 약관·계약 패턴 대조"
        )
        preliminary.append({
            "clause_index": cidx,
            "clause_title": str(clause["title"]),
            "clause_text": body,
            "char_start": int(clause["char_start"]),
            "char_end": int(clause["char_end"]),
            "categories": list(clause["categories"]),
            "verdict": verdict,
            "summary_ko": summary_ko,
            "evidence_summary": evidence_summary,
            "revision_hint": revision_hint,
            "evidence_refs": evidence_refs,
            "playbook_rule_id": primary_rule_id,
            "finding_origin": primary_origin,
            "contradicts_clause_index": contradicts_idx,
            "contradicts_clause_title": contradicts_title,
            "contradicts_quote": contradicts_quote,
            "contradiction_type": contradiction_type,
        })

    # Legacy per-clause enrichment only when Unified Playbook Audit did NOT run and caller requested LLM
    enrich_targets = [
        item for item in preliminary
        if (item["verdict"] in ("risk_high", "caution") or len(item["clause_text"]) >= 45)
    ][:24]
    if enable_llm and not playbook_findings and enrich_targets and any(item["evidence_refs"] for item in enrich_targets):
        review_schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["reviews"],
            "properties": {
                "reviews": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["clause_index", "verdict", "summary_ko", "revision_hint"],
                        "properties": {
                            "clause_index": {"type": "integer"},
                            "verdict": {"type": "string", "enum": ["risk_high", "caution", "clear"]},
                            "summary_ko": {"type": "string", "minLength": 6, "maxLength": 260},
                            "revision_hint": {"type": "string", "maxLength": 200},
                        },
                    },
                }
            },
        }
        llm_input = [
            {
                "clause_index": item["clause_index"],
                "clause_title": item["clause_title"],
                "clause_text": item["clause_text"][:240],
                "initial_verdict": item["verdict"],
                "db_evidence": [
                    {"title": ev["title"], "path": ev["path"], "quote": ev["quote"][:140]}
                    for ev in item["evidence_refs"][:1]
                ],
            }
            for item in enrich_targets
        ]
        try:
            resp = adapter_cls(
                max_calls=1,
                max_retries=0,
                timeout_seconds=12,
                response_schema=review_schema,
                max_output_tokens=900,
            ).generate_json(
                purpose="contract_clause_db_review",
                system_prompt=(
                    f"당신은 '{role_label}' 입장에서 계약 조항을 DB 법령·판례 근거와 대조해 검토합니다. "
                    "제공된 db_evidence 외의 조문·판례 번호를 지어내지 마세요. "
                    "각 조항의 verdict(risk_high: 법적 문제·수정 필요, caution: 보완 권장·모호 주의, clear: 특이 문제 미발견), "
                    "summary_ko, revision_hint를 간결한 한국어 JSON으로 반환하세요."
                ),
                user_prompt=json.dumps({"role_label": role_label, "clauses": llm_input}, ensure_ascii=False),
            )
            by_idx = {
                int(r["clause_index"]): r
                for r in ((resp.parsed_json or {}).get("reviews") or [])
                if isinstance(r, dict) and isinstance(r.get("clause_index"), int)
            }
            for item in preliminary:
                updated = by_idx.get(item["clause_index"])
                if not updated:
                    continue
                # Never downgrade a deterministic critical regex hit to clear
                if item["verdict"] == "risk_high" and updated.get("verdict") == "clear":
                    pass
                elif updated.get("verdict") in ("risk_high", "caution", "clear"):
                    item["verdict"] = updated["verdict"]
                if str(updated.get("summary_ko") or "").strip():
                    item["summary_ko"] = str(updated["summary_ko"]).strip()
                if str(updated.get("revision_hint") or "").strip():
                    item["revision_hint"] = str(updated["revision_hint"]).strip()
        except (ModelBudgetExceeded, ModelCallError):
            pass

    verdict_order = {"risk_high": 0, "caution": 1, "clear": 2}
    preliminary.sort(key=lambda item: (verdict_order.get(str(item.get("verdict")), 9), int(item.get("clause_index") or 0)))
    return preliminary


def build_role_focus_points(
    doc_type_id: str | None,
    doc_type_name: str,
    role: str,
    schema: Mapping[str, Any] | None = None,
    overlay: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Step 3: Return key checkpoints tailored to (document_type, user role)."""
    if role == "both":
        return [
            {"title": "양 당사자 핵심 급부·대가 균형", "description": f"{doc_type_name}에서 양측이 서로 제공해야 할 대금·서비스·의무의 균형", "why_important": "한쪽에만 일방적 해지권·면책권이 쏠리지 않았는지 비교해야 합니다."},
            {"title": "기한·통지·위약 책임 상호 대칭성", "description": "지연이자, 위약금, 해지 예고 기간이 양 당사자에게 대칭적으로 정해졌는지", "why_important": "동일한 계약 위반에 대해 책임을 다르게 둔 불균형 조항을 찾기 위함입니다."},
            {"title": "강행규정·불공정약관 저촉 여부", "description": "법령상 무효가 될 수 있는 면책·과다 위약금·전속관할 조항 포함 여부", "why_important": "양측 모두 추후 조항 무효 분쟁을 예방하기 위함입니다."},
        ]
    preset = ROLE_TYPE_FOCUS.get((doc_type_id or "", role))
    if not preset and doc_type_id and "." in doc_type_id:
        preset = ROLE_TYPE_FOCUS.get((doc_type_id.rsplit(".", 1)[0], role))
    if preset:
        return [dict(item) for item in preset]

    points: list[dict[str, str]] = []
    role_label = role_label_ko(role)
    role_desc = ROLE_DISPLAY.get(role, ("", ""))[1]
    prioritized = (overlay or {}).get("prioritized_clauses") or []
    for item in prioritized[:4]:
        if isinstance(item, str) and item.strip():
            points.append({
                "title": item.strip(),
                "description": f"{doc_type_name}에서 {role_label} 입장으로 우선 확인이 필요한 조항입니다.",
                "why_important": role_desc or f"{role_label}의 권리 보호 및 불리한 의무 예방을 위해 중요합니다.",
            })
    if not points:
        summary_fields = (schema or {}).get("summary_fields") or []
        for field in summary_fields[:3]:
            if isinstance(field, str) and field.strip():
                points.append({
                    "title": field.strip(),
                    "description": f"{doc_type_name}의 핵심 거래 조건인 '{field.strip()}' 명시 여부",
                    "why_important": f"{role_label} 관점에서 권리·의무 범위를 확정하기 위해 반드시 확인해야 합니다.",
                })
    if not points:
        points = [
            {"title": "핵심 권리·의무 및 대가 조건", "description": f"{doc_type_name}의 계약 기간, 금액, 이행 범위", "why_important": role_desc or f"{role_label}의 권익과 직결되는 조건입니다."},
            {"title": "기한·통지 및 계약 해지 조건", "description": "의무 이행 기한, 사전 통지 방법, 해지·환불 기준", "why_important": "기한 도과로 인한 불이익이나 과도한 위약금을 방지합니다."},
            {"title": "면책·손해배상 및 독소조항 유무", "description": "상대방의 일방적 면책이나 강행규정 위반 가능 조항", "why_important": "법적 분쟁 시 무효·부당 조항을 사전에 수정하기 위함입니다."},
        ]
    return points


def _extract_sentence_for_match(text: str, pos: int) -> str:
    sentences = re.split(r"(?<=[.다요\n])\s+", text.strip())
    cursor = 0
    for sent in sentences:
        s_clean = sent.strip()
        if not s_clean:
            continue
        end = cursor + len(sent) + 1
        if cursor <= pos <= end + 8:
            return re.sub(r"\s+", " ", s_clean)[:200]
        cursor = end
    return re.sub(r"\s+", " ", text.strip())[:200]


def _llm_scan_unfair_clauses(
    unflagged_clauses: Sequence[Mapping[str, Any]],
    *,
    role_label: str,
    doc_type_name: str,
    adapter_cls=QwenAdapter,
    db_session: Session | None = None,
) -> list[dict[str, Any]]:
    """Layer 2 fallback: Semantic AI scan for unfair/unlawful trap clauses missed by deterministic regex rules."""
    candidates = [
        {
            "clause_index": int(c.get("clause_index") or 0),
            "clause_title": str(c.get("title") or ""),
            "text": _clean_ocr_snippet(str(c.get("text") or ""), max_len=480),
        }
        for c in unflagged_clauses
        if len(str(c.get("text") or "").strip()) >= 20
        and not _is_noise_or_metadata_block(str(c.get("text") or ""), str(c.get("kind") or "paragraph"))
    ][:28]
    if not candidates:
        return []

    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["findings"],
        "properties": {
            "findings": {
                "type": "array",
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["clause_index", "menu_label", "action_text", "reason", "recommended_text", "legal_queries"],
                    "properties": {
                        "clause_index": {"type": "integer"},
                        "menu_label": {"type": "string", "minLength": 2, "maxLength": 24},
                        "action_text": {"type": "string", "minLength": 6, "maxLength": 140},
                        "reason": {"type": "string", "minLength": 10, "maxLength": 360},
                        "recommended_text": {"type": "string", "minLength": 10, "maxLength": 420},
                        "legal_queries": {
                            "type": "array",
                            "maxItems": 3,
                            "items": {"type": "string", "minLength": 2, "maxLength": 60},
                        },
                    },
                },
            }
        },
    }
    try:
        resp = adapter_cls(
            max_calls=1,
            max_retries=0,
            timeout_seconds=35,
            response_schema=schema,
            max_output_tokens=1400,
        ).generate_json(
            purpose="contract_trap_scanner",
            system_prompt=(
                f"문서 유형: {doc_type_name} / 검토 입장: {role_label}\n"
                "아래 조항 목록을 검토하여 **한쪽 당사자에게 현저히 불리하거나 강행법규·주택/상가임대차보호법·근로기준법·이자제한법·약관규제법·민법 위반 소지가 있는 독소·함정·상호모순 조항만** 선별하세요.\n"
                "- 계약일·근무장소·휴게 1시간·1일 8시간/주 40시간·월급/지급일·연차 15일·4대 사회보험 가입 등 법정 기준 이상을 기재한 정상 조건 표나 균형 잡힌 일반 조항은 **절대 포함하지 마세요**.\n"
                "- 각 항목마다 해당 clause_index, 간결한 menu_label, 수정 요청 제목(action_text), 법적 문제점(reason), 균형 잡힌 대체 조항(recommended_text), 법령 검색어(legal_queries)를 작성하세요."
            ),
            user_prompt=json.dumps({"clauses": candidates}, ensure_ascii=False),
            session=db_session,
        )
        raw = resp.parsed_json if isinstance(getattr(resp, "parsed_json", None), Mapping) else extract_json_object(getattr(resp, "raw_output", "") or "{}")
        items = raw.get("findings") if isinstance(raw, Mapping) else None
        return [item for item in (items or ()) if isinstance(item, Mapping)]
    except Exception:
        return []


def extract_must_follow_items(
    document: str,
    clauses: Sequence[Mapping[str, Any]],
    role: str,
    *,
    doc_type_name: str = "약관·계약서",
    summary_box: Mapping[str, Any] | None = None,
    playbook: Mapping[str, Any] | None = None,
    playbook_findings: Sequence[Mapping[str, Any]] | None = None,
    det_contra: Mapping[str, Any] | None = None,
    adapter_cls=QwenAdapter,
    enable_llm: bool = True,
    db_session: Session | None = None,
) -> list[dict[str, Any]]:
    """Step 5: Merge DB Playbook regex + Full-Context AI findings (Playbook/contradiction/open) + missing supplements + deadlines."""
    if not clauses:
        return []

    role_label = re.sub(r"\s*\([^)]*\)", "", role_label_ko(role)).strip()
    actions: list[dict[str, Any]] = []
    menu_to_action_idx: dict[str, int] = {}
    clause_to_action_idx: dict[int, int] = {}
    flagged_clause_indices: set[int] = set()

    playbook_regex_specs: list[dict[str, Any]] = []
    for r in ((playbook or {}).get("rules") or ()):
        if r.get("fallback_regex"):
            playbook_regex_specs.append({
                "level": r.get("severity") or "warn",
                "desc": r.get("topic_title") or r.get("action_title"),
                "pattern": r["fallback_regex"],
                "_pb_rule": r,
            })
    effective_doc_id = (
        str((playbook or {}).get("effective_doc_type_id") or (summary_box or {}).get("doc_type_id") or "").strip()
        or None
    )
    compiled_toxic = _compile_patterns([*playbook_regex_specs, *UNIVERSAL_TOXIC_PATTERNS], doc_type_id=effective_doc_id)
    if det_contra is None:
        det_contra = detect_cross_clause_contradictions(clauses, doc_type_id=effective_doc_id, role=role)
    det_by_clause: Mapping[int, Mapping[str, Any]] = det_contra.get("by_clause") or {}

    # 1. Deterministic Playbook fallback_regex + UNIVERSAL_TOXIC_PATTERNS across ALL clauses
    for clause in clauses:
        ctext = str(clause["text"])
        cidx = int(clause.get("clause_index") or 0)
        for pat, regex in compiled_toxic:
            if cidx in clause_to_action_idx:
                break
            m = regex.search(ctext)
            if not m:
                continue
            flagged_clause_indices.add(cidx)
            pb_rule = pat.get("_pb_rule") if isinstance(pat.get("_pb_rule"), Mapping) else None
            if pb_rule is not None:
                menu = str(pb_rule["menu_label"])
                action_text = str(pb_rule["action_title"])
                reason = str(pb_rule["reason_ko"])
                rec_text = str(pb_rule["recommended_clause"])
                verified_refs = list(pb_rule.get("verified_refs") or ())
                spec_key = {"선이자·공제": "실제 지급액", "최고이자율 상한": "약정 이자율"}.get(menu, menu)
                spec_q = list((_ACTION_GUIDE_SPECS.get(spec_key) or {}).get("legal_queries") or ())
                legal_queries = (
                    [str(ref["statute_label"]) for ref in verified_refs]
                    or spec_q
                    or [str(pb_rule.get("topic_title") or ""), menu]
                )
                mapped_quote = _clean_ocr_snippet(m.group(), max_len=64)
                mapped_basis = reason
                pb_rule_id = int(pb_rule["id"]) if pb_rule.get("id") is not None else None
            else:
                desc = str(pat.get("desc") or pat.get("label") or "")
                mapped = _format_checkpoint_burden(str(clause["title"]), ctext, desc, m.group())
                menu = mapped["menu_label"]
                spec = _ACTION_GUIDE_SPECS.get(menu) or {}
                action_text = str(spec.get("action") or f"{mapped['title']} 조항 수정·삭제 요청")
                reason = str(spec.get("reason") or mapped["legal_basis"])
                rec_text = str(
                    spec.get("recommended_text")
                    or f"당사자는 '{menu}' 관련 불리한 특약을 삭제하고 관련 강행법령 기준에 따른다."
                )
                verified_refs = []
                legal_queries = list(spec.get("legal_queries") or (menu, mapped["title"]))
                mapped_quote = mapped["quote"]
                mapped_basis = mapped["legal_basis"]
                pb_rule_id = None

            full_orig = _clean_ocr_snippet(ctext, max_len=900) or mapped_quote
            if menu in menu_to_action_idx:
                existing = actions[menu_to_action_idx[menu]]
                match_list = existing.setdefault("match_texts", [])
                if full_orig and full_orig not in match_list:
                    match_list.append(full_orig)
                clause_to_action_idx.setdefault(cidx, menu_to_action_idx[menu])
                continue
            action_idx = len(actions)
            menu_to_action_idx[menu] = action_idx
            clause_to_action_idx[cidx] = action_idx
            det_hit = det_by_clause.get(cidx)
            contra_idx = int(det_hit["contradicts_clause_index"]) if det_hit else None
            contra_title = str(det_hit["contradicts_clause_title"]) if det_hit else None
            contra_quote = str(det_hit["contradicts_quote"]) if det_hit else None
            contra_type = str(det_hit["contradiction_type"]) if det_hit else None
            reason_full = reason
            if det_hit and "모순" not in reason_full and "충돌" not in reason_full:
                reason_full = f"{reason_full} ({det_hit['summary_ko']})".strip()
            actions.append({
                "category": "prohibition",
                "category_label": "거부·수정",
                "clause_title": menu,
                "deadline_or_condition": "모순·수정 필수" if contra_idx else "서명 전 수정 필수",
                "action_text": action_text,
                "reason": reason_full,
                "consequence": mapped_basis,
                "original_text": full_orig,
                "match_texts": [full_orig] if full_orig else [],
                "recommended_text": rec_text,
                "quote": mapped_quote,
                "legal_queries": legal_queries,
                "verified_legal_refs": verified_refs,
                "playbook_rule_id": pb_rule_id,
                "finding_origin": "playbook_match" if pb_rule_id else ("contradiction" if contra_idx else "fallback_regex"),
                "primary_clause_index": cidx,
                "contradicts_clause_index": contra_idx,
                "contradicts_clause_title": contra_title,
                "contradicts_quote": contra_quote,
                "contradiction_type": contra_type,
            })

    # 1b. Full-Context Unified Playbook Audit findings (Playbook semantic matches, contradictions, and open traps)
    clause_by_idx = {int(c.get("clause_index") or 0): c for c in clauses}
    if playbook_findings is not None:
        ai_findings_list = list(playbook_findings)
    elif enable_llm:
        unflagged = [c for c in clauses if int(c.get("clause_index") or 0) not in flagged_clause_indices]
        ai_findings_list = _llm_scan_unfair_clauses(
            unflagged,
            role_label=role_label,
            doc_type_name=doc_type_name,
            adapter_cls=adapter_cls,
            db_session=db_session,
        )
    else:
        ai_findings_list = []

    for ai_item in ai_findings_list:
        target_idx = int(ai_item.get("clause_index") or 0)
        src_clause = clause_by_idx.get(target_idx)
        if not src_clause:
            continue
        flagged_clause_indices.add(target_idx)
        ctext = str(src_clause["text"])
        menu = str(ai_item.get("menu_label") or src_clause.get("title") or "불공정 조항").strip()[:24]
        full_orig = _clean_ocr_snippet(ctext, max_len=900)
        rec_text = str(ai_item.get("recommended_text") or "").strip()
        action_text = str(ai_item.get("action_text") or "").strip()
        reason = str(ai_item.get("reason") or "").strip()
        origin = str(ai_item.get("finding_origin") or "open_semantic")
        det_hit = det_by_clause.get(target_idx)
        contra_idx = ai_item.get("contradicts_clause_index") or (det_hit.get("contradicts_clause_index") if det_hit else None)
        contra_type = ai_item.get("contradiction_type") or (det_hit.get("contradiction_type") if det_hit else ("direct_conflict" if contra_idx else None))
        contra_clause = clause_by_idx.get(int(contra_idx)) if contra_idx else None
        contra_title = str(contra_clause.get("title") or ai_item.get("contradicts_clause_title") or f"조항 {contra_idx}") if contra_idx else None
        contra_quote = (
            _clean_ocr_snippet(str(contra_clause.get("text") or ""), max_len=200)
            if contra_clause
            else ai_item.get("contradicts_quote")
        )
        if contra_clause and "모순" not in reason and "충돌" not in reason:
            reason = f"{reason} (계약서 내 '{contra_title}' 조항과 내용상 모순)".strip()
        if not (full_orig and rec_text and action_text):
            continue
        if origin == "open_semantic" and ai_item.get("playbook_rule_id") is None:
            if not is_plausible_open_semantic_finding(full_orig, menu, action_text, reason, rec_text):
                continue

        # Enrich existing regex-matched card if same clause/menu rather than duplicating
        existing_idx = clause_to_action_idx.get(target_idx)
        if existing_idx is None:
            existing_idx = menu_to_action_idx.get(menu)
        if existing_idx is not None:
            existing = actions[existing_idx]
            match_list = existing.setdefault("match_texts", [])
            if full_orig not in match_list:
                match_list.append(full_orig)
            if contra_idx and not existing.get("contradicts_clause_index"):
                existing["contradicts_clause_index"] = int(contra_idx)
                existing["contradicts_clause_title"] = contra_title
                existing["contradicts_quote"] = contra_quote
                existing["contradiction_type"] = contra_type
            if contra_clause and "모순" not in str(existing.get("reason") or ""):
                existing["reason"] = f"{existing['reason']} (계약서 내 '{contra_title}' 조항과 모순)"
                existing["deadline_or_condition"] = "모순·수정 필수"
            if not existing.get("verified_legal_refs") and ai_item.get("verified_legal_refs"):
                existing["verified_legal_refs"] = list(ai_item["verified_legal_refs"])
            if not existing.get("playbook_rule_id") and ai_item.get("playbook_rule_id") is not None:
                existing["playbook_rule_id"] = ai_item["playbook_rule_id"]
            continue

        action_idx = len(actions)
        menu_to_action_idx[menu] = action_idx
        clause_to_action_idx[target_idx] = action_idx
        actions.append({
            "category": "prohibition",
            "category_label": "거부·수정",
            "clause_title": menu,
            "deadline_or_condition": "모순·수정 필수" if (origin == "contradiction" or contra_idx) else "서명 전 수정 필수",
            "action_text": action_text,
            "reason": reason or "일방에게 부당하게 불리한 독소·불공정 특약입니다.",
            "consequence": reason or "공정성 및 강행법규 위반 위험",
            "original_text": full_orig,
            "match_texts": [full_orig],
            "recommended_text": rec_text,
            "quote": _clean_ocr_snippet(ctext, max_len=64),
            "legal_queries": [str(q).strip() for q in (ai_item.get("legal_queries") or ()) if str(q).strip()] or [menu],
            "verified_legal_refs": list(ai_item.get("verified_legal_refs") or ()),
            "playbook_rule_id": ai_item.get("playbook_rule_id"),
            "finding_origin": origin,
            "primary_clause_index": target_idx,
            "contradicts_clause_index": int(contra_idx) if contra_idx else None,
            "contradicts_clause_title": contra_title,
            "contradicts_quote": contra_quote,
            "contradiction_type": contra_type,
        })

    # 1c. Deterministic contradictions (e.g., numeric rate conflicts / priority override) not yet emitted
    for det_pair in (det_contra.get("pairs") or ()):
        p_idx = int(det_pair.get("primary_clause_index") or 0)
        if not p_idx or p_idx in clause_to_action_idx or p_idx not in clause_by_idx:
            continue
        menu = str(det_pair.get("menu_label") or "조항 간 모순")[:24]
        if menu in menu_to_action_idx:
            continue
        p_clause = clause_by_idx[p_idx]
        flagged_clause_indices.add(p_idx)
        action_idx = len(actions)
        menu_to_action_idx[menu] = action_idx
        clause_to_action_idx[p_idx] = action_idx
        actions.append({
            "category": "prohibition",
            "category_label": "거부·수정",
            "clause_title": menu,
            "deadline_or_condition": "모순·수정 필수",
            "action_text": f"상충되는 '{menu}' 조항 간 기준 일치 및 불리한 제한 문구 정비 요청",
            "reason": str(det_pair.get("summary_ko") or "계약서 앞뒤 조항 간 내용이 서로 모순됩니다."),
            "consequence": "계약 해석 다툼 및 보호장치 무력화 위험",
            "original_text": _clean_ocr_snippet(str(p_clause.get("text") or ""), max_len=900),
            "match_texts": [_clean_ocr_snippet(str(p_clause.get("text") or ""), max_len=900)],
            "recommended_text": f"상충되는 두 조항('{det_pair.get('secondary_clause_title')}' 및 '{p_clause.get('title')}')을 단일 명확한 법정·합의 기준으로 통일하고 일방 제한 문구를 삭제한다.",
            "quote": _clean_ocr_snippet(str(p_clause.get("text") or ""), max_len=64),
            "legal_queries": [menu, "약관의 규제에 관한 법률"],
            "verified_legal_refs": [],
            "playbook_rule_id": None,
            "finding_origin": "contradiction",
            "primary_clause_index": p_idx,
            "contradicts_clause_index": int(det_pair["secondary_clause_index"]),
            "contradicts_clause_title": det_pair.get("secondary_clause_title"),
            "contradicts_quote": det_pair.get("secondary_quote"),
            "contradiction_type": det_pair.get("contradiction_type"),
        })

    # 2. Up to 2 missing-field supplementation guides derived from Step 4 summary_box missing rows
    missing_rows = [
        row for row in ((summary_box or {}).get("rows") or ())
        if isinstance(row, Mapping) and row.get("status") == "missing"
    ]
    missing_total = len(missing_rows)
    for row in missing_rows[:2]:
        key = str(row.get("key") or "")
        label = str(row.get("label") or "필수 조건")
        mspec = _MISSING_SUPPLEMENT_SPECS.get(key) or {}
        example = str(row.get("example") or "").replace("예:", "").strip()
        josa = "은" if (label and "가" <= label[-1] <= "힣" and (ord(label[-1]) - 0xAC00) % 28 != 0) else "는"
        if example and (example.startswith(label) or example.endswith(("다.", "다", "."))):
            fallback_rec = example if example.endswith(("다.", "다", ".")) else f"{example} 기준으로 명확히 기재한다."
        elif example:
            fallback_rec = f"{label}{josa} {example} 기준으로 명확히 기재한다."
        else:
            fallback_rec = f"{label}의 구체적 기준과 기한을 본 계약서에 명시한다."
        rec_text = str(mspec.get("recommended_text") or fallback_rec)
        actions.append({
            "category": "missing_fill",
            "category_label": "누락 보완",
            "clause_title": label,
            "deadline_or_condition": f"누락 {missing_total}건 중 우선 보완" if missing_total > 2 else "서명 전 추가 권장",
            "action_text": str(mspec.get("action") or f"{label} 항목 계약서 내 구체적 기준 명시 요청"),
            "reason": "핵심 조건이 비어 있으면 추후 구두 합의 주장이나 상대방에 유리한 해석으로 분쟁이 생길 수 있습니다.",
            "consequence": "계약서 내 해당 조건 미기재",
            "original_text": "문서 내 해당 조건 미기재",
            "recommended_text": rec_text,
            "quote": "미기재",
            "legal_queries": list(mspec.get("legal_queries") or (f"{label} 계약 조건 명시",)),
        })

    # 3. Up to 2 concrete payment or notice deadlines from non-toxic lines
    deadline_count = 0
    seen_deadlines: set[str] = set()
    m_due = re.search(r"(?:원금\s*)?(?:변제기|만기일?)\s*[:·]?\s*(\d{4}년\s*\d{1,2}월\s*\d{1,2}일|\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2})", document)
    if m_due:
        d_val = _clean_ocr_snippet(m_due.group(1), max_len=24)
        seen_deadlines.add(d_val)
        actions.append({
            "category": "deadline",
            "category_label": "이행·기한",
            "clause_title": "변제기",
            "deadline_or_condition": d_val,
            "action_text": f"원금 변제기({d_val}) 준수 및 상환 계좌·영수증 확인",
            "reason": "약정 변제기 경과 시 연체이자 발생 및 채무불이행 책임이 시작됩니다.",
            "consequence": "기한 경과 시 연체이자 주의",
            "original_text": _clean_ocr_snippet(m_due.group(0), max_len=100),
            "recommended_text": f"원금 변제기({d_val})까지 지정 계좌로 상환하고, 채권자는 완제 즉시 영수증(또는 채무완제확인서)을 교부한다.",
            "quote": d_val,
            "legal_queries": ["변제기 이행 지체 지체상금", "영수증 교부 청구"],
        })
        deadline_count += 1

    m_pay = re.search(r"(매월\s*(?:말일|\d{1,2}\s*일))", document)
    if m_pay and deadline_count < 2:
        p_val = _clean_ocr_snippet(m_pay.group(1), max_len=20)
        if p_val not in seen_deadlines:
            seen_deadlines.add(p_val)
            is_emp = any(k in document[:800] for k in ("근로계약서", "임금", "기본급"))
            pay_label = "임금 지급일" if is_emp else "정기 납입일"
            pay_action = (
                f"매월 급여 지급일({p_val}) 입금 및 급여명세서 교부 확인"
                if is_emp
                else f"매월 정기 납입일({p_val}) 이자·대금 이체 일정 준수"
            )
            pay_when = p_val if p_val.startswith("매월") else f"매월 {p_val}"
            pay_rec = (
                f"사용자는 {pay_when} 근로자 본인 명의 계좌로 임금을 전액 지급하고 임금명세서를 교부한다."
                if is_emp
                else f"{pay_when} 지정 계좌로 납입하며, 이체 확인 내역을 영수 증빙으로 갈음한다."
            )
            actions.append({
                "category": "deadline",
                "category_label": "이행·기한",
                "clause_title": pay_label,
                "deadline_or_condition": p_val,
                "action_text": pay_action,
                "reason": "정기 지급일과 입금 계좌·명세서 교부 여부를 확인해야 체불·연체 다툼을 막을 수 있습니다.",
                "consequence": "기한 도과 방지",
                "original_text": p_val,
                "recommended_text": pay_rec,
                "quote": p_val,
                "legal_queries": ["임금 정기 지급일 임금명세서 교부"] if is_emp else ["정기 변제 이자 지급일"],
            })
            deadline_count += 1

    if deadline_count < 2:
        for clause in clauses:
            cidx = int(clause.get("clause_index") or 0)
            if cidx in flagged_clause_indices:
                continue
            ctext = str(clause["text"])
            if any(rx.search(ctext) for _, rx in compiled_toxic):
                continue
            m_within = re.search(r"(\d+\s*(?:영업일|일|주|개월)\s*(?:이내|전))[^\n]{0,20}(?:통지|청구|철회|신고|반환|지급)", ctext)
            if m_within:
                dl = _clean_ocr_snippet(m_within.group(0), max_len=36)
                if dl not in seen_deadlines:
                    seen_deadlines.add(dl)
                    actions.append({
                        "category": "deadline",
                        "category_label": "이행·기한",
                        "clause_title": str(clause["title"]),
                        "deadline_or_condition": _clean_ocr_snippet(m_within.group(1), max_len=20),
                        "action_text": f"{dl} 기한 엄수",
                        "reason": "계약상 통지·행사 기한을 넘기면 권리 행사가 제한될 수 있습니다.",
                        "consequence": "기한 내 미이행 시 권리 제한 주의",
                        "original_text": _clean_ocr_snippet(ctext, max_len=120),
                        "recommended_text": f"{dl} 기한 내 서면 또는 전자문서로 통지하여 입증 자료를 남긴다.",
                        "quote": dl,
                        "legal_queries": [str(clause["title"]), dl],
                    })
                    deadline_count += 1
                    if deadline_count >= 2:
                        break

    if actions:
        return actions

    first_line = clauses[0]["text"].splitlines()[0].strip()[:80]
    return [
        {
            "category": "obligation",
            "category_label": "이행·의무",
            "clause_title": doc_type_name,
            "deadline_or_condition": "서명 전 확인",
            "action_text": f"{role_label} 기준 계약 기간·금액·해지 통지 기한 최종 확인 후 서명",
            "reason": "주요 거래 조건과 당사자 서명·날인 일치 여부를 마지막으로 점검하세요.",
            "consequence": "세부 조건 누락 방지",
            "original_text": _clean_ocr_snippet(first_line, max_len=100),
            "recommended_text": "양 당사자는 계약 내용 전부를 확인하고 기명날인 또는 서명 후 각각 1부씩 보관한다.",
            "quote": first_line,
            "legal_queries": list(DOC_DOMAIN_QUERY_HINTS.get("", [])),
        }
    ]


def build_guide_legal_bases(
    db: Session,
    must_follow_items: Sequence[Mapping[str, Any]],
    *,
    doc_type_id: str | None,
    retriever: LegalRetriever | None = None,
) -> list[dict[str, Any]]:
    """Step 6: Attach clean statutory legal bases directly to Step 5 action guides."""
    if not must_follow_items:
        return []

    retriever = retriever or LegalRetriever(db)
    domain_hints = _resolve_family_entry(doc_type_id, DOC_DOMAIN_QUERY_HINTS) or []
    query_cache: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    bases: list[dict[str, Any]] = []

    for idx, item in enumerate(must_follow_items):
        cat = str(item.get("category") or "obligation")
        if cat not in ("prohibition", "missing_fill", "deadline", "obligation"):
            continue
        raw_queries = [str(q).strip() for q in (item.get("legal_queries") or ()) if str(q).strip()]
        menu = str(item.get("clause_title") or "")
        pre_verified = [dict(r) for r in (item.get("verified_legal_refs") or ()) if isinstance(r, Mapping)]
        if pre_verified:
            refs = pre_verified[:3]
        else:
            law_hints = _resolve_family_entry(doc_type_id, DOC_LAW_TITLE_HINTS) or _DEFAULT_LAW_TITLE_HINTS
            explicit_from_text = extract_explicit_article_refs(
                [str(item.get("action_text") or ""), str(item.get("reason") or ""), *raw_queries],
                law_title_hints=law_hints,
            )
            explicit_queries = [
                f"{t or ''} 제{a}조" + (f"의{s}" if s else "")
                for t, a, s in explicit_from_text
            ]
            queries = list(dict.fromkeys([*explicit_queries, *raw_queries, menu, *domain_hints]))[:6]
            q_key = tuple(queries)
            if q_key not in query_cache:
                query_cache[q_key] = _collect_verified_legal_refs(
                    retriever,
                    queries,
                    doc_type_id=doc_type_id,
                    menu_label=menu,
                    topic_queries=[*explicit_queries, *(raw_queries or [menu])],
                    verify_topic_on_explicit=(item.get("playbook_rule_id") is None and item.get("finding_origin") == "open_semantic"),
                    max_refs=3,
                )
            refs = query_cache[q_key]
        if not refs:
            continue
        reason_str = str(item.get("reason") or item.get("consequence") or "").strip()
        orig_str = str(item.get("original_text") or item.get("quote") or "").strip()
        legal_summary = (
            f"문제 조항: \"{orig_str[:95]}\" → {reason_str}"
            if (cat == "prohibition" and orig_str and orig_str != "문서 내 해당 조건 미기재")
            else reason_str
        )
        bases.append({
            "guide_index": idx,
            "category": cat,
            "category_label": str(item.get("category_label") or "법적 근거"),
            "menu_label": menu,
            "action_text": str(item.get("action_text") or ""),
            "legal_summary": legal_summary,
            "evidence_refs": refs,
        })
    return bases


def build_legality_assessment(
    clause_reviews: Sequence[Mapping[str, Any]],
    *,
    role_label: str = "",
    contradiction_pairs: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Step 6: Produce overall legality / toxic-clause assessment with prohibition-first scorecard."""
    total = len(clause_reviews)
    risk_high_items = [r for r in clause_reviews if r.get("verdict") == "risk_high"]
    caution_items = [r for r in clause_reviews if r.get("verdict") == "caution"]
    clear_items = [r for r in clause_reviews if r.get("verdict") == "clear"]

    high_cnt = len(risk_high_items)
    caution_cnt = len(caution_items)
    clear_cnt = len(clear_items)
    role_prefix = (
        "계약 전체 기준으로 "
        if "전체 통합" in role_label
        else (f"{role_label} 입장에서 " if role_label else "")
    )

    contra_cnt = len(contradiction_pairs) or sum(
        1 for r in clause_reviews if r.get("contradicts_clause_index")
    )
    if high_cnt > 0:
        level = "toxic_found"
        headline = (
            f"독소·위법소지 조항 {high_cnt}건 · 조항 간 모순 {contra_cnt}건 발견"
            if contra_cnt > 0
            else f"독소·위법소지 조항 {high_cnt}건 발견"
        )
        summary = f"부당 조항 {high_cnt}건 · 주의 {caution_cnt}건 · 적정 {clear_cnt}건"
    elif contra_cnt > 0:
        level = "toxic_found"
        headline = f"조항 간 상호 모순 {contra_cnt}건 발견"
        summary = f"상호 모순 {contra_cnt}건 · 주의 {caution_cnt}건 · 적정 {clear_cnt}건"
    elif caution_cnt > 0:
        level = "caution_needed"
        headline = f"독소·위법소지 조항 0건 발견 (주의 {caution_cnt}건)"
        summary = f"{role_prefix}확인 필요 {caution_cnt}건 · 적정 {clear_cnt}건"
    else:
        level = "no_clear_violation"
        headline = "독소·위법소지 조항 0건 발견"
        summary = f"검토 조항 {total}건 적정 기준 (참고용)"

    # Build concise scorecard rows ordered: prohibition/special risk_high FIRST -> other risk_high -> caution -> clear
    verdict_badge_ko = {"risk_high": "부당", "caution": "주의", "clear": "적정"}
    sorted_for_card = sorted(
        clause_reviews,
        key=lambda r: (
            0 if r.get("verdict") == "risk_high" else (1 if r.get("verdict") == "caution" else 2),
            0 if ("특약" in str(r.get("clause_title") or "") or "금지" in str(r.get("summary_ko") or "")) else 1,
            int(r.get("clause_index") or 0),
        ),
    )
    clause_items = [
        {
            "clause_index": int(r.get("clause_index") or 0),
            "clause_title": str(r.get("clause_title") or ""),
            "short_summary": (
                re.sub(r"\s*\([^)]*\)", "", str(r.get("summary_ko") or "")).split(";")[0].strip()[:90]
            ),
            "verdict": str(r.get("verdict") or "clear"),
            "verdict_label": verdict_badge_ko.get(str(r.get("verdict") or "clear"), "적정"),
        }
        for r in sorted_for_card
    ]

    return {
        "level": level,
        "headline": headline,
        "summary": summary,
        "counts": {
            "total": total,
            "risk_high": high_cnt,
            "caution": caution_cnt,
            "clear": clear_cnt,
            "contradictions": contra_cnt,
        },
        "toxic_clause_titles": [str(r.get("clause_title") or "") for r in risk_high_items[:5]],
        "clause_items": clause_items,
    }


def persist_clause_reviews(
    db: Session,
    *,
    analysis_id: int | None,
    session_id: UUID | None,
    document_hash: str,
    evaluated_role: str,
    reviews: Sequence[Mapping[str, Any]],
) -> None:
    """Persist clause-by-clause review results idempotently for (session_id/analysis_id, evaluated_role)."""
    if not db.scalar(text("SELECT to_regclass('contract_clause_reviews') IS NOT NULL")):
        return
    if analysis_id is not None:
        db.execute(
            text("DELETE FROM contract_clause_reviews WHERE analysis_id = :aid AND evaluated_role = :role"),
            {"aid": analysis_id, "role": evaluated_role},
        )
    elif session_id is not None:
        db.execute(
            text("""
                DELETE FROM contract_clause_reviews
                WHERE session_id = :sid AND document_hash = :dhash AND evaluated_role = :role
            """),
            {"sid": session_id, "dhash": document_hash, "role": evaluated_role},
        )
    has_audit_cols = bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_name='contract_clause_reviews' AND column_name='playbook_rule_id')"
            )
        )
    )
    for item in reviews:
        if has_audit_cols:
            db.execute(
                text("""
                    INSERT INTO contract_clause_reviews
                        (analysis_id, session_id, document_hash, evaluated_role, clause_index,
                         clause_title, clause_text, char_start, char_end, verdict, summary_ko,
                         revision_hint, evidence_refs, playbook_rule_id, finding_origin,
                         tolerance_violation, contradicts_clause_index)
                    VALUES
                        (:aid, :sid, :dhash, :role, :cidx, :ctitle, :ctext, :cstart, :cend,
                         :verdict, :summary_ko, :revision_hint, CAST(:ev AS jsonb),
                         :pb_rule_id, :origin, CAST(:tol AS jsonb), :contra_idx)
                """),
                {
                    "aid": analysis_id,
                    "sid": session_id,
                    "dhash": document_hash,
                    "role": evaluated_role,
                    "cidx": int(item["clause_index"]),
                    "ctitle": sanitize_pg_text(str(item["clause_title"])),
                    "ctext": sanitize_pg_text(str(item["clause_text"])),
                    "cstart": int(item.get("char_start") or 0),
                    "cend": int(item.get("char_end") or 0),
                    "verdict": sanitize_pg_text(str(item["verdict"])),
                    "summary_ko": sanitize_pg_text(str(item["summary_ko"])),
                    "revision_hint": (
                        sanitize_pg_text(str(item["revision_hint"]))
                        if item.get("revision_hint") is not None
                        else None
                    ),
                    "ev": json.dumps(sanitize_pg_json(item.get("evidence_refs") or []), ensure_ascii=False),
                    "pb_rule_id": item.get("playbook_rule_id"),
                    "origin": item.get("finding_origin"),
                    "tol": json.dumps(sanitize_pg_json(item["tolerance_violation"]), ensure_ascii=False)
                    if item.get("tolerance_violation") is not None
                    else None,
                    "contra_idx": item.get("contradicts_clause_index"),
                },
            )
        else:
            db.execute(
                text("""
                    INSERT INTO contract_clause_reviews
                        (analysis_id, session_id, document_hash, evaluated_role, clause_index,
                         clause_title, clause_text, char_start, char_end, verdict, summary_ko,
                         revision_hint, evidence_refs)
                    VALUES
                        (:aid, :sid, :dhash, :role, :cidx, :ctitle, :ctext, :cstart, :cend,
                         :verdict, :summary_ko, :revision_hint, CAST(:ev AS jsonb))
                """),
                {
                    "aid": analysis_id,
                    "sid": session_id,
                    "dhash": document_hash,
                    "role": evaluated_role,
                    "cidx": int(item["clause_index"]),
                    "ctitle": sanitize_pg_text(str(item["clause_title"])),
                    "ctext": sanitize_pg_text(str(item["clause_text"])),
                    "cstart": int(item.get("char_start") or 0),
                    "cend": int(item.get("char_end") or 0),
                    "verdict": sanitize_pg_text(str(item["verdict"])),
                    "summary_ko": sanitize_pg_text(str(item["summary_ko"])),
                    "revision_hint": (
                        sanitize_pg_text(str(item["revision_hint"]))
                        if item.get("revision_hint") is not None
                        else None
                    ),
                    "ev": json.dumps(sanitize_pg_json(item.get("evidence_refs") or []), ensure_ascii=False),
                },
            )
