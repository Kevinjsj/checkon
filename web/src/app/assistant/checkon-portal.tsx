"use client";

import { useEffect, useRef, useState } from "react";
import {
  exportRevisedContractDocx,
  exportRevisedContractPdf,
  requestJson,
  resolveApiUrl,
  streamAssistantTurn,
  uploadTermsBatch,
  uploadTermsFile,
  verifyRevisedContractDraft,
  type ContractExportPayload,
  type DraftConsistencyReport,
} from "@/lib/api";
import {
  AI_SELECTION_EVENT,
  DEFAULT_AI_SELECTION,
  readStoredAiSelection,
  type AiSelection,
  type ModelsResponse,
} from "@/lib/ai-settings";
import { IssueCards } from "./issue-cards";
import type {
  AssistantConfig,
  DocumentOverview,
  DocumentSummary,
  Field,
  GuideLegalBasis,
  MustFollowItem,
  PerspectiveSummaryItem,
  RoleChoice,
  RoleFocusPoint,
  SourcePreview,
  SummaryBox,
  SummaryBoxRow,
  Turn,
} from "./checkon-types";
import "./assistant.css";

const fallbackConfig: AssistantConfig = {
  ui_labels: {},
  service_promise: {
    short: "첨부·입력한 계약서·약관의 핵심 조건과 불공정·누락 위험을 법령·판례 근거와 함께 검토하고, 수정 초안 PDF 생성을 지원하는 사전 점검 서비스입니다. 법률 자문·결과 보증을 제공하지 않습니다.",
    detail: "PDF·DOCX·HWPX·TXT 및 여러 장의 계약서 이미지를 자동 정렬·판독하여 8개 주요 계약·약관 유형별 요약표, 수정·보완 가이드, 변경 대비표 포함 인쇄용 수정 계약서 PDF 초안을 제공합니다. 생성된 분석 결과와 수정 예시 문구는 서명 전 참고용이며, 최종 계약 체결 및 법적 분쟁 대응은 법률 전문가의 확인이 필요합니다.",
  },
};

function renderSummaryInline(text: string) {
  // Clean stray OCR ASCII tokens on client defensively too, then highlight **bold** or critical amounts/dates/risks
  const sanitized = text.replace(
    /(?<=[가-힣]\s)(?!(?:KRW|USD|EUR|VAT|NDA|API|SLA|KPI|B2B|B2C|PDF|TXT|PNG|JPG|AM|PM|MB|KB|GB|TB|km|cm|mm)\b)[A-Za-z]{1,4}\)?(?=\s+(?:[가-힣]|[0-9])|\)|$)/g,
    "",
  );
  if (sanitized.includes("**")) {
    return sanitized.split(/(\*\*[^*]+\*\*)/g).map((part, idx) =>
      part.startsWith("**") && part.endsWith("**") && part.length > 4
        ? <strong key={idx} className="summary-key-highlight">{part.slice(2, -2)}</strong>
        : <span key={idx}>{part}</span>,
    );
  }
  const keyTokenRe = /((?:총\s*)?[0-9,]+(?:\s*(?:억|만|천))?\s*원|\d{4}년\s*\d{1,2}월\s*\d{1,2}일|\d+(?:\.\d+)?\s*(?:%|퍼센트|개월|년|시간|일)|위약금|위약벌|보증금 반환\s*유예|가산\s*수당|해지|면책|무효|기한의\s*이익\s*상실)/g;
  return sanitized.split(keyTokenRe).map((part, idx) =>
    idx % 2 === 1
      ? <strong key={idx} className="summary-key-highlight">{part}</strong>
      : <span key={idx}>{part}</span>,
  );
}

function splitSummaryLines(raw: string): string[] {
  const byNewline = raw
    .split(/\n+/)
    .map((ln) => ln.replace(/^[•\-*]\s*/, "").trim())
    .filter(Boolean);
  if (byNewline.length >= 2) return byNewline;
  return raw
    .split(/(?<=[.!?])\s+(?=[가-힣A-Za-z0-9*•\-])/)
    .map((ln) => ln.replace(/^[•\-*]\s*/, "").trim())
    .filter(Boolean);
}

const labels: Record<Field, string> = { role: "입장(역할)", document_type_id: "문서 유형" };
const fields = Object.keys(labels) as Field[];
const roleLabels: Record<string, string> = {
  both: "통합 검토", tenant: "임차인", landlord: "임대인", employee: "근로자",
  employer: "사용자", borrower: "채무자", lender: "채권자",
  consumer: "이용자", provider: "사업자", contractor: "수급인", client: "발주자",
  buyer: "매수인", seller: "매도인", recipient: "정보수령자", discloser: "정보제공자",
};
const CONTRACT_AND_TERMS_TAGS: { code: string; label: string }[] = [
  { code: "contract.lease", label: "임대차계약서" },
  { code: "contract.employment", label: "근로계약서" },
  { code: "contract.loan", label: "금전차용·대출계약서" },
  { code: "contract.service", label: "용역·위탁계약서" },
  { code: "contract.sale", label: "매매·공급계약서" },
  { code: "contract.nda", label: "비밀유지·동업약정서" },
  { code: "terms.service", label: "서비스 이용약관" },
  { code: "terms.insurance", label: "보험·금융약관" },
];
const guidance: Record<string, string> = {
  role: "어느 쪽 입장인지 선택하시면 해당 관점의 맞춤 위험·보호 기준을 안내합니다.",
  document_type_id: "문서 유형을 지정하면 더욱 정확한 필수 요약표를 구성합니다.",
};
const sources: Record<string, string> = { law: "법령", prec: "판례", easylaw: "생활법령 해설" };
const riskLabels: Record<string, string> = { critical: "중요", warn: "주의", info: "참고" };

function ClarifyControls({
  turn,
  busy,
  clarifyText,
  setClarifyText,
  send,
  name,
}: {
  turn: Turn;
  busy: boolean;
  clarifyText: string;
  setClarifyText: (v: string) => void;
  send: (kind: "option" | "free" | "unknown", choice?: Partial<Record<Field, string>>) => Promise<void>;
  name: (field: Field, code: string) => string;
}) {
  if (Object.keys(turn.clarify).length === 0) return null;
  return (
    <section className="assistant-clarify" aria-label="추가 정보 질문">
      {fields.filter((field) => field in turn.clarify).map((field) => (
        <div key={field}>
          <p>{labels[field]} 확인</p>
          <div className="row">
            {turn.clarify[field]?.map((code) => (
              <button className="btn" key={code} disabled={busy} onClick={() => void send("option", { [field]: code })}>
                {name(field, code)}
              </button>
            ))}
          </div>
        </div>
      ))}
      <div className="field">
        <label htmlFor="clarify-text">직접 입력</label>
        <input id="clarify-text" value={clarifyText} disabled={busy} maxLength={4000}
          onChange={(event) => setClarifyText(event.target.value)} />
      </div>
      <div className="row">
        <button className="btn btn-primary" disabled={busy || !clarifyText.trim()} onClick={() => void send("free")}>답변 적용</button>
        <button className="btn" disabled={busy} onClick={() => void send("unknown")}>모르겠다 · 기본값으로 진행</button>
      </div>
    </section>
  );
}

function Answer({
  turn,
  uiLabels,
  readOnly = false,
}: {
  turn: Turn;
  uiLabels: Record<string, string>;
  readOnly?: boolean;
}) {
  const notes = [turn.unconfirmed_facts, turn.question_mode_note, turn.consultation_note, turn.quality_note].filter(Boolean);
  const citationId = (reference: number) => `turn-${turn.turn_no}-source-${reference}`;
  const cards = turn.issue_cards || [];
  const mergedLabels = { ...uiLabels, ...(turn.ui_labels || {}) };
  const bothMode = turn.routing.role === "both";
  const emptyPerspectiveNotice = mergedLabels.empty_perspective_notice || "이 입장에서는 바로 연결된 쟁점 카드가 확인되지 않았습니다.";

  return (
    <div className="answer-layout">
      <div className="answer-main">
        {readOnly && <p className="muted">{mergedLabels.readonly_snapshot_notice || "이전 턴의 읽기 전용 스냅샷 결과입니다."}</p>}
        {turn.emergency_banner?.show && (
          <div className="alert alert-danger" role="alert">
            <strong>긴급 확인 안내</strong> · {turn.emergency_banner.message}
          </div>
        )}
        {cards.length > 0 && <IssueCards cards={cards} labels={mergedLabels} readOnly={readOnly} />}
        {bothMode && cards.length === 0 && (
          <details className="assistant-details">
            <summary>{roleLabels[turn.routing.role || "both"] || "관점별"} 쟁점 카드 상태</summary>
            <p className="muted">{emptyPerspectiveNotice}</p>
          </details>
        )}
        {turn.answer && <p className="answer-lead">{turn.answer}</p>}
        {(turn.claims.length > 0 || bothMode) && (
          <div className={bothMode ? "answer-sections answer-sections-paired" : "answer-sections"}>
            {turn.sections.map((section, index) => {
              const claims = turn.claims.filter((claim) => claim.section === section);
              return (
                <section key={section} className={bothMode && (index === 1 || index === 2) ? "answer-perspective" : "answer-section"}>
                  <h3>{roleLabels[section] || section}</h3>
                  {claims.length === 0 && (
                    <details className="assistant-details">
                      <summary className="muted">이 입장 설명 보기</summary>
                      <p className="muted">{emptyPerspectiveNotice}</p>
                    </details>
                  )}
                  {claims.map((claim, claimIndex) => (
                    <div key={claimIndex} className="answer-claim">
                      <p>{claim.text}{" "}{claim.references.map((reference) => (
                        <a className="citation-ref" key={reference} href={`#${citationId(reference)}`} aria-label={`인용 근거 R${reference} 보기`}>R{reference}</a>
                      ))}</p>
                      {claim.status === "warning" && <small>인용이 이 설명을 뒷받침하는지 원문에서 확인해 주세요.</small>}
                    </div>
                  ))}
                </section>
              );
            })}
          </div>
        )}
        {turn.risks.length > 0 && <section className="answer-section">
          <h3>검토할 조항</h3>
          <ul className="answer-risks">{turn.risks.map((risk, index) => (
            <li key={index}>
              <span className={`badge ${risk.level === "critical" ? "badge-danger" : risk.level === "warn" ? "badge-warn" : ""}`}>{riskLabels[risk.level] || risk.level}</span>
              <div><strong>{risk.label}</strong>{risk.match && <p className="muted">{risk.match}</p>}</div>
            </li>
          ))}</ul>
        </section>}
        {turn.packets.map((packet, index) => <details key={index} className="assistant-details">
          <summary>문서 {index + 1} · {turn.options.document_type_id[packet.type] || packet.type}</summary>
          <ul>{packet.blocks.map((block, blockIndex) => <li key={blockIndex}>
            {block.number ? `제${block.number}조 ` : ""}{block.title || block.kind}
            {block.categories.length > 0 && ` · ${block.categories.join(", ")}`}
            {block.note && ` · ${block.note}`}
          </li>)}</ul>
        </details>)}
        {turn.expert_resources && turn.expert_resources.length > 0 && (
          <section className="answer-section" aria-label="공식 상담·지원 기관">
            <h3>공식 상담·지원 기관</h3>
            <ul>{turn.expert_resources.map((res) => (
              <li key={res.id}>
                <strong>{res.name}</strong>{res.contact_note && ` · ${res.contact_note}`}
                {res.url && <> (<a href={res.url} target="_blank" rel="noreferrer">공식 안내</a>)</>}
              </li>
            ))}</ul>
          </section>
        )}
        {notes.length > 0 && (
          <section className="answer-aid" aria-label={mergedLabels.explanation_aid_title || "설명 보조"}>
            <h3>{mergedLabels.explanation_aid_title || "관련 법령 해설·참고 설명"}</h3>
            <ul className="answer-notes">{notes.map((note) => <li key={note}>{note}</li>)}</ul>
          </section>
        )}
      </div>
      <aside className="answer-sources" aria-label="인용 근거">
        <h3>인용 근거 {turn.citations.length > 0 && <span>{turn.citations.length}건</span>}</h3>
        {turn.citations.length === 0 && <p className="muted">표시할 인용 근거가 없습니다.</p>}
        {turn.citations.map((citation, index) => (
          <div className="source-card" id={citationId(index + 1)} tabIndex={-1} key={index}>
            <div className="source-kicker"><span>R{index + 1}</span>{sources[citation.source_type] || citation.source_type}</div>
            <strong>{citation.title}</strong>
            {citation.path && <p className="source-path">{citation.path}</p>}
            <blockquote>{citation.quote}</blockquote>
            {citation.source_type === "easylaw" && (
              <a href={citation.source_url && /^https:\/\/(?:www\.)?easylaw\.go\.kr\//.test(citation.source_url) ?
                citation.source_url : "https://www.easylaw.go.kr/"}>법제처 찾기 쉬운 생활법령정보(easylaw.go.kr) <span aria-hidden="true">↗</span></a>
            )}
          </div>
        ))}
      </aside>
    </div>
  );
}

async function extract(
  files: File[],
  onProgress: (pct: number, msg: string) => void,
  ai?: AiSelection,
) {
  const useBatch = files.length > 1;
  const first = files[0];
  const isLargeSingle = !useBatch && first.size > 1_500_000;
  const isImageLike = files.some((f) => /\.(png|jpe?g)$/i.test(f.name) || f.type.startsWith("image/"));
  onProgress(
    8,
    useBatch
      ? `문서 ${files.length}개 업로드 및 순서대로 판독 중…`
      : isLargeSingle && !isImageLike
        ? `대용량 문서(${(first.size / (1024 * 1024)).toFixed(1)}MB) 업로드 중…`
        : "문서에서 텍스트 및 표 구조를 정확히 판독하는 중…",
  );
  const useBackground = isLargeSingle && ai?.provider !== "gemini";
  const upload = useBatch
    ? await uploadTermsBatch(files, false, ai?.provider, ai?.model)
    : await uploadTermsFile(first, crypto.randomUUID(), !useBackground, useBackground, ai?.provider, ai?.model);
  if (upload.extraction_status === "failed" || upload.status === "failed") {
    throw new Error(upload.error_message || "문서에서 텍스트를 추출하지 못했습니다.");
  }
  if ((upload.extraction_status === "completed" || upload.extraction_status === "partial") && upload.artifact_id) {
    onProgress(18, "문서 텍스트 추출 완료, 정밀 분석 준비 중…");
    return upload.artifact_id;
  }
  for (let attempt = 0; attempt < 600; attempt++) {
    const job = await requestJson<{
      status: string;
      result?: { artifact_id?: string; done_pages?: number; total_pages?: number; done_files?: number; total_files?: number };
      last_error_message?: string;
    }>(upload.status_url);
    if (job.status === "completed" && job.result?.artifact_id) {
      onProgress(18, "문서 판독 완료, 정밀 분석 준비 중…");
      return job.result.artifact_id;
    }
    if (job.result?.done_pages && job.result?.total_pages) {
      const pct = 8 + Math.min(10, Math.round((job.result.done_pages / job.result.total_pages) * 10));
      onProgress(pct, `대용량 문서 OCR/판독 중 (${job.result.done_pages} / ${job.result.total_pages}쪽)…`);
    } else if (job.result?.total_files) {
      const pct = 8 + Math.min(10, Math.round(((job.result.done_files || 0) / job.result.total_files) * 10));
      onProgress(pct, `여러 파일 판독 중 (${(job.result.done_files || 0) + 1} / ${job.result.total_files}건)…`);
    }
    if (["completed", "failed", "dead_letter", "cancelled"].includes(job.status)) {
      throw new Error(job.last_error_message || "문서에서 텍스트를 추출하지 못했습니다.");
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error("문서 추출 시간이 초과되었습니다. 파일 상태를 확인해 주세요.");
}

export function CheckonPortal() {
  const [config, setConfig] = useState<AssistantConfig>(fallbackConfig);
  const [selectedContractTag, setSelectedContractTag] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [edits, setEdits] = useState<Partial<Record<Field, string>>>({});
  const [clarifyText, setClarifyText] = useState("");
  const [busy, setBusy] = useState(false);
  const [progressPct, setProgressPct] = useState(0);
  const [progressMsg, setProgressMsg] = useState("");
  const [error, setError] = useState("");
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  const [excludedGuides, setExcludedGuides] = useState<Record<number, boolean>>({});
  const [checkedInfoGuides, setCheckedInfoGuides] = useState<Record<number, boolean>>({});
  const [originalViewMode, setOriginalViewMode] = useState<"file" | "text">("file");
  const [originalPageIdx, setOriginalPageIdx] = useState(0);
  const [customRevisions, setCustomRevisions] = useState<Record<number, string>>({});
  const [editingGuideIdx, setEditingGuideIdx] = useState<Record<number, boolean>>({});
  const [missingFillValues, setMissingFillValues] = useState<Record<number, string>>({});
  const [includeDiffTable, setIncludeDiffTable] = useState(true);
  const [includeTrackedCopy, setIncludeTrackedCopy] = useState(true);
  const [exportMode, setExportMode] = useState<"auto" | "standard_template" | "preserve_original">("auto");
  const [exportingPdf, setExportingPdf] = useState(false);
  const [exportingDocx, setExportingDocx] = useState(false);
  const [verifyingDraft, setVerifyingDraft] = useState(false);
  const [draftCheck, setDraftCheck] = useState<DraftConsistencyReport | null>(null);
  const [selectedAi, setSelectedAi] = useState<AiSelection>(DEFAULT_AI_SELECTION);
  const [reviewSectionTab, setReviewSectionTab] = useState<"all" | "summary" | "guides">("all");
  const [guideFilter, setGuideFilter] = useState<"all" | "fix" | "supplement">("all");
  const [guideFeedback, setGuideFeedback] = useState<Record<number, "helpful" | "false_positive">>({});
  const [guideFeedbackBusy, setGuideFeedbackBusy] = useState<Record<number, boolean>>({});
  const [missedTrapOpen, setMissedTrapOpen] = useState(false);
  const [missedTrapClause, setMissedTrapClause] = useState("");
  const [missedTrapNote, setMissedTrapNote] = useState("");
  const [missedTrapBusy, setMissedTrapBusy] = useState(false);
  const [missedTrapMessage, setMissedTrapMessage] = useState("");
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const [isDragActive, setIsDragActive] = useState(false);
  const dragDepth = useRef(0);
  const questionInput = useRef<HTMLTextAreaElement>(null);

  function addFilesFromList(incoming: File[]) {
    if (incoming.length === 0) return;
    const allowed = new Set(["txt", "pdf", "docx", "hwpx", "png", "jpg", "jpeg"]);
    const accepted: File[] = [];
    const rejectedNames: string[] = [];
    for (const file of incoming) {
      const ext = file.name.split(".").pop()?.toLowerCase() || "";
      if (allowed.has(ext)) {
        accepted.push(file);
      } else {
        rejectedNames.push(file.name);
      }
    }
    if (accepted.length > 0) {
      setFiles((prev) => [...prev, ...accepted]);
      setError("");
    }
    if (rejectedNames.length > 0) {
      setError(`지원하지 않는 파일 형식입니다: ${rejectedNames.join(", ")} (지원: PDF, TXT, DOCX, HWPX, PNG, JPG, JPEG)`);
    }
  }

  function copyRecommended(idx: number, textValue: string) {
    if (!textValue) return;
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(textValue).catch(() => { /* ignore clipboard errors */ });
    }
    setCopiedIdx(idx);
    window.setTimeout(() => {
      setCopiedIdx((prev) => (prev === idx ? null : prev));
    }, 1800);
  }
  const documentInput = useRef<HTMLInputElement>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const errorAlert = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    void requestJson<AssistantConfig>("/api/v1/assistant/config")
      .then((data) => setConfig(data))
      .catch(() => { /* keep static fallback */ });
    const stored = readStoredAiSelection();
    if (stored) {
      setSelectedAi(stored);
    } else {
      void requestJson<ModelsResponse>("/api/v1/assistant/models")
        .then((data) => {
          const restored = readStoredAiSelection(data.models);
          setSelectedAi(restored || { provider: data.default_provider, model: data.default_model });
        })
        .catch(() => { /* keep default */ });
    }
    function onSelectionChanged(ev: Event) {
      const detail = (ev as CustomEvent<AiSelection>).detail;
      if (detail?.provider && detail?.model) setSelectedAi(detail);
    }
    window.addEventListener(AI_SELECTION_EVENT, onSelectionChanged);
    return () => window.removeEventListener(AI_SELECTION_EVENT, onSelectionChanged);
  }, []);

  useEffect(() => {
    if (!lightboxUrl) return;
    function onKeyDown(ev: KeyboardEvent) {
      if (ev.key === "Escape") setLightboxUrl(null);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightboxUrl]);

  const current = turns[0];
  const name = (field: Field, code: string) =>
    (field === "role" ? roleLabels[code] : current.options?.[field]?.[code]) || code;
  const selectedTagLabel = CONTRACT_AND_TERMS_TAGS.find((t) => t.code === selectedContractTag)?.label;

  function buildExportPayload(): ContractExportPayload | null {
    if (!current || !current.must_follow_items?.length) return null;
    const items = current.must_follow_items;
    const shortRole = (current.document_summary?.role_label || name("role", current.routing.role || "both"))
      .replace(/\s*\([^)]*\)/g, "")
      .trim();
    const legalBasisFor = (idx: number) =>
      (current.guide_legal_bases?.find((gb) => gb.guide_index === idx)?.evidence_refs || [])
        .slice(0, 2)
        .map((ev) => `${ev.title}${ev.path ? ` ${ev.path}` : ""}`)
        .join(" · ");

    const revisions: ContractExportPayload["revisions"] = [];
    const additions: ContractExportPayload["additions"] = [];
    const cautions: NonNullable<ContractExportPayload["cautions"]> = [];
    items.forEach((mf, idx) => {
      if (mf.category === "prohibition") {
        if (excludedGuides[idx]) return;
        revisions.push({
          menu_label: mf.clause_title,
          original_text: mf.original_text || mf.quote || "",
          extra_originals: mf.match_texts || [],
          revised_text: (customRevisions[idx] ?? mf.recommended_text ?? mf.action_text).trim(),
          legal_basis: legalBasisFor(idx),
          contradiction_note: mf.contradicts_clause_index
            ? `조항 모순 대상: ${mf.contradicts_clause_title || `조항 ${mf.contradicts_clause_index}`}`
            : "",
        });
      } else if (mf.category === "missing_fill") {
        if (excludedGuides[idx]) return;
        additions.push({
          menu_label: mf.clause_title,
          value: (missingFillValues[idx] ?? "").trim(),
          example: mf.recommended_text || mf.action_text || "",
          legal_basis: legalBasisFor(idx),
        });
      } else {
        cautions.push({
          menu_label: mf.clause_title,
          action_text: mf.action_text,
          deadline_or_condition: mf.deadline_or_condition || "",
          reason: (mf.reason || mf.consequence || "").trim(),
          checked: Boolean(checkedInfoGuides[idx]),
          legal_basis: legalBasisFor(idx),
        });
      }
    });
    return {
      session_id: current.session_id,
      artifact_id: current.source_preview?.artifact_id,
      doc_type_id: current.understood?.document_type_id || current.document_overview?.document_type_id || null,
      doc_type_name: current.document_summary?.doc_type_name || "계약서",
      role_label: shortRole,
      revisions,
      additions,
      cautions,
      summary_rows: (current.document_summary?.summary_box?.rows || []).map((r) => ({
        key: r.key,
        label: r.label,
        value: r.value,
        status: r.status,
      })),
      include_diff_table: includeDiffTable,
      include_tracked_copy: includeTrackedCopy,
      export_mode: exportMode,
    };
  }

  function triggerBlobDownload(blob: Blob, filename: string) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function handleVerifyDraft() {
    const payload = buildExportPayload();
    if (!payload) return;
    setVerifyingDraft(true);
    setError("");
    try {
      const report = await verifyRevisedContractDraft(payload);
      setDraftCheck(report);
    } catch (err) {
      setError(err instanceof Error ? err.message : "수정본 상충 검증에 실패했습니다.");
    } finally {
      setVerifyingDraft(false);
    }
  }

  async function handleExportDocx() {
    const payload = buildExportPayload();
    if (!payload) return;
    setExportingDocx(true);
    setError("");
    try {
      const { blob, report } = await exportRevisedContractDocx(payload);
      if (report) setDraftCheck(report);
      triggerBlobDownload(blob, "checkon_표준양식_수정계약서.docx");
    } catch (err) {
      setError(err instanceof Error ? err.message : "표준 양식 DOCX 생성에 실패했습니다.");
    } finally {
      setExportingDocx(false);
    }
  }

  async function handleExportPdf() {
    const payload = buildExportPayload();
    if (!payload) return;
    setExportingPdf(true);
    setError("");
    try {
      const { blob, report } = await exportRevisedContractPdf(payload);
      if (report) setDraftCheck(report);
      triggerBlobDownload(blob, "checkon_수정_계약서_초안.pdf");
    } catch (err) {
      setError(err instanceof Error ? err.message : "수정 계약서 PDF 생성에 실패했습니다.");
    } finally {
      setExportingPdf(false);
    }
  }

  async function send(
    kind: "question" | "edit" | "switch_role" | "unknown" | "option" | "free",
    choice?: Partial<Record<Field, string>>,
  ) {
    setBusy(true);
    setProgressPct(kind === "question" && files.length > 0 ? 6 : 18);
    setProgressMsg(kind === "switch_role" ? "선택한 당사자 관점으로 재정렬하는 중…" : "분석 요청을 준비하는 중…");
    setError("");
    try {
      const artifact =
        kind === "question" && files.length > 0
          ? await extract(
              files,
              (pct, msg) => {
                setProgressPct(pct);
                setProgressMsg(msg);
              },
              selectedAi,
            )
          : undefined;
      if (kind === "question") {
        setProgressPct((prev) => Math.max(prev, 20));
        setProgressMsg("계약서 통합 허점·분쟁 소지 및 법령 대조 시작…");
      }
      const trimmed = question.trim();
      const isDocInput = kind === "question" && (Boolean(artifact) || trimmed.length > 0);
      const requestBody: Record<string, unknown> = {
        session_id: isDocInput ? undefined : current?.session_id,
        question: kind === "question" ? trimmed || "첨부 문서를 검토해 주세요."
          : kind === "free" ? clarifyText.trim() : "분석 조건 수정",
        artifact_id: artifact,
        corrections: kind === "edit" ? edits : choice || {},
        clarify_response: kind === "option" || kind === "free" || kind === "unknown",
        dont_know: kind === "unknown",
        select_role: false,
        document_type_hint: selectedContractTag || undefined,
        ai_provider: selectedAi.provider,
        ai_model: selectedAi.model,
      };
      if (isDocInput && !artifact && trimmed) {
        requestBody.document_text = trimmed;
        requestBody.question = selectedTagLabel
          ? `입력한 ${selectedTagLabel}의 수정·보완 사항과 법적 분쟁 소지를 요약하고 검토해 주세요.`
          : "입력한 계약서·약관의 수정·보완 사항과 법적 분쟁 소지를 요약하고 검토해 주세요.";
      }
      const result = await streamAssistantTurn<Turn>(requestBody, (ev) => {
        setProgressPct(ev.percent);
        if (ev.label) setProgressMsg(ev.label);
      });
      setTurns((previous) => [result, ...previous]);
      setCopiedIdx(null);
      setExcludedGuides({});
      setCheckedInfoGuides({});
      setOriginalViewMode("file");
      setOriginalPageIdx(0);
      setCustomRevisions({});
      setEditingGuideIdx({});
      setMissingFillValues({});
      setReviewSectionTab("all");
      setGuideFilter("all");
      setGuideFeedback({});
      setGuideFeedbackBusy({});
      setMissedTrapOpen(false);
      setMissedTrapClause("");
      setMissedTrapNote("");
      setMissedTrapMessage("");
      setDraftCheck(null);
      setLightboxUrl(null);
      setEdits({});
      setClarifyText("");
      if (kind === "question") {
        setQuestion("");
        setFiles([]);
        if (documentInput.current) documentInput.current.value = "";
      }
      requestAnimationFrame(() => resultHeading.current?.focus());
    } catch (err) {
      setError(err instanceof Error ? err.message : "요청을 처리하지 못했습니다.");
      requestAnimationFrame(() => errorAlert.current?.focus());
    } finally {
      setBusy(false);
      setProgressPct(0);
      setProgressMsg("");
    }
  }

  async function submitGuideFeedback(idx: number, mf: MustFollowItem, kind: "helpful" | "false_positive") {
    if (!current || guideFeedbackBusy[idx]) return;
    setGuideFeedbackBusy((prev) => ({ ...prev, [idx]: true }));
    try {
      await requestJson("/api/v1/playbooks/feedback", {
        method: "POST",
        body: JSON.stringify({
          session_id: current.session_id || null,
          document_type_id: current.understood?.document_type_id || current.document_overview?.document_type_id || null,
          playbook_rule_id: mf.playbook_rule_id ?? null,
          clause_index: mf.primary_clause_index ?? null,
          clause_title: mf.clause_title || null,
          feedback_kind: kind,
          user_note: kind === "false_positive" ? mf.action_text : null,
        }),
      });
      setGuideFeedback((prev) => ({ ...prev, [idx]: kind }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "피드백 전송에 실패했습니다.");
    } finally {
      setGuideFeedbackBusy((prev) => ({ ...prev, [idx]: false }));
    }
  }

  async function submitMissedTrap() {
    if (!current || missedTrapBusy || !missedTrapNote.trim()) return;
    setMissedTrapBusy(true);
    setMissedTrapMessage("");
    try {
      await requestJson("/api/v1/playbooks/feedback", {
        method: "POST",
        body: JSON.stringify({
          session_id: current.session_id || null,
          document_type_id: current.understood?.document_type_id || current.document_overview?.document_type_id || null,
          clause_title: missedTrapClause.trim() || null,
          feedback_kind: "missed_trap",
          user_note: missedTrapNote.trim(),
        }),
      });
      setMissedTrapClause("");
      setMissedTrapNote("");
      setMissedTrapMessage("제보가 등록되었습니다. 상단 '표준 기준 관리' 메뉴에서 검토 후 플레이북 규칙에 반영할 수 있습니다.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "미탐 제보 전송에 실패했습니다.");
    } finally {
      setMissedTrapBusy(false);
    }
  }

  const clarifyIntegrated = current ? current.missing_fields.length > 0 && current.missing_fields.length <= 2 : false;
  const searchPlaceholder = selectedTagLabel
    ? `${selectedTagLabel} 전문을 붙여넣거나 파일을 끌어다 놓으세요 (+ 첨부)`
    : "계약서·약관 전문을 붙여넣거나 파일을 끌어다 놓으세요 (+ 첨부)";

  return (
    <div className="assistant-page">
      {(busy || exportingPdf) && (() => {
        const pct = exportingPdf ? 90 : Math.max(5, Math.min(100, progressPct));
        const label = exportingPdf
          ? "수정 반영 내용과 법령 근거 대비표로 PDF 초안을 생성하고 있습니다…"
          : (progressMsg || "CHECKON이 문서를 판독하고 관련 법령·판례 근거를 확인하고 있습니다.");
        const stages = [
          { min: 10, name: "① 판독·분류" },
          { min: 38, name: "② 법령·수치검증" },
          { min: 56, name: "③ 허점 분석" },
          { min: 74, name: "④ 수정안 생성" },
          { min: 90, name: "⑤ 완료" },
        ];
        return (
          <aside className="top-progress-banner" role="status" aria-live="polite" aria-label="실시간 문서 분석 진행률">
            <div className="top-progress-head">
              <span className="top-progress-title">
                <span className="top-progress-dot" aria-hidden="true" />
                <strong>{label}</strong>
              </span>
              <span className="top-progress-pct">{pct}%</span>
            </div>
            <div
              className="top-progress-track"
              role="progressbar"
              aria-valuenow={pct}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div className="top-progress-fill" style={{ width: `${pct}%` }} />
            </div>
            <div className="top-progress-steps" aria-hidden="true">
              {stages.map((st) => (
                <span key={st.name} className={`top-progress-step ${pct >= st.min ? "is-active" : ""}`}>
                  {st.name}
                </span>
              ))}
            </div>
          </aside>
        );
      })()}
      <section
        className={`checkon-portal ${current ? "is-compact" : ""}${isDragActive ? " is-drag-active" : ""}`}
        aria-labelledby="assistant-heading"
        onDragEnter={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (busy) return;
          dragDepth.current += 1;
          if (event.dataTransfer?.types?.includes("Files")) {
            setIsDragActive(true);
          }
        }}
        onDragOver={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (!busy && event.dataTransfer) {
            event.dataTransfer.dropEffect = "copy";
          }
        }}
        onDragLeave={(event) => {
          event.preventDefault();
          event.stopPropagation();
          dragDepth.current = Math.max(0, dragDepth.current - 1);
          if (dragDepth.current === 0) {
            setIsDragActive(false);
          }
        }}
        onDrop={(event) => {
          event.preventDefault();
          event.stopPropagation();
          dragDepth.current = 0;
          setIsDragActive(false);
          if (busy) return;
          const dropped = Array.from(event.dataTransfer?.files ?? []);
          addFilesFromList(dropped);
        }}
      >
        <div className="checkon-stage">
          <div className="checkon-wordmark-wrap">
            <h1 id="assistant-heading" className="checkon-logo" aria-label="CHECKON">
              <span>CHECK</span><span className="logo-on">ON</span>
            </h1>
            {!current && (
              <p className="checkon-tagline">계약서 싸인전엔 CHECKON</p>
            )}
          </div>

          <form
            id="question-composer"
            className="checkon-search-form"
            onSubmit={(event) => {
              event.preventDefault();
              if (!busy && (files.length > 0 || question.trim())) void send("question");
            }}
          >
            <div className={`checkon-search-pill${files.length > 0 ? " has-files" : ""}${isDragActive ? " is-drag-active" : ""}`}>
              {isDragActive && (
                <div className="checkon-drop-hint" role="status">
                  여기에 파일을 놓으면 바로 첨부됩니다 (PDF · DOCX · HWPX · TXT · 이미지)
                </div>
              )}
              {files.length > 0 && (
                <div className="checkon-file-row is-inside-pill">
                  {files.map((f, fIdx) => (
                    <span key={`${f.name}-${fIdx}`} className="checkon-file-chip">
                      📎 {f.name} ({(f.size / (1024 * 1024) >= 0.1 ? `${(f.size / (1024 * 1024)).toFixed(1)}MB` : `${Math.max(1, Math.round(f.size / 1024))}KB`)})
                      <button
                        type="button"
                        aria-label={`${f.name} 제거`}
                        disabled={busy}
                        onClick={() => setFiles((prev) => prev.filter((_, i) => i !== fIdx))}
                      >
                        ✕
                      </button>
                    </span>
                  ))}
                  {files.length > 1 && (
                    <button
                      type="button"
                      className="checkon-file-clear-all"
                      disabled={busy}
                      onClick={() => setFiles([])}
                    >
                      전체 지우기 ({files.length}개)
                    </button>
                  )}
                </div>
              )}
              <div className="checkon-search-input-row">
                <button
                  type="button"
                  className="checkon-attach-btn"
                  title="계약서·약관 파일 또는 여러 장 사진 첨부 (PDF 최대 500쪽/50MB, TXT, DOCX, HWPX, PNG, JPEG)"
                  aria-label="문서 또는 이미지 첨부 (다중 선택 가능)"
                  disabled={busy}
                  onClick={() => documentInput.current?.click()}
                >
                  +
                </button>
                <input
                  ref={documentInput}
                  id="legal-document"
                  className="checkon-hidden-file"
                  type="file"
                  multiple
                  accept=".txt,.pdf,.docx,.hwpx,.png,.jpg,.jpeg"
                  disabled={busy}
                  onChange={(event) => {
                    const picked = Array.from(event.target.files ?? []);
                    addFilesFromList(picked);
                    if (documentInput.current) documentInput.current.value = "";
                  }}
                />
                <textarea
                  ref={questionInput}
                  id="legal-question"
                  className="checkon-search-input"
                  rows={1}
                  aria-label="CHECKON 계약서·약관 입력"
                  value={question}
                  disabled={busy}
                  maxLength={120000}
                  placeholder={searchPlaceholder}
                  onChange={(event) => setQuestion(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && !event.shiftKey) {
                      event.preventDefault();
                      if (!busy && (files.length > 0 || question.trim())) void send("question");
                    }
                  }}
                />
                {question && (
                  <button
                    type="button"
                    className="checkon-clear-btn"
                    aria-label="입력 지우기"
                    disabled={busy}
                    onClick={() => {
                      setQuestion("");
                      questionInput.current?.focus();
                    }}
                  >
                    ✕
                  </button>
                )}
                <button
                  type="submit"
                  className="checkon-submit-pill"
                  disabled={busy || (files.length === 0 && !question.trim())}
                >
                  <span aria-hidden="true">✦</span>
                  <span>{busy ? "판독 중…" : "AI 검토"}</span>
                </button>
              </div>
            </div>

            <div className="checkon-helpers">
              <div className="checkon-domain-pills" role="group" aria-label="계약서 및 약관 종류">
                <button
                  type="button"
                  className="checkon-domain-pill"
                  aria-pressed={selectedContractTag === null}
                  disabled={busy}
                  onClick={() => {
                    setSelectedContractTag(null);
                    questionInput.current?.focus();
                  }}
                >
                  전체
                </button>
                {CONTRACT_AND_TERMS_TAGS.map((item) => (
                  <button
                    type="button"
                    key={item.code}
                    className="checkon-domain-pill"
                    aria-pressed={selectedContractTag === item.code}
                    disabled={busy}
                    onClick={() => {
                      setSelectedContractTag(selectedContractTag === item.code ? null : item.code);
                      questionInput.current?.focus();
                    }}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            {busy && (
              <p className="composer-status" role="status">
                {progressMsg || "CHECKON이 문서를 판독하고 관련 법령·판례 근거를 확인하고 있습니다."}
              </p>
            )}
            {error && <p ref={errorAlert} tabIndex={-1} className="alert alert-danger" role="alert">{error}</p>}
          </form>
        </div>
      </section>

      <section className="checkon-promise" aria-label="서비스 안내 및 기준">
        <details className="checkon-promise-details" open>
          <summary className="checkon-promise-summary">
            <span className="checkon-promise-title">
              <span className="checkon-promise-badge">안내</span>
              <span>서비스 이용 기준 및 법적 안내</span>
            </span>
            <span className="clause-expand-cue" aria-hidden="true">▾</span>
          </summary>
          <div className="checkon-promise-body">
            <p className="checkon-promise-lead">{config.service_promise.short}</p>
          </div>
        </details>
      </section>

      {current && current.stage === "select_role" && (
        <article className="card role-gate-card" aria-labelledby="role-gate-heading">
          <ol className="review-stepper" aria-label="검토 진행 단계">
            <li className="is-done"><span>1</span>문서 파악</li>
            <li className="is-current"><span>2</span>역할 선택</li>
            <li><span>3</span>중요 기준</li>
            <li><span>4</span>핵심 요약</li>
            <li><span>5</span>행동 가이드</li>
            <li><span>6</span>적법 근거</li>
          </ol>
          <div className="step-kicker-row">
            <span className="step-kicker">① 파악된 문서 정보</span>
            <span className="badge badge-ok">{current.document_overview?.document_type_name || "약관·계약서"}</span>
            <span className="muted">총 {current.document_overview?.clause_count ?? 0}개 조항 감지</span>
          </div>
          {current.document_overview?.party_labels && current.document_overview.party_labels.length > 0 && (
            <p className="muted step-party-line">
              감지된 당사자 입장: {current.document_overview.party_labels.join(" · ")}
            </p>
          )}
          <div className="step-kicker-row">
            <span className="step-kicker">② 문서 내 역할 선택</span>
          </div>
          <h2 id="role-gate-heading" ref={resultHeading} tabIndex={-1}>
            문서에서 어떤 역할(입장)이신가요?
          </h2>
          <p className="muted">
            역할을 선택하면 ③문서 유형×역할별 중요사항 → ④핵심내용 종합 요약 → ⑤실전 행동·수정 가이드 → ⑥행동 가이드의 적법성 법적 근거까지 6단계 흐름으로 안내합니다.
          </p>
          {current.document_overview && current.document_overview.clause_titles.length > 0 && (
            <details className="assistant-details">
              <summary>파악된 조항 목차 보기 ({current.document_overview.clause_count}건)</summary>
              <ul className="clause-preview-list">
                {current.document_overview.clause_titles.map((t, i) => <li key={i}>{t}</li>)}
              </ul>
            </details>
          )}
          <div className="role-choice-grid" role="group" aria-label="계약 입장 선택">
            {(current.role_choices || []).map((rc) => (
              <button
                type="button"
                key={rc.code}
                className="role-choice-btn"
                disabled={busy}
                onClick={() => void send("option", { role: rc.code })}
              >
                <strong>{rc.label}</strong>
                <small>{rc.description}</small>
                <span className="role-choice-cta">이 역할로 3~6단계 검토하기 →</span>
              </button>
            ))}
          </div>
        </article>
      )}

      {current && current.stage !== "select_role" && <article className="card assistant-result">
        {current.stage === "reviewed" ? (
          <header className="result-header is-reviewed-slim">
            <div className="reviewed-title-row">
              <div className="reviewed-title-left">
                <h2 ref={resultHeading} tabIndex={-1}>
                  {current.document_overview?.document_type_name || "약관·계약서"} 검토 결과
                </h2>
                <div className="reviewed-meta-chips">
                  {current.document_overview && (
                    <span className="legality-counts-chip">
                      총 {current.document_overview.clause_count}개 조항
                    </span>
                  )}
                  {current.must_follow_items && current.must_follow_items.length > 0 && (() => {
                    const fixCnt = current.must_follow_items.filter((it) => it.category === "prohibition").length;
                    const supCnt = current.must_follow_items.length - fixCnt;
                    const contraCnt = current.contradiction_pairs?.length || current.legality_assessment?.counts?.contradictions || 0;
                    return (
                      <>
                        {fixCnt > 0 && (
                          <span className="legality-counts-chip is-danger">
                            수정 {fixCnt}건
                          </span>
                        )}
                        {contraCnt > 0 && (
                          <span className="legality-counts-chip is-danger">
                            상호 모순 {contraCnt}건
                          </span>
                        )}
                        {supCnt > 0 && (
                          <span className="legality-counts-chip">
                            보완 {supCnt}건
                          </span>
                        )}
                      </>
                    );
                  })()}
                </div>
              </div>
              <div className="reviewed-top-actions">
                <div className="reviewed-view-tabs" role="tablist" aria-label="검토 결과 섹션 보기">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={reviewSectionTab === "all"}
                    className={`reviewed-view-tab${reviewSectionTab === "all" ? " is-active" : ""}`}
                    onClick={() => setReviewSectionTab("all")}
                  >
                    전체 보기
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={reviewSectionTab === "summary"}
                    className={`reviewed-view-tab${reviewSectionTab === "summary" ? " is-active" : ""}`}
                    onClick={() => setReviewSectionTab("summary")}
                  >
                    핵심 요약·조건표
                  </button>
                  {current.must_follow_items && current.must_follow_items.length > 0 && (
                    <button
                      type="button"
                      role="tab"
                      aria-selected={reviewSectionTab === "guides"}
                      className={`reviewed-view-tab${reviewSectionTab === "guides" ? " is-active" : ""}`}
                      onClick={() => setReviewSectionTab("guides")}
                    >
                      수정·보완 가이드
                    </button>
                  )}
                </div>
                {current.must_follow_items && current.must_follow_items.length > 0 && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busy || exportingPdf || !current.session_id}
                    onClick={() => void handleExportPdf()}
                  >
                    {exportingPdf ? "PDF 생성 중…" : "PDF 다운로드"}
                  </button>
                )}
              </div>
            </div>
          </header>
        ) : (
          <>
            <header className="result-header">
              <h2 ref={resultHeading} tabIndex={-1}>
                {current.reanalysis ? "변경된 정보를 반영해 다시 분석했습니다" : (config.ui_labels.understood_panel_title || "시스템이 이해한 내용")}
              </h2>
              <dl className="analysis-context">
                {fields.map((field) => (
                  <div key={field}>
                    <dt>{labels[field]}</dt>
                    <dd>{name(field, current.routing[field] || "미확인")}</dd>
                  </div>
                ))}
              </dl>
              {clarifyIntegrated && (
                <ClarifyControls turn={current} busy={busy} clarifyText={clarifyText} setClarifyText={setClarifyText} send={send} name={name} />
              )}
            </header>
            {current.missing_fields.length > 0 && <ul>{current.missing_fields.map((field) =>
              <li key={field}>{guidance[field] || field}</li>)}</ul>}
            {!clarifyIntegrated && (
              <ClarifyControls turn={current} busy={busy} clarifyText={clarifyText} setClarifyText={setClarifyText} send={send} name={name} />
            )}
            <details className="assistant-details result-settings">
              <summary>입장(역할) · 문서 유형 수정</summary>
              <div className="result-fields">{fields.map((field) => <div className="field" key={field}>
                <label htmlFor={`assistant-edit-${field}`}>{labels[field]}</label>
                <select id={`assistant-edit-${field}`} disabled={busy} value={edits[field] || current.routing[field] || ""}
                  onChange={(event) => setEdits({ ...edits, [field]: event.target.value })}>
                  <option value="" disabled>선택</option>
                  {(field === "role" ? current.options.role : Object.keys(current.options[field])).map((code) =>
                    <option key={code} value={code}>{name(field, code)}</option>)}
                </select>
              </div>)}</div>
              <button className="btn" disabled={busy || !Object.keys(edits).length} onClick={() => void send("edit")}>수정 적용</button>
            </details>
          </>
        )}

        {reviewSectionTab !== "guides" && current.document_summary && (() => {
          const supplements =
            current.document_summary.role_supplements ??
            (current.document_summary.summary_box?.rows || [])
              .filter((r) => r.status === "missing")
              .map((r) => ({
                menu_label: r.label,
                title: `${r.label} 미기재 — 계약서 본문에 명시 필요`,
                legal_basis: "계약서 내 미표기 필수 항목",
                example: r.example || undefined,
                guide_index: undefined,
                kind: "missing_fill",
              }));
          const hasCheckpoint = current.document_summary.role_burdens.length > 0 || supplements.length > 0;
          const preview = current.source_preview;
          const hasFilePreview = Boolean(preview && (preview.kind === "image" || preview.kind === "pdf"));
          const pageUrls = preview?.page_urls && preview.page_urls.length > 0
            ? preview.page_urls
            : preview?.preview_url
              ? [preview.preview_url]
              : [];
          const activePreviewUrl = pageUrls[Math.min(originalPageIdx, Math.max(0, pageUrls.length - 1))] || "";
          const showFile = hasFilePreview && originalViewMode === "file";
          const summaryOnly = !hasFilePreview && !current.document_text;
          return (
            <div className={`overview-split-layout${summaryOnly ? " is-summary-full" : ""}`}>
              {!summaryOnly && (
                <section className="original-viewer-card" aria-labelledby="original-doc-heading">
                  <div className="original-viewer-head">
                    <div>
                      <h3 id="original-doc-heading">원본 문서</h3>
                      <span className="original-filename">
                        {preview?.filename || "직접 입력한 계약서 원문"}
                      </span>
                    </div>
                    <div className="original-head-controls">
                      {hasFilePreview && (
                        <div className="original-view-toggle" role="group" aria-label="원본 보기 방식">
                          <button
                            type="button"
                            className={`original-toggle-btn ${originalViewMode === "file" ? "is-active" : ""}`}
                            onClick={() => setOriginalViewMode("file")}
                          >
                            원본 파일
                          </button>
                          <button
                            type="button"
                            className={`original-toggle-btn ${originalViewMode === "text" ? "is-active" : ""}`}
                            onClick={() => setOriginalViewMode("text")}
                          >
                            추출 텍스트
                          </button>
                        </div>
                      )}
                      {showFile && (preview?.kind === "image" || activePreviewUrl.includes("render=png")) && activePreviewUrl && (
                        <button
                          type="button"
                          className="original-zoom-btn"
                          onClick={() => setLightboxUrl(resolveApiUrl(activePreviewUrl))}
                        >
                          확대 보기
                        </button>
                      )}
                    </div>
                  </div>
                  {showFile && (preview?.kind === "image" || activePreviewUrl.includes("render=png")) && (
                    <div className="original-viewer-body is-file">
                      {pageUrls.length > 1 && (
                        <div className="original-page-tabs">
                          {pageUrls.map((_, pIdx) => (
                            <button
                              key={pIdx}
                              type="button"
                              className={`original-page-btn ${originalPageIdx === pIdx ? "is-active" : ""}`}
                              onClick={() => setOriginalPageIdx(pIdx)}
                            >
                              {pIdx + 1}쪽
                            </button>
                          ))}
                        </div>
                      )}
                      <img
                        src={resolveApiUrl(activePreviewUrl)}
                        alt={preview?.filename || "업로드된 계약서 원본"}
                        className="original-preview-image"
                        title="클릭하여 원본 크게 보기"
                        onClick={() => activePreviewUrl && setLightboxUrl(resolveApiUrl(activePreviewUrl))}
                      />
                    </div>
                  )}
                  {showFile && preview?.kind === "pdf" && !activePreviewUrl.includes("render=png") && (
                    <div className="original-viewer-body is-file">
                      <iframe
                        src={resolveApiUrl(activePreviewUrl)}
                        title={preview.filename || "원본 PDF 미리보기"}
                        className="original-preview-pdf"
                      />
                    </div>
                  )}
                  {(!showFile) && (
                    <div className="original-viewer-body is-text">
                      <pre className="original-preview-text">
                        {current.document_text || "원문 텍스트 정보가 없습니다."}
                      </pre>
                    </div>
                  )}
                </section>
              )}

              <section className="contract-summary-panel" aria-labelledby="contract-summary-heading">
                <div className="contract-summary-header">
                  <div>
                    <h3 id="contract-summary-heading">계약 핵심 종합 요약</h3>
                  </div>
                  <span className="badge">{current.document_summary.doc_type_name}</span>
                </div>
                {(current.document_summary.plain_summary || current.document_summary.overview) && (
                  <div className="plain-summary-card">
                    <div className="plain-summary-head">
                      <strong>계약서 요약 설명</strong>
                    </div>
                    <ul className="plain-summary-lines">
                      {splitSummaryLines(current.document_summary.plain_summary || current.document_summary.overview).map((line, lIdx) => (
                        <li key={lIdx}>{renderSummaryInline(line)}</li>
                      ))}
                    </ul>
                    {current.document_summary.term_glossary && current.document_summary.term_glossary.length > 0 && (
                      <details className="glossary-details">
                        <summary className="glossary-details-summary">
                          <span>용어 설명 보기 ({current.document_summary.term_glossary.length}건)</span>
                          <span className="clause-expand-cue">▾</span>
                        </summary>
                        <ul className="glossary-list">
                          {current.document_summary.term_glossary.map((g, gIdx) => (
                            <li key={gIdx} className="glossary-item">
                              <strong>{g.term}</strong>
                              <span>{g.meaning}</span>
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </div>
                )}
                {current.document_summary.summary_box ? (
                  <div className="doc-summary-box">
                    <div className="doc-summary-box-head">
                      <strong>{current.document_summary.summary_box.title}</strong>
                      <span className={`badge ${current.document_summary.summary_box.missing_count > 0 ? "badge-danger" : "badge-ok"}`}>
                        {current.document_summary.summary_box.missing_count > 0
                          ? `누락 ${current.document_summary.summary_box.missing_count}건`
                          : "필수 항목 확인"}
                      </span>
                    </div>
                    {current.document_summary.summary_box.missing_count > 0 && (
                      <div className="summary-missing-banner" role="alert">
                        <strong>싸인전에 꼭확인하세요.</strong>{" "}
                        <span>
                          {current.document_summary.summary_box.missing_alert ||
                            "누락된 필수 항목이 있습니다. 서명 전 반드시 확인하세요."}
                        </span>
                      </div>
                    )}
                    <dl className="summary-box-rows is-compact-grid">
                      {current.document_summary.summary_box.rows.map((row) => (
                        <div key={row.key} className={`summary-box-row is-${row.status}`}>
                          <dt>
                            {row.key === "party_giver" || row.key === "party_receiver"
                              ? row.label
                              : row.label.replace(/\s*\([^)]*\)/g, "").trim()}
                          </dt>
                          <dd>
                            {row.status === "missing" ? (
                              <div className="summary-missing-cell">
                                <span className="status-pill is-danger">미기재</span>
                                <span className="summary-example-text">
                                  {row.example || row.missing_notice || "예: 해당 항목 조건 명시"}
                                </span>
                              </div>
                            ) : row.status === "reference" ? (
                              <div className="summary-ref-cell">
                                <span className="status-pill is-info">참고</span>
                                <p className="summary-row-value">{row.value}</p>
                              </div>
                            ) : (
                              <p className="summary-row-value">{row.value}</p>
                            )}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                ) : current.document_summary.key_terms.length > 0 ? (
                  <div className="contract-key-terms">
                    {current.document_summary.key_terms.map((kt, idx) => (
                      <div key={idx} className="key-term-chip">
                        <span className="key-term-label">{kt.label.replace(/\s*\([^)]*\)/g, "")}</span>
                        <strong>{kt.value}</strong>
                      </div>
                    ))}
                  </div>
                ) : null}

                <div className="checkpoint-box">
                  <div className="checkpoint-box-head">
                    <h4>CHECKPOINT</h4>
                    <span className="muted">
                      수정 {current.document_summary.role_burdens.length}건 · 보완 {supplements.length}건
                    </span>
                  </div>
                  {!hasCheckpoint ? (
                    <p className="muted">수정·보완이 필요한 특이 사항이 감지되지 않았습니다.</p>
                  ) : (
                    <ul className="compact-item-list">
                      {current.document_summary.role_burdens.map((item, idx) => (
                        <li key={`b-${idx}`} className="compact-item-row is-risk">
                          <span className="status-pill is-danger">수정</span>
                          <span className="compact-item-text">
                            <strong>{item.menu_label || item.clause_title}</strong>
                            <span className="checkpoint-colon">:</span>{" "}
                            <span>{item.title}</span>
                          </span>
                        </li>
                      ))}
                      {supplements.map((item, idx) => (
                        <li key={`s-${idx}`} className="compact-item-row is-warn">
                          <span className="status-pill is-warn">보완</span>
                          <span className="compact-item-text">
                            <strong>{item.menu_label}</strong>
                            <span className="checkpoint-colon">:</span>{" "}
                            <span>{item.title}</span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </section>
            </div>
          );
        })()}

        {reviewSectionTab !== "summary" && current.must_follow_items && current.must_follow_items.length > 0 && (() => {
          const items = current.must_follow_items;
          const fixCount = items.filter((it) => it.category === "prohibition").length;
          const supCount = items.length - fixCount;
          const activeRevisionCount = items.filter((it, idx) => it.category === "prohibition" && !excludedGuides[idx]).length;
          const activeAdditionCount = items.filter((it, idx) => it.category === "missing_fill" && !excludedGuides[idx]).length;
          const hasModifiableItems = items.some((it) => it.category === "prohibition" || it.category === "missing_fill");
          const pillFor = (cat: string) => {
            if (cat === "prohibition") return { cls: "is-danger", cardCls: "is-risk", label: "수정", subLabel: "" };
            if (cat === "missing_fill") return { cls: "is-warn", cardCls: "is-warn", label: "보완", subLabel: "미기재 보완" };
            return { cls: "is-warn", cardCls: "is-info", label: "보완", subLabel: "기한·확인 안내" };
          };
          const verifiedLawCount = (current.guide_legal_bases || []).filter(
            (gb) => gb.evidence_refs.some((ev) => ev.source_type !== "easylaw"),
          ).length;
          return (
            <section className="must-follow-panel unified-verdict-panel" aria-labelledby="must-follow-heading">
              <div className="step-kicker-row">
                <span className="step-kicker">수정·보완 가이드 및 적법성 근거</span>
                <span className="legality-counts-chip">
                  수정 {fixCount}건 · 보완 {supCount}건
                  {verifiedLawCount > 0 ? ` · 법령 검증 ${verifiedLawCount}건` : ""}
                  {(current.contradiction_pairs?.length || 0) > 0 ? ` · 모순 ${current.contradiction_pairs?.length}건` : ""}
                </span>
              </div>
              <h3 id="must-follow-heading">체크포인트 항목별 수정·보완 및 관계 법령 근거</h3>
              {current.contradiction_pairs && current.contradiction_pairs.length > 0 && (
                <div className="contradiction-summary-banner" role="region" aria-label="조항 간 상호 모순 요약">
                  <div className="contradiction-summary-head">
                    <span className="contradiction-badge">조항 간 모순 {current.contradiction_pairs.length}건 탐지</span>
                    <span>계약서 앞뒤 조항 또는 특약이 서로 충돌하여 보호장치가 무력화될 위험이 있습니다.</span>
                  </div>
                  <div className="contradiction-pair-list">
                    {current.contradiction_pairs.map((pair) => (
                      <div key={pair.pair_id} className="contradiction-pair-item">
                        <div className="contradiction-pair-meta">
                          <span className="contradiction-type-pill">{pair.contradiction_type_label}</span>
                          <strong>
                            {pair.primary_clause_title} ↔ {pair.secondary_clause_title}
                          </strong>
                          {typeof pair.guide_index === "number" && (
                            <button
                              type="button"
                              className="contradiction-jump-btn"
                              onClick={() => document.getElementById(`guide-card-${pair.guide_index}`)?.scrollIntoView({ behavior: "smooth", block: "center" })}
                            >
                              수정 가이드 보기 ↓
                            </button>
                          )}
                        </div>
                        <p className="contradiction-pair-desc">{pair.summary_ko}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <div className="guide-toolbar">
                <div className="guide-filter-group" role="group" aria-label="가이드 항목 필터">
                  <button
                    type="button"
                    className={`guide-filter-btn${guideFilter === "all" ? " is-active" : ""}`}
                    onClick={() => setGuideFilter("all")}
                  >
                    전체 ({items.length})
                  </button>
                  <button
                    type="button"
                    className={`guide-filter-btn${guideFilter === "fix" ? " is-active" : ""}`}
                    onClick={() => setGuideFilter("fix")}
                  >
                    수정 필수 ({fixCount})
                  </button>
                  <button
                    type="button"
                    className={`guide-filter-btn${guideFilter === "supplement" ? " is-active" : ""}`}
                    onClick={() => setGuideFilter("supplement")}
                  >
                    보완·기한 ({supCount})
                  </button>
                </div>
                {hasModifiableItems && (
                  <div className="guide-batch-group" role="group" aria-label="수정본 반영 일괄 설정">
                    <button
                      type="button"
                      className="guide-batch-btn"
                      onClick={() => setExcludedGuides({})}
                    >
                      전체 반영
                    </button>
                    <button
                      type="button"
                      className="guide-batch-btn"
                      onClick={() => {
                        const next: Record<number, boolean> = {};
                        items.forEach((it, idx) => {
                          if (it.category === "missing_fill") next[idx] = true;
                        });
                        setExcludedGuides(next);
                      }}
                    >
                      수정 필수만
                    </button>
                    <button
                      type="button"
                      className="guide-batch-btn"
                      onClick={() => {
                        const next: Record<number, boolean> = {};
                        items.forEach((it, idx) => {
                          if (it.category === "prohibition" || it.category === "missing_fill") next[idx] = true;
                        });
                        setExcludedGuides(next);
                      }}
                    >
                      전체 해제
                    </button>
                  </div>
                )}
              </div>
              <div className="action-guide-list">
                {items.map((mf, idx) => {
                  if (guideFilter === "fix" && mf.category !== "prohibition") return null;
                  if (guideFilter === "supplement" && mf.category === "prohibition") return null;
                  const meta = pillFor(mf.category);
                  const origText = mf.original_text || mf.quote || "문서 원문 확인 필요";
                  const defaultRec = mf.recommended_text || mf.action_text;
                  const recText = customRevisions[idx] ?? defaultRec;
                  const isPdfModifiable = mf.category === "prohibition" || mf.category === "missing_fill";
                  const isIncluded = !excludedGuides[idx];
                  const isInfoChecked = Boolean(checkedInfoGuides[idx]);
                  const basis = current.guide_legal_bases?.find((gb) => gb.guide_index === idx);
                  const lawRefs = (basis?.evidence_refs || []).filter((ev) => ev.source_type !== "easylaw");
                  const gistText = (basis?.legal_summary || mf.reason || mf.consequence || "").trim();
                  return (
                    <article
                      key={idx}
                      id={`guide-card-${idx}`}
                      className={`action-guide-card ${meta.cardCls}${!isIncluded && isPdfModifiable ? " is-excluded" : ""}${!isPdfModifiable && isInfoChecked ? " is-checked" : ""}`}
                    >
                      <header className="action-guide-head">
                        <div className="action-guide-title-row">
                          <span className={`status-pill is-action ${meta.cls}`}>{meta.label}</span>
                          {meta.subLabel && <span className="guide-subtag">{meta.subLabel}</span>}
                          {mf.contradicts_clause_index && (
                            <span className="contradiction-badge">
                              {(() => {
                                const t = mf.contradiction_type;
                                const typeKo =
                                  t === "nullification" ? "보호장치 무력화"
                                    : t === "override_trap" ? "특약·별지 우선 우회"
                                    : t === "asymmetry_or_numeric" ? "비대칭·수치 불일치"
                                    : "이행·조건 모순";
                                return `${typeKo} · vs ${mf.contradicts_clause_title || `조항 ${mf.contradicts_clause_index}`}`;
                              })()}
                            </span>
                          )}
                          <strong className="action-guide-menu">{mf.clause_title}</strong>
                          <span className="action-guide-headline">{mf.action_text}</span>
                        </div>
                        <div className="action-guide-head-actions">
                          {mf.deadline_or_condition && (
                            <span className="action-condition-chip">{mf.deadline_or_condition}</span>
                          )}
                          {isPdfModifiable ? (
                            <label className="action-reflect-toggle">
                              <input
                                type="checkbox"
                                checked={isIncluded}
                                onChange={(e) => setExcludedGuides((prev) => ({ ...prev, [idx]: !e.target.checked }))}
                              />
                              <span>{mf.category === "missing_fill" ? "보완 특약 반영" : "수정본에 반영"}</span>
                            </label>
                          ) : (
                            <label className="action-check-toggle">
                              <input
                                type="checkbox"
                                checked={isInfoChecked}
                                onChange={(e) => setCheckedInfoGuides((prev) => ({ ...prev, [idx]: e.target.checked }))}
                              />
                              <span>확인 완료</span>
                            </label>
                          )}
                        </div>
                      </header>
                      {lawRefs.length > 0 ? (
                        <div className="legal-gist-card">
                          <div className="legal-gist-head">
                            <span className="legal-gist-kicker">핵심 적법성 요지</span>
                            <div className="legal-gist-chips">
                              {lawRefs.map((ev, cIdx) => (
                                <span key={cIdx} className="legal-gist-chip">
                                  {ev.title}{ev.path ? ` ${ev.path}` : ""}
                                </span>
                              ))}
                            </div>
                          </div>
                          {gistText && <p className="legal-gist-body">{gistText}</p>}
                        </div>
                      ) : (
                        gistText && <p className="action-guide-reason">{gistText}</p>
                      )}
                      {mf.contradicts_clause_index && (
                        <div className="action-contradiction-box">
                          <div className="action-contradiction-head">
                            <span className="action-contradiction-kicker">충돌하는 계약서 내 다른 조항</span>
                            <strong>{mf.contradicts_clause_title || `조항 ${mf.contradicts_clause_index}`}</strong>
                          </div>
                          {mf.contradicts_quote && (
                            <p className="action-contradiction-quote">“{mf.contradicts_quote}”</p>
                          )}
                        </div>
                      )}
                      <div className="action-diff-split">
                        <div className="action-diff-pane is-original">
                          <span className="action-diff-label">
                            {mf.category === "missing_fill" ? "현재 문서 상태" : "원문 조항"}
                          </span>
                          <p className="action-diff-text">{origText}</p>
                        </div>
                        <div className="action-diff-pane is-recommended">
                          <div className="action-diff-top">
                            <span className="action-diff-label is-rec">추천 수정 예시</span>
                            <div className="action-diff-btns">
                              {mf.category === "prohibition" && (
                                <button
                                  type="button"
                                  className="action-edit-btn"
                                  onClick={() => setEditingGuideIdx((prev) => ({ ...prev, [idx]: !prev[idx] }))}
                                >
                                  {editingGuideIdx[idx] ? "편집 완료" : "직접 수정"}
                                </button>
                              )}
                              <button
                                type="button"
                                className={`action-copy-btn ${copiedIdx === idx ? "is-copied" : ""}`}
                                onClick={() => copyRecommended(idx, recText)}
                                aria-label={`${mf.clause_title} 추천 수정 예시 복사`}
                              >
                                {copiedIdx === idx ? "복사됨 ✓" : "문구 복사"}
                              </button>
                            </div>
                          </div>
                          {mf.category === "prohibition" && editingGuideIdx[idx] ? (
                            <textarea
                              className="action-edit-input"
                              rows={3}
                              value={recText}
                              onChange={(e) => setCustomRevisions((prev) => ({ ...prev, [idx]: e.target.value }))}
                              aria-label={`${mf.clause_title} 수정 조항 문구`}
                            />
                          ) : (
                            <p className="action-diff-text">{recText}</p>
                          )}
                          {mf.category === "missing_fill" && isIncluded && (
                            <div className="action-missing-field">
                              <label htmlFor={`missing-fill-${idx}`}>계약서에 반영할 실제 조건 입력 (선택)</label>
                              <input
                                id={`missing-fill-${idx}`}
                                type="text"
                                className="action-missing-input"
                                value={missingFillValues[idx] || ""}
                                placeholder="예: 매도인·매수인 합의 조건 입력 (비워두면 [당사자 합의 후 기재 필요]로 표시)"
                                onChange={(e) => setMissingFillValues((prev) => ({ ...prev, [idx]: e.target.value }))}
                              />
                            </div>
                          )}
                        </div>
                      </div>
                      {lawRefs.length > 0 && (
                        <details className="guide-law-details">
                          <summary className="guide-law-summary">
                            <span>관계 법령 원문 보기 ({lawRefs.length}건)</span>
                            <span className="clause-expand-cue">펼쳐보기 ▾</span>
                          </summary>
                          <ul className="clause-evidence-list">
                            {lawRefs.map((ev, eIdx) => (
                              <li key={eIdx} className="legal-ref-item">
                                <div className="legal-ref-meta">
                                  <span className={`badge ${ev.source_type === "law" ? "badge-ok" : ev.source_type === "prec" ? "badge-warn" : ""}`}>
                                    {sources[ev.source_type] || ev.source_type}
                                  </span>
                                  <strong>{ev.title}</strong>
                                  {ev.path && <span className="legal-ref-path">{ev.path}</span>}
                                </div>
                                <blockquote className="legal-ref-quote">{ev.quote}</blockquote>
                              </li>
                            ))}
                          </ul>
                        </details>
                      )}
                      <div className="guide-feedback-bar" aria-label="가이드 정확도 피드백">
                        <span className="guide-feedback-label">
                          {guideFeedback[idx] === "helpful"
                            ? "도움이 되었다는 의견이 기록되었습니다."
                            : guideFeedback[idx] === "false_positive"
                              ? "오탐(불필요한 지적) 신고가 접수되었습니다."
                              : "이 지적이 계약 검토에 정확했나요?"}
                        </span>
                        <div className="guide-feedback-actions">
                          <button
                            type="button"
                            className={`guide-feedback-btn ${guideFeedback[idx] === "helpful" ? "is-selected-helpful" : ""}`}
                            disabled={Boolean(guideFeedbackBusy[idx])}
                            onClick={() => void submitGuideFeedback(idx, mf, "helpful")}
                          >
                            도움됨
                          </button>
                          <button
                            type="button"
                            className={`guide-feedback-btn ${guideFeedback[idx] === "false_positive" ? "is-selected-fp" : ""}`}
                            disabled={Boolean(guideFeedbackBusy[idx])}
                            onClick={() => void submitGuideFeedback(idx, mf, "false_positive")}
                          >
                            오탐 신고
                          </button>
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
              <div className="missed-trap-box">
                <div className="missed-trap-head">
                  <div>
                    <strong>탐지되지 않은 독소·누락 조항이 있나요?</strong>
                    <span className="missed-trap-sub">놓친 위험 조항을 제보하면 표준 플레이북 규칙 개선 큐에 누적됩니다.</span>
                  </div>
                  <button
                    type="button"
                    className="btn-inline"
                    onClick={() => {
                      setMissedTrapOpen((prev) => !prev);
                      setMissedTrapMessage("");
                    }}
                  >
                    {missedTrapOpen ? "접기" : "놓친 독소 조항 제보"}
                  </button>
                </div>
                {missedTrapOpen && (
                  <div className="missed-trap-form">
                    <input
                      type="text"
                      className="action-missing-input"
                      value={missedTrapClause}
                      onChange={(e) => setMissedTrapClause(e.target.value)}
                      placeholder="관련 조항명 또는 위치 (선택, 예: 제14조 지체상금 상한 미기재)"
                    />
                    <textarea
                      rows={2}
                      className="action-edit-textarea"
                      value={missedTrapNote}
                      onChange={(e) => setMissedTrapNote(e.target.value)}
                      placeholder="탐지되지 않았지만 위험하다고 판단되는 조항 내용이나 이유를 적어주세요."
                    />
                    <div className="missed-trap-submit-row">
                      {missedTrapMessage && <span className="missed-trap-success">{missedTrapMessage}</span>}
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={missedTrapBusy || !missedTrapNote.trim()}
                        onClick={() => void submitMissedTrap()}
                      >
                        {missedTrapBusy ? "전송 중…" : "미탐 제보 등록"}
                      </button>
                    </div>
                  </div>
                )}
              </div>
              <div className="pdf-export-bar" aria-label="수정 계약서 초안 생성 및 상충 검증">
                <div className="pdf-export-info">
                  <strong>수정 계약서 최종본 생성 (표준 양식 기반 · 체크표시본 포함)</strong>
                  <span>
                    선택 반영: 수정 {activeRevisionCount}건 · 보완 {activeAdditionCount}건 (수정 정본 + 변경·삭제·추가 체크표시본 + 부록 통합 PDF)
                  </span>
                </div>
                <div className="pdf-export-controls">
                  <div className="pdf-export-options">
                    <select
                      className="export-mode-select"
                      aria-label="계약서 서식 방식 선택"
                      value={exportMode}
                      onChange={(e) => setExportMode(e.target.value as "auto" | "standard_template" | "preserve_original")}
                    >
                      <option value="auto">자동 서식 (사진·HWPX → 유형별 표준 DOCX 틀 / PDF·DOCX → 원본 유지)</option>
                      <option value="standard_template">유형별 공식 표준 양식 (방법 A) 강제 적용</option>
                      <option value="preserve_original">원본 파일 레이아웃 우선</option>
                    </select>
                    <label className="pdf-export-checkbox">
                      <input
                        type="checkbox"
                        checked={includeTrackedCopy}
                        onChange={(e) => setIncludeTrackedCopy(e.target.checked)}
                      />
                      <span>변경·삭제·추가 체크표시 계약서 포함</span>
                    </label>
                    <label className="pdf-export-checkbox">
                      <input
                        type="checkbox"
                        checked={includeDiffTable}
                        onChange={(e) => setIncludeDiffTable(e.target.checked)}
                      />
                      <span>부록(주의사항 · 변경 대비표 · 법적 근거) 첨부</span>
                    </label>
                  </div>
                  <div className="pdf-export-actions">
                    <button
                      type="button"
                      className="btn-inline"
                      disabled={busy || verifyingDraft || !current.session_id}
                      onClick={() => void handleVerifyDraft()}
                    >
                      {verifyingDraft ? "상충 검증 중…" : "기존 문항 상충 점검"}
                    </button>
                    <button
                      type="button"
                      className="btn-inline"
                      disabled={busy || exportingDocx || !current.session_id}
                      onClick={() => void handleExportDocx()}
                    >
                      {exportingDocx ? "DOCX 생성 중…" : "표준 서식 DOCX"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-primary pdf-export-btn"
                      disabled={busy || exportingPdf || !current.session_id}
                      onClick={() => void handleExportPdf()}
                    >
                      {exportingPdf ? "PDF 생성 중…" : "수정 계약서 PDF 다운로드"}
                    </button>
                  </div>
                </div>
              </div>
              {draftCheck && (
                <div
                  className={`draft-consistency-alert ${draftCheck.conflict_count === 0 ? "is-passed" : "is-warn"}`}
                  role="status"
                >
                  <div className="draft-consistency-head">
                    <strong>
                      {draftCheck.conflict_count === 0
                        ? `✓ 수정 후 기존 문항 간 상충 검증 통과 (${draftCheck.checked_clause_count}개 조항 대조)`
                        : `⚠ 수정본 작성 후 기존 문항 상충·잔여 위험 ${draftCheck.conflict_count}건 감지`}
                    </strong>
                    {draftCheck.tracked_summary && (
                      <span className="draft-tracked-summary">
                        유지 {draftCheck.tracked_summary.kept} · 수정 {draftCheck.tracked_summary.modified} · 삭제 {draftCheck.tracked_summary.deleted} · 추가 {draftCheck.tracked_summary.added}
                      </span>
                    )}
                  </div>
                  {draftCheck.conflicts.length > 0 && (
                    <ul className="draft-conflict-list">
                      {draftCheck.conflicts.map((cf, cIdx) => (
                        <li key={cIdx}>
                          <strong>[{cf.conflict_label}]</strong> {cf.summary_ko}
                        </li>
                      ))}
                    </ul>
                  )}
                  {draftCheck.unresolved_placeholders.length > 0 && (
                    <p className="draft-placeholder-note">
                      미기재 빈칸 확인 필요: {draftCheck.unresolved_placeholders.join(", ")}
                    </p>
                  )}
                </div>
              )}
            </section>
          );
        })()}

        {current.stage === "reviewed" ? (
          <div className="reviewed-extra-block">
            {current.emergency_banner?.show && (
              <div className="alert alert-danger" role="alert">
                <strong>긴급 확인 안내</strong> · {current.emergency_banner.message}
              </div>
            )}
            {current.issue_cards && current.issue_cards.length > 0 && (
              <IssueCards cards={current.issue_cards} labels={{ ...config.ui_labels, ...(current.ui_labels || {}) }} />
            )}
            {current.expert_resources && current.expert_resources.length > 0 && (
              <section className="answer-section" aria-label="공식 상담·지원 기관">
                <h3>공식 상담·지원 기관</h3>
                <ul>{current.expert_resources.map((res) => (
                  <li key={res.id}>
                    <strong>{res.name}</strong>{res.contact_note && ` · ${res.contact_note}`}
                    {res.url && <> (<a href={res.url} target="_blank" rel="noreferrer">공식 안내</a>)</>}
                  </li>
                ))}</ul>
              </section>
            )}
          </div>
        ) : (
          <Answer turn={current} uiLabels={config.ui_labels} />
        )}
        <p className="assistant-disclaimer">{current.disclaimer}</p>
      </article>}

      {turns.slice(1).map((turn) => <details key={turn.turn_no} className="card assistant-details assistant-history">
        <summary>이전 답변 (읽기 전용) · {turn.turn_no}</summary><Answer turn={turn} uiLabels={config.ui_labels} readOnly />
      </details>)}

      {lightboxUrl && (
        <div
          className="image-lightbox-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="원본 문서 확대 보기"
          onClick={() => setLightboxUrl(null)}
        >
          <div className="image-lightbox-modal" onClick={(e) => e.stopPropagation()}>
            <div className="image-lightbox-head">
              <strong>원본 문서 확대 보기</strong>
              <button
                type="button"
                className="btn"
                onClick={() => setLightboxUrl(null)}
              >
                닫기 (ESC)
              </button>
            </div>
            <img src={lightboxUrl} alt="원본 문서 확대 이미지" className="image-lightbox-img" />
          </div>
        </div>
      )}
    </div>
  );
}
