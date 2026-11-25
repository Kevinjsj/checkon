"""코드 기반 인용 검증기 및 게시 가능성 판정기 (v2.0 10.4절 & 11장).

원칙:
- LLM이 제시한 인용문(quote)과 DB 원문(LegalSegment.text)을 코드가 직접 대조한다.
- 원문과 정확히 일치하는 경우에만 verified로 판정한다.
- 공백 변형·생략부호(...) 포함·부분 일치만 되는 경우는 ambiguous로 판정한다.
- 불일치·빈 문자열·최소 길이 미만은 rejected로 판정한다.
- 검증된 인용이 없거나 ambiguous/rejected 인용이 포함된 finding은 게시 불가(publish_eligible=False)로 판정한다.
- D(결과 검토)의 approve만으로 게시하지 않는다. 코드 검증 통과가 게시의 필수 조건이다.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

MIN_QUOTE_LEN = 4
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class VerifiedCitation:
    segment_id: int
    quote: str
    quote_hash: str
    quote_start: int | None
    quote_end: int | None
    verification_status: str  # "verified" | "ambiguous" | "rejected"
    reason: str


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _collapse_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def verify_quote(segment_id: int, quote: str | None, segment_text: str) -> VerifiedCitation:
    """인용문(quote)과 원문(segment_text)을 코드로 직접 대조한다."""
    raw_quote = (quote or "").strip()
    if len(raw_quote) < MIN_QUOTE_LEN:
        return VerifiedCitation(
            segment_id=segment_id,
            quote=raw_quote,
            quote_hash=_sha256(raw_quote),
            quote_start=None,
            quote_end=None,
            verification_status="rejected",
            reason="quote_too_short_or_empty",
        )

    if not segment_text:
        return VerifiedCitation(
            segment_id=segment_id,
            quote=raw_quote,
            quote_hash=_sha256(raw_quote),
            quote_start=None,
            quote_end=None,
            verification_status="rejected",
            reason="empty_segment_text",
        )

    # 1. 정확 부분 문자열 일치 -> verified
    idx = segment_text.find(raw_quote)
    if idx != -1:
        return VerifiedCitation(
            segment_id=segment_id,
            quote=raw_quote,
            quote_hash=_sha256(raw_quote),
            quote_start=idx,
            quote_end=idx + len(raw_quote),
            verification_status="verified",
            reason="exact_match",
        )

    # 2. 공백 정규화 일치 또는 생략부호 분할 일치 -> ambiguous (게시 불가)
    norm_quote = _collapse_ws(raw_quote)
    norm_seg = _collapse_ws(segment_text)
    if len(norm_quote) >= MIN_QUOTE_LEN and norm_quote in norm_seg:
        return VerifiedCitation(
            segment_id=segment_id,
            quote=raw_quote,
            quote_hash=_sha256(raw_quote),
            quote_start=None,
            quote_end=None,
            verification_status="ambiguous",
            reason="whitespace_modified_match",
        )

    if "..." in raw_quote or "…" in raw_quote:
        parts = [p.strip() for p in re.split(r"\.\.\.|…", raw_quote) if len(p.strip()) >= MIN_QUOTE_LEN]
        if len(parts) >= 2 and all(p in segment_text for p in parts):
            return VerifiedCitation(
                segment_id=segment_id,
                quote=raw_quote,
                quote_hash=_sha256(raw_quote),
                quote_start=None,
                quote_end=None,
                verification_status="ambiguous",
                reason="ellipsis_partial_match",
            )

    # 3. 불일치 -> rejected
    return VerifiedCitation(
        segment_id=segment_id,
        quote=raw_quote,
        quote_hash=_sha256(raw_quote),
        quote_start=None,
        quote_end=None,
        verification_status="rejected",
        reason="quote_not_found_in_segment",
    )


def evaluate_finding_publishability(
    citations: list[VerifiedCitation] | list[object],
    d_review_approved: bool,
) -> tuple[bool, str]:
    """검토 결과(finding)의 게시 가능 여부를 코드 기준으로 판정한다.

    규칙 (v2.0 10.5절, 11장):
    - 검증된 인용이 1건 이상 있어야 한다.
    - ambiguous 인용이 1건이라도 있으면 게시하지 않는다.
    - rejected 인용이 남아 있으면 게시하지 않는다.
    - D(결과 검토)의 approve만으로 게시하지 않는다.
    """
    if not citations:
        return False, "no_citations"

    statuses = [getattr(c, "verification_status", "rejected") for c in citations]
    if any(st == "ambiguous" for st in statuses):
        return False, "ambiguous_citation_present"
    if any(st == "rejected" for st in statuses):
        return False, "rejected_citation_present"

    verified_count = sum(1 for st in statuses if st == "verified")
    if verified_count == 0:
        return False, "no_verified_citations"

    if not d_review_approved:
        return False, "d_review_not_approved"

    return True, "verified_and_approved"
