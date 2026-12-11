"""계약서 수치·산술 교차검증 모듈 (Python 결정론 엔진).

범용 LLM이 취약한 실질 연이자율, 분할 대금 합산, 계약 기간 일수 대조를
정확한 산술 규칙으로 검증해 CHECKPOINT·요약·행동 가이드에 공급한다.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any


_KRW_NUM_RE = re.compile(r"[₩\\W]?\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{5,})\s*원?")
_MANWON_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*만\s*원")
_EOKWON_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*억\s*(?:([0-9,]+)\s*만)?\s*원?")
_DATE_KO_RE = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")


def _parse_amount_won(snippet: str) -> int | None:
    """Parse Korean numeric or '억/만원' expressions into KRW integer."""
    if not snippet:
        return None
    m_num = re.search(r"(?:(?:₩|\\|W)\s*([0-9]{1,3}(?:,[0-9]{3})+)|([0-9]{1,3}(?:,[0-9]{3})+)\s*원)", snippet)
    if m_num:
        raw = m_num.group(1) or m_num.group(2)
        try:
            val = int(raw.replace(",", ""))
            if val >= 1000:
                return val
        except ValueError:
            pass
    m_eok = _EOKWON_RE.search(snippet)
    if m_eok:
        try:
            eok = float(m_eok.group(1))
            man = float((m_eok.group(2) or "0").replace(",", ""))
            return int(round(eok * 100_000_000 + man * 10_000))
        except ValueError:
            pass
    m_man = _MANWON_RE.search(snippet)
    if m_man:
        try:
            return int(round(float(m_man.group(1)) * 10_000))
        except ValueError:
            pass
    # Handle Korean number words commonly seen in standard contracts
    word_map = {"일억": 100_000_000, "이억": 200_000_000, "삼억": 300_000_000, "사억": 400_000_000, "오억": 500_000_000,
                "오천만": 50_000_000, "일천만": 10_000_000, "이천만": 20_000_000, "삼천만": 30_000_000}
    total_word = 0
    for word, val in word_map.items():
        if word in snippet.replace(" ", ""):
            total_word += val
    return total_word or None


def _parse_date_ko(text: str) -> date | None:
    m = _DATE_KO_RE.search(text)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _fix_ocr_won(text: str) -> str:
    # Normalize OCR artifact where leading '₩' before thousands became '1' (e.g. 11000,000원 -> ₩1,000,000원)
    return re.sub(r"(?<!\d)1(?=(?:1\d{3}|[1-9]\d{2}),\d{3}(?:,\d{3})*\s*원)", "₩", text)


def audit_contract_math(document: str, doc_type_id: str | None) -> list[dict[str, Any]]:
    """Run deterministic arithmetic cross-checks for loan interest, installment sums, and term consistency."""
    if not document:
        return []
    findings: list[dict[str, Any]] = []
    norm_doc = _fix_ocr_won(document)

    # 1. Loan contract: effective annual interest rate including advance deductions (이자제한법 제3·4조)
    if doc_type_id == "contract.loan" or any(k in norm_doc[:500] for k in ("차용", "대여", "원금", "선이자", "취급비")):
        principal = None
        m_p = re.search(r"(?:차용\s*원금|대여\s*원금|원금)\s*[:·]?\s*([^\n]{4,60})", norm_doc)
        if m_p:
            principal = _parse_amount_won(m_p.group(1))
        actual_payout = None
        m_act = re.search(r"실제\s*(?:지급액|수령액|수령금)[^\n]{0,60}?([0-9,]+\s*원)", norm_doc)
        if m_act:
            actual_payout = _parse_amount_won(m_act.group(1))
        pre_deduct = None
        m_ded = re.search(r"(?:취급비|취급\s*수수료|선이자|수수료|중개료)[^\n]{0,30}?([0-9,]+\s*원)\s*(?:을|를)?\s*(?:원금에서\s*)?(?:사전\s*|미리\s*)?(?:공제|차감)", norm_doc)
        if m_ded:
            pre_deduct = _parse_amount_won(m_ded.group(1))
        if pre_deduct is None and principal and actual_payout and 0 < actual_payout < principal:
            pre_deduct = principal - actual_payout
        if actual_payout is None and principal and pre_deduct and 0 < pre_deduct < principal:
            actual_payout = principal - pre_deduct

        rate_m = re.search(r"(?:약정\s*)?이자(?:율)?\s*[:·]?\s*(연|월)\s*(\d+(?:\.\d+)?)\s*%", norm_doc)
        stated_annual_pct: float | None = None
        if rate_m:
            val = float(rate_m.group(2))
            stated_annual_pct = val * 12.0 if rate_m.group(1) == "월" else val

        if principal and actual_payout and pre_deduct and actual_payout > 0 and pre_deduct > 0:
            # Nominal 1-year total interest cost divided by actual received principal
            nominal_rate = (stated_annual_pct or 0.0) / 100.0
            total_interest_1y = principal * nominal_rate + pre_deduct
            effective_pct = round((total_interest_1y / actual_payout) * 100.0, 1)
            if effective_pct > 20.0:
                findings.append({
                    "kind": "loan_effective_rate",
                    "severity": "critical",
                    "menu_label": "실질 이자율(계산)",
                    "title": f"선이자·취급비 공제 합산 실질 연 {effective_pct:.1f}% (법정 상한 20% 초과)",
                    "legal_basis": "이자제한법 제2조·제3조·제4조 (실제 수령액 기준 최고 연 20%)",
                    "detail": (
                        f"명목 원금 {principal:,}원에서 사전 공제 {pre_deduct:,}원을 뺀 실제 수령액 {actual_payout:,}원 기준으로 "
                        f"간주이자를 합산하면 실질 연이율이 약 {effective_pct:.1f}%로 법정 최고이자율(연 20%)을 초과합니다."
                    ),
                    "quote": m_act.group(0) if m_act else (m_ded.group(0) if m_ded else ""),
                })
        elif stated_annual_pct is not None and stated_annual_pct > 20.0:
            findings.append({
                "kind": "loan_nominal_rate",
                "severity": "critical",
                "menu_label": "약정 이자율",
                "title": f"약정 이율 연 {stated_annual_pct:.1f}% — 법정 최고이자율(연 20%) 초과",
                "legal_basis": "이자제한법 제2조 제1항·제3항 (초과 부분 무효)",
                "detail": f"약정 이자율(연 {stated_annual_pct:.1f}%)은 법정 상한 연 20%를 초과해 초과분 이자는 무효입니다.",
                "quote": rate_m.group(0) if rate_m else "",
            })

    # 2. Sale / Service contract: total price vs sum of installments (계약금 + 중도금 + 잔금 / 선금 + 잔금)
    if doc_type_id in ("contract.sale", "contract.service") or "매매대금" in norm_doc or "계약금" in norm_doc:
        total_amt = None
        total_quote = ""
        for m_tot in re.finditer(r"(?:매매\s*대금|총\s*용역\s*대금|총\s*계약\s*금액|위탁\s*대금|총\s*대금)\s*[:·|ㅣ\s]+([^\n]{4,90})", norm_doc):
            cand = _parse_amount_won(m_tot.group(1))
            if cand and cand >= 10_000:
                total_amt = cand
                total_quote = m_tot.group(0).strip()[:90]
                break
        parts: list[tuple[str, int]] = []
        for label_key, pat in (
            ("계약금", r"(?:계약금|선금)\s*[:·|ㅣ\s]+([^\n]{3,85})"),
            ("중도금", r"중도금\s*[:·|ㅣ\s]+([^\n]{3,85})"),
            ("잔금", r"잔\s*금\s*[:·|ㅣ\s]+([^\n]{3,85})"),
        ):
            for m_part in re.finditer(pat, norm_doc):
                amt = _parse_amount_won(m_part.group(1))
                if amt and amt >= 10_000:
                    parts.append((label_key, amt))
                    break
        if total_amt and len(parts) >= 2:
            sub_sum = sum(v for _, v in parts)
            breakdown = " + ".join(f"{k} {v:,}원" for k, v in parts)
            if abs(sub_sum - total_amt) >= 1000:
                findings.append({
                    "kind": "price_sum_mismatch",
                    "severity": "warn",
                    "menu_label": "대금 합계 검증",
                    "title": f"총액({total_amt:,}원)과 분할 합계({sub_sum:,}원) 불일치",
                    "legal_basis": "민법 제105조·계약서 금액 표기 불일치 정정 필요",
                    "detail": f"총 대금 {total_amt:,}원과 분할 지급 합계({breakdown} = {sub_sum:,}원)에 차액 {abs(total_amt - sub_sum):,}원이 있습니다.",
                    "quote": total_quote,
                })
            else:
                findings.append({
                    "kind": "price_sum_verified",
                    "severity": "info",
                    "menu_label": "대금 합계 검증",
                    "title": f"총 {total_amt:,}원 = 분할 지급 합계 일치 확인",
                    "legal_basis": "수치 교차검증 통과",
                    "detail": f"총 대금 {total_amt:,}원 ({breakdown})이 정확히 일치합니다.",
                    "quote": total_quote,
                })

    # 3. Lease / Service term date span vs stated month/year duration check
    m_span = re.search(
        r"(\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일)\s*(?:부터|~|-)\s*(\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일)([^\n]{0,35})",
        norm_doc,
    )
    if m_span:
        d1 = _parse_date_ko(m_span.group(1))
        d2 = _parse_date_ko(m_span.group(2))
        tail = m_span.group(3) or ""
        if d1 and d2:
            if d2 <= d1:
                findings.append({
                    "kind": "term_order_error",
                    "severity": "warn",
                    "menu_label": "계약기간 모순",
                    "title": "종료일이 시작일보다 빠르거나 같습니다",
                    "legal_basis": "계약기간 날짜 오기 확인 필요",
                    "detail": f"기재된 기간({m_span.group(1)} ~ {m_span.group(2)})의 선후 날짜를 다시 확인하세요.",
                    "quote": m_span.group(0).strip()[:90],
                })
            else:
                actual_days = (d2 - d1).days + 1
                m_dur = re.search(r"(\d+)\s*(개월|년)", tail)
                if m_dur:
                    qty = int(m_dur.group(1))
                    expected_days = qty * (365 if m_dur.group(2) == "년" else 30.4)
                    if abs(actual_days - expected_days) > 40:
                        findings.append({
                            "kind": "term_duration_mismatch",
                            "severity": "warn",
                            "menu_label": "계약기간 불일치",
                            "title": f"날짜 기간(약 {round(actual_days / 30.4)}개월)과 표기({m_dur.group(0)}) 차이",
                            "legal_basis": "계약기간 오기·해석 분쟁 예방",
                            "detail": f"날짜 기준 기간({actual_days}일)과 괄호 내 기재 기간({m_dur.group(0)})이 다릅니다.",
                            "quote": m_span.group(0).strip()[:90],
                        })

    return findings
