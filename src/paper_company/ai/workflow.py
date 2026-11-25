"""LangGraph 기반 3단계 AI 분석 워크플로우 (A → 확인 → B → C → 인용 검증 → D).

원칙 (v2.0 10장, 11장, 14장, 16장):
- A(요청 이해): 약관 유형·이용 목적·우려 사항 구조화, 불명확 시 waiting_user로 중단.
- B(쟁점·검색 계획): 쟁점 후보 도출 후 법령(law) → 판례(prec) → 사례(case) 순서 검색.
- C(근거 분석): 찬성·반대·예외·한계 정리, 근거 없는 단정 금지.
- 코드 기반 인용 검증: DB 원문과 대조해 verified / ambiguous / rejected 판정.
- D(결과 검토): 누락·과장·근거 부족 점검. 단, D approve만으로 게시 허용하지 않으며 코드 검증 통과 필수.
- 로그·이벤트에 약관 원문·사용자 입력 원문·비밀값 기록 금지.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paper_company.ai.citation_verifier import (
    VerifiedCitation,
    evaluate_finding_publishability,
    verify_quote,
)
from paper_company.ai.provider import create_adapter
from paper_company.ai.qwen_adapter import ModelAdapter
from paper_company.ai.retriever import LegalRetriever, SearchHit
from paper_company.logging_config import get_logger
from paper_company.models import (
    Analysis,
    AnalysisRun,
    Citation,
    Evidence,
    Finding,
    Issue,
    JobCommand,
    LegalSegment,
    RunEvent,
)
from paper_company.settings import get_settings

log = get_logger("ai.workflow")

_MAX_TERMS_PROMPT_CHARS = 6000
_MAX_SEGMENT_PROMPT_CHARS = 1800
_DISCLAIMER_TEXT = (
    "본 분석 결과는 입력된 약관과 검색된 법령·판례 근거를 구조화한 참고 자료이며, "
    "법률 자문이나 적법성 보증이 아닙니다."
)


class AnalysisState(TypedDict, total=False):
    analysis_id: int
    run_id: int
    job_id: int | None
    terms_text: str
    purpose_text: str
    user_concerns: str
    confirmed_understanding: dict[str, Any] | None
    max_research_rounds: int
    research_round: int

    current_step: str
    understanding: dict[str, Any]
    needs_confirmation: bool
    confirmation_questions: list[str]

    planned_issues: list[dict[str, Any]]
    issue_ids_by_code: dict[str, int]
    evidence_by_issue: dict[str, list[dict[str, Any]]]

    draft_findings: list[dict[str, Any]]
    verified_by_issue: dict[str, list[dict[str, Any]]]

    review_result: dict[str, Any]
    additional_queries: list[str]
    final_findings_summary: list[dict[str, Any]]
    status: str  # "completed" | "waiting_user" | "failed"


def _add_run_event(
    session: Session,
    *,
    job_id: int | None,
    run_id: int,
    event_type: str,
    data: dict[str, Any] | None = None,
) -> None:
    if job_id is None:
        return
    session.add(
        RunEvent(
            job_id=job_id,
            run_id=run_id,
            event_type=event_type[:64],
            data=data,
        )
    )
    session.flush()


class JobCancelledError(Exception):
    """사용자의 중단(cancel) 명령에 의해 분석 실행이 중단됨."""


def _update_run_step(session: Session, run: AnalysisRun, step: str, job_id: int | None = None) -> None:
    if job_id is not None:
        cancel_cmd = session.scalars(
            select(JobCommand).where(
                JobCommand.job_id == job_id,
                JobCommand.command == "cancel",
                JobCommand.status == "pending",
            )
        ).first()
        if cancel_cmd is not None:
            now = session.execute(select(func.now())).scalar_one()
            cancel_cmd.status = "applied"
            cancel_cmd.applied_at = now
            _add_run_event(
                session,
                job_id=job_id,
                run_id=run.id,
                event_type="analysis_cancelled",
                data={"step": step},
            )
            raise JobCancelledError(f"작업이 {step} 단계 전에 중단되었습니다.")
    run.current_step = step[:64]
    session.flush()


def build_analysis_graph(
    *,
    session: Session,
    adapter: ModelAdapter,
    run: AnalysisRun,
    job_id: int | None = None,
):
    """LangGraph StateGraph를 조립·컴파일한다."""
    retriever = LegalRetriever(session)

    def node_a_understand(state: AnalysisState) -> dict[str, Any]:
        _update_run_step(session, run, "A_understand", job_id=job_id)
        confirmed = state.get("confirmed_understanding")
        purpose = (state.get("purpose_text") or "").strip()
        concerns = (state.get("user_concerns") or "").strip()
        terms_excerpt = (state.get("terms_text") or "")[:_MAX_TERMS_PROMPT_CHARS]

        if confirmed:
            _add_run_event(
                session,
                job_id=job_id,
                run_id=run.id,
                event_type="stage_a_confirmed",
                data={"terms_type": confirmed.get("terms_type", "unknown")},
            )
            return {
                "current_step": "A_understand",
                "understanding": confirmed,
                "needs_confirmation": False,
                "confirmation_questions": [],
            }

        # 이용 목적이 비어 있으면 모델 호출 전이라도 사용자 확인 필요로 처리
        if not purpose:
            questions = ["이 약관을 검토하려는 구체적인 이용 목적과 주요 우려 사항을 입력해 주세요."]
            understanding = {
                "terms_type": "미상",
                "purpose": "",
                "concerns": [concerns] if concerns else [],
                "needs_confirmation": True,
                "questions": questions,
            }
            _add_run_event(
                session,
                job_id=job_id,
                run_id=run.id,
                event_type="waiting_user_confirmation",
                data={"reason": "missing_purpose", "question_count": len(questions)},
            )
            return {
                "current_step": "waiting_user",
                "understanding": understanding,
                "needs_confirmation": True,
                "confirmation_questions": questions,
                "status": "waiting_user",
            }

        system_prompt = (
            "당신은 한국어 약관 분석 파이프라인의 A단계(요청 이해) 모듈입니다. "
            "입력된 약관 발췌본, 이용 목적, 우려 사항을 바탕으로 반드시 다음 JSON 형식으로만 응답하세요.\n"
            '{"terms_type": "문자열", "purpose": "요약된 이용 목적", '
            '"concerns": ["우려사항1"], "needs_confirmation": false, "questions": []}'
        )
        user_prompt = (
            f"[이용 목적]\n{purpose}\n\n"
            f"[사용자 우려 사항]\n{concerns or '없음'}\n\n"
            f"[약관 발췌]\n{terms_excerpt}"
        )
        resp = adapter.generate_json(
            purpose="stage_a_understand",
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            session=session,
            job_id=job_id,
            run_id=run.id,
        )
        data = resp.parsed_json or {}
        needs_conf = bool(data.get("needs_confirmation", False))
        questions = [str(q) for q in (data.get("questions") or []) if str(q).strip()]
        if needs_conf and not questions:
            questions = ["요청 의도 및 검토 범위를 확인해 주세요."]

        understanding = {
            "terms_type": str(data.get("terms_type") or "일반 약관"),
            "purpose": str(data.get("purpose") or purpose),
            "concerns": [str(c) for c in (data.get("concerns") or [])],
            "needs_confirmation": needs_conf,
            "questions": questions,
        }

        if needs_conf:
            _add_run_event(
                session,
                job_id=job_id,
                run_id=run.id,
                event_type="waiting_user_confirmation",
                data={"reason": "ambiguous_request", "question_count": len(questions)},
            )
            return {
                "current_step": "waiting_user",
                "understanding": understanding,
                "needs_confirmation": True,
                "confirmation_questions": questions,
                "status": "waiting_user",
            }

        _add_run_event(
            session,
            job_id=job_id,
            run_id=run.id,
            event_type="stage_a_completed",
            data={"terms_type": understanding["terms_type"], "concern_count": len(understanding["concerns"])},
        )
        return {
            "current_step": "A_understand",
            "understanding": understanding,
            "needs_confirmation": False,
            "confirmation_questions": [],
        }

    def route_after_a(state: AnalysisState) -> str:
        if state.get("needs_confirmation"):
            return "wait_user"
        return "proceed"

    def node_b_plan_and_search(state: AnalysisState) -> dict[str, Any]:
        _update_run_step(session, run, "B_plan_search", job_id=job_id)
        understanding = state.get("understanding") or {}
        extra_queries = state.get("additional_queries") or []
        terms_excerpt = (state.get("terms_text") or "")[:_MAX_TERMS_PROMPT_CHARS]

        existing_issues: dict[str, int] = dict(state.get("issue_ids_by_code") or {})
        evidence_by_issue: dict[str, list[dict[str, Any]]] = {
            k: list(v) for k, v in (state.get("evidence_by_issue") or {}).items()
        }
        planned_issues: list[dict[str, Any]] = list(state.get("planned_issues") or [])

        if not planned_issues:
            system_prompt = (
                "당신은 한국어 약관 분석 파이프라인의 B단계(쟁점·검색 계획) 모듈입니다. "
                "법령→판례→사례 순서 검색을 위한 쟁점 후보(최대 4개)와 검색 키워드를 JSON으로 반환하세요.\n"
                '{"issues": [{"code": "ISSUE_1", "title": "쟁점 제목", "queries": ["핵심 법령어", "판례 키워드"]}]}'
            )
            user_prompt = (
                f"[구조화된 요청]\n유형: {understanding.get('terms_type', '')}\n"
                f"목적: {understanding.get('purpose', '')}\n"
                f"우려사항: {', '.join(understanding.get('concerns') or [])}\n\n"
                f"[약관 발췌]\n{terms_excerpt}"
            )
            resp = adapter.generate_json(
                purpose="stage_b_plan",
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                session=session,
                job_id=job_id,
                run_id=run.id,
            )
            raw_issues = (resp.parsed_json or {}).get("issues") or []
            for idx, item in enumerate(raw_issues[:4], start=1):
                code = str(item.get("code") or f"ISSUE_{idx}")[:64]
                title = str(item.get("title") or f"쟁점 {idx}")
                queries = [str(q).strip() for q in (item.get("queries") or []) if str(q).strip()]
                if not queries:
                    queries = [title]
                planned_issues.append({"code": code, "title": title, "queries": queries})

        # DB Issue 저장 및 법령 → 판례 → 사례 순 검색 수행
        total_new_evidence = 0
        for issue_def in planned_issues:
            code = issue_def["code"]
            if code not in existing_issues:
                db_issue = Issue(
                    analysis_id=state["analysis_id"],
                    run_id=run.id,
                    code=code,
                    title=issue_def["title"],
                )
                session.add(db_issue)
                session.flush()
                existing_issues[code] = db_issue.id

            issue_id = existing_issues[code]
            queries = list(issue_def["queries"]) + list(extra_queries)
            hits: list[SearchHit] = retriever.search_ordered(queries, limit_per_tier=4)

            current_hits = evidence_by_issue.setdefault(code, [])
            seen_seg_ids = {h["segment_id"] for h in current_hits}
            for hit in hits:
                if hit.segment_id in seen_seg_ids:
                    continue
                seen_seg_ids.add(hit.segment_id)
                ev = session.scalars(
                    select(Evidence).where(
                        Evidence.run_id == run.id,
                        Evidence.issue_id == issue_id,
                        Evidence.segment_id == hit.segment_id,
                    )
                ).first()
                if ev is None:
                    ev = Evidence(
                        run_id=run.id,
                        issue_id=issue_id,
                        segment_id=hit.segment_id,
                        score=hit.score,
                    )
                    session.add(ev)
                    session.flush()
                    total_new_evidence += 1
                hit_dict = asdict(hit)
                hit_dict["evidence_id"] = ev.id
                current_hits.append(hit_dict)

        _add_run_event(
            session,
            job_id=job_id,
            run_id=run.id,
            event_type="stage_b_completed",
            data={
                "issue_count": len(planned_issues),
                "new_evidence_count": total_new_evidence,
                "research_round": state.get("research_round", 0),
            },
        )
        return {
            "current_step": "B_plan_search",
            "planned_issues": planned_issues,
            "issue_ids_by_code": existing_issues,
            "evidence_by_issue": evidence_by_issue,
            "additional_queries": [],
        }

    def node_c_analyze(state: AnalysisState) -> dict[str, Any]:
        _update_run_step(session, run, "C_analyze", job_id=job_id)
        planned_issues = state.get("planned_issues") or []
        evidence_by_issue = state.get("evidence_by_issue") or {}
        terms_excerpt = (state.get("terms_text") or "")[:_MAX_TERMS_PROMPT_CHARS]

        drafts: list[dict[str, Any]] = []
        for issue_def in planned_issues:
            code = issue_def["code"]
            title = issue_def["title"]
            ev_list = evidence_by_issue.get(code) or []

            if not ev_list:
                drafts.append(
                    {
                        "issue_code": code,
                        "issue_title": title,
                        "risk_level": "unclear",
                        "conclusion": "관련 법령·판례 근거가 검색되지 않아 단정적 판단을 보류합니다.",
                        "pro_grounds": [],
                        "con_grounds": [],
                        "exceptions": [],
                        "limitations": ["검색된 법령·판례 근거 없음"],
                        "citations": [],
                    }
                )
                continue

            evidence_context = "\n".join(
                f"- segment_id={ev['segment_id']} [{ev['source_type']}:{ev['source_id']}] {ev['title']} ({ev['path']}):\n"
                f"{ev['text'][:_MAX_SEGMENT_PROMPT_CHARS]}"
                for ev in ev_list[:6]
            )
            system_prompt = (
                "당신은 한국어 약관 분석 파이프라인의 C단계(근거 분석) 모듈입니다. "
                "반드시 제공된 근거(segment_id)의 원문만 정확히 인용(quote)하여 찬성·반대·예외·한계를 정리하세요. "
                "근거 없는 단정이나 법률 자문 표현을 피하고 다음 JSON 형식으로만 응답하세요.\n"
                '{"risk_level": "high|medium|low|unclear", "conclusion": "결론 요약", '
                '"pro_grounds": ["찬성/위험 근거"], "con_grounds": ["반대/방어 근거"], '
                '"exceptions": ["예외 사항"], "limitations": ["판단 한계 및 추가 확인 사항"], '
                '"citations": [{"segment_id": 123, "quote": "원문과 글자 하나 틀리지 않고 일치하는 인용문"}]}'
            )
            user_prompt = (
                f"[쟁점] {code}: {title}\n\n"
                f"[약관 발췌]\n{terms_excerpt}\n\n"
                f"[검색된 법령·판례·사례 근거]\n{evidence_context}"
            )
            resp = adapter.generate_json(
                purpose="stage_c_analyze",
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                session=session,
                job_id=job_id,
                run_id=run.id,
            )
            data = resp.parsed_json or {}
            drafts.append(
                {
                    "issue_code": code,
                    "issue_title": title,
                    "risk_level": str(data.get("risk_level") or "unclear")[:16],
                    "conclusion": str(data.get("conclusion") or ""),
                    "pro_grounds": [str(x) for x in (data.get("pro_grounds") or [])],
                    "con_grounds": [str(x) for x in (data.get("con_grounds") or [])],
                    "exceptions": [str(x) for x in (data.get("exceptions") or [])],
                    "limitations": [str(x) for x in (data.get("limitations") or [])],
                    "citations": list(data.get("citations") or []),
                }
            )

        _add_run_event(
            session,
            job_id=job_id,
            run_id=run.id,
            event_type="stage_c_completed",
            data={"draft_finding_count": len(drafts)},
        )
        return {
            "current_step": "C_analyze",
            "draft_findings": drafts,
        }

    def node_verify_citations(state: AnalysisState) -> dict[str, Any]:
        _update_run_step(session, run, "verify_citations", job_id=job_id)
        drafts = state.get("draft_findings") or []
        evidence_by_issue = state.get("evidence_by_issue") or {}

        verified_by_issue: dict[str, list[dict[str, Any]]] = {}
        counts = {"verified": 0, "ambiguous": 0, "rejected": 0}

        for draft in drafts:
            code = draft["issue_code"]
            ev_map = {ev["segment_id"]: ev for ev in (evidence_by_issue.get(code) or [])}
            issue_verifications: list[dict[str, Any]] = []

            for cit in draft.get("citations") or []:
                try:
                    seg_id = int(cit.get("segment_id"))
                except (TypeError, ValueError):
                    seg_id = -1
                quote = str(cit.get("quote") or "")

                ev_info = ev_map.get(seg_id)
                if ev_info is None:
                    # DB에서 검색·연결되지 않은 segment_id 인용은 rejected
                    vc = verify_quote(seg_id, quote, "")
                    vc = VerifiedCitation(
                        segment_id=seg_id,
                        quote=vc.quote,
                        quote_hash=vc.quote_hash,
                        quote_start=None,
                        quote_end=None,
                        verification_status="rejected",
                        reason="segment_not_in_issue_evidence",
                    )
                    ev_id = None
                else:
                    # 권위 있는 DB LegalSegment 원문을 다시 조회하여 코드 대조
                    seg_row = session.get(LegalSegment, seg_id)
                    seg_text = seg_row.text if seg_row is not None else ev_info["text"]
                    vc = verify_quote(seg_id, quote, seg_text)
                    ev_id = ev_info["evidence_id"]

                counts[vc.verification_status] = counts.get(vc.verification_status, 0) + 1
                item = asdict(vc)
                item["evidence_id"] = ev_id
                issue_verifications.append(item)

            verified_by_issue[code] = issue_verifications

        _add_run_event(
            session,
            job_id=job_id,
            run_id=run.id,
            event_type="citations_verified",
            data=counts,
        )
        return {
            "current_step": "verify_citations",
            "verified_by_issue": verified_by_issue,
        }

    def node_d_review(state: AnalysisState) -> dict[str, Any]:
        _update_run_step(session, run, "D_review", job_id=job_id)
        drafts = state.get("draft_findings") or []
        verified_by_issue = state.get("verified_by_issue") or {}
        research_round = int(state.get("research_round") or 0)
        max_rounds = int(state.get("max_research_rounds") or 0)

        review_summary_input = []
        for draft in drafts:
            code = draft["issue_code"]
            v_list = verified_by_issue.get(code) or []
            review_summary_input.append(
                {
                    "issue_code": code,
                    "risk_level": draft["risk_level"],
                    "conclusion": draft["conclusion"],
                    "pro_grounds": draft["pro_grounds"],
                    "con_grounds": draft["con_grounds"],
                    "exceptions": draft["exceptions"],
                    "limitations": draft["limitations"],
                    "citation_statuses": [v["verification_status"] for v in v_list],
                }
            )

        system_prompt = (
            "당신은 한국어 약관 분석 파이프라인의 D단계(결과 검토) 모듈입니다. "
            "각 쟁점별로 누락·과장·근거 부족·단정적 법률자문 표현 여부를 검토하세요. "
            "쟁점의 citation_statuses에 'verified'가 1개 이상이고 limitations가 포함되어 있으며 과장이 없으면 해당 쟁점은 'approved', "
            "검증된 인용이 없거나 근거가 현저히 부족하면 'needs_revision'으로 판정하세요. "
            "반드시 다음 JSON 형식으로만 응답하세요:\n"
            '{"verdict": "approved|needs_revision", '
            '"finding_verdicts": {"ISSUE_CODE": "approved|needs_revision"}, '
            '"review_notes": "검토 의견", "additional_queries": []}'
        )
        user_prompt = f"[검토 대상 요약]\n{review_summary_input}"
        resp = adapter.generate_json(
            purpose="stage_d_review",
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            session=session,
            job_id=job_id,
            run_id=run.id,
        )
        d_data = resp.parsed_json or {}
        d_verdict = str(d_data.get("verdict") or "needs_revision")
        finding_verdicts = d_data.get("finding_verdicts") or {}
        review_notes = str(d_data.get("review_notes") or "")
        add_queries = [str(q).strip() for q in (d_data.get("additional_queries") or []) if str(q).strip()]

        # 추가 조사가 요청되고 라운드 예산이 남아 있는 경우 B로 재순환
        if d_verdict == "needs_revision" and add_queries and research_round < max_rounds:
            _add_run_event(
                session,
                job_id=job_id,
                run_id=run.id,
                event_type="stage_d_recheck_requested",
                data={"research_round": research_round + 1, "query_count": len(add_queries)},
            )
            return {
                "current_step": "D_review",
                "research_round": research_round + 1,
                "additional_queries": add_queries,
                "review_result": {"verdict": d_verdict, "review_notes": review_notes},
            }

        # 최종 Finding / Citation DB 영속화 및 코드 기준 게시 가능 여부 판정
        overall_d_approved = d_verdict == "approved"
        issue_ids_by_code = state.get("issue_ids_by_code") or {}
        final_summary: list[dict[str, Any]] = []

        for draft in drafts:
            code = draft["issue_code"]
            issue_id = issue_ids_by_code[code]
            v_list = verified_by_issue.get(code) or []
            vc_objs = [
                VerifiedCitation(
                    segment_id=v["segment_id"],
                    quote=v["quote"],
                    quote_hash=v["quote_hash"],
                    quote_start=v["quote_start"],
                    quote_end=v["quote_end"],
                    verification_status=v["verification_status"],
                    reason=v["reason"],
                )
                for v in v_list
            ]
            item_verdict = str(finding_verdicts.get(code) or d_verdict)
            item_d_approved = item_verdict == "approved" or overall_d_approved
            # 핵심 규칙: D의 approve만으로 게시하지 않으며 코드 검증 통과가 필수 조건
            publish_eligible, block_reason = evaluate_finding_publishability(vc_objs, item_d_approved)

            details = {
                "pro_grounds": draft["pro_grounds"],
                "con_grounds": draft["con_grounds"],
                "exceptions": draft["exceptions"],
                "limitations": draft["limitations"],
                "d_verdict": item_verdict if code in finding_verdicts else d_verdict,
                "review_notes": review_notes,
                "publish_eligible": publish_eligible,
                "publish_block_reason": block_reason,
                "disclaimer": _DISCLAIMER_TEXT,
            }
            finding = Finding(
                run_id=run.id,
                issue_id=issue_id,
                risk_level=draft["risk_level"],
                conclusion=draft["conclusion"],
                details_json=details,
            )
            session.add(finding)
            session.flush()

            seen_cit_keys: set[tuple[int, str]] = set()
            for v in v_list:
                ev_id = v.get("evidence_id")
                if ev_id is None:
                    continue
                dedup_key = (ev_id, v["quote_hash"])
                if dedup_key in seen_cit_keys:
                    continue
                seen_cit_keys.add(dedup_key)
                session.add(
                    Citation(
                        run_id=run.id,
                        finding_id=finding.id,
                        evidence_id=ev_id,
                        quote=v["quote"],
                        quote_hash=v["quote_hash"],
                        quote_start=v["quote_start"],
                        quote_end=v["quote_end"],
                        verification_status=v["verification_status"],
                    )
                )
            session.flush()
            final_summary.append(
                {
                    "finding_id": str(finding.public_id),
                    "issue_code": code,
                    "risk_level": draft["risk_level"],
                    "publish_eligible": publish_eligible,
                    "publish_block_reason": block_reason,
                    "citation_count": len(v_list),
                }
            )

        _add_run_event(
            session,
            job_id=job_id,
            run_id=run.id,
            event_type="stage_d_completed",
            data={
                "verdict": d_verdict,
                "finding_count": len(final_summary),
                "publishable_count": sum(1 for f in final_summary if f["publish_eligible"]),
            },
        )
        return {
            "current_step": "done",
            "review_result": {"verdict": d_verdict, "review_notes": review_notes},
            "final_findings_summary": final_summary,
            "additional_queries": [],
            "status": "completed",
        }

    def route_after_d(state: AnalysisState) -> str:
        if state.get("additional_queries"):
            return "research_again"
        return "finish"

    graph = StateGraph(AnalysisState)
    graph.add_node("A_understand", node_a_understand)
    graph.add_node("B_plan_search", node_b_plan_and_search)
    graph.add_node("C_analyze", node_c_analyze)
    graph.add_node("verify_citations", node_verify_citations)
    graph.add_node("D_review", node_d_review)

    graph.add_edge(START, "A_understand")
    graph.add_conditional_edges(
        "A_understand",
        route_after_a,
        {"wait_user": END, "proceed": "B_plan_search"},
    )
    graph.add_edge("B_plan_search", "C_analyze")
    graph.add_edge("C_analyze", "verify_citations")
    graph.add_edge("verify_citations", "D_review")
    graph.add_conditional_edges(
        "D_review",
        route_after_d,
        {"research_again": "B_plan_search", "finish": END},
    )
    return graph.compile()


def run_analysis_pipeline(
    session: Session,
    *,
    analysis: Analysis,
    terms_text: str,
    purpose_text: str,
    user_concerns: str = "",
    confirmed_understanding: dict[str, Any] | None = None,
    job_id: int | None = None,
    adapter: ModelAdapter | None = None,
    provider: str = "qwen",
) -> tuple[AnalysisRun, AnalysisState]:
    """3~4단계 LangGraph A~D 파이프라인을 실행하고 DB에 결과를 영속화한다."""
    s = get_settings()
    llm = adapter or create_adapter(provider)

    max_run_no = session.scalars(
        select(func.coalesce(func.max(AnalysisRun.run_no), 0)).where(
            AnalysisRun.analysis_id == analysis.id
        )
    ).one()

    run = AnalysisRun(
        analysis_id=analysis.id,
        run_no=int(max_run_no) + 1,
        status="running",
        current_step="A_understand",
        model_name=llm.model_name,
        started_at=session.execute(select(func.now())).scalar_one(),
    )
    session.add(run)
    session.flush()

    compiled = build_analysis_graph(session=session, adapter=llm, run=run, job_id=job_id)

    initial_state: AnalysisState = {
        "analysis_id": analysis.id,
        "run_id": run.id,
        "job_id": job_id,
        "terms_text": terms_text,
        "purpose_text": purpose_text,
        "user_concerns": user_concerns,
        "confirmed_understanding": confirmed_understanding,
        "max_research_rounds": s.analysis_max_research_rounds,
        "research_round": 0,
        "status": "running",
    }

    try:
        final_state: AnalysisState = compiled.invoke(initial_state)
    except JobCancelledError:
        run.status = "cancelled"
        run.current_step = "cancelled"
        run.finished_at = session.execute(select(func.now())).scalar_one()
        analysis.status = "cancelled"
        session.flush()
        raise
    except Exception:
        run.status = "failed"
        run.current_step = "failed"
        run.finished_at = session.execute(select(func.now())).scalar_one()
        analysis.status = "failed"
        session.flush()
        raise

    if final_state.get("status") == "waiting_user":
        run.status = "waiting_user"
        run.current_step = "waiting_user"
        run.state_json = {
            "understanding": final_state.get("understanding"),
            "confirmation_questions": final_state.get("confirmation_questions") or [],
        }
        analysis.status = "waiting_user"
    else:
        run.status = "completed"
        run.current_step = "done"
        run.finished_at = session.execute(select(func.now())).scalar_one()
        run.state_json = {
            "understanding": final_state.get("understanding"),
            "review_result": final_state.get("review_result"),
            "findings_summary": final_state.get("final_findings_summary") or [],
        }
        analysis.status = "completed"

    session.flush()
    log.info(
        "analysis_pipeline_finished",
        extra={
            "fields": {
                "analysis_id": str(analysis.public_id),
                "run_id": str(run.public_id),
                "status": run.status,
                "model": llm.model_name,
            }
        },
    )
    return run, final_state
