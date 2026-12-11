"""API routes for Standard Template management, revision history, Playbook rules, and user feedback loop."""
from __future__ import annotations

import json
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from checkon.ai.playbook_engine import load_effective_playbook
from checkon.db import get_db
from checkon.errors import ProblemError

router = APIRouter(prefix="/api/v1/playbooks", tags=["playbooks"])


class TemplateRevisionCreate(BaseModel):
    version_tag: str = Field(min_length=1, max_length=64)
    change_summary: str = Field(min_length=2, max_length=600)
    changed_by: str = Field(default="admin", min_length=1, max_length=64)
    legal_basis_statute: str | None = Field(default=None, max_length=400)


class PlaybookRulePatch(BaseModel):
    severity: Literal["critical", "warn"] | None = None
    redline_criteria: str | None = Field(default=None, min_length=4, max_length=1000)
    recommended_clause: str | None = Field(default=None, min_length=4, max_length=1000)
    is_active: bool | None = None


class PlaybookFeedbackCreate(BaseModel):
    session_id: UUID | None = None
    document_type_id: str | None = Field(default=None, max_length=80)
    playbook_rule_id: int | None = Field(default=None, ge=1)
    clause_index: int | None = Field(default=None, ge=1)
    clause_title: str | None = Field(default=None, max_length=160)
    feedback_kind: Literal["helpful", "false_positive", "missed_trap"]
    user_note: str | None = Field(default=None, max_length=1000)


class PlaybookFeedbackStatusPatch(BaseModel):
    status: Literal["open", "reviewed", "applied"]


@router.get("")
def list_playbooks_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return all standard templates with revision history, document types, rule counts, and feedback stats."""
    has_revs = bool(db.scalar(text("SELECT to_regclass('playbook_template_revisions') IS NOT NULL")))
    has_fb = bool(db.scalar(text("SELECT to_regclass('playbook_feedback') IS NOT NULL")))

    templates_raw = db.execute(
        text("""
            SELECT id, code, document_type_id, title, issuing_authority,
                   legal_basis_statute, standard_version, is_active, updated_at
            FROM standard_templates
            ORDER BY id
        """)
    ).mappings().all()

    revisions_by_tid: dict[int, list[dict[str, Any]]] = {}
    if has_revs:
        for rev in db.execute(
            text("""
                SELECT id, template_id, version_tag, change_summary, changed_by, is_active, created_at
                FROM playbook_template_revisions
                ORDER BY created_at DESC, id DESC
            """)
        ).mappings():
            row = dict(rev)
            if row.get("created_at") is not None:
                row["created_at"] = row["created_at"].isoformat()
            revisions_by_tid.setdefault(int(rev["template_id"]), []).append(row)

    templates: list[dict[str, Any]] = []
    for t in templates_raw:
        td = dict(t)
        if td.get("updated_at") is not None:
            td["updated_at"] = td["updated_at"].isoformat()
        td["revisions"] = revisions_by_tid.get(int(t["id"]), [])
        templates.append(td)

    rule_counts = {
        str(r["document_type_id"]): int(r["cnt"])
        for r in db.execute(
            text("SELECT document_type_id, count(*) AS cnt FROM playbook_rules WHERE is_active = true GROUP BY document_type_id")
        ).mappings()
    }
    slot_counts = {
        str(r["document_type_id"]): int(r["cnt"])
        for r in db.execute(
            text("SELECT document_type_id, count(*) AS cnt FROM standard_slots WHERE is_active = true GROUP BY document_type_id")
        ).mappings()
    }
    doc_types = [
        dict(r)
        for r in db.execute(
            text("""
                SELECT code, name, parent_code, default_role
                FROM document_types
                WHERE code NOT IN ('employment', 'lease', 'loan')
                ORDER BY code
            """)
        ).mappings()
    ]

    feedback_summary = {"open": 0, "reviewed": 0, "applied": 0, "false_positive": 0, "missed_trap": 0, "helpful": 0}
    if has_fb:
        for r in db.execute(text("SELECT status, count(*) AS cnt FROM playbook_feedback GROUP BY status")).mappings():
            if r["status"] in feedback_summary:
                feedback_summary[str(r["status"])] = int(r["cnt"])
        for r in db.execute(text("SELECT feedback_kind, count(*) AS cnt FROM playbook_feedback GROUP BY feedback_kind")).mappings():
            if r["feedback_kind"] in feedback_summary:
                feedback_summary[str(r["feedback_kind"])] = int(r["cnt"])

    return {
        "templates": templates,
        "document_types": doc_types,
        "rule_counts_by_type": rule_counts,
        "slot_counts_by_type": slot_counts,
        "total_rules": sum(rule_counts.values()),
        "total_slots": sum(slot_counts.values()),
        "feedback_summary": feedback_summary,
    }


@router.get("/feedback")
def list_playbook_feedback(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List submitted false-positive / missed-trap / helpful feedback entries."""
    if not db.scalar(text("SELECT to_regclass('playbook_feedback') IS NOT NULL")):
        return {"items": []}
    where = "WHERE pf.status = :st" if status else ""
    params: dict[str, Any] = {"lim": limit}
    if status:
        params["st"] = status
    rows_out = db.execute(
        text(f"""
            SELECT pf.id, pf.session_id, pf.document_type_id, pf.playbook_rule_id,
                   pf.clause_index, pf.clause_title, pf.feedback_kind, pf.user_note,
                   pf.status, pf.created_at, pr.code AS rule_code, pr.menu_label AS rule_menu
            FROM playbook_feedback pf
            LEFT JOIN playbook_rules pr ON pf.playbook_rule_id = pr.id
            {where}
            ORDER BY pf.created_at DESC, pf.id DESC
            LIMIT :lim
        """),
        params,
    ).mappings().all()
    items = []
    for r in rows_out:
        d = dict(r)
        if d.get("session_id") is not None:
            d["session_id"] = str(d["session_id"])
        if d.get("created_at") is not None:
            d["created_at"] = d["created_at"].isoformat()
        items.append(d)
    return {"items": items}


@router.post("/feedback", status_code=201)
def create_playbook_feedback(body: PlaybookFeedbackCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Record user feedback (helpful / false_positive / missed_trap) on clause reviews or Playbook rules."""
    if not db.scalar(text("SELECT to_regclass('playbook_feedback') IS NOT NULL")):
        raise ProblemError(status=503, code="feedback_unavailable", detail="피드백 테이블이 준비되지 않았습니다.")

    valid_rule_id = body.playbook_rule_id
    if valid_rule_id is not None:
        exists = db.scalar(text("SELECT id FROM playbook_rules WHERE id=:id"), {"id": valid_rule_id})
        if not exists:
            valid_rule_id = None

    valid_dt = body.document_type_id
    if valid_dt:
        exists_dt = db.scalar(text("SELECT code FROM document_types WHERE code=:c"), {"c": valid_dt})
        if not exists_dt:
            valid_dt = None

    fb_id = db.scalar(
        text("""
            INSERT INTO playbook_feedback
                (session_id, document_type_id, playbook_rule_id, clause_index, clause_title, feedback_kind, user_note, status)
            VALUES
                (:sid, :dt, :rid, :cidx, :ctitle, :kind, :note, 'open')
            RETURNING id
        """),
        {
            "sid": body.session_id,
            "dt": valid_dt,
            "rid": valid_rule_id,
            "cidx": body.clause_index,
            "ctitle": body.clause_title,
            "kind": body.feedback_kind,
            "note": body.user_note,
        },
    )
    db.commit()
    return {"feedback_id": int(fb_id), "feedback_kind": body.feedback_kind, "status": "open"}


@router.patch("/feedback/{feedback_id}")
def patch_playbook_feedback(
    feedback_id: int,
    body: PlaybookFeedbackStatusPatch,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    updated = db.scalar(
        text("UPDATE playbook_feedback SET status=:st WHERE id=:id RETURNING id"),
        {"st": body.status, "id": feedback_id},
    )
    if not updated:
        raise ProblemError(status=404, code="feedback_not_found", detail="피드백 항목을 찾을 수 없습니다.")
    db.commit()
    return {"id": int(updated), "status": body.status}


@router.post("/templates/{template_id}/revisions", status_code=201)
def add_template_revision(
    template_id: int,
    body: TemplateRevisionCreate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Record a new standard template revision and update current standard_version."""
    exists = db.scalar(text("SELECT id FROM standard_templates WHERE id=:id"), {"id": template_id})
    if not exists:
        raise ProblemError(status=404, code="template_not_found", detail="표준 양식을 찾을 수 없습니다.")

    rev_id = db.scalar(
        text("""
            INSERT INTO playbook_template_revisions (template_id, version_tag, change_summary, changed_by, is_active)
            VALUES (:tid, :ver, :sum, :by, true)
            RETURNING id
        """),
        {"tid": template_id, "ver": body.version_tag, "sum": body.change_summary, "by": body.changed_by},
    )
    if body.legal_basis_statute:
        db.execute(
            text("""
                UPDATE standard_templates
                SET standard_version=:ver, legal_basis_statute=:law, updated_at=now()
                WHERE id=:tid
            """),
            {"ver": body.version_tag, "law": body.legal_basis_statute, "tid": template_id},
        )
    else:
        db.execute(
            text("UPDATE standard_templates SET standard_version=:ver, updated_at=now() WHERE id=:tid"),
            {"ver": body.version_tag, "tid": template_id},
        )
    db.commit()
    return {"revision_id": int(rev_id), "template_id": template_id, "version_tag": body.version_tag}


@router.patch("/rules/{rule_id}")
def update_playbook_rule(rule_id: int, body: PlaybookRulePatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Update Playbook rule severity, redline, recommended clause, or active flag."""
    cur = db.execute(text("SELECT id FROM playbook_rules WHERE id=:id"), {"id": rule_id}).first()
    if not cur:
        raise ProblemError(status=404, code="rule_not_found", detail="Playbook 규칙을 찾을 수 없습니다.")
    sets = ["updated_at = now()"]
    params: dict[str, Any] = {"id": rule_id}
    if body.severity is not None:
        sets.append("severity = :sev")
        params["sev"] = body.severity
    if body.redline_criteria is not None:
        sets.append("redline_criteria = :red")
        params["red"] = body.redline_criteria
    if body.recommended_clause is not None:
        sets.append("recommended_clause = :rec")
        params["rec"] = body.recommended_clause
    if body.is_active is not None:
        sets.append("is_active = :act")
        params["act"] = body.is_active

    db.execute(text(f"UPDATE playbook_rules SET {', '.join(sets)} WHERE id=:id"), params)
    db.commit()
    row = db.execute(
        text("SELECT id, code, document_type_id, severity, is_active FROM playbook_rules WHERE id=:id"),
        {"id": rule_id},
    ).mappings().first()
    return dict(row) if row else {"id": rule_id}


@router.get("/{doc_type_id}")
def get_effective_playbook_detail(doc_type_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return inherited templates, slots, rules, verified statutory refs, and rule feedback counts."""
    pb = load_effective_playbook(db, doc_type_id, role="both", include_inactive=True)
    for slot in pb["slots"]:
        slot.setdefault("label", slot.get("label_ko") or slot.get("slot_key"))
        slot.setdefault("default_example", slot.get("example_text"))
    rule_ids = [int(r["id"]) for r in pb["rules"] if r.get("id") is not None]
    fb_by_rule: dict[int, dict[str, int]] = {}
    if rule_ids and db.scalar(text("SELECT to_regclass('playbook_feedback') IS NOT NULL")):
        for r in db.execute(
            text("""
                SELECT playbook_rule_id, feedback_kind, count(*) AS cnt
                FROM playbook_feedback
                WHERE playbook_rule_id = ANY(:ids)
                GROUP BY playbook_rule_id, feedback_kind
            """),
            {"ids": rule_ids},
        ).mappings():
            rid = int(r["playbook_rule_id"])
            fb_by_rule.setdefault(rid, {})[str(r["feedback_kind"])] = int(r["cnt"])
    for rule in pb["rules"]:
        rule["target_role"] = rule.get("applies_to_role") or "both"
        rule["is_active"] = bool(rule.get("is_active", True))
        rule["feedback_counts"] = fb_by_rule.get(int(rule["id"]), {})
    return pb
