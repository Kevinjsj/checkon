"""D53 UI configuration, 3-stage domain inference, emergency cues, and source policy loaders."""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

ATTRIBUTION_NOTICE = "법제처 찾기 쉬운 생활법령정보(easylaw.go.kr)"

_DEFAULT_LIFE_DOMAINS = (
    {
        "code": "home_housing",
        "label_ko": "집·임대차",
        "subtitle": "전세·월세·계약 갱신·보증금·수리·퇴거",
        "entry_kind": "question",
        "internal_domains": ["real_estate"],
        "wave_ready": True,
    },
    {
        "code": "home_work",
        "label_ko": "일·근로",
        "subtitle": "고용·해고·임금·퇴직금·근로계약",
        "entry_kind": "question",
        "internal_domains": ["labor"],
        "wave_ready": True,
    },
    {
        "code": "home_money",
        "label_ko": "돈·거래",
        "subtitle": "빌려주기·빌리기·보증·채권추심·할부",
        "entry_kind": "question",
        "internal_domains": ["finance"],
        "wave_ready": True,
    },
    {
        "code": "home_consumer",
        "label_ko": "물건·소비",
        "subtitle": "온라인 구매·중고거래·구독·환불·AS",
        "entry_kind": "question",
        "internal_domains": ["consumer"],
        "wave_ready": True,
    },
    {
        "code": "home_family",
        "label_ko": "가족·상속",
        "subtitle": "혼인·이혼·상속·양육",
        "entry_kind": "question",
        "internal_domains": ["family"],
        "wave_ready": True,
    },
    {
        "code": "home_document",
        "label_ko": "계약서·약관",
        "subtitle": "문서 입력 — 어떤 계약이든 여기로",
        "entry_kind": "document",
        "internal_domains": ["real_estate", "labor", "finance", "consumer", "civil", "other"],
        "wave_ready": True,
    },
)

_DOMAIN_SIGNAL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "real_estate": ("임대차", "전세", "월세", "보증금", "집주인", "임차인", "임대인", "퇴거", "전입신고", "주택"),
    "labor": ("근로", "노동", "퇴직금", "임금", "월급", "해고", "근로자", "직장", "퇴사", "출산"),
    "finance": ("대출", "이자", "선이자", "차용증", "채무", "채권추심", "대부", "원본"),
    "consumer": ("소비자", "환불", "청약철회", "온라인", "쇼핑몰", "중고", "구독", "배송", "할부"),
    "family": ("가족", "이혼", "혼인", "상속", "유언", "유증", "양육", "입양", "배우자"),
    "criminal": ("형사", "고소", "수사", "수색", "영장", "체포", "구속", "절도", "사기", "추행", "손괴"),
    "tax": ("세금", "국세", "지방세", "세무서", "환급금", "경정청구", "과세"),
    "admin": ("행정심판", "행정청", "행정처분", "면허", "민원", "과징금"),
    "civil": ("손해배상", "불법행위", "수리비", "계약금", "위약금"),
}

_INTERNAL_TO_LIFE: dict[str, tuple[str | None, str]] = {
    "real_estate": ("home_housing", "집·임대차"),
    "labor": ("home_work", "일·근로"),
    "finance": ("home_money", "돈·거래"),
    "consumer": ("home_consumer", "물건·소비"),
    "family": ("home_family", "가족·상속"),
    "civil": (None, "민사·손해"),
    "criminal": (None, "형사·신고"),
    "tax": (None, "세금"),
    "admin": (None, "행정·민원"),
    "other": (None, "기타 질문"),
}


def issue_fallback_payload(
    *,
    reason: str = "verified_path_not_ready",
    ui_labels: dict[str, str] | None = None,
    emergency_banner: dict[str, Any] | None = None,
    expert_resources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fail-closed response payload when verified catalog or facts are unavailable."""
    payload: dict[str, Any] = {
        "issue_cards": [],
        "folded_cards": [],
        "ui_labels": ui_labels or {},
        "issue_discovery": {"status": "unavailable", "reason": reason},
    }
    if emergency_banner:
        payload["emergency_banner"] = emergency_banner
    if expert_resources:
        payload["expert_resources"] = expert_resources
    return payload


def _has_issue_tables(db: Session) -> bool:
    return bool(db.scalar(text("SELECT to_regclass('issue_catalog') IS NOT NULL")))


def _load_ui_labels(db: Session) -> dict[str, str]:
    rows = db.execute(
        text("SELECT code, text_ko FROM ui_labels WHERE content_status='confirmed' ORDER BY code")
    ).all()
    if not rows:
        rows = db.execute(text("SELECT code, text_ko FROM ui_labels ORDER BY code")).all()
    return {str(code): str(label) for code, label in rows}


def get_ui_config(db: Session) -> dict[str, Any]:
    """Return D53 UI life domains, situation example chips, labels, and threshold."""
    has_d53 = bool(db.scalar(text("SELECT to_regclass('ui_life_domains') IS NOT NULL")))
    labels = _load_ui_labels(db) if db.scalar(text("SELECT to_regclass('ui_labels') IS NOT NULL")) else {}
    threshold = 0.65
    if db.scalar(text("SELECT to_regclass('engine_parameters') IS NOT NULL")):
        raw_thr = db.scalar(
            text("SELECT value_json FROM engine_parameters WHERE key='domain_confirm_threshold'")
        )
        if raw_thr is not None:
            threshold = float(raw_thr)
    if has_d53:
        dom_rows = db.execute(
            text("""
                SELECT code, label_ko, subtitle, entry_kind, internal_domains, wave_ready
                FROM ui_life_domains
                ORDER BY sort_order, code
            """)
        ).mappings().all()
        life_domains = [
            {
                "code": r["code"],
                "label_ko": r["label_ko"],
                "subtitle": r["subtitle"],
                "entry_kind": r["entry_kind"],
                "internal_domains": list(r["internal_domains"] or []),
                "wave_ready": bool(r["wave_ready"]),
            }
            for r in dom_rows
        ]
        ex_rows = db.execute(
            text("""
                SELECT id, life_domain_code, label_ko, prompt_text
                FROM ui_situation_examples
                WHERE is_active
                ORDER BY sort_order, id
            """)
        ).mappings().all()
        examples = [dict(r) for r in ex_rows]
    else:
        life_domains = [dict(d) for d in _DEFAULT_LIFE_DOMAINS]
        examples = []

    return {
        "life_domains": life_domains,
        "situation_examples": examples,
        "ui_labels": labels,
        "domain_confirm_threshold": threshold,
        "service_promise": {
            "short": labels.get(
                "service_promise_short",
                "첨부·입력한 계약서·약관의 핵심 조건과 불공정·누락 위험을 법령·판례 근거와 함께 검토하고, 수정 초안 PDF 생성을 지원하는 사전 점검 서비스입니다. 법률 자문·결과 보증을 제공하지 않습니다.",
            ),
            "detail": labels.get(
                "service_promise_detail",
                "PDF·DOCX·HWPX·TXT 및 여러 장의 계약서 이미지를 자동 정렬·판독하여 8개 주요 계약·약관 유형별 요약표, 수정·보완 가이드, 변경 대비표 포함 인쇄용 수정 계약서 PDF 초안을 제공합니다. 생성된 분석 결과와 수정 예시 문구는 서명 전 참고용이며, 최종 계약 체결 및 법적 분쟁 대응은 법률 전문가의 확인이 필요합니다.",
            ),
        },
    }


def infer_domain_3stage(
    db: Session,
    *,
    combined_text: str,
    document_type_id: str | None = None,
    effective_domain: str | None = None,
    facts: list[dict[str, Any]] | None = None,
    cards: list[dict[str, Any]] | None = None,
    explicit_life_domain: str | None = None,
    explicit_domain_code: str | None = None,
) -> dict[str, Any]:
    """D53 Principle 5: 3-stage automatic domain inference (signal -> fact -> catalog)."""
    threshold = 0.65
    if db.scalar(text("SELECT to_regclass('engine_parameters') IS NOT NULL")):
        raw_thr = db.scalar(
            text("SELECT value_json FROM engine_parameters WHERE key='domain_confirm_threshold'")
        )
        if raw_thr is not None:
            threshold = float(raw_thr)

    life_map = dict(_INTERNAL_TO_LIFE)
    if db.scalar(text("SELECT to_regclass('ui_life_domains') IS NOT NULL")):
        for r in db.execute(
            text("SELECT code, label_ko, entry_kind, internal_domains FROM ui_life_domains")
        ).mappings():
            if r["entry_kind"] == "question" and r["internal_domains"]:
                life_map[str(r["internal_domains"][0])] = (str(r["code"]), str(r["label_ko"]))

    if explicit_domain_code and explicit_domain_code in life_map:
        lcode, llabel = life_map[explicit_domain_code]
        return {
            "domain_code": explicit_domain_code,
            "life_domain_code": lcode,
            "domain_label": llabel,
            "confidence": 1.0,
            "stages": {"signal": explicit_domain_code, "fact": None, "catalog": None},
            "domain_confirm": {"needed": False, "threshold": threshold},
        }
    if explicit_life_domain:
        for dcode, (lcode, llabel) in life_map.items():
            if lcode == explicit_life_domain:
                return {
                    "domain_code": dcode,
                    "life_domain_code": lcode,
                    "domain_label": llabel,
                    "confidence": 1.0,
                    "stages": {"signal": dcode, "fact": None, "catalog": None},
                    "domain_confirm": {"needed": False, "threshold": threshold},
                }

    scores: dict[str, float] = {}
    doc_map = {
        "contract.lease": "real_estate",
        "contract.lease.housing": "real_estate",
        "contract.lease.commercial": "real_estate",
        "contract.employment": "labor",
        "contract.loan": "finance",
        "contract.invest_partner": "finance",
        "terms.insurance": "finance",
        "terms.service": "consumer",
        "terms.consumer_life": "consumer",
        "contract.sale": "consumer",
        "contract.franchise_agency": "consumer",
        "contract.service": "civil",
        "contract.nda": "civil",
        "contract.ip_creative": "civil",
        "contract.settlement": "civil",
    }
    stage1_pick: str | None = None
    for candidate in (document_type_id, effective_domain):
        if candidate in doc_map:
            dom = doc_map[candidate]
            scores[dom] = scores.get(dom, 0.0) + 0.45
            stage1_pick = dom
            break
    kw_hits = {dom: sum(1 for kw in kws if kw in combined_text) for dom, kws in _DOMAIN_SIGNAL_KEYWORDS.items()}
    best_kw_dom, best_kw_cnt = max(kw_hits.items(), key=lambda kv: (kv[1], kv[0]))
    if best_kw_cnt > 0:
        scores[best_kw_dom] = scores.get(best_kw_dom, 0.0) + min(0.45, 0.22 * best_kw_cnt)
        stage1_pick = stage1_pick or best_kw_dom

    stage2_pick: str | None = None
    if facts:
        lex_ids = sorted({int(lid) for f in facts for lid in (f.get("object_lexicon_ids") or ())})
        if lex_ids and db.scalar(text("SELECT to_regclass('object_lexicon') IS NOT NULL")):
            dom_lists = db.scalars(
                text("SELECT domain_codes FROM object_lexicon WHERE id = ANY(:ids)"),
                {"ids": lex_ids},
            ).all()
            for dl in dom_lists:
                for dom in dl or ():
                    if dom != "other":
                        scores[dom] = scores.get(dom, 0.0) + 0.25
                        stage2_pick = stage2_pick or dom

    stage3_pick: str | None = None
    if cards:
        for card in cards:
            for d in (card.get("issue") or {}).get("domains") or []:
                dom = d.get("code")
                if dom and dom != "other":
                    scores[dom] = scores.get(dom, 0.0) + 0.35
                    stage3_pick = stage3_pick or dom

    if scores:
        top_dom, raw_score = max(scores.items(), key=lambda kv: (kv[1], kv[0]))
        confidence = min(1.0, round(raw_score, 2))
    else:
        top_dom = "other"
        confidence = 0.25

    life_code, label = life_map.get(top_dom, (None, "기타 질문"))
    needs_confirm = confidence < threshold
    confirm_payload: dict[str, Any] = {"needed": needs_confirm, "threshold": threshold}
    if needs_confirm:
        confirm_payload["prompt"] = (
            f"이 사안은 {label} 상황으로 보았습니다. 다른 상황인가요?"
            if life_code
            else "이 사안은 특정 생활영역으로 한정하지 않고 기타 질문으로 보았습니다. 해당하는 상황이 있나요?"
        )
    return {
        "domain_code": top_dom,
        "life_domain_code": life_code,
        "domain_label": label,
        "confidence": confidence,
        "stages": {"signal": stage1_pick, "fact": stage2_pick, "catalog": stage3_pick},
        "domain_confirm": confirm_payload,
    }


def _detect_emergency(db: Session, text_input: str) -> dict[str, Any] | None:
    cues = db.execute(
        text(
            "SELECT cue_text, category FROM emergency_cues "
            "WHERE is_active AND content_status='confirmed' ORDER BY id"
        )
    ).mappings().all()
    matched = [row["cue_text"] for row in cues if row["cue_text"] and row["cue_text"] in text_input]
    if not matched:
        return None
    categories = sorted({row["category"] for row in cues if row["cue_text"] in matched})
    return {
        "show": True,
        "categories": categories,
        "matched_cues": matched[:5],
        "message": "긴급하거나 시급한 조치가 필요한 상황일 수 있습니다. 아래 공식 상담·신고 기관을 먼저 확인하세요.",
    }


def _load_expert_resources(db: Session, domains: set[str]) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, category, name, contact_note, official_source_url "
            "FROM expert_resources WHERE is_active ORDER BY id"
        )
    ).mappings().all()
    preferred = [
        dict(r) for r in rows if r["category"] in domains or r["category"] in ("legal_aid", "emergency")
    ]
    chosen = preferred or [dict(r) for r in rows]
    return [
        {
            "id": str(r["id"]),
            "category": r["category"],
            "name": r["name"],
            "contact_note": r["contact_note"],
            "url": r["official_source_url"],
        }
        for r in chosen[:4]
    ]


def _load_enabled_sources(db: Session) -> set[str]:
    rows = db.execute(
        text("SELECT source_type, collection_method, enabled_for_service FROM source_policy")
    ).all()
    enabled: set[str] = set()
    for source_type, method, is_on in rows:
        if not is_on:
            continue
        if source_type == "easylaw" and method != "api":
            continue
        enabled.add(str(source_type))
    return enabled
