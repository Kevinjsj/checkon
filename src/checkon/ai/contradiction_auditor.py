"""Cross-clause contradiction detection graph & full-document compact index."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

CONTRADICTION_TYPE_LABELS: dict[str, str] = {
    "direct_conflict": "이행·조건 충돌",
    "nullification": "보호장치 무력화",
    "override_trap": "특약·별지 우선 우회",
    "asymmetry_or_numeric": "비대칭·수치 불일치",
}

_OVERRIDE_RIDER_RE = re.compile(
    r"(?:특약\s*(?:사항)?|별지|부칙|개별\s*합의)(?:이|가|은|는)?\s*(?:본\s*(?:계약|약관)|본문|일반\s*조항)(?:보다|에)?\s*우선"
    r"|(?:본\s*(?:계약|약관)|본문|일반\s*조항)(?:보다|(?:과|와)\s*다르|에\s*반하).{0,24}(?:특약\s*(?:사항)?|별지|부칙|개별\s*합의).{0,16}우선",
    re.IGNORECASE,
)

_NUMBER_EXTRACT_RE = re.compile(
    r"(?:연|월)?\s*\d+(?:\.\d+)?\s*%"
    r"|\d{1,3}(?:,\d{3})+\s*원"
    r"|\d+\s*(?:일|개월|년)\s*(?:이내|이상|동안|전|후)?"
)


@dataclass(frozen=True)
class _TopicSpec:
    topic_key: str
    menu_label: str
    rule_code: str
    conflict_type: str
    protect_re: re.Pattern[str]
    restrict_re: re.Pattern[str]
    summary_template: str


_CONTRADICTION_TOPICS: tuple[_TopicSpec, ...] = (
    _TopicSpec(
        topic_key="opposability",
        menu_label="전입신고·확정일자",
        rule_code="lease.housing.opposability_defer",
        conflict_type="nullification",
        protect_re=re.compile(
            r"전입\s*신고.{0,22}마친\s*다음\s*날까지|담보권.{0,12}설정하지\s*않"
            r"|우선\s*변제권|즉시\s*전입\s*신고|대항력.{0,12}(?:보장|취득)"
        ),
        restrict_re=re.compile(
            r"(?:전입\s*신고|확정\s*일자|임차권\s*등기).{0,38}(?:유예|미루|지연|보류|금지|제한|사전\s*(?:서면\s*)?동의|승낙|협조.{0,6}않)"
        ),
        summary_template="'{p_title}'에서는 전입신고·대항력 보호 의무를 정하면서도, '{r_title}'에서 전입신고·확정일자를 유예하거나 임대인 사전 동의로 제한해 보호장치를 무력화합니다.",
    ),
    _TopicSpec(
        topic_key="deposit_return",
        menu_label="보증금 반환·선인도",
        rule_code="lease.housing.deposit_defer_no_interest",
        conflict_type="direct_conflict",
        protect_re=re.compile(
            r"다툼.{0,14}보증금.{0,25}동시|반환과\s*동시에\s*(?:지급|반환)|동시\s*이행|지연\s*이자.{0,12}(?:가산|지급)"
        ),
        restrict_re=re.compile(
            r"(?:주택|목적물)을?\s*먼저\s*(?:반환|인도|명도)"
            r"|(?:후속|신규|다음)\s*임차인.{0,28}(?:잔금|보증금).{0,22}(?:수령한\s*날|지급|반환)"
            r"|지연\s*이자를?\s*(?:부담하지|지급하지)\s*않"
        ),
        summary_template="'{p_title}'의 보증금 동시이행 반환 규정과 '{r_title}'의 주택 선반환·후속임차인 잔금 연동 유예·지연이자 배제 규정이 정면 충돌합니다.",
    ),
    _TopicSpec(
        topic_key="renewal",
        menu_label="계약갱신요구권",
        rule_code="lease.housing.renewal_prewaiver",
        conflict_type="nullification",
        protect_re=re.compile(
            r"묵시적\s*갱신|계약\s*갱신\s*요구권.{0,16}(?:보장|행사할\s*수\s*있|법령)"
            r"|관계\s*법령.{0,15}갱신"
        ),
        restrict_re=re.compile(
            r"(?:계약\s*갱신\s*요구권|갱신\s*요청|갱신권).{0,35}(?:행사하지\s*않|포기|받아들일\s*의무.{0,10}없|응할\s*의무.{0,10}없|인정하지\s*않|최종\s*퇴거일)"
        ),
        summary_template="'{p_title}'의 갱신 절차 규정과 달리, '{r_title}'에서 법정 계약갱신요구권을 사전 포기·배제해 임차인의 갱신권을 무력화합니다.",
    ),
    _TopicSpec(
        topic_key="termination",
        menu_label="일방 해지·최고 생략",
        rule_code="common.unilateral_termination_no_cure",
        conflict_type="direct_conflict",
        protect_re=re.compile(
            r"(?:상당한\s*기간|이행.{0,12}최고|\d+\s*일\s*이상.{0,12}(?:최고|유예)|서면\s*(?:최고|통지).{0,12}(?:해지|해제))"
        ),
        restrict_re=re.compile(
            r"(?:사전\s*)?(?:최고|통지)\s*없이.{0,18}(?:즉시|임의로).{0,18}(?:해지|해제)"
            r"|일방적으로\s*(?:해지|해제).{0,12}(?:할\s*수\s*있|가능)"
            r"|단\s*하루.{0,14}(?:연체|지체).{0,22}(?:기한의?\s*이익\s*상실|해지)"
        ),
        summary_template="'{p_title}'에서 상당한 기간 최고·통지 후 해지하도록 정했으나, '{r_title}'에서는 최고·유예 없이 즉시·일방 해지가 가능하도록 정해 서로 모순됩니다.",
    ),
    _TopicSpec(
        topic_key="jurisdiction",
        menu_label="권리구제·분쟁해결",
        rule_code="common.access_to_justice_waiver",
        conflict_type="nullification",
        protect_re=re.compile(
            r"분쟁조정위원회|민사소송법.{0,15}관할|협의.{0,15}관할\s*법원|조정.{0,10}청구"
        ),
        restrict_re=re.compile(
            r"(?:전속\s*(?:적\s*)?관할|일체의?\s*이의.{0,12}제기하지\s*않|민.?형사상.{0,15}이의.{0,12}금지|신고.{0,15}할\s*수\s*없)"
        ),
        summary_template="'{p_title}'에서 분쟁조정·법원 구제 절차를 허용하면서도, '{r_title}'에서 이의제기 금지·일방 전속관할로 재판·구제청구권을 제한합니다.",
    ),
    _TopicSpec(
        topic_key="liability_asymmetry",
        menu_label="면책·책임배분",
        rule_code="common.gross_negligence_indemnity",
        conflict_type="asymmetry_or_numeric",
        protect_re=re.compile(
            r"(?:귀책\s*사유|고의.{0,8}중과실).{0,18}(?:손해를?\s*배상|책임을?\s*진다|부담한다)"
        ),
        restrict_re=re.compile(
            r"(?:고의.{0,8}(?:중)?과실.{0,14}(?:책임.{0,8}지지\s*않|면책)|일체의?\s*책임을?\s*지지\s*않|어떠한\s*(?:민.?형사상\s*)?책임도\s*부담하지\s*않)"
        ),
        summary_template="'{p_title}'에서는 귀책사유에 따른 손해배상 원칙을 두면서, '{r_title}'에서 사업자/일방 책임을 전면 면제해 책임 배분이 비대칭적으로 충돌합니다.",
    ),
    _TopicSpec(
        topic_key="payment_deduction",
        menu_label="대금·원금 지급",
        rule_code="service.unfair_payment_reduction",
        conflict_type="direct_conflict",
        protect_re=re.compile(
            r"(?:약정\s*원금\s*전액|대금\s*전액을\s*지급|정당한\s*사유\s*없이.{0,12}감액하지\s*않)"
        ),
        restrict_re=re.compile(
            r"(?:취급비|수수료|선이자|중개료|공제금).{0,32}(?:원금에서|미리|사전\s*공제|차감)"
            r"|(?:대금을?\s*(?:일방적으로\s*)?감액|대금\s*전액을?\s*보류|지급을\s*유예)"
        ),
        summary_template="'{p_title}'의 전액 지급 약정과 '{r_title}'의 사전 공제·일방 감액·지급 보류 규정이 충돌합니다.",
    ),
    _TopicSpec(
        topic_key="restoration",
        menu_label="원상복구·수선",
        rule_code="lease.common.restoration_normal_wear",
        conflict_type="direct_conflict",
        protect_re=re.compile(
            r"통상.{0,12}(?:마모|손모|사용).{0,14}(?:제외|책임.{0,6}지지\s*않)"
        ),
        restrict_re=re.compile(
            r"원상\s*(?:복구|회복).{0,32}(?:일체|전부|신축|자연\s*마모.{0,10}포함).{0,15}(?:임차인|부담|공제)"
        ),
        summary_template="'{p_title}'의 통상 마모 제외 원칙과 '{r_title}'의 전면·자연마모 포함 원상복구 전가 규정이 모순됩니다.",
    ),
    _TopicSpec(
        topic_key="overtime_allowance",
        menu_label="연장·야간·휴일 수당",
        rule_code="employment.unpaid_overtime_blanket",
        conflict_type="direct_conflict",
        protect_re=re.compile(
            r"(?:연장|야간|휴일)\s*(?:근로|노동).{0,28}(?:100분의\s*50|50\s*%|가산.{0,12}수당|가산하여\s*지급)"
        ),
        restrict_re=re.compile(
            r"(?:연장|야간|휴일).{0,32}(?:별도\s*(?:수당|보상).{0,14}(?:청구하지\s*않|지급하지\s*않)|무상으로|포함된\s*것으로\s*간주)"
        ),
        summary_template="'{p_title}'에서는 법정 연장·야간·휴일 가산수당 지급을 정하면서, '{r_title}'에서는 별도 수당 미지급·청구 금지를 정해 상호 상충합니다.",
    ),
    _TopicSpec(
        topic_key="wage_penalty",
        menu_label="위약금 예정·임금 공제",
        rule_code="employment.penalty_wage_deduction",
        conflict_type="direct_conflict",
        protect_re=re.compile(
            r"위약금.{0,20}예정하지\s*아니|임금\s*전액을.{0,16}(?:공제하지\s*않|지급)"
        ),
        restrict_re=re.compile(
            r"(?:위약금으로\s*공제|임금에서.{0,18}공제|퇴사.{0,18}통지.{0,22}(?:위약금|배상))"
        ),
        summary_template="'{p_title}'의 위약예정·임금공제 금지 조항과 '{r_title}'의 위약금 공제·배상 규정이 정면 충돌합니다.",
    ),
    _TopicSpec(
        topic_key="unilateral_condition_change",
        menu_label="근로·계약조건 변경",
        rule_code="employment.unilateral_condition_change",
        conflict_type="nullification",
        protect_re=re.compile(
            r"(?:근무장소|업무내용|임금|계약조건).{0,24}(?:사전\s*협의|서면\s*동의).{0,12}(?:얻어야|받아야)"
        ),
        restrict_re=re.compile(
            r"(?:근무장소|업무내용|임금|근로조건).{0,24}(?:동의\s*없이|일방적으로|임의로).{0,16}(?:변경|감액|조정)"
        ),
        summary_template="'{p_title}'의 사전 협의·서면 동의 원칙과 '{r_title}'의 동의 없는 일방 변경 규정이 모순됩니다.",
    ),
)

_METRIC_RATE_SPECS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("penalty_pct", "위약금·위약벌 비율", re.compile(r"(?:위약금|위약벌|손해배상예정).{0,24}?(\d+(?:\.\d+)?)\s*%")),
    ("delay_pct", "지체상금·연체이율", re.compile(r"(?:지체상금|연체이자|지연손해금|연체이율).{0,24}?(\d+(?:\.\d+)?)\s*%")),
    ("interest_pct", "약정 이자율", re.compile(r"(?:약정\s*)?이자(?:율)?\s*[:·은는]?\s*(?:연\s*)?(\d+(?:\.\d+)?)\s*%")),
)


def _clean_snippet(text: str, max_len: int = 180) -> str:
    compact = re.sub(r"\s+", " ", (text or "")).strip()
    return compact if len(compact) <= max_len else compact[: max_len - 1].rstrip() + "…"


def build_compact_clause_index(clauses: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Build compact full-document index (topics + numbers + 1-line snippet) for Cross-Batch AI comparison."""
    items: list[dict[str, Any]] = []
    for c in clauses:
        text = re.sub(r"\s+", " ", str(c.get("text") or "")).strip()
        if len(text) < 12:
            continue
        cidx = int(c.get("clause_index") or 0)
        tags: list[str] = []
        if _OVERRIDE_RIDER_RE.search(text):
            tags.append("priority_override")
        for spec in _CONTRADICTION_TOPICS:
            if spec.protect_re.search(text):
                tags.append(f"{spec.topic_key}:protect")
            if spec.restrict_re.search(text):
                tags.append(f"{spec.topic_key}:restrict")
        nums = list(dict.fromkeys(_NUMBER_EXTRACT_RE.findall(text)))[:6]
        items.append({
            "clause_index": cidx,
            "clause_title": str(c.get("title") or f"조항 {cidx}"),
            "topic_tags": tags[:6],
            "key_numbers": nums,
            "snippet": _clean_snippet(text, max_len=140),
        })
    return items


def detect_cross_clause_contradictions(
    clauses: Sequence[Mapping[str, Any]],
    *,
    doc_type_id: str | None = None,
    role: str = "both",
) -> dict[str, Any]:
    """Deterministically detect cross-clause contradictions, priority-override traps, and numeric conflicts."""
    clause_by_idx = {int(c.get("clause_index") or 0): c for c in clauses if int(c.get("clause_index") or 0) > 0}
    override_indices = [
        cidx for cidx, c in clause_by_idx.items()
        if _OVERRIDE_RIDER_RE.search(str(c.get("text") or ""))
    ]

    pairs: list[dict[str, Any]] = []
    by_clause: dict[int, dict[str, Any]] = {}
    seen_pairs: set[tuple[int, int, str]] = set()

    def _register_pair(
        *,
        primary_idx: int,
        secondary_idx: int,
        ctype: str,
        menu_label: str,
        rule_code: str | None,
        summary_ko: str,
        origin: str = "contradiction",
    ) -> None:
        if primary_idx == secondary_idx:
            return
        p_clause = clause_by_idx.get(primary_idx)
        s_clause = clause_by_idx.get(secondary_idx)
        if not p_clause or not s_clause:
            return
        dedupe = (min(primary_idx, secondary_idx), max(primary_idx, secondary_idx), menu_label)
        if dedupe in seen_pairs:
            return
        seen_pairs.add(dedupe)

        p_title = str(p_clause.get("title") or f"조항 {primary_idx}")
        s_title = str(s_clause.get("title") or f"조항 {secondary_idx}")
        p_quote = _clean_snippet(str(p_clause.get("text") or ""), 200)
        s_quote = _clean_snippet(str(s_clause.get("text") or ""), 200)
        ctype_label = CONTRADICTION_TYPE_LABELS.get(ctype, "조항 간 모순")

        pair_obj = {
            "primary_clause_index": primary_idx,
            "primary_clause_title": p_title,
            "primary_quote": p_quote,
            "secondary_clause_index": secondary_idx,
            "secondary_clause_title": s_title,
            "secondary_quote": s_quote,
            "contradiction_type": ctype,
            "contradiction_type_label": ctype_label,
            "menu_label": menu_label,
            "rule_code": rule_code,
            "summary_ko": summary_ko,
            "origin": origin,
        }
        pairs.append(pair_obj)

        by_clause.setdefault(primary_idx, {
            "clause_index": primary_idx,
            "contradicts_clause_index": secondary_idx,
            "contradicts_clause_title": s_title,
            "contradicts_quote": s_quote,
            "contradiction_type": ctype,
            "contradiction_type_label": ctype_label,
            "menu_label": menu_label,
            "matched_rule_code": rule_code,
            "summary_ko": summary_ko,
        })

    # 1. Topic-bucket protect vs restrict scan across ALL clauses
    for spec in _CONTRADICTION_TOPICS:
        protect_list: list[int] = []
        restrict_list: list[int] = []
        for cidx, c in clause_by_idx.items():
            txt = str(c.get("text") or "")
            if spec.restrict_re.search(txt):
                restrict_list.append(cidx)
            if spec.protect_re.search(txt):
                protect_list.append(cidx)
        for r_idx in restrict_list:
            for p_idx in protect_list:
                if r_idx == p_idx:
                    continue
                r_title = str(clause_by_idx[r_idx].get("title") or f"조항 {r_idx}")
                p_title = str(clause_by_idx[p_idx].get("title") or f"조항 {p_idx}")
                has_override = bool(override_indices) and (r_idx > p_idx or any(oi != r_idx for oi in override_indices))
                ctype = "override_trap" if (has_override and spec.conflict_type in ("direct_conflict", "nullification")) else spec.conflict_type
                summary = spec.summary_template.format(p_title=p_title, r_title=r_title)
                if has_override:
                    summary = f"{summary} 특히 특약·별지 우선 적용 조항과 맞물려 앞선 보호조항을 무력화할 위험이 높습니다."
                _register_pair(
                    primary_idx=r_idx,
                    secondary_idx=p_idx,
                    ctype=ctype,
                    menu_label=spec.menu_label,
                    rule_code=spec.rule_code,
                    summary_ko=summary,
                )
                break

    # 2. Priority override clause directly neutralizing earlier protective clauses without pair match
    if override_indices:
        ov_idx = override_indices[0]
        for spec in _CONTRADICTION_TOPICS:
            for cidx, c in clause_by_idx.items():
                if cidx == ov_idx:
                    continue
                if spec.restrict_re.search(str(c.get("text") or "")) and cidx not in by_clause:
                    r_title = str(c.get("title") or f"조항 {cidx}")
                    ov_title = str(clause_by_idx[ov_idx].get("title") or f"조항 {ov_idx}")
                    _register_pair(
                        primary_idx=cidx,
                        secondary_idx=ov_idx,
                        ctype="override_trap",
                        menu_label=spec.menu_label,
                        rule_code=spec.rule_code,
                        summary_ko=f"'{ov_title}'의 특약·별지 우선 규정과 '{r_title}'의 제한 특약이 결합해 계약 본문의 일반 보호조항을 덮어쓸 위험이 있습니다.",
                    )

    # 3. Same-metric numeric mismatch across different clauses (e.g., penalty 10% vs 30%)
    for _mkey, mlabel, m_re in _METRIC_RATE_SPECS:
        hits: list[tuple[int, float]] = []
        for cidx, c in clause_by_idx.items():
            txt = str(c.get("text") or "")
            m = m_re.search(txt)
            if m:
                try:
                    hits.append((cidx, float(m.group(1))))
                except ValueError:
                    continue
        if len(hits) >= 2:
            distinct_vals = {val for _, val in hits}
            if len(distinct_vals) >= 2:
                hits_sorted = sorted(hits, key=lambda x: (-x[1], x[0]))
                high_idx, high_val = hits_sorted[0]
                low_idx, low_val = hits_sorted[-1]
                if high_idx != low_idx and abs(high_val - low_val) >= 1.0:
                    hi_t = str(clause_by_idx[high_idx].get("title") or f"조항 {high_idx}")
                    lo_t = str(clause_by_idx[low_idx].get("title") or f"조항 {low_idx}")
                    _register_pair(
                        primary_idx=high_idx,
                        secondary_idx=low_idx,
                        ctype="asymmetry_or_numeric",
                        menu_label=mlabel,
                        rule_code=None,
                        summary_ko=f"동일 항목({mlabel})에 대해 '{lo_t}'({low_val:g}%)과 '{hi_t}'({high_val:g}%)이 서로 다른 비율을 정하고 있어 분쟁 소지가 큽니다.",
                    )

    return {
        "pairs": pairs,
        "by_clause": by_clause,
        "override_clauses": override_indices,
    }


def merge_contradiction_pairs(
    clauses: Sequence[Mapping[str, Any]],
    must_follow_items: Sequence[Mapping[str, Any]],
    clause_reviews: Sequence[Mapping[str, Any]],
    det_result: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build canonical deduplicated contradiction_pairs list across deterministic & AI results."""
    clause_by_idx = {int(c.get("clause_index") or 0): c for c in clauses if int(c.get("clause_index") or 0) > 0}
    pairs: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()

    guide_idx_by_clause: dict[int, int] = {}
    for g_idx, mf in enumerate(must_follow_items):
        p_idx = mf.get("primary_clause_index")
        if p_idx:
            guide_idx_by_clause[int(p_idx)] = g_idx

    def _add(
        p_idx: int,
        s_idx: int,
        *,
        ctype: str,
        menu_label: str,
        summary_ko: str,
        origin: str,
        guide_index: int | None,
    ) -> None:
        if not (p_idx and s_idx and p_idx != s_idx):
            return
        if p_idx not in clause_by_idx or s_idx not in clause_by_idx:
            return
        key = (min(p_idx, s_idx), max(p_idx, s_idx))
        if key in seen:
            return
        seen.add(key)
        p_c = clause_by_idx[p_idx]
        s_c = clause_by_idx[s_idx]
        norm_type = ctype if ctype in CONTRADICTION_TYPE_LABELS else "direct_conflict"
        pairs.append({
            "pair_id": f"c_{p_idx}_{s_idx}",
            "primary_clause_index": p_idx,
            "primary_clause_title": str(p_c.get("title") or f"조항 {p_idx}"),
            "primary_quote": _clean_snippet(str(p_c.get("text") or ""), 220),
            "secondary_clause_index": s_idx,
            "secondary_clause_title": str(s_c.get("title") or f"조항 {s_idx}"),
            "secondary_quote": _clean_snippet(str(s_c.get("text") or ""), 220),
            "contradiction_type": norm_type,
            "contradiction_type_label": CONTRADICTION_TYPE_LABELS[norm_type],
            "menu_label": menu_label,
            "summary_ko": summary_ko,
            "origin": origin,
            "guide_index": guide_index if guide_index is not None else guide_idx_by_clause.get(p_idx),
        })

    for g_idx, mf in enumerate(must_follow_items):
        p_idx = int(mf.get("primary_clause_index") or 0)
        s_idx = int(mf.get("contradicts_clause_index") or 0)
        if p_idx and s_idx:
            _add(
                p_idx,
                s_idx,
                ctype=str(mf.get("contradiction_type") or "direct_conflict"),
                menu_label=str(mf.get("clause_title") or "조항 간 모순"),
                summary_ko=str(mf.get("reason") or ""),
                origin=str(mf.get("finding_origin") or "contradiction"),
                guide_index=g_idx,
            )

    for cr in clause_reviews:
        p_idx = int(cr.get("clause_index") or 0)
        s_idx = int(cr.get("contradicts_clause_index") or 0)
        if p_idx and s_idx:
            _add(
                p_idx,
                s_idx,
                ctype=str(cr.get("contradiction_type") or "direct_conflict"),
                menu_label=str(cr.get("clause_title") or f"조항 {p_idx}"),
                summary_ko=str(cr.get("summary_ko") or ""),
                origin=str(cr.get("finding_origin") or "contradiction"),
                guide_index=guide_idx_by_clause.get(p_idx) or guide_idx_by_clause.get(s_idx),
            )

    for dp in ((det_result or {}).get("pairs") or ()):
        _add(
            int(dp.get("primary_clause_index") or 0),
            int(dp.get("secondary_clause_index") or 0),
            ctype=str(dp.get("contradiction_type") or "direct_conflict"),
            menu_label=str(dp.get("menu_label") or "조항 간 모순"),
            summary_ko=str(dp.get("summary_ko") or ""),
            origin=str(dp.get("origin") or "contradiction"),
            guide_index=guide_idx_by_clause.get(int(dp.get("primary_clause_index") or 0)),
        )

    return pairs


_DATE_DAY_RATE_SPECS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("payday", "지급일(매월 N일)", re.compile(r"(?:임금|급여|대금|월차임|로열티).{0,22}매월\s*(\d{1,2})\s*일")),
    ("cure_days", "해지 시정·최고 유예기간", re.compile(r"(?:시정|이행\s*최고|유예).{0,14}(\d{1,3})\s*일\s*이상")),
)

_RESIDUAL_TOXIC_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("전입신고·대항력 제한", "전입신고 유예·동의 제한 문구가 잔존합니다.", re.compile(r"(?:전입\s*신고|확정\s*일자).{0,30}(?:유예|보류|금지|사전\s*(?:서면\s*)?동의)")),
    ("수당 청구 포기", "연장·야간·휴일 수당 미지급 문구가 잔존합니다.", re.compile(r"(?:연장|야간|휴일).{0,26}별도\s*(?:수당|보상).{0,12}(?:청구하지\s*않|지급하지\s*않)")),
    ("위약예정·임금공제", "퇴직·위약 시 임금 일방 공제 문구가 잔존합니다.", re.compile(r"(?:위약금|임금).{0,20}(?:원|만원).{0,12}(?:위약금으로\s*공제|배상한다)")),
    ("일방 해지·최고 생략", "사전 최고 없는 즉시 일방 해지 문구가 잔존합니다.", re.compile(r"(?:사전\s*)?(?:최고|통지)\s*없이.{0,16}즉시.{0,14}(?:해지|해제)")),
    ("최고이자율 초과", "법정 최고이자율(연 20%) 초과 이율 표기가 잔존합니다.", re.compile(r"(?:이자|지연손해금|연체).{0,14}연\s*(?:2[1-9]|[3-9]\d)\s*%")),
)

_PLACEHOLDER_PATTERNS = re.compile(r"\[(?:당사자\s*합의\s*후\s*기재\s*필요|[^\]\n]{2,24}\s*입력)\]")


def _split_contract_clauses_for_audit(document_text: str) -> list[dict[str, Any]]:
    """Lightweight standalone clause splitter for post-rewrite consistency audit."""
    lines = [ln.strip() for ln in (document_text or "").splitlines() if ln.strip()]
    clauses: list[dict[str, Any]] = []
    cur_title = ""
    cur_lines: list[str] = []
    idx = 0

    def _flush() -> None:
        nonlocal idx, cur_title, cur_lines
        if not cur_lines:
            return
        body = " ".join(cur_lines).strip()
        if len(body) >= 8:
            idx += 1
            clauses.append({
                "clause_index": idx,
                "title": cur_title or f"조항 {idx}",
                "text": body,
            })
        cur_title = ""
        cur_lines = []

    for ln in lines:
        m_art = re.match(r"^(제\s*\d+\s*조(?:\s*\([^)]+\))?)\s*(.*)$", ln)
        if m_art:
            _flush()
            cur_title = m_art.group(1).strip()
            if m_art.group(2).strip():
                cur_lines.append(m_art.group(2).strip())
            continue
        m_num = re.match(r"^(\d{1,2}\.\s*[^:\n]{1,26}|[①-⑮]|\(\d+\))\s+(.*)$", ln)
        if m_num:
            _flush()
            cur_title = m_num.group(1).strip()
            cur_lines.append(ln)
            continue
        cur_lines.append(ln)
    _flush()
    return clauses


def verify_revised_contract_consistency(
    revised_document: str,
    *,
    tracked_items: Sequence[Mapping[str, Any]] = (),
    doc_type_id: str | None = None,
    role: str = "both",
    playbook_rules: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Audit newly assembled revised contract for conflicts against surviving clauses, numeric drift, and residual traps."""
    clauses = _split_contract_clauses_for_audit(revised_document)
    modified_norms = {
        re.sub(r"\s+", "", str(it.get("revised_text") or ""))[:28]
        for it in tracked_items
        if it.get("status") in ("modified", "added") and len(str(it.get("revised_text") or "").strip()) >= 10
    }

    def _provenance_tag(quote: str) -> str:
        nq = re.sub(r"\s+", "", quote or "")
        for mn in modified_norms:
            if mn and mn in nq:
                return "modified_or_added"
        return "kept"

    conflicts: list[dict[str, Any]] = []
    seen_sigs: set[tuple[str, str, str]] = set()

    det = detect_cross_clause_contradictions(clauses, doc_type_id=doc_type_id, role=role)
    new_vs_existing_count = 0
    for pair in det.get("pairs") or ():
        p_tag = _provenance_tag(str(pair.get("primary_quote") or ""))
        s_tag = _provenance_tag(str(pair.get("secondary_quote") or ""))
        is_cross_new = (p_tag != s_tag) or ("modified_or_added" in (p_tag, s_tag))
        if is_cross_new:
            new_vs_existing_count += 1
        sig = (
            str(pair.get("primary_clause_title") or ""),
            str(pair.get("secondary_clause_title") or ""),
            str(pair.get("menu_label") or ""),
        )
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)
        conflicts.append({
            "conflict_kind": "new_vs_existing" if is_cross_new else "existing_vs_existing",
            "conflict_label": "신규/수정 조항 ↔ 기존 조항 상충" if is_cross_new else "잔여 조항 간 모순",
            "primary_title": str(pair.get("primary_clause_title") or ""),
            "secondary_title": str(pair.get("secondary_clause_title") or ""),
            "summary_ko": str(pair.get("summary_ko") or ""),
            "quote_primary": str(pair.get("primary_quote") or ""),
            "quote_secondary": str(pair.get("secondary_quote") or ""),
        })

    # Same-day / cure-period mismatch across clauses
    for _key, label, regex in _DATE_DAY_RATE_SPECS:
        found: list[tuple[dict[str, Any], int]] = []
        for c in clauses:
            m = regex.search(str(c.get("text") or ""))
            if m:
                try:
                    found.append((c, int(m.group(1))))
                except ValueError:
                    continue
        if len({val for _, val in found}) >= 2:
            lo_c, lo_v = min(found, key=lambda x: x[1])
            hi_c, hi_v = max(found, key=lambda x: x[1])
            if lo_c["clause_index"] != hi_c["clause_index"]:
                sig = (str(lo_c["title"]), str(hi_c["title"]), label)
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    is_cross = _provenance_tag(lo_c["text"]) != _provenance_tag(hi_c["text"])
                    if is_cross:
                        new_vs_existing_count += 1
                    conflicts.append({
                        "conflict_kind": "numeric_mismatch",
                        "conflict_label": f"{label} 불일치",
                        "primary_title": str(lo_c["title"]),
                        "secondary_title": str(hi_c["title"]),
                        "summary_ko": f"'{lo_c['title']}'({lo_v}일)와 '{hi_c['title']}'({hi_v}일)의 기준 일수가 서로 달라 혼선이 발생할 수 있습니다.",
                        "quote_primary": _clean_snippet(str(lo_c["text"]), 160),
                        "quote_secondary": _clean_snippet(str(hi_c["text"]), 160),
                    })

    # Residual critical redline scan on surviving ('kept') clauses
    residual_risk_count = 0
    rule_patterns: list[tuple[str, str, re.Pattern[str]]] = list(_RESIDUAL_TOXIC_PATTERNS)
    for r in playbook_rules:
        rx = str(r.get("fallback_regex") or "").strip()
        if rx and r.get("severity") == "critical":
            try:
                rule_patterns.append((str(r.get("menu_label") or "Playbook 규칙"), str(r.get("action_title") or "잔여 불공정 조항 확인 필요"), re.compile(rx)))
            except re.error:
                continue

    for it in tracked_items:
        if it.get("status") != "kept":
            continue
        txt = str(it.get("revised_text") or it.get("original_text") or "").strip()
        if len(txt) < 10:
            continue
        for lbl, desc, pat in rule_patterns:
            if pat.search(txt):
                sig = (lbl, _clean_snippet(txt, 40), "residual_toxic")
                if sig in seen_sigs:
                    break
                seen_sigs.add(sig)
                residual_risk_count += 1
                conflicts.append({
                    "conflict_kind": "residual_toxic",
                    "conflict_label": f"기존 유지 조항 내 잔여 위험 ({lbl})",
                    "primary_title": lbl,
                    "secondary_title": "기존 유지 문항",
                    "summary_ko": f"{desc} 대상 문구: \"{_clean_snippet(txt, 90)}\"",
                    "quote_primary": _clean_snippet(txt, 160),
                    "quote_secondary": "",
                })
                break

    placeholders = list(dict.fromkeys(_PLACEHOLDER_PATTERNS.findall(revised_document or "")))
    return {
        "status": "warnings_found" if conflicts else "passed",
        "conflict_count": len(conflicts),
        "new_vs_existing_count": new_vs_existing_count,
        "residual_risk_count": residual_risk_count,
        "placeholder_count": len(placeholders),
        "conflicts": conflicts,
        "unresolved_placeholders": placeholders,
        "checked_clause_count": len(clauses),
    }
