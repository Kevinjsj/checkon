/** W5 issue-card schema v1.0. IDs are strings because DB IDs are bigint. */
export type Id = string;
export type GradeReason = "full_match" | "law_basis_verified" | "partial_missing_required" |
  "weak_slot" | "inferred_fact" | "counterparty_only" | "relevance_only" | "non_law_basis_only";
export type ExpertReason = "policy_forced" | "issue_expert_required" | "deadline_present" |
  "deadline_imminent" | "procedure_stage" | "low_confidence";

export interface FactChip {
  fact_id: Id;
  role: { code: string; label: string } | null;
  target_role: { code: string; label: string } | null;
  action: { code: string; label: string };
  other_verb: string | null;
  object: { text: string | null; lexicon_ids: Id[] };
  polarity: { code: "affirmed" | "negated" | "hypothetical" | "asked"; label: string };
  attribution: { code: "self" | "document" | "counterparty" | "third"; label: string };
  certainty: "stated" | "inferred";
  when: { date_iso: string | null; date_raw: string | null;
    status: "exact" | "relative_resolved" | "year_missing" | "none" };
  amount: { value_text: string | null; value_num: number | null; unit: string | null } | null;
  source_ref: { kind: "document" | "turn"; source_id: Id; start: number; end: number };
  excerpt: string | null;
  excerpt_status: "available" | "expired";
  conflict: boolean;
  used_for_slots: string[];
}

export interface SlotReport {
  slot_id: string;
  label: { action: string; object: string | null };
  required: boolean;
  level: "exact" | "weak" | "missing";
  fact_ids: Id[];
}
export interface MissingItem { slot_id: string; question_id: Id | null; question: string; priority: number }

interface BasisCommon {
  ref_id: string;
  role: "primary" | "supporting";
  document_id: Id;
  segment_id: Id;
  quote: { text: string; start: number; end: number; truncated: boolean };
  verified: true;
}
export interface LawBasis extends BasisCommon {
  kind: "law";
  law_name: string;
  law_type: string;
  article: { no: number; branch: number | null; paragraph: number | null; title: string | null };
  effective_date: string | null;
  promulgated_date: string | null;
  scope_note: "current_version_only";
}
export interface PrecBasis extends BasisCommon {
  kind: "prec";
  case_number: string;
  court_name: string;
  court_tier: string | null;
  decision_date: string | null;
  date_status: "ok" | "missing" | "era_converted" | "unparseable";
  segment_kind: "holding" | "summary" | "reason" | "ref_statutes";
}
export interface EasylawBasis extends BasisCommon {
  kind: "easylaw";
  title: string;
  section_heading: string | null;
  attribution: string;
  source_notice: string | null;
}
export type BasisRef = LawBasis | PrecBasis | EasylawBasis;

export interface PrecedentSummary {
  total: number;
  by_tier: Record<string, number>;
  latest_decision_year: number | null;
  example_ref_ids: string[];
  note: string;
}
export interface Deadline {
  kind: "statutory" | "procedural" | "unknown";
  period_text: string | null;
  period_ref_id: string | null;
  start_event: { action: string; object_text: string | null; fact_id: Id | null } | null;
  start_date: string | null;
  due_date_reference: string | null;
  computation: "disabled" | "needs_start_date" | "computed_reference" | "not_computable";
  days_remaining: number | null;
  urgency: "imminent" | "normal" | "unknown";
  notice_code: "deadline_not_computed";
}
export interface ActionStep {
  seq: number;
  text: string;
  authority: string | null;
  deadline_text: string | null;
  basis_ref_id: string;
}
export interface LimitNote {
  code: "law_version_may_differ" | "appendix_not_included" | "prec_date_missing" |
    "old_law_marked" | "admin_interpretation_not_included" | "source_partial";
  text: string;
  level: "info" | "warn";
  ref_id: string | null;
}
export interface IssueCard {
  schema_version: "1.0";
  card_id: Id;
  match_id?: Id;
  kind: "issue" | "related_rule";
  grade: "A" | "B";
  grade_reasons: GradeReason[];
  source: "catalog_t1" | "catalog_t2" | "retrieval" | "pattern" | "crosscheck";
  issue: { code: string | null; revision: number | null; title: string;
    domains: { code: string; label: string }[]; severity: 1 | 2 | 3 | null };
  description: { text: string; origin: "catalog_verified" | "template_b" | "template_related";
    verification: "approved" | "auto_verified" | null };
  perspective: { role_code: string | null; label: string | null; mode: "single" | "both" };
  facts: FactChip[];
  trigger_slots: SlotReport[];
  missing: MissingItem[];
  basis: BasisRef[];
  doc_refs: { artifact_id: Id; clause_path: string; char_start: number; char_end: number }[];
  precedents: PrecedentSummary | null;
  deadline: Deadline | null;
  actions: ActionStep[];
  limits: LimitNote[];
  expert_hint: { show: boolean; reasons: ExpertReason[] };
  display: { rank: number; section: "core" | "folded"; expanded: boolean };
  feedback: { enabled: boolean };
}
