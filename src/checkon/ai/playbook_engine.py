"""DB-grounded Contract & Terms Playbook loader and Full-Context AI Unified Auditor."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from checkon.ai.citation_verifier import verify_quote
from checkon.ai.contradiction_auditor import (
    CONTRADICTION_TYPE_LABELS,
    build_compact_clause_index,
    detect_cross_clause_contradictions,
)
from checkon.ai.qwen_adapter import QwenAdapter, extract_json_object
from checkon.ai.retriever import format_legal_path

log = logging.getLogger(__name__)

_ADVERSE_OPEN_RISK_RE = re.compile(
    r"포기|청구.{0,8}(?:하지\s*않|없|불가)|지급.{0,8}(?:하지\s*않|않는다)|미지급|감액|공제|차감|"
    r"위약(?:금|벌)|배상|전액.{0,8}부담|동의\s*없이|일방(?:적|으로)|임의로|"
    r"즉시\s*(?:해지|해제|종료|상실|퇴거)|사전\s*최고\s*없이|최고\s*없이|"
    r"유예|면책|책임.{0,10}(?:지지\s*않|면제|없)|전속\s*(?:적\s*)?관할|이의.{0,8}(?:제기.{0,6}않|금지)|"
    r"금지|제한|포괄|모두\s*(?:넘|귀속)|귀속|소멸|몰수|선납|자동\s*(?:결제|연장|갱신)|환불.{0,8}불가|"
    r"무상|강제|추적|감시|제출|신고.{0,8}(?:할\s*수\s*없|금지)|단축|거부|전가|불이행"
)

_COMPLIANT_STANDARD_ROW_RE = re.compile(
    r"^(?:"
    r"계약일\s*[:·]?\s*\d{4}년|"
    r"근로개시일\s*[:·]?\s*\d{4}년|"
    r"(?:근무\s*장소|사업장\s*주소|업무\s*내용|주휴일)\s*[:·]|"
    r".*(?:국민연금|건강보험|고용보험|산재보험|산업재해보상보험|사회보험).{0,24}가입(?:한다|됨)|"
    r".*계약서를?.{0,18}1부.{0,8}교부(?:한다|함)|"
    r".*정하지\s*아니한\s*사항은.{0,24}(?:근로기준법|관계\s*법령|법령).{0,18}따른다"
    r")"
)

_TAUTOLOGY_ACTION_RE = re.compile(
    r"^(?:.{1,22}\s*)?(?:조항|항목|규정|사항|문구)?\s*(?:수정|보완|검토|변경)(?:\s*요청)?$"
)


def is_plausible_open_semantic_finding(
    clause_text: str,
    menu_label: str,
    action_text: str,
    reason: str,
    recommended_text: str,
) -> bool:
    """Reject LLM open_semantic false positives on standard lawful/factual clauses or tautological rewrites."""
    orig = re.sub(r"\s+", " ", (clause_text or "")).strip()
    if len(orig) < 8:
        return False

    has_adverse = bool(_ADVERSE_OPEN_RISK_RE.search(orig))
    if not has_adverse:
        # 1. Pure standard-compliance boilerplate or factual condition row
        if _COMPLIANT_STANDARD_ROW_RE.match(orig):
            return False

        # 2. Lawful Labor Standards benchmarks stated cleanly without restrictions
        if "휴게시간" in orig and re.search(r"(?:1\s*시간|60\s*분)", orig):
            return False
        if "근로시간" in orig and "8시간" in orig and "40시간" in orig:
            return False
        if "연차" in orig and re.search(r"80\s*%", orig) and re.search(r"1[5-9]|[2-9]\d", orig):
            return False
        if re.match(r"^(?:월\s*기본급|기본급|급여)\s*[:·]?\s*[\d,]+\s*원", orig):
            return False
        if re.match(r"^(?:•\s*)?(?:지급일|임금\s*지급일)\s*[:·]?\s*매월\s*\d{1,2}\s*일", orig):
            return False

        # 3. Any non-adverse clause with generic/tautological action or circular reasoning is a hallucination
        act_clean = re.sub(r"\s+", " ", (action_text or "")).strip()
        menu_clean = re.sub(r"\s+", " ", (menu_label or "")).strip()
        if _TAUTOLOGY_ACTION_RE.match(act_clean) and (not menu_clean or menu_clean in act_clean):
            return False

        # High lexical overlap between original and recommended text without introducing protection
        orig_toks = set(re.findall(r"[가-힣0-9]{2,}", orig))
        rec_toks = set(re.findall(r"[가-힣0-9]{2,}", recommended_text or ""))
        if orig_toks and rec_toks:
            overlap = len(orig_toks & rec_toks) / max(1, min(len(orig_toks), len(rec_toks)))
            if overlap >= 0.72 and len(orig_toks) <= 8:
                return False

    # 4. Circular reasoning check even if triggered ("법은 1시간 보장인데 본 조항은 1시간으로 제한")
    reason_s = re.sub(r"\s+", " ", (reason or "")).strip()
    if not has_adverse and reason_s:
        for num_unit in ("1시간", "8시간", "40시간", "15일"):
            if num_unit in orig and reason_s.count(num_unit) >= 2:
                return False
        if "제한하고 있" in reason_s and ("휴게시간" in orig or "근로시간" in orig) and not re.search(r"(?:불가|초과|미만|없|단축)", orig):
            return False

    return bool(has_adverse or re.search(r"(?:해지|위반|지연|면책|손해|권리|의무|책임|비밀|전직|영업)", orig))

_LEGACY_DOC_TYPE_ALIAS: dict[str, str] = {
    "lease": "contract.lease",
    "loan": "contract.loan",
    "employment": "contract.employment",
    "other": "common",
}


def refine_doc_type_for_playbook(doc_type_id: str | None, document: str) -> str:
    """Resolve base aliases and specialize family codes (e.g., housing vs commercial lease) from document text."""
    code = _LEGACY_DOC_TYPE_ALIAS.get(doc_type_id or "", doc_type_id or "contract")
    head = (document or "")[:4000]
    if code == "contract.lease":
        if any(tok in head for tok in ("상가건물", "권리금", "상가임대차", "점포", "영업허가")):
            return "contract.lease.commercial"
        if any(tok in head for tok in ("주택", "전세", "아파트", "공동주택", "다세대", "오피스텔", "전입신고", "확정일자")):
            return "contract.lease.housing"
    return code


def _ancestry_chain(db: Session, doc_type_id: str | None) -> list[str]:
    """Return inheritance chain from root ('common') down to specific profile (e.g. ['common','contract','contract.lease','contract.lease.housing'])."""
    code = _LEGACY_DOC_TYPE_ALIAS.get(doc_type_id or "", doc_type_id or "common")
    has_table = db.scalar(text("SELECT to_regclass('document_types') IS NOT NULL"))
    if not has_table:
        return ["common"] if code == "common" else ["common", code]

    parents: dict[str, str | None] = {
        str(r[0]): (str(r[1]) if r[1] is not None else None)
        for r in db.execute(text("SELECT code, parent_code FROM document_types")).fetchall()
    }
    chain_rev: list[str] = []
    cur: str | None = code
    seen: set[str] = set()
    while cur and cur not in seen:
        seen.add(cur)
        if cur in parents:
            chain_rev.append(cur)
        cur = parents.get(cur)
    if "common" not in chain_rev and "common" in parents:
        chain_rev.append("common")
    chain_rev.reverse()
    return chain_rev or ["common"]


def _resolve_rule_verified_refs(db: Session, rule_ids: Sequence[int]) -> dict[int, list[dict[str, Any]]]:
    """Load DB-verified statutory excerpts bound directly to playbook rules."""
    if not rule_ids:
        return {}
    has_refs = db.scalar(text("SELECT to_regclass('playbook_rule_legal_refs') IS NOT NULL"))
    if not has_refs:
        return {}
    rows = db.execute(
        text("""
            SELECT
                r.playbook_rule_id,
                r.statute_label,
                r.ref_role,
                r.legal_segment_id,
                ld.source_type,
                ld.source_id,
                ld.title AS doc_title,
                ls.path AS seg_path,
                ls.heading AS seg_heading,
                ls.text AS seg_text
            FROM playbook_rule_legal_refs r
            LEFT JOIN legal_segments ls ON ls.id = r.legal_segment_id
            LEFT JOIN legal_documents ld ON ld.id = r.legal_document_id
            WHERE r.playbook_rule_id = ANY(:rids)
            ORDER BY r.playbook_rule_id, r.display_order, r.id
        """),
        {"rids": list(rule_ids)},
    ).mappings().all()

    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        rid = int(row["playbook_rule_id"])
        seg_id = row["legal_segment_id"]
        seg_text = str(row["seg_text"] or "").strip()
        if seg_id is None or len(seg_text) < 20:
            continue
        vc = verify_quote(int(seg_id), seg_text[:220], seg_text)
        if vc.verification_status != "verified":
            continue
        doc_title = str(row["doc_title"] or row["statute_label"] or "")
        stype = str(row["source_type"] or "law")
        source_id = str(row["source_id"] or "")
        source_url = (
            f"https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={source_id}"
            if stype == "law" and source_id.isdigit()
            else None
        )
        grouped.setdefault(rid, []).append({
            "segment_id": int(seg_id),
            "source_type": stype,
            "title": doc_title,
            "path": format_legal_path(row["seg_path"], row["seg_heading"]),
            "quote": vc.quote,
            "source_url": source_url,
            "verification_status": vc.verification_status,
            "statute_label": str(row["statute_label"] or doc_title),
        })
    return grouped


def load_effective_playbook(
    db: Session,
    doc_type_id: str | None,
    *,
    role: str = "both",
    document: str = "",
    include_inactive: bool = False,
) -> dict[str, Any]:
    """Load merged standard templates, slots, and legal Playbook rules across document_types inheritance chain."""
    effective_code = refine_doc_type_for_playbook(doc_type_id, document) if document else (
        _LEGACY_DOC_TYPE_ALIAS.get(doc_type_id or "", doc_type_id or "common")
    )
    chain = _ancestry_chain(db, effective_code)
    has_playbook = db.scalar(text("SELECT to_regclass('playbook_rules') IS NOT NULL"))
    if not has_playbook:
        return {
            "effective_doc_type_id": effective_code,
            "chain": chain,
            "templates": [],
            "slots": [],
            "rules": [],
            "rules_by_code": {},
        }

    # 1. Templates
    tmpl_rows = db.execute(
        text("""
            SELECT id, code, document_type_id, title, issuing_authority, legal_basis_statute, standard_version, standard_sections
            FROM standard_templates
            WHERE is_active = true AND document_type_id = ANY(:chain)
            ORDER BY id
        """),
        {"chain": chain},
    ).mappings().all()
    templates = [dict(r) for r in tmpl_rows]

    # 2. Slots (merge parent -> child so child overrides duplicate slot_key)
    slot_rows = db.execute(
        text("""
            SELECT document_type_id, slot_key, label_ko, importance, expected_rule,
                   example_text, missing_alert_ko, fallback_supplement_clause,
                   priority_roles, extract_patterns, exclude_pattern, display_order
            FROM standard_slots
            WHERE is_active = true AND document_type_id = ANY(:chain)
            ORDER BY display_order, id
        """),
        {"chain": chain},
    ).mappings().all()
    chain_rank = {code: i for i, code in enumerate(chain)}
    merged_slots: dict[str, dict[str, Any]] = {}
    for row in sorted(slot_rows, key=lambda r: (chain_rank.get(str(r["document_type_id"]), 0), int(r["display_order"] or 100))):
        merged_slots[str(row["slot_key"])] = dict(row)
    slots = sorted(merged_slots.values(), key=lambda r: int(r.get("display_order") or 100))

    # 3. Playbook rules (filtered cleanly to 'both' + selected role when role != 'both')
    active_filter = "" if include_inactive else "is_active = true AND "
    rule_rows = db.execute(
        text(f"""
            SELECT id, code, document_type_id, applies_to_role, section_category,
                   menu_label, topic_title, severity, standard_baseline,
                   legal_tolerance_json, redline_criteria, contradiction_check_hint,
                   action_title, reason_ko, recommended_clause, fallback_regex, priority, is_active
            FROM playbook_rules
            WHERE {active_filter}document_type_id = ANY(:chain)
            ORDER BY priority, id
        """),
        {"chain": chain},
    ).mappings().all()
    merged_rules: dict[str, dict[str, Any]] = {}
    for row in sorted(rule_rows, key=lambda r: (chain_rank.get(str(r["document_type_id"]), 0), int(r["priority"] or 100))):
        applies_role = str(row["applies_to_role"] or "both")
        if role != "both" and applies_role not in ("both", role):
            # Keep opposite-role rules only if critical mandatory rules? No: filter neatly so tenant doesn't see landlord-only warnings, while 'both' covers common mandatory rules.
            if str(row["document_type_id"]) == "common":
                pass
            elif applies_role != role:
                continue
        merged_rules[str(row["code"])] = dict(row)

    rules = sorted(merged_rules.values(), key=lambda r: (int(r.get("priority") or 100), int(r.get("id") or 0)))
    refs_by_rule = _resolve_rule_verified_refs(db, [int(r["id"]) for r in rules])
    for rule in rules:
        rule["verified_refs"] = refs_by_rule.get(int(rule["id"]), [])

    return {
        "effective_doc_type_id": effective_code,
        "chain": chain,
        "templates": templates,
        "slots": slots,
        "rules": rules,
        "rules_by_code": {str(r["code"]): r for r in rules},
    }


def run_unified_playbook_audit(
    clauses: Sequence[Mapping[str, Any]],
    *,
    role_label: str,
    doc_type_name: str,
    playbook: Mapping[str, Any],
    adapter_cls=QwenAdapter,
    det_contra: Mapping[str, Any] | None = None,
    db_session: Session | None = None,
) -> list[dict[str, Any]]:
    """Run Full-Context Unified AI audit comparing ALL clauses against DB Playbook baselines, cross-clause contradictions, and open traps."""
    substantive = [
        {
            "clause_index": int(c.get("clause_index") or 0),
            "clause_title": str(c.get("title") or ""),
            "text": re.sub(r"\s+", " ", str(c.get("text") or "")).strip()[:520],
        }
        for c in clauses
        if len(str(c.get("text") or "").strip()) >= 16
    ]
    if not substantive:
        return []

    is_local_qwen = getattr(adapter_cls, "provider", None) == "qwen"
    rules_payload = [
        {
            "code": str(r["code"]),
            "topic": str(r["topic_title"])[:100],
            "standard": str(r["standard_baseline"])[:140 if is_local_qwen else 400],
            "tolerance": r.get("legal_tolerance_json") or {},
            "redline": str(r["redline_criteria"])[:160 if is_local_qwen else 420],
            "contradiction_hint": str(r.get("contradiction_check_hint") or "")[:120 if is_local_qwen else 300],
        }
        for r in (playbook.get("rules") or ())
    ]
    rules_by_code: Mapping[str, Mapping[str, Any]] = playbook.get("rules_by_code") or {}
    clause_by_idx = {item["clause_index"]: item for item in substantive}
    full_index = build_compact_clause_index(clauses)
    if is_local_qwen:
        compact_index = [
            {
                "clause_index": it["clause_index"],
                "clause_title": it["clause_title"][:40],
                "topic_tags": it["topic_tags"],
                "key_numbers": it["key_numbers"][:3],
            }
            for it in full_index
        ]
    else:
        compact_index = full_index
    if det_contra is None:
        det_contra = detect_cross_clause_contradictions(clauses)

    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["findings"],
        "properties": {
            "findings": {
                "type": "array",
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "clause_index",
                        "matched_rule_code",
                        "finding_origin",
                        "contradicts_clause_index",
                        "contradiction_type",
                        "severity",
                        "menu_label",
                        "action_text",
                        "reason",
                        "recommended_text",
                        "legal_queries",
                    ],
                    "properties": {
                        "clause_index": {"type": "integer"},
                        "matched_rule_code": {"type": "string", "maxLength": 120},
                        "finding_origin": {
                            "type": "string",
                            "enum": ["playbook_match", "contradiction", "open_semantic"],
                        },
                        "contradicts_clause_index": {"type": "integer"},
                        "contradiction_type": {
                            "type": "string",
                            "enum": ["none", "direct_conflict", "nullification", "override_trap", "asymmetry_or_numeric"],
                        },
                        "severity": {"type": "string", "enum": ["critical", "warn"]},
                        "menu_label": {"type": "string", "minLength": 2, "maxLength": 28},
                        "action_text": {"type": "string", "minLength": 6, "maxLength": 160},
                        "reason": {"type": "string", "minLength": 10, "maxLength": 420},
                        "recommended_text": {"type": "string", "minLength": 10, "maxLength": 480},
                        "legal_queries": {
                            "type": "array",
                            "maxItems": 3,
                            "items": {"type": "string", "minLength": 2, "maxLength": 80},
                        },
                    },
                },
            }
        },
    }

    system_prompt = (
        f"당신은 대한민국 법령과 표준계약서·표준약관 Playbook을 기준으로 '{doc_type_name}' 문서를 전수 감사하는 '{role_label}' 입장 법률 검토 AI입니다.\n"
        "단순 키워드 일치가 아니라 **완곡하거나 우회적으로 표현된 불공정·강행규정 위반·조항 간 모순**을 문맥으로 정확히 판별하세요.\n"
        "검토 규칙:\n"
        "1) playbook_rules에 제시된 각 기준(standard/tolerance/redline)을 모든 조항과 대조해, 표현이 달라도 의미상 위반이면 finding_origin='playbook_match'와 해당 matched_rule_code를 기재하세요.\n"
        "2) 같은 계약서 안의 앞뒤 조항(다른 배치나 별지·특약 포함: document_clause_index·candidate_contradictions 참고)이 서로 모순되거나 한 조항이 다른 조항의 보호장치를 무력화하면 finding_origin='contradiction', contradicts_clause_index(충돌 조항 번호), contradiction_type('nullification'|'direct_conflict'|'override_trap'|'asymmetry_or_numeric')을 기재하세요.\n"
        "3) playbook_rules에 없더라도 권리 포기·일방 변경·면책·위약벌·프라이버시 침해 등 명백한 불공정 요소가 문언에 있는 신종 함정 조항만 finding_origin='open_semantic'(matched_rule_code='')로 보고하세요.\n"
        "4) 단순 조건 표 항목(계약일, 근무장소, 휴게시간 1시간, 1일 8시간/주 40시간, 정상 급여·지급일, 연차 15일 부여, 4대 사회보험 가입, 계약서 교부, 관계법령 준거)이나 균형 잡힌 정상 조항은 **절대 포함하지 마세요**."
    )

    batch_size = 16 if is_local_qwen else 30
    all_findings: list[dict[str, Any]] = []
    seen_keys: set[tuple[int, str]] = set()

    for start in range(0, len(substantive), batch_size):
        chunk = substantive[start : start + batch_size]
        try:
            resp = adapter_cls(
                max_calls=1,
                max_retries=0,
                timeout_seconds=90 if is_local_qwen else 45,
                response_schema=schema,
                max_output_tokens=950 if is_local_qwen else 2000,
            ).generate_json(
                purpose="contract_playbook_audit",
                system_prompt=system_prompt,
                user_prompt=json.dumps(
                    {
                        "document_type": doc_type_name,
                        "role_label": role_label,
                        "playbook_rules": rules_payload,
                        "document_clause_index": compact_index,
                        "candidate_contradictions": det_contra.get("pairs", [])[:10],
                        "clauses": chunk,
                    },
                    ensure_ascii=False,
                ),
                session=db_session,
            )
            parsed = resp.parsed_json if isinstance(resp.parsed_json, Mapping) else extract_json_object(resp.raw_output)
            items = parsed.get("findings") if isinstance(parsed, Mapping) else None
            for raw in (items or ()):
                if not isinstance(raw, Mapping):
                    continue
                cidx = int(raw.get("clause_index") or 0)
                if cidx not in clause_by_idx:
                    continue
                rule_code = str(raw.get("matched_rule_code") or "").strip()
                rule = rules_by_code.get(rule_code)
                origin = str(raw.get("finding_origin") or ("playbook_match" if rule else "open_semantic"))
                if origin not in ("playbook_match", "contradiction", "open_semantic"):
                    origin = "playbook_match" if rule else "open_semantic"
                dedupe_key = (cidx, rule_code or str(raw.get("menu_label") or "")[:12])
                if dedupe_key in seen_keys:
                    continue
                seen_keys.add(dedupe_key)

                contra_idx_raw = int(raw.get("contradicts_clause_index") or 0)
                contra_idx = contra_idx_raw if (contra_idx_raw > 0 and contra_idx_raw != cidx and contra_idx_raw in clause_by_idx) else None
                ctype_raw = str(raw.get("contradiction_type") or "").strip()
                ctype = ctype_raw if (contra_idx and ctype_raw in CONTRADICTION_TYPE_LABELS) else ("direct_conflict" if contra_idx else None)
                contra_clause = clause_by_idx.get(contra_idx) if contra_idx else None

                reason_ai = str(raw.get("reason") or "").strip()
                action_ai = str(raw.get("action_text") or "").strip()
                rec_ai = str(raw.get("recommended_text") or "").strip()
                menu = str((rule["menu_label"] if rule else raw.get("menu_label")) or "불공정 조항").strip()[:24]
                if origin == "open_semantic" and rule is None:
                    if not is_plausible_open_semantic_finding(
                        str(clause_by_idx[cidx].get("text") or ""),
                        menu,
                        action_ai,
                        reason_ai,
                        rec_ai,
                    ):
                        continue
                severity = str((rule["severity"] if rule and rule.get("severity") == "critical" else raw.get("severity")) or "warn")
                if severity not in ("critical", "warn"):
                    severity = "warn"

                all_findings.append({
                    "clause_index": cidx,
                    "playbook_rule_id": int(rule["id"]) if rule else None,
                    "matched_rule_code": rule_code if rule else None,
                    "finding_origin": origin,
                    "contradicts_clause_index": contra_idx,
                    "contradicts_clause_title": str(contra_clause.get("clause_title") or "") if contra_clause else None,
                    "contradicts_quote": str(contra_clause.get("text") or "")[:200] if contra_clause else None,
                    "contradiction_type": ctype,
                    "severity": severity,
                    "menu_label": menu,
                    "action_text": action_ai or (str(rule["action_title"]) if rule else f"{menu} 조항 수정 요청"),
                    "reason": reason_ai or (str(rule["reason_ko"]) if rule else "강행법규 위반 또는 불공정 소지가 있는 조항입니다."),
                    "recommended_text": rec_ai or (str(rule["recommended_clause"]) if rule else ""),
                    "verified_legal_refs": list(rule.get("verified_refs") or ()) if rule else [],
                    "legal_queries": [
                        str(q).strip() for q in (raw.get("legal_queries") or ()) if str(q).strip()
                    ] or ([r["statute_label"] for r in (rule.get("verified_refs") or ())] if rule else [menu]),
                })
        except Exception as exc:
            log.warning("Unified playbook audit failed for batch %s: %s", start, exc)
            continue

    return all_findings
