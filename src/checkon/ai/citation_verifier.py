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
import unicodedata
from dataclasses import dataclass

MIN_QUOTE_LEN = 4
_WS_RE = re.compile(r"\s+")
_REFERENCE = re.compile(r"\[R(\d+)\]")
_ARTICLE = re.compile(r"제\s*\d+\s*조(?:\s*의\s*\d+)?(?:\s*제\s*\d+\s*항)?(?:\s*제\s*\d+\s*호)?")
_CASE = re.compile(r"(?<!\d)\d{4}\s*(?![년월일]\s*\d)[가-힣]{1,3}\s*\d{1,8}(?!\d)")
_DATE = re.compile(r"(?<!\d)(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})(?:\s*일|\.)?(?!\d)")
_LAW = re.compile(r"[「『]([^」』]+)[」』]|([가-힣]+(?:시행령|시행규칙|법률|특별법|보호법)|민법|형법|상법)")
_QUANTITY = re.compile(
    r"(?<![\d.,])([+−-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*"
    r"(퍼센트포인트|퍼센트|%p|%|개월|시간|조\s*원|억\s*원|만\s*원|천\s*원|억|만|년|월|주|일|분|원|회|건|배)"
)
_LINK_OR_QUOTE = re.compile(r"https?://|www\.|[“”\"‘’]")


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


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value)


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", _normalize(value))


def _identifiers(value: str) -> set[str]:
    law_names = {_compact(match[1] or match[2]) for match in _LAW.finditer(value)}
    return (
        law_names
        | {_compact(match[0]) for match in _ARTICLE.finditer(value)}
        | {_compact(match[0]) for match in _CASE.finditer(value)}
        | {"-".join(str(int(part)) for part in match.groups()) for match in _DATE.finditer(value)}
    )


def _quantities(value: str) -> set[tuple[str, str]]:
    value = _ARTICLE.sub("", _DATE.sub("", value))
    aliases = {"퍼센트": "%", "퍼센트포인트": "%p"}
    return {
        (match[1].replace(",", "").replace("−", "-"), aliases.get(match[2], _compact(match[2])))
        for match in _QUANTITY.finditer(value)
    }


def gate_sentence(sentence: str, citations: list[dict]) -> dict | None:
    """Accept a sentence only when all references and identifiers are grounded."""
    sentence = _normalize(sentence).strip()
    if len(sentence) > 650:
        return None
    reference_ids = list(dict.fromkeys(int(match[1]) for match in _REFERENCE.finditer(sentence)))
    if not reference_ids or any(index < 1 or index > len(citations) for index in reference_ids):
        return None
    claim = _REFERENCE.sub("", sentence).strip()
    if not claim or len(claim) > 500 or "[" in claim or "]" in claim or _LINK_OR_QUOTE.search(claim):
        return None
    # Each payload item must be one claim. Reject multi-sentence blocks with only one marker.
    if re.search(r"[.!?。！？](?:\s+|$)\s*\S", claim):
        return None
    evidence = [citations[index - 1] for index in reference_ids]
    if "법령상" in claim and not any(item["source_type"] == "law" for item in evidence):
        return None
    # An explanation may cite Easylaw without an article number. Any article number
    # actually asserted still has to exist in the referenced text/path.
    sources = [_normalize(" ".join(item[key] for key in ("title", "path", "quote"))) for item in evidence]
    identifiers = set().union(*(_identifiers(source) for source in sources))
    claim_identifiers = _identifiers(claim)
    if any(identifier not in identifiers for identifier in claim_identifiers):
        return None
    quantities = set().union(*(_quantities(source) for source in sources))
    if not _quantities(claim) <= quantities:
        return None
    return {"text": claim, "references": reference_ids, "status": "verified"}
