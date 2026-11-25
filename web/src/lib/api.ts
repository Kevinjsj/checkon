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

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") || "http://127.0.0.1:8000";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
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
): Promise<AcceptedJobResponse> {
  const form = new FormData();
  form.append("file", file);
  return requestJson("/api/v1/uploads", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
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
