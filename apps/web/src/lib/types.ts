export type Role = "ap_clerk" | "controller" | "auditor" | "admin";

export interface UserProfile {
  sub: string;
  username: string;
  email: string;
  display_name: string;
  roles: Role[];
  is_read_only: boolean;
}

export interface DemoPersona {
  username: string;
  display_name: string;
  email: string;
  role: Role;
  description: string;
  uses_shared_demo_password: boolean;
}

export interface DemoTokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: UserProfile;
}

export interface Tier1RunSummary {
  run_id: string;
  entity_code: string;
  invoices_evaluated: number;
  reconciled_count: number;
  exceptions_created: number;
  lump_sum_exceptions_created: number;
  sqs_enqueued: number;
  llm_cost_usd: string;
  exception_breakdown: Record<string, number>;
}

export interface TriggerRunResponse {
  runs: Tier1RunSummary[];
  total_invoices_evaluated: number;
  total_reconciled: number;
  total_exceptions: number;
  total_sqs_enqueued: number;
}

export interface PolicyCitation {
  doc_id?: string;
  title: string;
  version: string;
  section_ref: string;
  effective_from?: string;
  effective_to?: string | null;
  snippet?: string;
  score?: number;
}

export interface ControlFlag {
  code: string;
  severity: "hard_block" | "escalation" | "warning";
  is_fraud?: boolean;
  message: string;
  details?: Record<string, unknown>;
}

export interface ControlVerdict {
  passed: boolean;
  effective_action: string;
  can_auto_post: boolean;
  requires_hitl: boolean;
  requires_controller: boolean;
  has_fraud_flag: boolean;
  hard_blocks: ControlFlag[];
  escalations: ControlFlag[];
  warnings: ControlFlag[];
}

export interface ProposedJeLine {
  line_number: number;
  gl_account_code: string;
  debit: string;
  credit: string;
  memo: string;
}

export interface ProposedJe {
  entity_code: string;
  period_code: string;
  description: string;
  created_by: string;
  approved_by?: string | null;
  lines: ProposedJeLine[];
}

export interface ResolutionProposal {
  proposed_action: string;
  variance_amount: string;
  referenced_po_numbers?: string[];
  proposed_je?: ProposedJe | null;
  cited_policy_versions?: string[];
  rationale?: string;
}

export interface ExceptionResolutionJson {
  invoice_number?: string;
  po_number?: string | null;
  bank_ref?: string;
  reason?: string;
  proposal?: ResolutionProposal;
  policy_citations?: PolicyCitation[];
  control_verdict?: ControlVerdict;
  dispute_draft?: {
    vendor_id: string;
    subject: string;
    body_markdown: string;
  } | null;
  posted_je_id?: string | null;
  dispute_memo_id?: string | null;
  s3_bundle_key?: string | null;
  evidence_hash?: string | null;
  human_decision?: {
    decision: string;
    approver: string;
    approver_role: string;
    notes?: string;
  } | null;
  [key: string]: unknown;
}

export interface ReconciliationExceptionItem {
  exception_id: string;
  run_id: string | null;
  entity_code: string;
  invoice_id: string | null;
  bank_tx_id: string | null;
  exception_type: string;
  variance_amount: string;
  currency_code: string;
  status: string;
  rollout_mode: string;
  langgraph_thread_id: string | null;
  resolution_json: ExceptionResolutionJson;
  created_at: string;
  updated_at: string;
}

export interface AuditEventItem {
  event_id: string;
  exception_id: string | null;
  entity_code: string;
  actor_id: string;
  actor_role: string;
  action: string;
  evidence_hash: string;
  s3_bundle_key: string | null;
  langsmith_trace_id: string | null;
  payload_json: Record<string, unknown>;
  created_at: string;
}

export interface ExceptionDetailResponse {
  exception: ReconciliationExceptionItem;
  audit_events: AuditEventItem[];
}

export interface ExceptionDecisionResponse {
  exception_id: string;
  thread_id: string;
  status: string;
  effective_action: string | null;
  posted_je_id: string | null;
  dispute_memo_id: string | null;
  s3_bundle_key: string | null;
  evidence_hash: string | null;
  decided_by: string;
}

export interface JournalEntryLineItem {
  je_line_id: string;
  line_number: number;
  gl_account_code: string;
  debit: string;
  credit: string;
  memo: string;
}

export interface JournalEntryItem {
  je_id: string;
  exception_id: string | null;
  entity_code: string;
  period_code: string;
  description: string;
  status: string;
  created_by: string;
  approved_by: string | null;
  posted_at: string | null;
  created_at: string;
  lines: JournalEntryLineItem[];
}

export interface ReconciliationRunItem {
  run_id: string;
  entity_code: string;
  run_mode: string;
  graph_version: string;
  status: string;
  started_at: string;
  completed_at: string | null;
  stats_json: Record<string, unknown>;
}

export interface OverviewMetricsResponse {
  entity_code: string | null;
  total_invoices: number;
  reconciled_invoices: number;
  unmatched_invoices: number;
  exception_invoices: number;
  disputed_invoices: number;
  paid_invoices: number;
  straight_through_rate: number;
  total_exceptions: number;
  open_exceptions: number;
  active_control_holds: number;
  exceptions_by_status: Record<string, number>;
  exceptions_by_type: Record<string, number>;
  total_variance_amount: string;
  blocked_risk_amount: string;
  posted_journal_entries: number;
  total_audit_events: number;
  total_processing_cost_usd: string;
  estimated_manual_hours_saved: number;
  current_rollout_mode: string;
  shadow_mode_enabled: boolean;
  recent_runs: ReconciliationRunItem[];
}

export interface ShadowComparisonItem {
  comparison_id: string;
  exception_id: string;
  champion_version: string;
  challenger_version: string;
  champion_decision: string;
  challenger_decision: string;
  decision_match: boolean;
  gl_exact_match: boolean;
  dollar_leakage: string;
  champion_cost_usd: string;
  challenger_cost_usd: string;
  champion_latency_ms: number;
  challenger_latency_ms: number;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface PromotionReadinessReport {
  total_comparisons: number;
  decision_parity_rate: number;
  gl_exact_match_rate: number;
  total_dollar_leakage: string;
  total_champion_cost_usd: string;
  total_challenger_cost_usd: string;
  cost_delta_usd: string;
  champion_p95_latency_ms: number;
  challenger_p95_latency_ms: number;
  latency_p95_delta_ms: number;
  promotion_ready: boolean;
  blocking_reasons: string[];
}

export interface ShadowSummaryResponse {
  current_rollout_mode: string;
  shadow_mode_enabled: boolean;
  readiness: PromotionReadinessReport;
}

export interface UpdateRolloutModeResponse {
  rollout_mode: string;
  shadow_mode_enabled: boolean;
  updated_by: string;
  readiness: PromotionReadinessReport;
}
