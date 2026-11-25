"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  ApiError,
  cancelJob,
  confirmAnalysis,
  createCase,
  deleteAnalysis,
  finalizeAnalysis,
  formatKst,
  getAnalysis,
  getAnalysisResults,
  getAnalysisStatus,
  getMessages,
  patchAnalysis,
  postMessage,
  retryJob,
} from "@/lib/api";
import type {
  AnalysisDetail,
  AnalysisResultsResponse,
  AnalysisStatusResponse,
  FollowupMessage,
  ProviderChoice,
} from "@/types/api";

export default function AnalysisDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const analysisId = params.id;

  const [detail, setDetail] = useState<AnalysisDetail | null>(null);
  const [statusInfo, setStatusInfo] = useState<AnalysisStatusResponse | null>(null);
  const [results, setResults] = useState<AnalysisResultsResponse | null>(null);
  const [messages, setMessages] = useState<FollowupMessage[]>([]);

  // 로컬 UI 상태 (서버 상태 및 게시 결과 상태와 철저히 분리)
  const [uiBusy, setUiBusy] = useState(false);
  const [pollingError, setPollingError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  // 초안·확인 편집 폼
  const [editTitle, setEditTitle] = useState("");
  const [editPurpose, setEditPurpose] = useState("");
  const [editConcerns, setEditConcerns] = useState("");
  const [editProvider, setEditProvider] = useState<ProviderChoice>("qwen");

  // 후속 대화 / 사례 저장 입력
  const [chatInput, setChatInput] = useState("");
  const [caseTitle, setCaseTitle] = useState("");
  const [caseSummary, setCaseSummary] = useState("");

  const loadAll = useCallback(async (isPoll = false) => {
    try {
      const [d, st] = await Promise.all([
        getAnalysis(analysisId),
        getAnalysisStatus(analysisId),
      ]);
      setDetail(d);
      setStatusInfo(st);
      setPollingError(null);

      if (!isPoll) {
        setEditTitle(d.title || "");
        setEditPurpose(d.purpose_text || "");
        setEditConcerns(d.user_concerns || "");
        setEditProvider(d.provider);
      }

      if (st.status === "completed" || st.run_status === "completed") {
        const [resData, msgData] = await Promise.all([
          getAnalysisResults(analysisId),
          getMessages(analysisId),
        ]);
        setResults(resData);
        setMessages(msgData.messages);
      }
    } catch (err) {
      if (isPoll) {
        // 폴링 실패는 분석 실패가 아니다 (v2.0 13.2절)
        setPollingError("상태 폴링에 일시적으로 실패했습니다. 서버 분석 상태에는 영향이 없으며 자동 재시도합니다.");
      } else if (err instanceof ApiError) {
        setActionError(`${err.message} (${err.code})`);
      } else {
        setActionError("분석 정보를 불러오지 못했습니다.");
      }
    }
  }, [analysisId]);

  useEffect(() => {
    loadAll(false);
  }, [loadAll]);

  useEffect(() => {
    if (!statusInfo) return;
    if (statusInfo.job_status === "queued" || statusInfo.job_status === "running") {
      const timer = setInterval(() => loadAll(true), 2500);
      return () => clearInterval(timer);
    }
  }, [statusInfo, loadAll]);

  async function handleSaveDraft(e: React.FormEvent) {
    e.preventDefault();
    if (!detail) return;
    setActionError(null);
    setActionNotice(null);
    setUiBusy(true);
    try {
      await patchAnalysis(
        analysisId,
        {
          lock_version: detail.lock_version,
          title: editTitle,
          purpose_text: editPurpose,
          user_concerns: editConcerns,
          provider: editProvider,
        },
        crypto.randomUUID(),
      );
      setActionNotice("초안 변경 사항이 저장되었습니다.");
      await loadAll(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "저장에 실패했습니다.");
    } finally {
      setUiBusy(false);
    }
  }

  async function handleConfirm() {
    if (!detail) return;
    setActionError(null);
    setActionNotice(null);
    setUiBusy(true);
    try {
      await confirmAnalysis(
        analysisId,
        {
          lock_version: detail.lock_version,
          purpose_text: editPurpose,
          user_concerns: editConcerns,
          provider: editProvider,
        },
        crypto.randomUUID(),
      );
      setActionNotice("확인 및 분석 재개 요청이 큐에 등록되었습니다.");
      await loadAll(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "확인 요청에 실패했습니다.");
    } finally {
      setUiBusy(false);
    }
  }

  async function handleCancel() {
    if (!statusInfo?.job_id) return;
    setActionError(null);
    setUiBusy(true);
    try {
      await cancelJob(statusInfo.job_id);
      setActionNotice("작업 중단 요청이 반영되었습니다.");
      await loadAll(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "중단 처리에 실패했습니다.");
    } finally {
      setUiBusy(false);
    }
  }

  async function handleRetry() {
    if (!statusInfo?.job_id) return;
    setActionError(null);
    setUiBusy(true);
    try {
      await retryJob(statusInfo.job_id);
      setActionNotice("작업 재시도가 대기열에 등록되었습니다.");
      await loadAll(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "재시도 요청에 실패했습니다.");
    } finally {
      setUiBusy(false);
    }
  }

  async function handleFinalize() {
    setActionError(null);
    setUiBusy(true);
    try {
      const res = await finalizeAnalysis(analysisId, crypto.randomUUID());
      setActionNotice(`게시 확정 완료 (ID: ${res.analysis_finalization_id})`);
      await loadAll(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "게시 확정에 실패했습니다.");
    } finally {
      setUiBusy(false);
    }
  }

  async function handleSendMessage(e: React.FormEvent) {
    e.preventDefault();
    if (!chatInput.trim()) return;
    setActionError(null);
    setUiBusy(true);
    try {
      await postMessage(analysisId, chatInput.trim(), editProvider);
      setChatInput("");
      await loadAll(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "후속 대화 응답 생성에 실패했습니다.");
    } finally {
      setUiBusy(false);
    }
  }

  async function handleSaveCase(e: React.FormEvent) {
    e.preventDefault();
    if (!results) return;
    setActionError(null);
    setUiBusy(true);

    const verifiedSegmentIds = Array.from(
      new Set(
        results.findings.flatMap((f) =>
          f.citations
            .filter((c) => c.verification_status === "verified" && c.segment_id !== null)
            .map((c) => c.segment_id as number),
        ),
      ),
    );
    try {
      await createCase(
        {
          title: caseTitle.trim() || detail?.title || "검증된 약관 사례",
          summary: caseSummary.trim() || results.findings.map((f) => f.conclusion).join(" / "),
          source_analysis_id: analysisId,
          segment_ids: verifiedSegmentIds,
          status: verifiedSegmentIds.length > 0 ? "published" : "draft",
        },
        crypto.randomUUID(),
      );
      setActionNotice("사례가 저장되었습니다.");
      setCaseTitle("");
      setCaseSummary("");
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "사례 저장에 실패했습니다.");
    } finally {
      setUiBusy(false);
    }
  }

  async function handleDelete() {
    if (!confirm("이 분석과 실행·근거·대화 기록을 모두 영구 삭제하시겠습니까?")) return;
    setUiBusy(true);
    try {
      await deleteAnalysis(analysisId);
      router.push("/history");
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "삭제에 실패했습니다.");
      setUiBusy(false);
    }
  }

  const allowed = statusInfo?.allowed_actions || [];
  const publishableCount = results?.findings.filter((f) => f.publish_eligible).length || 0;

  return (
    <div>
      {pollingError && (
        <div className="alert alert-warn" role="status" aria-live="polite">
          {pollingError}
        </div>
      )}
      {actionError && (
        <div className="alert alert-danger" role="alert">
          {actionError}
        </div>
      )}
      {actionNotice && (
        <div className="alert" role="status" aria-live="polite" style={{ background: "#eff6ff" }}>
          {actionNotice}
        </div>
      )}

      {/* 1. 상태 분리 헤더 (서버 작업 상태 / 게시 결과 상태 / 로컬 UI 상태) */}
      <section className="card" aria-labelledby="status-heading">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div>
            <h1 id="status-heading" style={{ margin: "0 0 0.35rem 0" }}>
              {detail?.title || "약관 분석 상세"}
            </h1>
            <p className="muted" style={{ margin: 0 }}>
              분석 ID: {analysisId} · 버전(lock_version): {detail?.lock_version ?? "-"} · 생성(KST):{" "}
              {formatKst(detail?.created_at)}
            </p>
          </div>
          <button type="button" className="btn btn-danger" onClick={handleDelete} disabled={uiBusy}>
            분석 영구 삭제
          </button>
        </div>

        <div className="row" style={{ marginTop: "0.85rem" }} aria-live="polite">
          <span className="badge">
            서버 작업 상태: {statusInfo?.job_status || statusInfo?.status || "로딩 중"}
          </span>
          <span className={`badge ${results?.result_status === "published" ? "badge-ok" : "badge-warn"}`}>
            게시 결과 상태: {results?.result_status || "unpublished"}
          </span>
          <span className="badge">
            로컬 UI 상태: {uiBusy ? "요청 처리 중" : pollingError ? "폴링 재연결 중" : "대기"}
          </span>
          {statusInfo?.current_step && (
            <span className="badge">현재 단계: {statusInfo.current_step}</span>
          )}
          {statusInfo?.model_name && (
            <span className="badge">모델: {statusInfo.model_name} (호출 {statusInfo.model_calls_count}회)</span>
          )}
        </div>

        <div className="row" style={{ marginTop: "0.85rem" }}>
          {allowed.includes("cancel") && (
            <button type="button" className="btn btn-danger" onClick={handleCancel} disabled={uiBusy}>
              작업 중단 (Cancel)
            </button>
          )}
          {allowed.includes("retry") && (
            <button type="button" className="btn btn-primary" onClick={handleRetry} disabled={uiBusy}>
              작업 재시도 (Retry)
            </button>
          )}
        </div>
      </section>

      {/* 2. 요청 확인 · 초안 수정 (waiting_user / extracted / draft) */}
      <section className="card" aria-labelledby="confirm-heading">
        <h2 id="confirm-heading">요청 확인 및 입력 수정</h2>
        {statusInfo && statusInfo.confirmation_questions.length > 0 && (
          <div className="alert alert-warn">
            <strong>사용자 확인이 필요합니다 (A단계):</strong>
            <ul>
              {statusInfo.confirmation_questions.map((q, idx) => (
                <li key={idx}>{q}</li>
              ))}
            </ul>
          </div>
        )}

        <form onSubmit={handleSaveDraft}>
          <div className="field">
            <label htmlFor="edit-title">제목</label>
            <input
              id="edit-title"
              type="text"
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="edit-purpose">이용 목적</label>
            <input
              id="edit-purpose"
              type="text"
              value={editPurpose}
              onChange={(e) => setEditPurpose(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="edit-concerns">우려 사항</label>
            <input
              id="edit-concerns"
              type="text"
              value={editConcerns}
              onChange={(e) => setEditConcerns(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="edit-provider">모델 공급자</label>
            <select
              id="edit-provider"
              value={editProvider}
              onChange={(e) => setEditProvider(e.target.value as ProviderChoice)}
            >
              <option value="qwen">Qwen2.5-14B (기본)</option>
              <option value="gemini">Gemini (사용자 선택)</option>
            </select>
          </div>
          <div className="row">
            <button type="submit" className="btn" disabled={uiBusy}>
              초안 저장 (PATCH)
            </button>
            {(statusInfo?.status === "waiting_user" ||
              statusInfo?.status === "extracted" ||
              statusInfo?.status === "cancelled" ||
              statusInfo?.status === "failed" ||
              allowed.includes("respond")) && (
              <button type="button" className="btn btn-primary" onClick={handleConfirm} disabled={uiBusy}>
                확인 완료 · 분석 실행/재개
              </button>
            )}
          </div>
        </form>
      </section>

      {/* 3. 결과 · 검증된 인용 근거 · 게시 확정 */}
      {results && (
        <section className="card" aria-labelledby="results-heading">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 id="results-heading">분석 결과 및 검증된 법령·판례 근거</h2>
            {results.result_status === "unpublished" && (
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleFinalize}
                disabled={uiBusy || publishableCount === 0}
                title={publishableCount === 0 ? "검증된 인용이 있는 항목이 없어 게시할 수 없습니다." : ""}
              >
                게시 확정 ({publishableCount}건)
              </button>
            )}
          </div>

          <div className="alert alert-warn" role="note">
            {results.disclaimer}
            {results.analysis_finalization_id && (
              <div>
                <strong>확정 게시 ID:</strong> {results.analysis_finalization_id} (확정 시각 KST:{" "}
                {formatKst(results.finalized_at)})
              </div>
            )}
          </div>

          {results.findings.length === 0 ? (
            <p className="muted">표시할 검토 결과가 없습니다.</p>
          ) : (
            results.findings.map((f) => (
              <article key={f.finding_id} className="card" style={{ background: "#fcfcfd" }}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <h3 style={{ margin: 0 }}>
                    [{f.issue_code}] {f.issue_title}
                  </h3>
                  <div className="row">
                    <span className="badge">위험도: {f.risk_level || "-"}</span>
                    <span className={`badge ${f.publish_eligible ? "badge-ok" : "badge-danger"}`}>
                      {f.publish_eligible ? "게시 가능 (코드 검증 통과)" : `게시 차단 (${f.publish_block_reason})`}
                    </span>
                  </div>
                </div>

                <p><strong>결론:</strong> {f.conclusion}</p>
                {f.pro_grounds.length > 0 && (
                  <p><strong>찬성/위험 근거:</strong> {f.pro_grounds.join(" · ")}</p>
                )}
                {f.con_grounds.length > 0 && (
                  <p><strong>반대/방어 근거:</strong> {f.con_grounds.join(" · ")}</p>
                )}
                {f.exceptions.length > 0 && (
                  <p><strong>예외:</strong> {f.exceptions.join(" · ")}</p>
                )}
                {f.limitations.length > 0 && (
                  <p><strong>한계·추가 확인:</strong> {f.limitations.join(" · ")}</p>
                )}

                <div>
                  <strong>인용 검증 내역 ({f.citations.length}건):</strong>
                  {f.citations.map((c) => (
                    <div key={c.citation_id} className="quote-box">
                      <div className="row" style={{ justifyContent: "space-between" }}>
                        <span>
                          [{c.source_type}:{c.source_id}] {c.document_title} ({c.path})
                        </span>
                        <span
                          className={`badge ${
                            c.verification_status === "verified"
                              ? "badge-ok"
                              : c.verification_status === "ambiguous"
                              ? "badge-warn"
                              : "badge-danger"
                          }`}
                        >
                          {c.verification_status}
                        </span>
                      </div>
                      <div>&ldquo;{c.quote}&rdquo;</div>
                    </div>
                  ))}
                </div>
              </article>
            ))
          )}
        </section>
      )}

      {/* 4. 후속 대화 및 사례 저장 */}
      {results && (
        <div className="row" style={{ alignItems: "stretch" }}>
          <section className="card" style={{ flex: "1 1 460px" }} aria-labelledby="chat-heading">
            <h2 id="chat-heading">후속 대화</h2>
            <div style={{ maxHeight: "280px", overflowY: "auto", marginBottom: "0.75rem" }}>
              {messages.length === 0 ? (
                <p className="muted">추가 질문을 입력하면 검증된 근거 범위 내에서 답변합니다.</p>
              ) : (
                messages.map((m) => (
                  <div key={m.message_id} className="quote-box">
                    <strong>{m.role === "user" ? "사용자" : "어시스턴트"}</strong>{" "}
                    <span className="muted">({formatKst(m.created_at)})</span>
                    <div>{m.content}</div>
                  </div>
                ))
              )}
            </div>
            <form onSubmit={handleSendMessage}>
              <div className="field">
                <label htmlFor="followup-input">후속 질문</label>
                <input
                  id="followup-input"
                  type="text"
                  value={chatInput}
                  onChange={(e) => setChatInput(e.target.value)}
                  placeholder="예: 경과실 면책으로 수정할 경우 유의점은 무엇인가요?"
                />
              </div>
              <button type="submit" className="btn btn-primary" disabled={uiBusy}>
                질문 전송
              </button>
            </form>
          </section>

          <section className="card" style={{ flex: "1 1 360px" }} aria-labelledby="save-case-heading">
            <h2 id="save-case-heading">검증된 사례로 저장</h2>
            <p className="muted">공용 사례로 자동 발행되지 않으며 사용자가 명시적으로 저장한 경우만 등록됩니다.</p>
            <form onSubmit={handleSaveCase}>
              <div className="field">
                <label htmlFor="case-title">사례 제목</label>
                <input
                  id="case-title"
                  type="text"
                  value={caseTitle}
                  onChange={(e) => setCaseTitle(e.target.value)}
                  placeholder={detail?.title || "사례 제목"}
                />
              </div>
              <div className="field">
                <label htmlFor="case-summary">요약</label>
                <textarea
                  id="case-summary"
                  rows={3}
                  value={caseSummary}
                  onChange={(e) => setCaseSummary(e.target.value)}
                  placeholder="재사용할 핵심 쟁점 및 결론 요약"
                />
              </div>
              <button type="submit" className="btn" disabled={uiBusy}>
                사례 저장
              </button>
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
