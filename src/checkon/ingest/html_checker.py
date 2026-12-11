"""판례 HTML 파일 정밀 분석 및 빈 래퍼 판별기."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class HtmlCheckResult:
    is_empty_wrapper: bool
    status: str  # invalid | partial | ok
    reason: str
    has_script_json: bool
    visible_chars: int
    prec_seq: str | None


def check_html_content(content_bytes: bytes, file_name: str = "") -> HtmlCheckResult:
    if not content_bytes or not content_bytes.strip():
        return HtmlCheckResult(
            is_empty_wrapper=True,
            status="invalid",
            reason="empty_file",
            has_script_json=False,
            visible_chars=0,
            prec_seq=None,
        )

    try:
        text = content_bytes.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = content_bytes.decode("cp949")
        except UnicodeDecodeError:
            text = content_bytes.decode("euc-kr", errors="replace")

    # 1. script 태그 내 JSON 여부 확인
    has_script_json = False
    scripts = re.findall(r"(?is)<script[^>]*>(.*?)</script>", text)
    for sc in scripts:
        if "{" in sc and "}" in sc and ":" in sc:
            # JSON 유사 문자열 탐색
            if any(k in sc for k in ("판례내용", "판결요지", "사건명", "body", "content")):
                has_script_json = True
                break

    # 2. iframe 및 법제처 URL 확인
    prec_seq_match = re.search(r"precSeq=(\d+)", text)
    prec_seq = prec_seq_match.group(1) if prec_seq_match else None
    has_iframe = "<iframe" in text.lower()

    # 3. 가시 텍스트 추출 (태그 제거)
    no_scripts = re.sub(r"(?is)<script[^>]*>.*?</script>", "", text)
    no_styles = re.sub(r"(?is)<style[^>]*>.*?</style>", "", no_scripts)
    visible_text = re.sub(r"<[^>]+>", " ", no_styles)
    visible_text = html.unescape(visible_text)
    visible_text = re.sub(r"\s+", " ", visible_text).strip()
    visible_chars = len(visible_text)

    # 4. 판별
    # 크기가 1921바이트 안팎이고 가시 텍스트가 거의 없으며 iframe만 있는 경우 -> 빈 래퍼
    if has_iframe and visible_chars < 50 and not has_script_json:
        return HtmlCheckResult(
            is_empty_wrapper=True,
            status="invalid",
            reason="empty_iframe_wrapper",
            has_script_json=False,
            visible_chars=visible_chars,
            prec_seq=prec_seq,
        )
    elif visible_chars >= 50:
        return HtmlCheckResult(
            is_empty_wrapper=False,
            status="ok",
            reason="visible_text_present",
            has_script_json=has_script_json,
            visible_chars=visible_chars,
            prec_seq=prec_seq,
        )
    else:
        return HtmlCheckResult(
            is_empty_wrapper=True,
            status="partial",
            reason="wrapper_or_insufficient_content",
            has_script_json=has_script_json,
            visible_chars=visible_chars,
            prec_seq=prec_seq,
        )

