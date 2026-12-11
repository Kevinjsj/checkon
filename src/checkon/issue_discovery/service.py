"""Service orchestration for W5/P4 issue discovery, persistence, and fail-closed gating."""
from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from checkon.issue_discovery.card_gate import validate_card
from checkon.issue_discovery.domain_config import (
    ATTRIBUTION_NOTICE,
    _detect_emergency,
    _has_issue_tables,
    _load_enabled_sources,
    _load_expert_resources,
    _load_ui_labels,
    get_ui_config,
    infer_domain_3stage,
    issue_fallback_payload,
)
from checkon.issue_discovery.engine import (
    assemble_catalog_cards,
    assemble_related_rules,
    crosscheck_segments,
    snapshot_cards,
)
from checkon.issue_discovery.local_extract import VERSION as EXTRACTOR_VERSION
from checkon.issue_discovery.local_extract import extract_facts
from checkon.issue_discovery.matching import ENGINE_VERSION
from checkon.settings import get_settings


def _persist_facts(
    db: Session,
    *,
    analysis_id: int,
    source_kind: str,
    source_id: int,
    facts: tuple[dict[str, Any], ...],
    extractor_version: str,
    lexicon_by_norm: dict[str, int],
    force_inferred: bool = False,
) -> list[dict[str, Any]]:
    persisted: list[dict[str, Any]] = []
    for fact in facts:
        norm = "".join(str(fact.get("object_text") or "").split())
        lex_ids = [lexicon_by_norm[norm]] if norm in lexicon_by_norm else []
        certainty = "inferred" if force_inferred else fact["certainty"]
        row = db.execute(
            text("""
                INSERT INTO case_facts
                  (analysis_id, action_type, object_text, object_char_start, object_char_end,
                   object_lexicon_ids, value_text, value_num, unit, value_date, date_raw, date_status,
                   polarity, attribution, certainty, conflict_group, source_kind, source_id,
                   char_start, char_end, quote_sha256, extractor_version)
                VALUES
                  (:analysis_id, :action_type, :object_text, :object_char_start, :object_char_end,
                   CAST(:lex_ids AS bigint[]), :value_text, :value_num, :unit, :value_date, :date_raw, :date_status,
                   :polarity, :attribution, :certainty, :conflict_group, :source_kind, :source_id,
                   :char_start, :char_end, :quote_sha256, :extractor_version)
                RETURNING *
            """),
            {
                **fact,
                "analysis_id": analysis_id,
                "lex_ids": lex_ids,
                "certainty": certainty,
                "conflict_group": fact.get("conflict_group"),
                "source_kind": source_kind,
                "source_id": source_id,
                "extractor_version": extractor_version,
            },
        ).mappings().first()
        if row:
            persisted.append(dict(row))
    return persisted


def _build_basis_rows(db: Session, issue_ids: list[int]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    if not issue_ids:
        return [], {}
    rows = db.execute(
        text("""
            SELECT b.id, b.issue_id, b.basis_kind, b.segment_id, b.role, b.quote_start, b.quote_end,
                   s.text, s.heading, s.path, v.effective_date, v.promulgated_date,
                   d.id AS document_id, d.title, d.metadata,
                   a.article_no, a.article_branch, a.paragraph_no, a.article_title
            FROM issue_bases b
            JOIN legal_segments s ON s.id = b.segment_id
            JOIN legal_versions v ON v.id = s.version_id
            JOIN legal_documents d ON d.id = v.document_id
            LEFT JOIN law_article_index a ON a.segment_id = s.id AND a.index_status='ok'
            WHERE b.issue_id = ANY(:ids)
            ORDER BY b.issue_id, b.id
        """),
        {"ids": issue_ids},
    ).mappings().all()
    basis_rows: list[dict[str, Any]] = []
    segments: dict[str, str] = {}
    for r in rows:
        seg_id = str(r["segment_id"])
        segments[seg_id] = str(r["text"])
        meta_json = r["metadata"] or {}
        kind = r["basis_kind"]
        if kind == "law":
            meta = {
                "law_name": r["title"] or "",
                "law_type": str(meta_json.get("law_type") or "법령"),
                "article": {
                    "no": int(r["article_no"] or 1),
                    "branch": r["article_branch"],
                    "paragraph": r["paragraph_no"],
                    "title": r["article_title"],
                },
                "effective_date": r["effective_date"].isoformat() if r["effective_date"] else None,
                "promulgated_date": r["promulgated_date"].isoformat() if r["promulgated_date"] else None,
                "scope_note": "current_version_only",
            }
        elif kind == "easylaw":
            meta = {
                "collection_method": meta_json.get("collection_method"),
                "title": r["title"] or "",
                "section_heading": r["heading"],
                "attribution": ATTRIBUTION_NOTICE,
                "source_notice": meta_json.get("source_url"),
            }
        else:
            meta = {
                "case_number": str(meta_json.get("case_number") or ""),
                "court_name": str(meta_json.get("court_name") or ""),
                "court_tier": meta_json.get("court_tier"),
                "decision_date": meta_json.get("decision_date"),
                "date_status": str(meta_json.get("date_status") or "missing"),
                "segment_kind": "summary",
            }
        basis_rows.append(
            {
                "id": r["id"],
                "issue_id": r["issue_id"],
                "basis_kind": kind,
                "segment_id": r["segment_id"],
                "document_id": r["document_id"],
                "role": r["role"],
                "quote_start": r["quote_start"],
                "quote_end": r["quote_end"],
                "metadata": meta,
            }
        )
    return basis_rows, segments


def _enrich_and_revalidate(
    db: Session,
    cards: tuple[dict[str, Any], ...],
    *,
    triggers: list[dict[str, Any]],
    action_labels: dict[str, str],
    questions: list[dict[str, Any]],
    actions_rows: list[dict[str, Any]],
    segments: dict[str, str],
    enabled_sources: set[str],
    domain_policies: dict[str, dict[str, Any]],
    role_labels: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    trig_by_id = {str(t["id"]): t for t in triggers}
    q_by_key = {
        (str(q["issue_id"]), str(q["trigger_id"])): q["question_text"]
        for q in questions
        if q.get("trigger_id") is not None
    }
    act_by_issue: dict[str, list[dict[str, Any]]] = {}
    for row in actions_rows:
        act_by_issue.setdefault(str(row["issue_id"]), []).append(row)

    accepted: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []

    for card in cards:
        issue_id = str(card["card_id"])
        for slot in card.get("trigger_slots") or []:
            tr = trig_by_id.get(str(slot["slot_id"]))
            if tr:
                slot["label"] = {
                    "action": action_labels.get(tr["action_type"], tr["action_type"]),
                    "object": tr.get("object_term"),
                }
        for missing in card.get("missing") or []:
            q = q_by_key.get((issue_id, str(missing["slot_id"])))
            if q:
                missing["question"] = q

        basis_ref_by_seg = {str(b["segment_id"]): str(b["ref_id"]) for b in card.get("basis") or []}
        card_actions = []
        for row in act_by_issue.get(issue_id, []):
            ref_id = basis_ref_by_seg.get(str(row["basis_segment_id"]))
            if ref_id:
                card_actions.append(
                    {
                        "seq": int(row["seq"]),
                        "text": row["action_text"],
                        "authority": row.get("authority_text"),
                        "deadline_text": row.get("deadline_text"),
                        "basis_ref_id": ref_id,
                    }
                )
        card["actions"] = card_actions

        card_domains = [d["code"] for d in (card.get("issue") or {}).get("domains") or []]
        banned: list[str] = []
        limits: list[dict[str, Any]] = []
        seen_limit_codes: set[str] = set()
        force_expert = False
        for dc in card_domains:
            pol = domain_policies.get(dc) or {}
            banned.extend(pol.get("banned_phrases") or ())
            if pol.get("force_expert_link"):
                force_expert = True
            if pol.get("require_basis_date") and "law_version_may_differ" not in seen_limit_codes:
                seen_limit_codes.add("law_version_may_differ")
                limits.append(
                    {
                        "code": "law_version_may_differ",
                        "text": "사건 당시 적용 법령을 별도로 확인해 주세요.",
                        "level": "info",
                        "ref_id": None,
                    }
                )
        if any(dc in ("tax", "admin") for dc in card_domains) and "admin_interpretation_not_included" not in seen_limit_codes:
            limits.append(
                {
                    "code": "admin_interpretation_not_included",
                    "text": "행정 해석은 검색 범위에 포함되지 않습니다.",
                    "level": "info",
                    "ref_id": None,
                }
            )
        card["limits"] = limits
        if force_expert:
            hint = card.setdefault("expert_hint", {"show": False, "reasons": []})
            hint["show"] = True
            if "policy_forced" not in hint["reasons"]:
                hint["reasons"].append("policy_forced")
        persp = card.get("perspective") or {}
        if persp.get("role_code"):
            persp["label"] = role_labels.get(persp["role_code"], persp["role_code"])

        failures = validate_card(
            card,
            segment_texts=segments,
            enabled_sources=enabled_sources,
            forbidden_phrases=tuple(banned),
        )
        if failures:
            suppressed.append({"issue_id": issue_id, "reason": "gate_rejected", "checks": failures})
            continue
        accepted.append(card)
    return accepted, suppressed


def _related_rules_fallback(
    db: Session,
    *,
    summary_segment_ids: list[int],
    enabled_sources: set[str],
    max_cards: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not summary_segment_ids or "law" not in enabled_sources:
        return [], []
    rows = db.execute(
        text("""
            SELECT s.id AS segment_id, s.text, v.effective_date, v.promulgated_date,
                   d.id AS document_id, d.title, d.metadata,
                   a.article_no, a.article_branch, a.paragraph_no, a.article_title
            FROM legal_segments s
            JOIN legal_versions v ON v.id = s.version_id
            JOIN legal_documents d ON d.id = v.document_id
            JOIN law_article_index a ON a.segment_id = s.id AND a.index_status='ok'
            WHERE d.source_type='law' AND s.id = ANY(:ids)
            ORDER BY s.id
            LIMIT :lim
        """),
        {"ids": summary_segment_ids, "lim": max_cards},
    ).mappings().all()
    if not rows:
        return [], []
    hits = [{"segment_id": r["segment_id"]} for r in rows]
    # Caller already verified summary citations against exact legal segments.
    judgments = [{"segment_id": r["segment_id"], "verdict": "yes"} for r in rows]
    segments = {str(r["segment_id"]): str(r["text"]) for r in rows}
    basis_rows = [
        {
            "id": f"ret-{r['segment_id']}",
            "basis_kind": "law",
            "segment_id": r["segment_id"],
            "document_id": r["document_id"],
            "role": "primary",
            "quote_start": 0,
            "quote_end": len(r["text"]),
            "metadata": {
                "law_name": r["title"] or "",
                "law_type": str((r["metadata"] or {}).get("law_type") or "법령"),
                "article": {
                    "no": int(r["article_no"] or 1),
                    "branch": r["article_branch"],
                    "paragraph": r["paragraph_no"],
                    "title": r["article_title"],
                },
                "effective_date": r["effective_date"].isoformat() if r["effective_date"] else None,
                "promulgated_date": r["promulgated_date"].isoformat() if r["promulgated_date"] else None,
                "scope_note": "current_version_only",
            },
        }
        for r in rows
    ]
    out = assemble_related_rules(
        hits=hits,
        judgments=judgments,
        basis_rows=basis_rows,
        segments=segments,
        enabled_sources=enabled_sources,
        max_cards=max_cards,
    )
    return list(out.cards), list(out.suppressed)


def run_issue_discovery(
    db: Session,
    *,
    session_id: UUID,
    turn_no: int,
    analysis_id: int,
    question_text: str,
    document_text: str = "",
    document_quality: str = "high",
    user_role: str | None = None,
    domain_hint: str | None = None,
    summary_segment_ids: list[int] | None = None,
    reuse_facts: bool = False,
    role_labels: dict[str, str] | None = None,
    explicit_life_domain: str | None = None,
    explicit_domain_code: str | None = None,
) -> dict[str, Any]:
    """Execute fail-closed issue discovery, fact storage, matching, and crosscheck."""
    if not _has_issue_tables(db):
        return issue_fallback_payload(reason="schema_not_ready")

    ui_labels = _load_ui_labels(db)
    combined_input = "\n".join(p for p in (question_text, document_text) if p and p.strip())
    emergency_banner = _detect_emergency(db, combined_input)
    hint_domains = {domain_hint} if domain_hint else set()
    expert_resources = _load_expert_resources(db, hint_domains)
    enabled_sources = _load_enabled_sources(db)

    t1_catalog = [
        dict(r)
        for r in db.execute(
            text("""
                SELECT id, issue_code, revision, tier, title, description, domain_codes,
                       severity, deadline_kind, expert_required, status
                FROM issue_catalog
                WHERE status IN ('approved', 'auto_verified') AND pdf_dependent=false AND tier='T1'
                ORDER BY id
            """)
        ).mappings().all()
    ]
    total_verified = int(
        db.scalar(
            text(
                "SELECT count(*) FROM issue_catalog "
                "WHERE status IN ('approved', 'auto_verified') AND pdf_dependent=false"
            )
        )
        or 0
    )
    if total_verified == 0:
        return issue_fallback_payload(
            reason="verified_path_not_ready",
            ui_labels=ui_labels,
            emergency_banner=emergency_banner,
            expert_resources=expert_resources,
        )

    actions_rows = db.execute(
        text("SELECT code, label_ko, description FROM fact_action_types WHERE is_active")
    ).all()
    action_labels = {str(code): str(lbl) for code, lbl, _ in actions_rows}
    action_descriptions = {str(code): str(desc) for code, _, desc in actions_rows}

    lex_rows = db.execute(
        text("""
            SELECT id, term, term_norm FROM object_lexicon
            WHERE is_active AND length(term) BETWEEN 1 AND 100 AND position(term in :src) > 0
            ORDER BY length(term) DESC, id LIMIT 80
        """),
        {"src": combined_input},
    ).all()
    allowed_objects = {str(t) for _, t, _ in lex_rows}
    lexicon_by_norm = {str(tn): int(lid) for lid, _, tn in lex_rows}
    params = dict(
        db.execute(
            text(
                "SELECT key, value_json FROM engine_parameters "
                "WHERE key IN ('extract_window_sentences','extract_consistency_enabled')"
            )
        ).all()
    )

    facts: list[dict[str, Any]] = []
    facts_reused = False
    extractor_notes: tuple[str, ...] = ()
    if reuse_facts:
        prev_facts = db.execute(
            text("""
                SELECT cf.* FROM case_facts cf
                JOIN assistant_turn_analyses ata ON ata.analysis_id = cf.analysis_id
                WHERE ata.session_id = :sid AND cf.analysis_id <> :aid
                ORDER BY ata.turn_no DESC, cf.id ASC
            """),
            {"sid": session_id, "aid": analysis_id},
        ).mappings().all()
        if prev_facts:
            facts = [dict(r) for r in prev_facts]
            facts_reused = True

    if not facts:
        win = int(params.get("extract_window_sentences", 40))
        cons = bool(params.get("extract_consistency_enabled", True))
        if question_text.strip():
            q_graph = asyncio.run(
                extract_facts(
                    question_text,
                    action_descriptions=action_descriptions,
                    allowed_objects=allowed_objects,
                    window_sentences=win,
                    consistency=cons,
                    quality="native",
                    document=False,
                )
            )
            extractor_notes = q_graph.notes
            facts.extend(
                _persist_facts(
                    db,
                    analysis_id=analysis_id,
                    source_kind="turn",
                    source_id=turn_no,
                    facts=q_graph.facts,
                    extractor_version=q_graph.extractor_version,
                    lexicon_by_norm=lexicon_by_norm,
                    force_inferred=False,
                )
            )
        if document_text.strip():
            d_graph = asyncio.run(
                extract_facts(
                    document_text,
                    action_descriptions=action_descriptions,
                    allowed_objects=allowed_objects,
                    window_sentences=win,
                    consistency=False,
                    quality="low" if document_quality == "low" else "native",
                    document=True,
                    document_term_limit=20,
                )
            )
            facts.extend(
                _persist_facts(
                    db,
                    analysis_id=analysis_id,
                    source_kind="document",
                    source_id=turn_no,
                    facts=d_graph.facts,
                    extractor_version=d_graph.extractor_version,
                    lexicon_by_norm=lexicon_by_norm,
                    force_inferred=(document_quality == "low"),
                )
            )

    domain_policies = {
        str(r["domain_code"]): dict(r)
        for r in db.execute(text("SELECT * FROM domain_policies")).mappings().all()
    }
    all_banned = tuple(
        p for pol in domain_policies.values() for p in (pol.get("banned_phrases") or ())
    )

    t1_ids = [int(item["id"]) for item in t1_catalog]
    triggers = (
        [
            dict(r)
            for r in db.execute(
                text("SELECT * FROM issue_triggers WHERE issue_id = ANY(:ids) ORDER BY id"),
                {"ids": t1_ids},
            ).mappings().all()
        ]
        if t1_ids
        else []
    )
    questions = (
        [
            dict(r)
            for r in db.execute(
                text("SELECT * FROM issue_questions WHERE issue_id = ANY(:ids) ORDER BY priority, id"),
                {"ids": t1_ids},
            ).mappings().all()
        ]
        if t1_ids
        else []
    )
    action_rows = (
        [
            dict(r)
            for r in db.execute(
                text("SELECT * FROM issue_actions WHERE issue_id = ANY(:ids) ORDER BY seq, id"),
                {"ids": t1_ids},
            ).mappings().all()
        ]
        if t1_ids
        else []
    )
    basis_rows, segments = _build_basis_rows(db, t1_ids)

    raw_out = assemble_catalog_cards(
        catalog=t1_catalog,
        triggers=triggers,
        basis_rows=basis_rows,
        facts=facts,
        segments=segments,
        enabled_sources=enabled_sources,
        user_role=None if user_role == "both" else user_role,
        core_max=5,
        folded_max=10,
        forbidden_phrases=all_banned,
    )
    cards, suppressed = _enrich_and_revalidate(
        db,
        raw_out.cards,
        triggers=triggers,
        action_labels=action_labels,
        questions=questions,
        actions_rows=action_rows,
        segments=segments,
        enabled_sources=enabled_sources,
        domain_policies=domain_policies,
        role_labels=role_labels or {},
    )
    suppressed = list(raw_out.suppressed) + suppressed

    if not cards and summary_segment_ids:
        rel_cards, rel_supp = _related_rules_fallback(
            db,
            summary_segment_ids=summary_segment_ids,
            enabled_sources=enabled_sources,
            max_cards=3,
        )
        cards.extend(rel_cards)
        suppressed.extend(rel_supp)

    # Persist issue_matches (and assign DB match_id to emitted cards for feedback API)
    for card in cards:
        seg_ids = [int(b["segment_id"]) for b in card.get("basis") or []]
        iid = int(card["card_id"]) if str(card["card_id"]).isdigit() else None
        level = (
            "full"
            if card["grade"] == "A"
            else "relevance"
            if card["source"] in ("catalog_t2", "retrieval")
            else "partial"
        )
        match_id = db.scalar(
            text("""
                INSERT INTO issue_matches
                  (analysis_id, source, issue_id, basis_segment_ids, match_level, grade,
                   suppressed_reason, rank_key, match_report, engine_version)
                VALUES
                  (:aid, :src, :iid, CAST(:segs AS bigint[]), :lvl, :grd,
                   NULL, CAST(:rk AS jsonb), CAST(:rep AS jsonb), :ev)
                RETURNING id
            """),
            {
                "aid": analysis_id,
                "src": card["source"],
                "iid": iid,
                "segs": seg_ids,
                "lvl": level,
                "grd": card["grade"],
                "rk": json.dumps(card.get("display") or {}),
                "rep": json.dumps(
                    {
                        "card_id": card["card_id"],
                        "grade_reasons": card.get("grade_reasons"),
                        "trigger_slots": card.get("trigger_slots"),
                    },
                    ensure_ascii=False,
                ),
                "ev": ENGINE_VERSION,
            },
        )
        card["match_id"] = str(match_id)

    for item in suppressed:
        if item.get("reason") in ("contradicted", "gate_rejected", "source_disabled_primary"):
            iid = int(item["issue_id"]) if str(item.get("issue_id", "")).isdigit() else None
            db.execute(
                text("""
                    INSERT INTO issue_matches
                      (analysis_id, source, issue_id, basis_segment_ids, match_level, grade,
                       suppressed_reason, rank_key, match_report, engine_version)
                    VALUES
                      (:aid, 'catalog_t1', :iid, '{}', 'relevance', NULL,
                       :reason, '{}'::jsonb, CAST(:rep AS jsonb), :ev)
                """),
                {
                    "aid": analysis_id,
                    "iid": iid,
                    "reason": str(item["reason"])[:24],
                    "rep": json.dumps(item, ensure_ascii=False),
                    "ev": ENGINE_VERSION,
                },
            )

    # Crosscheck card primary segments vs summary citations if enabled
    crosscheck_enabled = db.scalar(
        text("SELECT enabled FROM feature_flags WHERE key='crosscheck_enabled'")
    )
    if crosscheck_enabled and summary_segment_ids is not None:
        summary_ids_str = [str(s) for s in summary_segment_ids]
        cc = crosscheck_segments(cards, summary_ids_str)
        card_seg_ints = sorted({int(b["segment_id"]) for c in cards for b in c.get("basis") or [] if b.get("role") == "primary"})
        union_len = len(set(card_seg_ints) | set(summary_segment_ids))
        agreement = Decimal(len(cc["shared"])) / Decimal(union_len) if union_len else Decimal("1")
        db.execute(
            text("""
                INSERT INTO crosscheck_results
                  (analysis_id, card_segment_ids, summary_segment_ids, only_card, only_summary, agreement, engine_version)
                VALUES
                  (:aid, CAST(:cs AS bigint[]), CAST(:ss AS bigint[]), CAST(:oc AS bigint[]), CAST(:os AS bigint[]), :ag, :ev)
            """),
            {
                "aid": analysis_id,
                "cs": card_seg_ints,
                "ss": list(summary_segment_ids),
                "oc": [int(x) for x in cc["cards_only"]],
                "os": [int(x) for x in cc["summary_only"]],
                "ag": agreement,
                "ev": ENGINE_VERSION,
            },
        )

    folded = [c for c in cards if (c.get("display") or {}).get("section") == "folded"]
    matched_domains = {
        d["code"]
        for c in cards
        for d in (c.get("issue") or {}).get("domains") or []
    } | hint_domains
    if matched_domains:
        expert_resources = _load_expert_resources(db, matched_domains)

    # Mark sensitive domains cleanly on internal analysis metadata
    sensitive = any((domain_policies.get(d) or {}).get("is_sensitive") for d in matched_domains)
    if sensitive:
        db.execute(
            text("""
                UPDATE analyses
                SET input_data = coalesce(input_data, '{}'::jsonb) || '{"sensitive_domain": true}'::jsonb
                WHERE id = :aid
            """),
            {"aid": analysis_id},
        )

    status = "ready" if cards else ("degraded" if "local_model_unavailable_or_invalid" in extractor_notes else "empty")
    domain_summary = infer_domain_3stage(
        db,
        combined_text=combined_input,
        document_type_id=domain_hint,
        effective_domain=domain_hint,
        facts=facts,
        cards=cards,
        explicit_life_domain=explicit_life_domain,
        explicit_domain_code=explicit_domain_code,
    )
    payload: dict[str, Any] = {
        "issue_cards": cards,
        "folded_cards": folded,
        "ui_labels": ui_labels,
        "understood_domain": domain_summary,
        "issue_discovery": {
            "status": status,
            "engine_version": ENGINE_VERSION,
            "extractor_version": EXTRACTOR_VERSION,
            "fact_count": len(facts),
            "facts_reused": facts_reused,
            "core_count": sum(1 for c in cards if (c.get("display") or {}).get("section") == "core"),
            "folded_count": len(folded),
            "suppressed": suppressed,
            "sensitive_domain": sensitive,
            "sanitized_snapshot": snapshot_cards(cards) if cards else [],
        },
    }
    if emergency_banner:
        payload["emergency_banner"] = emergency_banner
    if expert_resources and (
        any((c.get("expert_hint") or {}).get("show") for c in cards) or emergency_banner or sensitive
    ):
        payload["expert_resources"] = expert_resources
    return payload
