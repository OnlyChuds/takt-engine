const ACTION_LABELS: Record<string, string> = {
  approved_and_sent: "Email Approved & Sent",
  approved_logged: "Approved (Logged)",
  approved: "Approved",
  reply_ingested: "Inbound Reply Processed",
  email_reply_received: "Inbound Reply Received",
  draft_generated: "Draft Generated",
  case_draft_generated: "Draft Generated",
  portal_sync: "Portal Sync",
  sync_completed: "Portal Sync",
  extract_priority_documents: "Document Extraction",
  extract_completed: "Document Extraction",
  auto_escalated_ooo: "Auto-Escalated (OOO)",
  resolved_by_erp_sync: "Resolved via ERP Sync",
  case_status_changed: "Case Status Updated",
  status_updated: "Case Status Updated",
  policy_updated: "Policy Updated",
  autopilot_toggled: "Autopilot Toggled",
  autopilot_run: "Autopilot Run",
  email_sent: "Email Sent",
  brief_generated: "Executive Brief Generated",
  onboard_saved: "Workspace Connected",
  workspace_configured: "Workspace Connected",
};

const ACTOR_LABELS: Record<string, string> = {
  sync_worker: "Sync Worker",
  action_agent: "Action Agent",
  portal_sync: "Portal Sync",
  autopilot: "Autopilot Agent",
  autopilot_agent: "Autopilot Agent",
  mail_poller: "Mail Poller",
  imap_poller: "Mail Poller",
  brief_agent: "Executive Brief Agent",
  reconcile_engine: "Reconciliation Engine",
  system: "System",
};

const URGENCY_LABELS: Record<string, string> = {
  immediate: "Immediate",
  this_week: "This Week",
  today: "Today",
  before_cutoff: "Before Cutoff",
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
};

const STATUS_LABELS: Record<string, string> = {
  open: "Needs Action",
  reply_received: "Reply Received",
  agent_sent: "Agent Sent",
  awaiting_approval: "Awaiting Approval",
  resolved: "Resolved",
  approved: "Approved",
  dismissed: "Dismissed",
};

const TABLE_LABELS: Record<string, string> = {
  purchase_orders: "Purchase Orders",
  goods_receipts: "Goods Receipts",
  supplier_components: "Supplier Catalog",
  stock_batches: "Stock Batches",
  logistics_tracker: "Logistics Tracker",
  suppliers: "Suppliers",
  materials: "Materials",
  bom: "Bill of Materials",
  contracts: "Contracts",
  contract_terms: "Contract Terms",
  invoices: "Invoices",
  quality_inspections: "Quality Inspections",
};

function toTitleCase(raw: string): string {
  return raw
    .trim()
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function humanizeAction(action: string): string {
  const key = (action || "").trim().toLowerCase();
  if (!key) return "Event";
  return ACTION_LABELS[key] ?? toTitleCase(action);
}

export function humanizeActor(actor: string): string {
  const trimmed = (actor || "").trim();
  if (!trimmed) return "System";
  const key = trimmed.toLowerCase();
  if (ACTOR_LABELS[key]) return ACTOR_LABELS[key];
  if (trimmed.includes("@") || (trimmed.includes(" ") && !trimmed.includes("_"))) {
    return trimmed;
  }
  return toTitleCase(trimmed);
}

export function humanizeUrgency(urgency: string): string {
  const key = (urgency || "").trim().toLowerCase();
  if (!key) return "Normal";
  return URGENCY_LABELS[key] ?? toTitleCase(urgency);
}

export function humanizeStatus(status: string): string {
  const key = (status || "").trim().toLowerCase();
  if (!key) return "Needs Action";
  return STATUS_LABELS[key] ?? toTitleCase(status);
}

export function humanizeTableName(table: string): string {
  const key = (table || "").trim().toLowerCase();
  if (!key) return "";
  return TABLE_LABELS[key] ?? toTitleCase(table);
}

export function isRawPreviewable(sourceFile: string | null | undefined): boolean {
  const s = (sourceFile || "").trim();
  if (!s) return false;
  if (s.toLowerCase().startsWith("email:")) return false;
  return s.includes(".") || s.includes("/");
}

function stripSesIds(text: string): string {
  return text
    .replace(/<[^>]*amazonses\.com[^>]*>/gi, "")
    .replace(/<[0-9a-f-]+@[^>]+>/gi, "")
    .trim();
}

function formatEmailSenderHint(rawSender: string): string {
  const cleaned = stripSesIds(rawSender).replace(/[()]/g, "").trim();
  if (!cleaned) return "";

  if (cleaned.includes("@")) {
    const [local, domain] = cleaned.split("@");
    const org = (domain || "").split(".")[0]?.split("-")[0] || "";
    if (local && org) return `${local} (${org})`;
    return local || cleaned;
  }

  // Handle flattened identifiers like "sy.kim.hwaseong-electronics.co.kr"
  const parts = cleaned.split(".");
  if (parts.length >= 3) {
    const userPart = parts.slice(0, 2).join(".");
    const orgPart = parts[2].split("-")[0] || parts[2];
    if (userPart && orgPart) return `${userPart} (${orgPart})`;
  }
  return cleaned;
}

export function cleanEmailLocator(locator: string | null | undefined): string {
  if (!locator) return "";
  const cleaned = stripSesIds(locator)
    .replace(/\s+·\s*$/, "")
    .replace(/^\s*·\s+/, "")
    .trim();
  return cleaned;
}

export function formatSourceLabel(
  sourceFile: string,
  locator?: string | null
): string {
  const raw = (sourceFile || "").trim();
  if (!raw) return "Source";

  if (raw.toLowerCase().startsWith("email:")) {
    const loc = cleanEmailLocator(locator);
    const replyMatch = loc.match(/(?:reply\s+from|from)\s+([^\s·,;]+)/i);
    if (replyMatch?.[1]) {
      const hint = formatEmailSenderHint(replyMatch[1]);
      if (hint) return `Email · ${hint}`;
    }
    const sentMatch = loc.match(/(?:sent\s+to|to)\s+([^\s·,;]+)/i);
    if (sentMatch?.[1]) {
      const hint = formatEmailSenderHint(sentMatch[1]);
      if (hint) return `Email · ${hint}`;
    }
    if (/reply|inbound/i.test(loc)) return "Email Reply";
    if (/sent|outbound/i.test(loc)) return "Outbound Email";
    return "Email Thread";
  }

  if (!isRawPreviewable(raw)) {
    return humanizeTableName(raw);
  }

  const parts = raw.split("/");
  return parts[parts.length - 1] || raw;
}
