"use client";

import { useCallback, useEffect, useState } from "react";
import { ApiError, formatKst, requestJson } from "@/lib/api";

type TemplateRevision = {
  id: number;
  template_id: number;
  version_tag: string;
  change_summary: string;
  changed_by: string;
  is_active: boolean;
  created_at: string;
};

type StandardTemplate = {
  id: number;
  code: string;
  document_type_id: string;
  title: string;
  issuing_authority: string;
  legal_basis_statute: string;
  standard_version: string;
  is_active: boolean;
  updated_at: string;
  revisions: TemplateRevision[];
};

type DocTypeEntry = {
  code: string;
  name: string;
  parent_code: string | null;
  default_role: string | null;
};

type OverviewResponse = {
  templates: StandardTemplate[];
  document_types: DocTypeEntry[];
  rule_counts_by_type: Record<string, number>;
  slot_counts_by_type: Record<string, number>;
  total_rules: number;
  total_slots: number;
  feedback_summary: Record<string, number>;
};

type PlaybookRuleItem = {
  id: number;
  code: string;
  document_type_id: string;
  target_role: string;
  severity: "critical" | "warn" | string;
  menu_label: string;
  redline_criteria: string;
  recommended_clause: string;
  is_active: boolean;
  verified_refs?: { title: string; path: string; source_type: string }[];
  feedback_counts?: Record<string, number>;
};

type StandardSlotItem = {
  slot_key: string;
  label: string;
  importance: string;
  default_example?: string | null;
};

type EffectivePlaybookResponse = {
  effective_doc_type_id: string;
  chain: string[];
  templates: StandardTemplate[];
  slots: StandardSlotItem[];
  rules: PlaybookRuleItem[];
};

type FeedbackItem = {
  id: number;
  session_id: string | null;
  document_type_id: string | null;
  playbook_rule_id: number | null;
  clause_index: number | null;
  clause_title: string | null;
  feedback_kind: "helpful" | "false_positive" | "missed_trap" | string;
  user_note: string | null;
  status: "open" | "reviewed" | "applied" | string;
  created_at: string;
  rule_code: string | null;
  rule_menu: string | null;
};

const FEEDBACK_KIND_LABEL: Record<string, { label: string; cls: string }> = {
  helpful: { label: "도움됨", cls: "badge-ok" },
  false_positive: { label: "오탐 신고", cls: "badge-warn" },
  missed_trap: { label: "미탐 제보", cls: "badge-danger" },
};

const FEEDBACK_STATUS_LABEL: Record<string, string> = {
  open: "미처리",
  reviewed: "검토 중",
  applied: "규칙 반영",
};

export default function PlaybooksPage() {
  const [tab, setTab] = useState<"rules" | "templates" | "feedback">("rules");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [selectedDocType, setSelectedDocType] = useState("contract.lease.housing");
  const [detail, setDetail] = useState<EffectivePlaybookResponse | null>(null);
  const [feedbackItems, setFeedbackItems] = useState<FeedbackItem[]>([]);
  const [feedbackFilter, setFeedbackFilter] = useState<"all" | "open" | "reviewed" | "applied">("all");
  const [editingRule, setEditingRule] = useState<PlaybookRuleItem | null>(null);
  const [revisionTargetId, setRevisionTargetId] = useState<number | null>(null);
  const [revVersion, setRevVersion] = useState("");
  const [revSummary, setRevSummary] = useState("");
  const [revStatute, setRevStatute] = useState("");
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    const data = await requestJson<OverviewResponse>("/api/v1/playbooks");
    setOverview(data);
    return data;
  }, []);

  const loadDetail = useCallback(async (docTypeId: string) => {
    const data = await requestJson<EffectivePlaybookResponse>(
      `/api/v1/playbooks/${encodeURIComponent(docTypeId)}`,
    );
    setDetail(data);
  }, []);

  const loadFeedback = useCallback(async (statusFilter: "all" | "open" | "reviewed" | "applied") => {
    const qs = statusFilter === "all" ? "" : `?status=${encodeURIComponent(statusFilter)}`;
    const data = await requestJson<{ items: FeedbackItem[] }>(`/api/v1/playbooks/feedback${qs}`);
    setFeedbackItems(data.items);
  }, []);

  useEffect(() => {
    loadOverview().catch((err) =>
      setErrorMsg(err instanceof ApiError ? err.message : "표준 기준 현황 조회에 실패했습니다."),
    );
  }, [loadOverview]);

  useEffect(() => {
    loadDetail(selectedDocType).catch((err) =>
      setErrorMsg(err instanceof ApiError ? err.message : "계약 유형별 플레이북 조회에 실패했습니다."),
    );
  }, [selectedDocType, loadDetail]);

  useEffect(() => {
    loadFeedback(feedbackFilter).catch((err) =>
      setErrorMsg(err instanceof ApiError ? err.message : "피드백 큐 조회에 실패했습니다."),
    );
  }, [feedbackFilter, loadFeedback]);

  async function saveRulePatch(ruleId: number, patch: Record<string, unknown>, message: string) {
    setBusy(true);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      await requestJson(`/api/v1/playbooks/rules/${ruleId}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      await Promise.all([loadDetail(selectedDocType), loadOverview()]);
      setEditingRule(null);
      setNoticeMsg(message);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "규칙 수정에 실패했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function submitRevision(templateId: number) {
    if (!revVersion.trim() || !revSummary.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      await requestJson(`/api/v1/playbooks/templates/${templateId}/revisions`, {
        method: "POST",
        body: JSON.stringify({
          version_tag: revVersion.trim(),
          change_summary: revSummary.trim(),
          changed_by: "admin",
          legal_basis_statute: revStatute.trim() || null,
        }),
      });
      setRevisionTargetId(null);
      setRevVersion("");
      setRevSummary("");
      setRevStatute("");
      await loadOverview();
      setNoticeMsg("표준 양식 개정 이력이 등록되었습니다.");
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "개정 이력 등록에 실패했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function updateFeedbackStatus(feedbackId: number, status: "open" | "reviewed" | "applied") {
    setBusy(true);
    setErrorMsg(null);
    try {
      await requestJson(`/api/v1/playbooks/feedback/${feedbackId}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      await Promise.all([loadFeedback(feedbackFilter), loadOverview()]);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "피드백 상태 변경에 실패했습니다.");
    } finally {
      setBusy(false);
    }
  }

  const fbSummary = overview?.feedback_summary || {};

  return (
    <div>
      <section className="card" aria-labelledby="playbooks-heading">
        <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
          <div>
            <h1 id="playbooks-heading" style={{ marginTop: 0, marginBottom: "0.3rem" }}>
              표준 기준 · 플레이북 관리
            </h1>
            <p className="muted" style={{ margin: 0 }}>
              계약 유형별 표준 필수 슬롯·독소 조항 Playbook 규칙, 표준계약서 개정 이력, 사용자 오탐·미탐 제보 큐를 관리합니다.
            </p>
          </div>
          {overview && (
            <div className="row" style={{ gap: "0.45rem" }}>
              <span className="badge badge-ok">규칙 {overview.total_rules}개</span>
              <span className="badge badge-ok">필수 슬롯 {overview.total_slots}개</span>
              <span className="badge">표준 양식 {overview.templates.length}종</span>
              <span className={`badge ${(fbSummary.open || 0) > 0 ? "badge-warn" : ""}`}>
                미처리 피드백 {fbSummary.open || 0}건
              </span>
            </div>
          )}
        </div>

        <div className="row" style={{ marginTop: "1rem", borderBottom: "1px solid var(--border)", paddingBottom: "0.75rem" }}>
          <button
            type="button"
            className={`btn ${tab === "rules" ? "btn-primary" : ""}`}
            onClick={() => setTab("rules")}
          >
            플레이북 규칙 · 슬롯
          </button>
          <button
            type="button"
            className={`btn ${tab === "templates" ? "btn-primary" : ""}`}
            onClick={() => setTab("templates")}
          >
            표준 양식 개정 이력
          </button>
          <button
            type="button"
            className={`btn ${tab === "feedback" ? "btn-primary" : ""}`}
            onClick={() => setTab("feedback")}
          >
            오탐·미탐 피드백 큐 ({fbSummary.open || 0})
          </button>
        </div>

        {errorMsg && (
          <div className="alert alert-danger" role="alert" style={{ marginTop: "0.85rem" }}>
            {errorMsg}
          </div>
        )}
        {noticeMsg && (
          <div className="alert alert-info" role="status" style={{ marginTop: "0.85rem" }}>
            {noticeMsg}
          </div>
        )}
      </section>

      {tab === "rules" && (
        <section className="card">
          <div className="field" style={{ maxWidth: "460px" }}>
            <label htmlFor="pb-doc-type">계약·약관 유형 선택</label>
            <select
              id="pb-doc-type"
              value={selectedDocType}
              onChange={(e) => {
                setSelectedDocType(e.target.value);
                setEditingRule(null);
              }}
            >
              {(overview?.document_types || []).map((dt) => {
                const rCnt = overview?.rule_counts_by_type[dt.code] || 0;
                const sCnt = overview?.slot_counts_by_type[dt.code] || 0;
                return (
                  <option key={dt.code} value={dt.code}>
                    {dt.name} ({dt.code}) — 규칙 {rCnt} · 슬롯 {sCnt}
                  </option>
                );
              })}
            </select>
          </div>

          {detail && (
            <>
              <div className="row" style={{ marginBottom: "0.9rem" }}>
                <span className="muted" style={{ fontSize: "0.85rem" }}>
                  상속 체인: {detail.chain.join(" → ")}
                </span>
              </div>

              <h2 style={{ fontSize: "1.02rem", marginBottom: "0.5rem" }}>
                표준 필수 슬롯 ({detail.slots.length}개)
              </h2>
              <div style={{ overflowX: "auto", marginBottom: "1.35rem" }}>
                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.88rem" }}>
                  <thead>
                    <tr style={{ borderBottom: "1px solid var(--border-strong)", textAlign: "left" }}>
                      <th style={{ padding: "0.45rem 0.5rem" }}>라벨</th>
                      <th style={{ padding: "0.45rem 0.5rem" }}>중요도</th>
                      <th style={{ padding: "0.45rem 0.5rem" }}>표준 예시</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.slots.map((slot) => (
                      <tr key={slot.slot_key} style={{ borderBottom: "1px solid var(--border)" }}>
                        <td style={{ padding: "0.45rem 0.5rem", fontWeight: 600 }}>{slot.label}</td>
                        <td style={{ padding: "0.45rem 0.5rem" }}>
                          <span className={`badge ${slot.importance === "required" ? "badge-danger" : ""}`}>
                            {slot.importance === "required" ? "필수" : "권장"}
                          </span>
                        </td>
                        <td style={{ padding: "0.45rem 0.5rem", color: "var(--muted)" }}>
                          {slot.default_example || "-"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <h2 style={{ fontSize: "1.02rem", marginBottom: "0.5rem" }}>
                적용 플레이북 규칙 ({detail.rules.length}개)
              </h2>
              <div style={{ display: "grid", gap: "0.8rem" }}>
                {detail.rules.map((rule) => {
                  const isEditing = editingRule?.id === rule.id;
                  const fb = rule.feedback_counts || {};
                  return (
                    <article
                      key={rule.id}
                      className="card"
                      style={{
                        marginBottom: 0,
                        background: rule.is_active ? "var(--surface)" : "var(--surface-inset)",
                        opacity: rule.is_active ? 1 : 0.72,
                      }}
                    >
                      <div className="row" style={{ justifyContent: "space-between" }}>
                        <div className="row" style={{ gap: "0.45rem" }}>
                          <span className={`badge ${rule.severity === "critical" ? "badge-danger" : "badge-warn"}`}>
                            {rule.severity === "critical" ? "고위험" : "주의"}
                          </span>
                          <strong>{rule.menu_label}</strong>
                          <span className="muted" style={{ fontSize: "0.8rem" }}>
                            {rule.code} · {rule.document_type_id} ({rule.target_role})
                          </span>
                        </div>
                        <div className="row" style={{ gap: "0.4rem" }}>
                          {(fb.helpful || 0) > 0 && <span className="badge badge-ok">도움 {fb.helpful}</span>}
                          {(fb.false_positive || 0) > 0 && (
                            <span className="badge badge-warn">오탐 {fb.false_positive}</span>
                          )}
                          <button
                            type="button"
                            className="btn"
                            disabled={busy}
                            onClick={() => setEditingRule(isEditing ? null : { ...rule })}
                          >
                            {isEditing ? "취소" : "규칙 편집"}
                          </button>
                          <button
                            type="button"
                            className="btn"
                            disabled={busy}
                            onClick={() =>
                              void saveRulePatch(
                                rule.id,
                                { is_active: !rule.is_active },
                                `${rule.code} 규칙을 ${rule.is_active ? "비활성화" : "활성화"}했습니다.`,
                              )
                            }
                          >
                            {rule.is_active ? "비활성화" : "활성화"}
                          </button>
                        </div>
                      </div>

                      {isEditing && editingRule ? (
                        <div style={{ marginTop: "0.85rem", display: "grid", gap: "0.6rem" }}>
                          <div className="field" style={{ marginBottom: 0 }}>
                            <label>심각도</label>
                            <select
                              value={editingRule.severity}
                              onChange={(e) => setEditingRule({ ...editingRule, severity: e.target.value })}
                            >
                              <option value="critical">고위험 (critical)</option>
                              <option value="warn">주의 (warn)</option>
                            </select>
                          </div>
                          <div className="field" style={{ marginBottom: 0 }}>
                            <label>적발 기준 (Redline Criteria)</label>
                            <textarea
                              rows={2}
                              value={editingRule.redline_criteria}
                              onChange={(e) => setEditingRule({ ...editingRule, redline_criteria: e.target.value })}
                            />
                          </div>
                          <div className="field" style={{ marginBottom: 0 }}>
                            <label>대체 수정안 (Recommended Clause)</label>
                            <textarea
                              rows={2}
                              value={editingRule.recommended_clause}
                              onChange={(e) => setEditingRule({ ...editingRule, recommended_clause: e.target.value })}
                            />
                          </div>
                          <div className="row" style={{ justifyContent: "flex-end" }}>
                            <button
                              type="button"
                              className="btn btn-primary"
                              disabled={busy}
                              onClick={() =>
                                void saveRulePatch(
                                  rule.id,
                                  {
                                    severity: editingRule.severity,
                                    redline_criteria: editingRule.redline_criteria,
                                    recommended_clause: editingRule.recommended_clause,
                                  },
                                  `${rule.code} 규칙 내용을 저장했습니다.`,
                                )
                              }
                            >
                              저장
                            </button>
                          </div>
                        </div>
                      ) : (
                        <div style={{ marginTop: "0.65rem", fontSize: "0.88rem" }}>
                          <p style={{ margin: "0 0 0.3rem" }}>
                            <strong>판정 기준:</strong> {rule.redline_criteria}
                          </p>
                          <p style={{ margin: "0 0 0.35rem", color: "var(--ok-ink)" }}>
                            <strong>권고 수정안:</strong> {rule.recommended_clause}
                          </p>
                          {rule.verified_refs && rule.verified_refs.length > 0 && (
                            <div className="row" style={{ gap: "0.35rem", marginTop: "0.3rem" }}>
                              {rule.verified_refs.map((ref, idx) => (
                                <span key={idx} className="badge">
                                  {ref.title} {ref.path}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            </>
          )}
        </section>
      )}

      {tab === "templates" && (
        <section style={{ display: "grid", gap: "0.9rem" }}>
          {(overview?.templates || []).map((tpl) => {
            const isOpen = revisionTargetId === tpl.id;
            return (
              <article key={tpl.id} className="card" style={{ marginBottom: 0 }}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <div>
                    <div className="row" style={{ gap: "0.45rem" }}>
                      <strong>{tpl.title}</strong>
                      <span className="badge badge-ok">{tpl.standard_version}</span>
                      <span className="badge">{tpl.document_type_id}</span>
                    </div>
                    <p className="muted" style={{ margin: "0.25rem 0 0", fontSize: "0.84rem" }}>
                      {tpl.issuing_authority} · 근거: {tpl.legal_basis_statute}
                    </p>
                  </div>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      if (isOpen) {
                        setRevisionTargetId(null);
                      } else {
                        setRevisionTargetId(tpl.id);
                        setRevStatute(tpl.legal_basis_statute || "");
                      }
                    }}
                  >
                    {isOpen ? "닫기" : "개정 이력 추가"}
                  </button>
                </div>

                {isOpen && (
                  <div
                    style={{
                      marginTop: "0.85rem",
                      padding: "0.85rem",
                      borderRadius: "10px",
                      background: "var(--surface-elevated)",
                      border: "1px solid var(--border)",
                      display: "grid",
                      gap: "0.55rem",
                    }}
                  >
                    <div className="field" style={{ marginBottom: 0 }}>
                      <label>신규 버전 태그</label>
                      <input
                        type="text"
                        value={revVersion}
                        onChange={(e) => setRevVersion(e.target.value)}
                        placeholder="예: 2026.12 법령 개정 반영"
                      />
                    </div>
                    <div className="field" style={{ marginBottom: 0 }}>
                      <label>개정 내용 요약</label>
                      <textarea
                        rows={2}
                        value={revSummary}
                        onChange={(e) => setRevSummary(e.target.value)}
                        placeholder="예: 주택임대차보호법 제3조의3 소액보증금 기준 반영 및 특약 보완"
                      />
                    </div>
                    <div className="field" style={{ marginBottom: 0 }}>
                      <label>법령 근거 (선택)</label>
                      <input
                        type="text"
                        value={revStatute}
                        onChange={(e) => setRevStatute(e.target.value)}
                      />
                    </div>
                    <div className="row" style={{ justifyContent: "flex-end" }}>
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={busy || !revVersion.trim() || !revSummary.trim()}
                        onClick={() => void submitRevision(tpl.id)}
                      >
                        개정 등록
                      </button>
                    </div>
                  </div>
                )}

                {tpl.revisions && tpl.revisions.length > 0 && (
                  <ul style={{ margin: "0.75rem 0 0", paddingLeft: "1.1rem", fontSize: "0.84rem" }}>
                    {tpl.revisions.map((rev) => (
                      <li key={rev.id} style={{ marginBottom: "0.25rem" }}>
                        <strong>{rev.version_tag}</strong> — {rev.change_summary}{" "}
                        <span className="muted">
                          ({rev.changed_by} · {formatKst(rev.created_at)})
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </article>
            );
          })}
        </section>
      )}

      {tab === "feedback" && (
        <section className="card">
          <div className="row" style={{ justifyContent: "space-between", marginBottom: "0.9rem" }}>
            <h2 style={{ fontSize: "1.02rem", margin: 0 }}>사용자 피드백 검토 큐 ({feedbackItems.length}건)</h2>
            <div className="row" style={{ gap: "0.4rem" }}>
              {(["all", "open", "reviewed", "applied"] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  className={`btn ${feedbackFilter === st ? "btn-primary" : ""}`}
                  onClick={() => setFeedbackFilter(st)}
                >
                  {st === "all" ? "전체" : FEEDBACK_STATUS_LABEL[st]}
                </button>
              ))}
            </div>
          </div>

          {feedbackItems.length === 0 ? (
            <p className="muted">조건에 맞는 피드백 내역이 없습니다.</p>
          ) : (
            <div style={{ display: "grid", gap: "0.75rem" }}>
              {feedbackItems.map((item) => {
                const meta = FEEDBACK_KIND_LABEL[item.feedback_kind] || { label: item.feedback_kind, cls: "" };
                return (
                  <article key={item.id} className="card" style={{ marginBottom: 0 }}>
                    <div className="row" style={{ justifyContent: "space-between" }}>
                      <div className="row" style={{ gap: "0.45rem" }}>
                        <span className={`badge ${meta.cls}`}>{meta.label}</span>
                        <span className="badge">{FEEDBACK_STATUS_LABEL[item.status] || item.status}</span>
                        {item.clause_title && <strong>{item.clause_title}</strong>}
                        {item.rule_code && (
                          <span className="muted" style={{ fontSize: "0.8rem" }}>
                            ({item.rule_code})
                          </span>
                        )}
                      </div>
                      <span className="muted" style={{ fontSize: "0.8rem" }}>
                        {item.document_type_id || "유형 미지정"} · {formatKst(item.created_at)}
                      </span>
                    </div>
                    {item.user_note && (
                      <p style={{ margin: "0.55rem 0 0", fontSize: "0.88rem" }}>{item.user_note}</p>
                    )}
                    <div className="row" style={{ marginTop: "0.65rem", justifyContent: "flex-end", gap: "0.4rem" }}>
                      {item.status !== "reviewed" && (
                        <button
                          type="button"
                          className="btn"
                          disabled={busy}
                          onClick={() => void updateFeedbackStatus(item.id, "reviewed")}
                        >
                          검토 중 표시
                        </button>
                      )}
                      {item.status !== "applied" && (
                        <button
                          type="button"
                          className="btn btn-primary"
                          disabled={busy}
                          onClick={() => void updateFeedbackStatus(item.id, "applied")}
                        >
                          규칙 반영 완료
                        </button>
                      )}
                      {item.status !== "open" && (
                        <button
                          type="button"
                          className="btn"
                          disabled={busy}
                          onClick={() => void updateFeedbackStatus(item.id, "open")}
                        >
                          미처리로 복원
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
