import type { IssueCard } from "@/lib/issue-card";

export type Field = "role" | "document_type_id";

export type AssistantConfig = {
  ui_labels: Record<string, string>;
  service_promise: { short: string; detail: string };
};

export type Understood = {
  purpose_code: string;
  role: string;
  document_type_id: string | null;
};

export type RoleChoice = { code: string; label: string; description: string };

export type DocumentOverview = {
  document_type_id: string | null;
  document_type_name: string;
  clause_count: number;
  clause_titles: string[];
  signals: string[];
  party_labels?: string[];
};

export type RoleFocusPoint = { title: string; description: string; why_important: string };

export type PerspectiveSummaryItem = {
  menu_label?: string;
  title: string;
  legal_basis?: string;
  clause_title: string;
  quote: string;
  point: string;
  guide_index?: number;
  kind?: string;
};

export type SourcePreview = {
  artifact_id: string;
  filename: string;
  media_type: string;
  kind: "image" | "pdf" | "text" | string;
  preview_url: string;
  page_urls?: string[];
};

export type SummaryBoxRow = {
  key: string;
  label: string;
  value: string | null;
  status: "ok" | "missing" | "attention" | "reference";
  example?: string | null;
  missing_notice?: string | null;
  role_note?: string;
  priority?: boolean;
};

export type SummaryBox = {
  title: string;
  doc_type_id?: string | null;
  role?: string;
  missing_count: number;
  missing_alert?: string | null;
  rows: SummaryBoxRow[];
};

export type TermGlossaryItem = {
  term: string;
  meaning: string;
};

export type DocumentSummary = {
  role: string;
  role_label: string;
  doc_type_name: string;
  overview: string;
  plain_summary?: string;
  term_glossary?: TermGlossaryItem[];
  key_terms: { label: string; value: string; clause_title: string }[];
  summary_box?: SummaryBox | null;
  role_advantages: PerspectiveSummaryItem[];
  role_burdens: PerspectiveSummaryItem[];
  role_supplements?: {
    menu_label: string;
    title: string;
    legal_basis?: string;
    example?: string;
    guide_index?: number;
    kind?: string;
  }[];
  generation_mode: string;
};

export type MustFollowItem = {
  category: "obligation" | "deadline" | "prohibition" | "missing_fill" | string;
  category_label: string;
  clause_title: string;
  deadline_or_condition: string;
  action_text: string;
  reason?: string;
  consequence: string;
  original_text?: string;
  match_texts?: string[];
  recommended_text?: string;
  quote: string;
  playbook_rule_id?: number | null;
  finding_origin?: "playbook_match" | "contradiction" | "open_semantic" | "fallback_regex" | string | null;
  primary_clause_index?: number | null;
  contradicts_clause_index?: number | null;
  contradicts_clause_title?: string | null;
  contradicts_quote?: string | null;
  contradiction_type?: "direct_conflict" | "nullification" | "override_trap" | "asymmetry_or_numeric" | string | null;
};

export type ContradictionPair = {
  pair_id: string;
  primary_clause_index: number;
  primary_clause_title: string;
  primary_quote: string;
  secondary_clause_index: number;
  secondary_clause_title: string;
  secondary_quote: string;
  contradiction_type: "direct_conflict" | "nullification" | "override_trap" | "asymmetry_or_numeric" | string;
  contradiction_type_label: string;
  menu_label: string;
  summary_ko: string;
  origin: string;
  guide_index?: number | null;
};

export type ClauseReview = {
  clause_index: number;
  clause_title: string;
  clause_text: string;
  verdict: "risk_high" | "caution" | "clear" | string;
  summary_ko: string;
  evidence_summary?: string;
  revision_hint?: string | null;
  evidence_refs?: ClauseEvidenceRef[];
  playbook_rule_id?: number | null;
  finding_origin?: string | null;
  contradicts_clause_index?: number | null;
  contradicts_clause_title?: string | null;
  contradicts_quote?: string | null;
  contradiction_type?: string | null;
};

export type LegalityAssessment = {
  level: string;
  headline: string;
  summary: string;
  counts: {
    total: number;
    risk_high: number;
    caution: number;
    clear: number;
    contradictions?: number;
  };
  toxic_clause_titles?: string[];
};

export type GuideLegalBasis = {
  guide_index: number;
  category: string;
  category_label: string;
  menu_label: string;
  action_text: string;
  legal_summary: string;
  evidence_refs: ClauseEvidenceRef[];
};

export type ClauseEvidenceRef = {
  segment_id: number;
  source_type: string;
  title: string;
  path: string;
  quote: string;
  source_url?: string | null;
  verification_status: string;
};

export type Turn = {
  stage?: "select_role" | "reviewed" | "answer";
  document_text?: string | null;
  source_preview?: SourcePreview | null;
  document_overview?: DocumentOverview | null;
  role_choices?: RoleChoice[];
  role_focus_points?: RoleFocusPoint[];
  document_summary?: DocumentSummary | null;
  must_follow_items?: MustFollowItem[];
  guide_legal_bases?: GuideLegalBasis[];
  contradiction_pairs?: ContradictionPair[];
  legality_assessment?: LegalityAssessment | null;
  clause_reviews?: ClauseReview[];
  ai_model?: { provider: string; model: string };
  issue_cards?: IssueCard[];
  folded_cards?: IssueCard[];
  ui_labels?: Record<string, string>;
  emergency_banner?: { show: boolean; categories: string[]; matched_cues: string[]; message: string };
  expert_resources?: { id: string; category: string; name: string; contact_note?: string; url?: string }[];
  issue_discovery?: { status: string; reason?: string; fact_count?: number };
  understood?: Understood;
  session_id: string;
  turn_no: number;
  answer: string;
  claims: { section: string; text: string; references: number[]; status: "verified" | "warning" }[];
  sections: string[];
  disclaimer: string;
  citations: { title: string; path: string; quote: string; source_type: string; source_url?: string }[];
  packets: {
    type: string;
    blocks: { kind: string; title: string; number: string | null; categories: string[]; note: string | null }[];
  }[];
  risks: { label: string; level: string; match: string }[];
  question_mode_note?: string;
  unconfirmed_facts?: string;
  consultation_note?: string;
  quality_note?: string;
  routing: Partial<Record<Field, string | null>> & {
    purpose_code?: string | null;
    confidence: number | null;
    evidence?: { signals: string[] };
  };
  missing_fields: string[];
  reanalysis: boolean;
  clarify: Partial<Record<Field, string[]>>;
  options: { document_type_id: Record<string, string>; role: string[] };
};
