export type CaseType =
  | "line_stop_risk"
  | "erp_governance"
  | "execution_gap"
  | "commercial_leakage";

export type Severity = "critical" | "high" | "medium" | "low";

export type CaseStatus =
  | "open"
  | "awaiting_approval"
  | "agent_sent"
  | "reply_received"
  | "approved"
  | "resolved"
  | "dismissed";

export interface CaseOption {
  id: string;
  label: string;
  cost_or_impact: string;
  trade_off: string;
  recommended?: boolean;
}

export interface EvidenceItem {
  source_file: string;
  locator: string;
  label: string;
  erp_value: string;
  doc_value: string;
  verbatim_quote: string;
  confidence: number;
}

export interface CaseSummary {
  case_id: string;
  case_type: CaseType | string;
  severity: Severity | string;
  title: string;
  summary: string;
  supplier_id: string | null;
  supplier_name?: string | null;
  material_id: string | null;
  po_number: string | null;
  impact_eur: number;
  impact_label: string;
  days_of_cover_erp: number | null;
  days_of_cover_true: number | null;
  owner_name: string | null;
  owner_email: string | null;
  recommended_action: string | null;
  options: CaseOption[];
  evidence: EvidenceItem[];
  autonomy_policy_key: string;
  autonomy_mode?: "auto_act" | "human_approve" | string;
  autopilot_state?: string;
  agent_reason?: string;
  checked_at?: string;
  next_check_at?: string;
  finding?: string;
  followup_due_at?: string | null;
  thread_count?: number;
  status: CaseStatus | string;
  draft_to: string | null;
  draft_subject: string | null;
  draft_body: string | null;
  created_at: string;
  updated_at: string;
}

export interface ParsedPoUpdate {
  po_number: string;
  material_id?: string | null;
  confirmed_date?: string | null;
  qty?: number | null;
  delivery_status?: string | null;
}

export interface ParsedReplyUpdate {
  summary_en?: string;
  sentiment?: string;
  commitment_made?: boolean;
  commitment_quote?: string | null;
  response_due_date?: string | null;
  formal_shutdown_quote?: string | null;
  new_promised_date?: string | null;
  confirmed_qty?: number | null;
  po_updates?: ParsedPoUpdate[];
  shutdown_dates?: string | null;
  dispute_response?: string | null;
  next_recommended_action?: string;
  resolves_case?: boolean;
}

export interface EmailThreadItem {
  id: number;
  case_id: string;
  direction: "outbound" | "inbound" | string;
  message_id: string;
  in_reply_to: string;
  from_email: string;
  to_email: string;
  subject: string;
  body: string;
  parsed_update?: ParsedReplyUpdate | null;
  timestamp: string;
}

export interface AuditLogItem {
  id: number;
  case_id: string | null;
  actor: string;
  action: string;
  details: Record<string, unknown>;
  timestamp: string;
}

export interface PolicyItem {
  policy_key: string;
  label: string;
  description: string;
  autonomy_mode: "auto_act" | "human_approve" | string;
  threshold_eur: number;
  enabled: number;
  updated_at: string;
}

export interface SupplierRecord {
  supplier_id: string;
  name: string;
  legal_name: string;
  category: string;
  country: string;
  city: string;
  currency: string;
  payment_terms: string;
  incoterm: string;
  status: string;
  qualification_status: string;
  contact_name: string;
  contact_email: string;
  phone: string;
  preferred_language: string;
}

export interface CaseDocument {
  id: number;
  thread_id: number;
  filename: string;
  kind: "settlement" | "sent" | "received";
  created_at: string;
}

export interface WorkbookSheet {
  name: string;
  rows: string[][];
  truncated: boolean;
}

export interface CaseDetail extends CaseSummary {
  tasks?: Array<{
    request_id: number;
    owner: string;
    deliverable: string;
    state: string;
    due_date?: string | null;
    evidence_id?: number | null;
    note: string;
  }>;
  closure_record?: string | null;
  documents?: CaseDocument[];
  threads: EmailThreadItem[];
  audit_log: AuditLogItem[];
  policy: PolicyItem | null;
  supplier: SupplierRecord | null;
}

export interface StockSummaryItem {
  material_id: string;
  description: string;
  abc_class: string | null;
  critical: string | null;
  uom: string | null;
  erp_stock: number;
  safety_stock: number;
  days_of_cover_erp: number | null;
  days_of_cover_true: number | null;
  case_id: string | null;
  severity: string | null;
  at_risk: boolean;
}

export interface LastSyncSummary {
  timestamp: string | null;
  files_seen: number;
  downloaded: number;
  tables: Record<string, number>;
  erp_rows: number;
  extracted_documents: number;
  contract_terms: number;
  doc_chunks: number;
}

export interface AgentPerformanceSummary {
  resolved_cases: number;
  documented_closures: number;
  commitment_flags: number;
  settlements_pending_review: number;
  resolved_value_eur: number;
  commitments_secured: number;
  po_schedules_updated: number;
  outbound_sent: number;
  inbound_replies: number;
  coverage_pct: number;
}

export interface DashboardData {
  as_of_date: string;
  total_cases: number;
  at_risk_parts: number;
  active_threads: number;
  total_thread_messages: number;
  recoverable_eur: number;
  spend_at_risk_eur: number;
  line_stop_exposure_eur: number;
  sourcing_savings_eur?: number;
  price_drift_eur?: number;
  ld_claim_eur?: number;
  stock_correction_eur?: number;
  agent_performance?: AgentPerformanceSummary;
  by_type: Record<string, number>;
  by_severity: Record<string, number>;
  by_status: Record<string, number>;
  recent_audit: AuditLogItem[];
  last_sync?: LastSyncSummary;
  stock_summary: StockSummaryItem[];
}

export interface BriefPriorityItem {
  case_id: string;
  part_or_shipment: string;
  true_cover_days: number | null;
  erp_cover_days: number | null;
  recommended_option: string;
  trade_off: string;
  urgency: string;
}

export interface BriefDecisionItem {
  case_id: string;
  decision_title: string;
  owner: string;
  impact_eur: number;
  recommendation: string;
  supplier_ask?: string | null;
  our_give?: string | null;
  validation_owner?: string | null;
  prerequisite?: string | null;
}

export interface BriefRecoveryBreakdown {
  category: string;
  amount_eur: number;
  action: string;
}

export interface ExecutiveBrief {
  headline: string;
  executive_summary: string;
  line_down_priorities: BriefPriorityItem[];
  top_decisions: BriefDecisionItem[];
  commercial_recovery_summary: {
    total_recoverable_eur: number;
    breakdown: BriefRecoveryBreakdown[];
  };
  metrics: {
    as_of_date: string;
    total_cases: number;
    at_risk_parts: number;
    active_threads: number;
    total_thread_messages: number;
    recoverable_eur: number;
    spend_at_risk_eur: number;
    line_stop_exposure_eur: number;
    by_type: Record<string, number>;
    by_severity: Record<string, number>;
  };
  generated_at: string;
  model_used?: string;
  cached?: boolean;
}

export interface SearchHit {
  id: number;
  source_file: string;
  supplier_id: string | null;
  doc_type: string;
  locator: string;
  content: string;
  score: number;
}

export interface WorkspaceConfig {
  company_name: string;
  portal_url: string;
  portal_token: string;
  has_portal_token: boolean;
  mail_address: string;
  updated_at: string | null;
  configured: boolean;
}

export interface SseEvent {
  id: number;
  type: string;
  timestamp: string;
  payload: Record<string, unknown>;
}

export interface FilePreviewData {
  path?: string;
  kind: "table" | "json" | "document" | "text";
  headers?: string[];
  rows?: Array<Array<string | number | boolean | null>>;
  total_rows?: number;
  highlighted_row?: number | null;
  truncated?: boolean;
  data?: unknown;
  paragraphs?: string[];
  tables?: Array<Array<Array<string | number | null>>>;
  text?: string;
}
