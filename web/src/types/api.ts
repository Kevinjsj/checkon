export type ProviderChoice = "qwen" | "gemini";
export type ResultStatus = "unpublished" | "published" | "withdrawn";
export type VerificationStatus = "pending" | "verified" | "ambiguous" | "rejected";

export interface ModelsStatusResponse {
  default_provider: "qwen";
  providers: {
    qwen: {
      configured_model: string;
      available: boolean;
      installed_models?: string[];
    };
    gemini: {
      configured: boolean;
      selectable: boolean;
    };
  };
}

export interface AcceptedJobResponse {
  analysis_id: string;
  job_id: string;
  status: string;
  status_url: string;
  artifact_id?: string;
  extraction_status?: string;
  extracted_chars?: number;
  error_message?: string | null;
}

export interface AnalysisSummary {
  analysis_id: string;
  title: string | null;
  status: string;
  lock_version: number;
  provider: ProviderChoice;
  created_at: string | null;
  updated_at: string | null;
}

export interface AnalysisDetail extends AnalysisSummary {
  purpose_text: string;
  user_concerns: string;
  confirmed_understanding: Record<string, unknown> | null;
  has_terms_input: boolean;
  latest_run: {
    run_id: string;
    run_no: number;
    status: string;
    current_step: string | null;
    model_name: string | null;
    understanding: Record<string, unknown> | null;
    confirmation_questions: string[];
  } | null;
  latest_job: {
    job_id: string;
    kind: string;
    status: string;
    allowed_actions: string[];
  } | null;
}

export interface AnalysisStatusResponse {
  analysis_id: string;
  status: string;
  lock_version: number;
  job_id: string | null;
  job_status: string | null;
  allowed_actions: string[];
  run_id: string | null;
  run_status: string | null;
  current_step: string | null;
  model_name: string | null;
  confirmation_questions: string[];
  model_calls_count: number;
  events: Array<{
    event_type: string;
    data: Record<string, unknown> | null;
    created_at: string | null;
  }>;
}

export interface CitationItem {
  citation_id: number;
  segment_id: number | null;
  source_type: string | null;
  source_id: string | null;
  document_title: string | null;
  path: string | null;
  heading: string | null;
  quote: string | null;
  quote_hash: string;
  quote_start: number | null;
  quote_end: number | null;
  verification_status: VerificationStatus;
}

export interface FindingItem {
  finding_id: string;
  issue_code: string;
  issue_title: string;
  risk_level: string | null;
  conclusion: string | null;
  pro_grounds: string[];
  con_grounds: string[];
  exceptions: string[];
  limitations: string[];
  d_verdict: string | null;
  review_notes: string | null;
  publish_eligible: boolean;
  publish_block_reason: string;
  citations: CitationItem[];
}

export interface AnalysisResultsResponse {
  analysis_id: string;
  result_status: ResultStatus;
  analysis_finalization_id: string | null;
  finalized_at: string | null;
  disclaimer: string;
  run: {
    run_id: string;
    run_no: number;
    status: string;
    model_name: string | null;
  } | null;
  findings: FindingItem[];
  excluded_count?: number;
}

export interface FollowupMessage {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string | null;
}

export interface CaseSummary {
  case_id: string;
  title: string;
  status: "draft" | "published";
  source_analysis_id: string | null;
  latest_revision_no: number;
  summary: string;
  reuse_count: number;
  created_at: string | null;
}

export interface CaseDetail {
  case_id: string;
  title: string;
  status: "draft" | "published";
  source_analysis_id: string | null;
  reuse_count: number;
  revisions: Array<{
    revision_no: number;
    summary: string;
    created_at: string | null;
    evidence: Array<{
      segment_id: number;
      source_type: string | null;
      source_id: string | null;
      document_title: string | null;
      path: string | null;
      heading: string | null;
      text: string | null;
      note: string | null;
    }>;
  }>;
  created_at: string | null;
}
