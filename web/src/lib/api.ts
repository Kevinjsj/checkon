import type {
  AcceptedJobResponse,
  AnalysisDetail,
  AnalysisResultsResponse,
  AnalysisStatusResponse,
  AnalysisSummary,
  CaseDetail,
  CaseSummary,
  FollowupMessage,
  ModelsStatusResponse,
  ProviderChoice,
} from "@/types/api";

export function getApiBase(): string {
  const envBase = process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "");
  if (envBase) return envBase;
  if (typeof window !== "undefined") {
    const isLocalDirect3000 =
      (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1") &&
      window.location.port === "3000";
    return isLocalDirect3000 ? "http://127.0.0.1:8000" : "";
  }
  return "http://127.0.0.1:8000";
}

export function resolveApiUrl(path: string): string {
  if (!path) return "";
  if (/^https?:\/\//i.test(path)) return path;
  return `${getApiBase()}${path.startsWith("/") ? "" : "/"}${path}`;
}

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers || {}),
    },
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    throw new ApiError(
      res.status,
      data.code || "http_error",
      data.detail || `요청 처리 중 오류가 발생했습니다 (${res.status}).`,
    );
  }
  return data as T;
}

/** UTC ISO 문자열을 사용자 화면 전용 KST(Asia/Seoul) 문자열로 변환 (v2.0 7.3절) */
export function formatKst(iso: string | null | undefined): string {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

export function fetchModels(): Promise<ModelsStatusResponse> {
  return requestJson("/api/v1/models");
}

export function uploadTermsFile(
  file: File,
  idempotencyKey: string,
  sync = false,
  background = false,
  aiProvider?: string,
  aiModel?: string,
): Promise<AcceptedJobResponse> {
  const form = new FormData();
  form.append("file", file);
  const params = new URLSearchParams();
  if (sync) params.set("sync", "true");
  else if (background) params.set("background", "true");
  if (aiProvider) params.set("ai_provider", aiProvider);
  if (aiModel) params.set("ai_model", aiModel);
  const query = params.toString() ? `?${params.toString()}` : "";
  return requestJson(`/api/v1/uploads${query}`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: form,
  });
}

export function uploadTermsBatch(
  files: File[],
  sync = false,
  aiProvider?: string,
  aiModel?: string,
): Promise<AcceptedJobResponse> {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  const params = new URLSearchParams();
  if (sync) params.set("sync", "true");
  if (aiProvider) params.set("ai_provider", aiProvider);
  if (aiModel) params.set("ai_model", aiModel);
  const query = params.toString() ? `?${params.toString()}` : "";
  return requestJson(`/api/v1/uploads/batch${query}`, {
    method: "POST",
    body: form,
  });
}

export function createAnalysis(
  payload: {
    title?: string;
    terms_text?: string;
    artifact_id?: string;
    purpose_text: string;
    user_concerns: string;
    provider: ProviderChoice;
  },
  idempotencyKey: string,
): Promise<AcceptedJobResponse> {
  return requestJson("/api/v1/analyses", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  });
}

export function listAnalyses(limit = 50, offset = 0): Promise<{ total: number; items: AnalysisSummary[] }> {
  return requestJson(`/api/v1/analyses?limit=${limit}&offset=${offset}`);
}

export function getAnalysis(analysisId: string): Promise<AnalysisDetail> {
  return requestJson(`/api/v1/analyses/${analysisId}`);
}

export function patchAnalysis(
  analysisId: string,
  payload: {
    lock_version: number;
    title?: string;
    purpose_text?: string;
    user_concerns?: string;
    provider?: ProviderChoice;
  },
  idempotencyKey: string,
): Promise<AnalysisSummary & { purpose_text: string; user_concerns: string }> {
  return requestJson(`/api/v1/analyses/${analysisId}`, {
    method: "PATCH",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  });
}

export function confirmAnalysis(
  analysisId: string,
  payload: {
    lock_version?: number;
    purpose_text?: string;
    user_concerns?: string;
    provider?: ProviderChoice;
  },
  idempotencyKey: string,
): Promise<AcceptedJobResponse> {
  return requestJson(`/api/v1/analyses/${analysisId}/confirm`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  });
}

export function getAnalysisStatus(analysisId: string): Promise<AnalysisStatusResponse> {
  return requestJson(`/api/v1/analyses/${analysisId}/status`);
}

export function getAnalysisResults(analysisId: string): Promise<AnalysisResultsResponse> {
  return requestJson(`/api/v1/analyses/${analysisId}/results`);
}

export function finalizeAnalysis(
  analysisId: string,
  idempotencyKey: string,
): Promise<{ analysis_finalization_id: string; status: string; published_findings_count: number }> {
  return requestJson(`/api/v1/analyses/${analysisId}/finalize`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
  });
}

export function withdrawAnalysis(
  analysisId: string,
): Promise<{ analysis_finalization_id: string; status: string; withdrawn_at: string | null }> {
  return requestJson(`/api/v1/analyses/${analysisId}/withdraw`, {
    method: "POST",
  });
}

export function deleteAnalysis(analysisId: string): Promise<{ deleted: boolean }> {
  return requestJson(`/api/v1/analyses/${analysisId}`, { method: "DELETE" });
}

export function cancelJob(jobId: string): Promise<{ status: string; allowed_actions: string[] }> {
  return requestJson(`/api/v1/jobs/${jobId}/cancel`, { method: "POST" });
}

export function retryJob(jobId: string): Promise<AcceptedJobResponse> {
  return requestJson(`/api/v1/jobs/${jobId}/retry`, { method: "POST" });
}

export function getMessages(analysisId: string): Promise<{ messages: FollowupMessage[] }> {
  return requestJson(`/api/v1/analyses/${analysisId}/messages`);
}

export function postMessage(
  analysisId: string,
  content: string,
  provider?: ProviderChoice,
): Promise<{ user_message: FollowupMessage; assistant_message: FollowupMessage }> {
  return requestJson(`/api/v1/analyses/${analysisId}/messages`, {
    method: "POST",
    body: JSON.stringify({ content, provider }),
  });
}

export function listCases(status = "all"): Promise<{ total: number; items: CaseSummary[] }> {
  return requestJson(`/api/v1/cases?status=${status}`);
}

export function getCase(caseId: string): Promise<CaseDetail> {
  return requestJson(`/api/v1/cases/${caseId}`);
}

export function createCase(
  payload: {
    title: string;
    summary: string;
    source_analysis_id?: string;
    segment_ids: number[];
    status: "draft" | "published";
  },
  idempotencyKey: string,
): Promise<{ case_id: string; title: string; status: string }> {
  return requestJson("/api/v1/cases", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(payload),
  });
}

export type ContractExportPayload = {
  session_id?: string;
  artifact_id?: string;
  document_text?: string;
  doc_type_id?: string | null;
  doc_type_name: string;
  role_label?: string;
  revisions: {
    menu_label: string;
    original_text: string;
    extra_originals?: string[];
    revised_text: string;
    legal_basis: string;
    contradiction_note?: string;
  }[];
  additions: {
    menu_label: string;
    value: string;
    example: string;
    legal_basis: string;
  }[];
  cautions?: {
    menu_label: string;
    action_text: string;
    deadline_or_condition: string;
    reason: string;
    checked: boolean;
    legal_basis: string;
  }[];
  summary_rows?: {
    key: string;
    label: string;
    value: string | null;
    status: string;
  }[];
  include_diff_table: boolean;
  include_tracked_copy?: boolean;
  export_mode?: "auto" | "standard_template" | "preserve_original";
};

export type DraftConsistencyReport = {
  status: "passed" | "warnings_found" | string;
  conflict_count: number;
  new_vs_existing_count: number;
  residual_risk_count: number;
  placeholder_count: number;
  conflicts: {
    conflict_kind: string;
    conflict_label: string;
    primary_title: string;
    secondary_title: string;
    summary_ko: string;
    quote_primary: string;
    quote_secondary: string;
  }[];
  unresolved_placeholders: string[];
  checked_clause_count: number;
  tracked_summary?: { kept: number; modified: number; deleted: number; added: number };
};

export type ExportBlobWithReport = {
  blob: Blob;
  report: DraftConsistencyReport | null;
};

function decodeConsistencyHeader(raw: string | null): DraftConsistencyReport | null {
  if (!raw) return null;
  try {
    const bin = atob(raw);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) {
      bytes[i] = bin.charCodeAt(i);
    }
    const jsonText = new TextDecoder("utf-8").decode(bytes);
    return JSON.parse(jsonText) as DraftConsistencyReport;
  } catch {
    return null;
  }
}

async function fetchExportBlob(path: string, payload: ContractExportPayload, fallbackMsg: string): Promise<ExportBlobWithReport> {
  const res = await fetch(`${getApiBase()}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const text = await res.text();
    let data: { code?: string; detail?: string } = {};
    try {
      data = text ? (JSON.parse(text) as { code?: string; detail?: string }) : {};
    } catch {
      /* ignore non-json error */
    }
    throw new ApiError(res.status, data.code || "export_failed", data.detail || `${fallbackMsg} (${res.status}).`);
  }
  const report = decodeConsistencyHeader(res.headers.get("X-Checkon-Consistency"));
  return { blob: await res.blob(), report };
}

export function exportRevisedContractPdf(payload: ContractExportPayload): Promise<ExportBlobWithReport> {
  return fetchExportBlob("/api/v1/assistant/export-pdf", payload, "수정 계약서 PDF 생성 중 오류가 발생했습니다");
}

export function exportRevisedContractDocx(payload: ContractExportPayload): Promise<ExportBlobWithReport> {
  return fetchExportBlob("/api/v1/assistant/export-docx", payload, "표준 양식 DOCX 생성 중 오류가 발생했습니다");
}

export function verifyRevisedContractDraft(payload: ContractExportPayload): Promise<DraftConsistencyReport> {
  return requestJson<DraftConsistencyReport>("/api/v1/assistant/verify-draft", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export type StreamProgressEvent = {
  percent: number;
  step: string;
  label: string;
};

export async function streamAssistantTurn<T>(
  payload: Record<string, unknown>,
  onProgress?: (progress: StreamProgressEvent) => void,
): Promise<T> {
  const res = await fetch(`${getApiBase()}/api/v1/assistant/turns/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const text = await res.text();
    let data: { code?: string; detail?: string } = {};
    try {
      data = text ? (JSON.parse(text) as { code?: string; detail?: string }) : {};
    } catch {
      /* ignore non-json error */
    }
    throw new ApiError(
      res.status,
      data.code || "http_error",
      data.detail || `요청 처리 중 오류가 발생했습니다 (${res.status}).`,
    );
  }
  if (!res.body) {
    return requestJson<T>("/api/v1/assistant/turns", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let finalResult: T | undefined;

  const parseBlock = (rawBlock: string) => {
    const trimmed = rawBlock.trim();
    if (!trimmed) return;
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of trimmed.split(/\r?\n/)) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");
    const parsed = JSON.parse(rawData) as Record<string, unknown>;
    if (eventName === "progress" && onProgress) {
      onProgress({
        percent: Number(parsed.percent ?? 0),
        step: String(parsed.step ?? ""),
        label: String(parsed.label ?? ""),
      });
    } else if (eventName === "error") {
      throw new ApiError(
        Number(parsed.status ?? 500),
        String(parsed.code ?? "stream_error"),
        String(parsed.detail ?? "분석 처리 중 오류가 발생했습니다."),
      );
    } else if (eventName === "result") {
      finalResult = parsed as T;
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (value) {
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || "";
      for (const part of parts) {
        parseBlock(part);
      }
    }
    if (done) break;
  }
  if (buffer.trim()) {
    parseBlock(buffer);
  }
  if (finalResult === undefined) {
    throw new ApiError(500, "incomplete_stream", "분석 응답이 완료되지 않았습니다.");
  }
  return finalResult;
}
