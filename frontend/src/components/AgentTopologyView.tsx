"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  Cpu,
  Database,
  FileText,
  Loader2,
  Mail,
  RefreshCw,
  ScanSearch,
  Send,
  ShieldCheck,
} from "lucide-react";
import { formatEur, formatNumber, formatTimeAgo } from "@/lib/api";
import {
  humanizeAction,
  humanizeActor,
  humanizeStatus,
  humanizeTableName,
} from "@/lib/format";
import type {
  CaseSummary,
  DashboardData,
  PolicyItem,
  SseEvent,
  WorkspaceConfig,
} from "@/lib/types";
import type { ActiveTab } from "@/components/TopBar";

export interface AgentTopologyViewProps {
  simulationEnd?: string | null;
  dashboard: DashboardData | null;
  cases: CaseSummary[];
  policies: PolicyItem[];
  workspace: WorkspaceConfig | null;
  busyAction?: string | null;
  recentEvents: SseEvent[];
  onJumpToCase: (caseId: string) => void;
  onOpenTab: (tab: ActiveTab) => void;
  onSync?: () => void;
  onPollMail?: () => void;
}

type AgentId =
  | "sync"
  | "extractor"
  | "reconcile"
  | "guardrail"
  | "autopilot"
  | "brief";

interface AgentNodeSpec {
  id: AgentId;
  name: string;
  stage: string;
  role: string;
  cx: number;
  cy: number;
  status: "working" | "active" | "standby";
  statusLabel: string;
  primaryMetricLabel: string;
  primaryMetricValue: string;
  secondaryMetricLabel: string;
  secondaryMetricValue: string;
  icon: React.ComponentType<{ className?: string }>;
}

const VIEW_W = 1120;
const VIEW_H = 470;
const NODE_W = 244;

const holdLabels: Record<string, string> = {
  contact_hold: "Commitment or contact restriction",
  unverified_recipient: "Recipient not verified",
  unavailable_mailbox: "Internal inbox unavailable",
  plant_review: "Receiving or inventory owner needed for posting review",
  owner_needed: "Handoff needs a verified internal owner",
  awaiting_evidence: "Request already sent · waiting for new evidence",
  threshold: "Above policy threshold",
  unknown_send_time: "Send time unavailable",
  no_outbound: "No outbound message to follow up",
  paused: "Autopilot paused",
  outside_window: "Next reminder falls after the simulation cutoff",
  simulation_ended: "Simulation finished",
};

function berlinTime(value: string) {
  return new Date(value).toLocaleString("en-GB", {
    timeZone: "Europe/Berlin", day: "numeric", month: "short",
    hour: "2-digit", minute: "2-digit", timeZoneName: "short",
  });
}

function holdLabel(c: CaseSummary) {
  if (c.agent_reason) {
    const next = c.next_check_at || c.followup_due_at;
    return next ? `${c.agent_reason} Next check: ${berlinTime(next)}` : c.agent_reason;
  }
  if (c.autopilot_state === "waiting_for_reply" && c.followup_due_at) {
    return `Next internal check: ${berlinTime(c.followup_due_at)}`;
  }
  return holdLabels[c.autopilot_state ?? ""] ?? "On hold";
}

function summarizeAuditDetails(details: Record<string, unknown>): string {
  if (!details || Object.keys(details).length === 0) return "";
  if (typeof details.files_seen === "number") {
    const tables = details.tables as Record<string, number> | undefined;
    const poCount = tables?.purchase_orders;
    return `${details.files_seen} files synced${
      typeof poCount === "number" ? ` · ${poCount} POs` : ""
    }`;
  }
  if (typeof details.new_status === "string") {
    return `${humanizeStatus(String(details.old_status || "open"))} → ${humanizeStatus(
      details.new_status
    )}`;
  }
  if (typeof details.company_name === "string") {
    return `Workspace "${details.company_name}" configured`;
  }
  if (typeof details.policy_key === "string") {
    const nextPolicy = details.new as
      | { autonomy_mode?: string; threshold_eur?: number }
      | undefined;
    const modeLabel =
      nextPolicy?.autonomy_mode === "auto_act" ? "Auto-Act" : "Approval";
    const policyLabel = humanizeTableName(details.policy_key);
    return nextPolicy?.autonomy_mode
      ? `${policyLabel} → ${modeLabel}`
      : policyLabel;
  }
  if (typeof details.to === "string") {
    return `Dispatched to ${details.to}`;
  }
  return Object.entries(details)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .slice(0, 2)
    .map(([k, v]) => {
      const formatted =
        typeof v === "object"
          ? Object.entries(v as Record<string, unknown>)
              .slice(0, 2)
              .map(([nk, nv]) => `${humanizeTableName(nk)}: ${String(nv)}`)
              .join(", ")
          : String(v);
      return `${humanizeTableName(k)}: ${formatted}`;
    })
    .join(" · ");
}

export function AgentTopologyView({
  simulationEnd,
  dashboard,
  cases,
  policies,
  workspace,
  busyAction = null,
  recentEvents,
  onJumpToCase,
  onOpenTab,
  onSync,
  onPollMail,
}: AgentTopologyViewProps) {
  const [selectedId, setSelectedId] = useState<AgentId>("reconcile");
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [planeFlying, setPlaneFlying] = useState(false);
  const motionRef = useRef<SVGAnimateMotionElement | null>(null);
  const replyMotionRef = useRef<SVGAnimateMotionElement | null>(null);

  useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  const stats = useMemo(() => {
    const syncEntry = dashboard?.recent_audit?.find(
      (a) => a.action === "portal_sync"
    );
    const syncDetails = (syncEntry?.details || {}) as {
      files_seen?: number;
      downloaded?: number;
      tables?: Record<string, number>;
    };
    const lastSync = dashboard?.last_sync;
    const filesSynced = lastSync?.files_seen ?? syncDetails.files_seen ?? 0;
    const tables = lastSync?.tables ?? syncDetails.tables ?? {};
    const erpRows =
      lastSync?.erp_rows ??
      Object.values(tables).reduce(
        (acc, n) => acc + (typeof n === "number" ? n : 0),
        0
      );

    const uniqueSourceFiles = new Set<string>();
    let totalCitations = 0;
    for (const c of cases) {
      for (const ev of c.evidence || []) {
        totalCitations += 1;
        if (ev.source_file) uniqueSourceFiles.add(ev.source_file);
      }
    }

    const enabledPolicies = policies.filter((p) => Boolean(p.enabled));
    const autoActPolicies = enabledPolicies.filter(
      (p) => p.autonomy_mode === "auto_act"
    );
    const humanPolicies = enabledPolicies.filter(
      (p) => p.autonomy_mode !== "auto_act"
    );
    const autoActPolicyKeys = new Set(
      autoActPolicies.map((p) => p.policy_key)
    );
    const enabledPolicyKeys = new Set(
      enabledPolicies.map((p) => p.policy_key)
    );
    const eligibleAutoCases = cases.filter((c) => {
      if (c.autopilot_state) return c.autopilot_state === "eligible";
      return (
        (c.status === "open" || c.status === "awaiting_approval") &&
        (c.autonomy_mode
          ? c.autonomy_mode === "auto_act"
          : autoActPolicyKeys.has(c.autonomy_policy_key)) &&
        (policies.length === 0 ||
          !c.autonomy_policy_key ||
          enabledPolicyKeys.has(c.autonomy_policy_key))
      );
    });
    const heldAutoCases = cases
      .filter((c) => c.autopilot_state && !["eligible", "inactive", "policy"].includes(c.autopilot_state))
      .sort((a, b) => Number(a.status === "agent_sent") - Number(b.status === "agent_sent"));

    return {
      filesSynced,
      erpRows,
      tables,
      lastSyncAt: lastSync?.timestamp ?? syncEntry?.timestamp ?? null,
      uniqueEvidenceFiles: uniqueSourceFiles.size,
      totalCitations,
      totalCases: dashboard?.total_cases ?? cases.length,
      atRiskParts: dashboard?.at_risk_parts ?? 0,
      autoActCount: autoActPolicies.length,
      humanApproveCount: humanPolicies.length,
      activeThreads: dashboard?.active_threads ?? 0,
      totalMessages: dashboard?.total_thread_messages ?? 0,
      eligibleAutoCases,
      heldAutoCases,
      exposureEur: dashboard?.line_stop_exposure_eur ?? 0,
      recoverableEur: dashboard?.recoverable_eur ?? 0,
    };
  }, [dashboard, cases, policies]);

  const liveEmailDispatch = useMemo(() => {
    const HOT_WINDOW_MS = 12_000;
    const isFresh = (ts: string | null | undefined) => {
      if (!ts) return false;
      const parsed = Date.parse(ts);
      if (Number.isNaN(parsed)) return false;
      const age = nowMs - parsed;
      return age >= -5000 && age <= HOT_WINDOW_MS;
    };

    for (const evt of recentEvents) {
      if (evt.type === "email_sent" && isFresh(evt.timestamp)) {
        const to = typeof evt.payload?.to === "string" ? evt.payload.to : null;
        return {
          active: true,
          recipient: to,
          key: `sse-${evt.id}-${evt.timestamp}`,
        };
      }
    }
    for (const audit of dashboard?.recent_audit || []) {
      if (audit.action === "approved_and_sent" && isFresh(audit.timestamp)) {
        const to =
          typeof audit.details?.to === "string" ? audit.details.to : null;
        return {
          active: true,
          recipient: to,
          key: `audit-${audit.id}-${audit.timestamp}`,
        };
      }
    }
    return { active: false, recipient: null as string | null, key: "" };
  }, [dashboard?.recent_audit, nowMs, recentEvents]);

  useEffect(() => {
    if (!liveEmailDispatch.active || !liveEmailDispatch.key) {
      setPlaneFlying(false);
      return;
    }
    setPlaneFlying(false);
    const timer = setTimeout(() => {
      setPlaneFlying(true);
      try {
        motionRef.current?.beginElement();
      } catch {
        // ignore if SMIL element not yet attached
      }
    }, 760);
    return () => clearTimeout(timer);
  }, [liveEmailDispatch.active, liveEmailDispatch.key]);

  const liveInboundReply = useMemo(() => {
    const HOT_WINDOW_MS = 12_000;
    const isFresh = (ts: string | null | undefined) => {
      if (!ts) return false;
      const parsed = Date.parse(ts);
      if (Number.isNaN(parsed)) return false;
      const age = nowMs - parsed;
      return age >= -5000 && age <= HOT_WINDOW_MS;
    };
    for (const evt of recentEvents) {
      if (evt.type === "email_reply_received" && isFresh(evt.timestamp)) {
        const from = typeof evt.payload?.from === "string" ? evt.payload.from : null;
        return { active: true, sender: from, key: `rsse-${evt.id}-${evt.timestamp}` };
      }
    }
    for (const audit of dashboard?.recent_audit || []) {
      if (audit.action === "reply_ingested" && isFresh(audit.timestamp)) {
        return {
          active: true,
          sender: audit.actor || null,
          key: `raudit-${audit.id}-${audit.timestamp}`,
        };
      }
    }
    return { active: false, sender: null as string | null, key: "" };
  }, [dashboard?.recent_audit, nowMs, recentEvents]);

  useEffect(() => {
    if (!liveInboundReply.active || !liveInboundReply.key) return;
    const raf = requestAnimationFrame(() => {
      try {
        replyMotionRef.current?.beginElement();
      } catch {
        // ignore if SMIL element not yet attached
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [liveInboundReply.active, liveInboundReply.key]);

  const nodes: AgentNodeSpec[] = useMemo(() => {
    const syncWorking = busyAction === "sync";
    const mailWorking =
      busyAction === "autopilot" ||
      busyAction === "poll" ||
      liveEmailDispatch.active;

    return [
      {
        id: "sync",
        name: "Portal Sync Agent",
        stage: "Ingest",
        role: "SHA-256 incremental portal polling & German/English ERP schema normalization.",
        cx: 160,
        cy: 152,
        status: syncWorking
          ? "working"
          : stats.filesSynced > 0
          ? "active"
          : "standby",
        statusLabel: syncWorking
          ? "Syncing"
          : stats.filesSynced > 0
          ? "Synced"
          : "Standby",
        primaryMetricLabel: "Files",
        primaryMetricValue: formatNumber(stats.filesSynced),
        secondaryMetricLabel: "ERP Rows",
        secondaryMetricValue: formatNumber(stats.erpRows),
        icon: Database,
      },
      {
        id: "extractor",
        name: "Multimodal Extractor",
        stage: "Parse & Index",
        role: "Checksum-gated PDF, dock scan & multilingual notice parsing with Hybrid RAG indexing.",
        cx: 160,
        cy: 346,
        status: syncWorking
          ? "working"
          : stats.totalCitations > 0
          ? "active"
          : "standby",
        statusLabel: syncWorking
          ? "Extracting"
          : stats.totalCitations > 0
          ? "Indexed"
          : "Standby",
        primaryMetricLabel: "Sources",
        primaryMetricValue: formatNumber(stats.uniqueEvidenceFiles),
        secondaryMetricLabel: "Citations",
        secondaryMetricValue: formatNumber(stats.totalCitations),
        icon: ScanSearch,
      },
      {
        id: "reconcile",
        name: "Reconciliation Engine",
        stage: "Ground Truth",
        role: "Deterministic BOM stock-cover math, contract price audits & 4-category anomaly detection.",
        cx: 560,
        cy: 152,
        status: syncWorking || mailWorking
          ? "working"
          : stats.totalCases > 0
          ? "active"
          : "standby",
        statusLabel: syncWorking || mailWorking
          ? "Computing"
          : stats.totalCases > 0
          ? "Monitoring"
          : "Standby",
        primaryMetricLabel: "Cases",
        primaryMetricValue: formatNumber(stats.totalCases),
        secondaryMetricLabel: "At-Risk Parts",
        secondaryMetricValue: formatNumber(stats.atRiskParts),
        icon: Cpu,
      },
      {
        id: "guardrail",
        name: "Policy Guardrail Router",
        stage: "Governance",
        role: "Enforces customer-defined autonomy thresholds, routing routine chases vs. human sign-offs.",
        cx: 560,
        cy: 346,
        status: policies.length > 0 ? "active" : "standby",
        statusLabel: policies.length > 0 ? "Enforcing" : "Standby",
        primaryMetricLabel: "Auto-Act",
        primaryMetricValue: String(stats.autoActCount),
        secondaryMetricLabel: "Approval",
        secondaryMetricValue: String(stats.humanApproveCount),
        icon: ShieldCheck,
      },
      {
        id: "autopilot",
        name: "Autopilot Mail Agent",
        stage: "Closed Loop",
        role: "Dispatches bilingual supplier chases via SMTP and projects IMAP replies back into PO schedules.",
        cx: 960,
        cy: 152,
        status: mailWorking
          ? "working"
          : stats.activeThreads > 0 || stats.eligibleAutoCases.length > 0
          ? "active"
          : "standby",
        statusLabel: liveEmailDispatch.active
          ? "Sending"
          : mailWorking
          ? "Executing"
          : stats.activeThreads > 0
          ? "Live Loop"
          : stats.eligibleAutoCases.length > 0
          ? "Ready"
          : "Idle",
        primaryMetricLabel: "Threads",
        primaryMetricValue: formatNumber(stats.activeThreads),
        secondaryMetricLabel: "Eligible",
        secondaryMetricValue: formatNumber(stats.eligibleAutoCases.length),
        icon: Mail,
      },
      {
        id: "brief",
        name: "Executive Brief Agent",
        stage: "Synthesis",
        role: "Synthesizes line-down priorities, Ask/Give tradeoffs, and commercial recovery exposure.",
        cx: 960,
        cy: 346,
        status: stats.totalCases > 0 ? "active" : "standby",
        statusLabel: stats.totalCases > 0 ? "Ready" : "Standby",
        primaryMetricLabel: "Exposure",
        primaryMetricValue: formatEur(stats.exposureEur),
        secondaryMetricLabel: "Est. claims",
        secondaryMetricValue: formatEur(stats.recoverableEur),
        icon: FileText,
      },
    ];
  }, [busyAction, liveEmailDispatch.active, policies.length, stats]);

  const selectedNode = useMemo(
    () => nodes.find((n) => n.id === selectedId) || nodes[2],
    [nodes, selectedId]
  );

  const feedItems = useMemo(() => {
    const caseTitleMap = new Map<string, string>();
    for (const c of cases) {
      caseTitleMap.set(c.case_id, c.title);
    }

    const rawItems: Array<{
      id: string;
      timestamp: string;
      actor: string;
      action: string;
      summary: string;
      caseId?: string | null;
      isLive?: boolean;
      rawAction: string;
    }> = [];

    for (const evt of recentEvents) {
      const cid =
        typeof evt.payload?.case_id === "string" ? evt.payload.case_id : null;
      const actionLabel = humanizeAction(evt.type);
      const fallbackSummary = summarizeAuditDetails(evt.payload || {});
      rawItems.push({
        id: `sse-${evt.id}`,
        timestamp: evt.timestamp,
        actor: "Live Stream",
        action: actionLabel,
        summary: cid
          ? caseTitleMap.get(cid) || `Case ${cid}`
          : fallbackSummary,
        caseId: cid,
        isLive: true,
        rawAction: evt.type,
      });
    }

    for (const audit of dashboard?.recent_audit || []) {
      const actionLabel = humanizeAction(audit.action);
      const auditMs = Date.parse(audit.timestamp);
      const isDuplicateOfSse = rawItems.some((sse) => {
        if (sse.action !== actionLabel) return false;
        if ((sse.caseId || "") !== (audit.case_id || "")) return false;
        const sseMs = Date.parse(sse.timestamp);
        if (Number.isNaN(auditMs) || Number.isNaN(sseMs)) return false;
        return Math.abs(sseMs - auditMs) <= 15_000;
      });
      if (isDuplicateOfSse) continue;

      const summaryText =
        summarizeAuditDetails(audit.details || {}) ||
        (audit.case_id ? caseTitleMap.get(audit.case_id) || "" : "");

      rawItems.push({
        id: `audit-${audit.id}`,
        timestamp: audit.timestamp,
        actor: humanizeActor(audit.actor),
        action: actionLabel,
        summary: summaryText,
        caseId: audit.case_id,
        rawAction: audit.action,
      });
    }

    const collapsed: Array<{
      id: string;
      timestamp: string;
      actor: string;
      action: string;
      summary: string;
      caseId?: string | null;
      isLive?: boolean;
      count: number;
    }> = [];

    for (const item of rawItems) {
      const prev = collapsed[collapsed.length - 1];
      if (
        prev &&
        item.action === "Portal Sync" &&
        prev.action === "Portal Sync" &&
        prev.summary === item.summary
      ) {
        prev.count += 1;
        continue;
      }
      collapsed.push({
        id: item.id,
        timestamp: item.timestamp,
        actor: item.actor,
        action: item.action,
        summary: item.summary,
        caseId: item.caseId,
        isLive: item.isLive,
        count: 1,
      });
    }

    return collapsed.slice(0, 12);
  }, [cases, recentEvents, dashboard?.recent_audit]);

  const pipeState = useMemo(() => {
    const HOT_WINDOW_MS = 12_000;
    const isFresh = (ts: string | null | undefined) => {
      if (!ts) return false;
      const parsed = Date.parse(ts);
      if (Number.isNaN(parsed)) return false;
      const age = nowMs - parsed;
      return age >= -5000 && age <= HOT_WINDOW_MS;
    };

    const liveActions = new Set<string>();
    for (const evt of recentEvents) {
      if (isFresh(evt.timestamp)) liveActions.add(evt.type);
    }
    for (const audit of dashboard?.recent_audit || []) {
      if (isFresh(audit.timestamp)) liveActions.add(audit.action);
    }

    const syncHot =
      busyAction === "sync" ||
      liveActions.has("portal_sync") ||
      liveActions.has("sync_completed");
    const extractHot =
      busyAction === "sync" ||
      liveActions.has("extract_priority_documents") ||
      liveActions.has("extract_completed");
    const guardrailHot =
      liveActions.has("resolved_by_erp_sync") ||
      liveActions.has("case_status_changed") ||
      liveActions.has("policy_updated") ||
      liveActions.has("case_draft_generated") ||
      liveActions.has("draft_generated") ||
      liveActions.has("email_sent") ||
      liveActions.has("approved_and_sent");
    const autopilotHot =
      busyAction === "autopilot" ||
      liveActions.has("case_draft_generated") ||
      liveActions.has("draft_generated") ||
      liveActions.has("email_sent") ||
      liveActions.has("approved_and_sent") ||
      liveActions.has("autopilot_toggled");
    const replyHot =
      busyAction === "poll" ||
      liveActions.has("email_reply_received") ||
      liveActions.has("reply_ingested");
    const briefHot = liveActions.has("brief_generated");

    const hasData = stats.totalCases > 0 || stats.filesSynced > 0;
    return {
      syncToReconcile: syncHot ? "hot" : hasData ? "active" : "idle",
      extractToReconcile: extractHot ? "hot" : hasData ? "active" : "idle",
      reconcileToGuardrail: guardrailHot ? "hot" : hasData ? "active" : "idle",
      reconcileToBrief: briefHot ? "hot" : hasData ? "active" : "idle",
      guardrailToAutopilot: autopilotHot ? "hot" : hasData ? "active" : "idle",
      guardrailToBrief: briefHot ? "hot" : hasData ? "active" : "idle",
      closedLoopReturn: replyHot
        ? "hot"
        : stats.activeThreads > 0
        ? "active"
        : "idle",
    };
  }, [busyAction, dashboard?.recent_audit, nowMs, recentEvents, stats]);

  const pipeStroke = (state: string) => {
    if (state === "hot") return "#5856D6";
    if (state === "active") return "rgba(88, 86, 214, 0.22)";
    return "rgba(29, 29, 31, 0.12)";
  };

  return (
    <div className="mx-auto max-w-[1440px] space-y-6 px-6 py-6">
      {/* Open Canvas Header */}
      <header className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
        <div className="space-y-1">
          <h1 className="font-display text-[24px] font-semibold leading-tight tracking-[-0.025em] text-[#1D1D1F]">
            Agent Orchestration
          </h1>
          <p className="text-[13px] text-[#6E6E73]">
            {workspace?.company_name
              ? `${workspace.company_name} · `
              : ""}
            Autonomous ingestion, deterministic ground-truth reconciliation, and
            closed-loop supplier execution.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="mr-1 hidden font-mono text-[11px] text-[#6E6E73] md:inline">
            Select a node to inspect
          </span>
          {onPollMail && (
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={onPollMail}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-white px-3 text-xs font-medium text-[#1D1D1F] shadow-sm ring-1 ring-black/[0.06] transition-colors hover:bg-[#F5F5F7] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {busyAction === "poll" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#5856D6]" />
              ) : (
                <Mail className="h-3.5 w-3.5 text-[#6E6E73]" />
              )}
              <span>Check Replies</span>
            </button>
          )}
          {onSync && (
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={onSync}
              className="apple-pill-primary inline-flex h-8 items-center gap-1.5 px-3 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${
                  busyAction === "sync" ? "animate-spin" : ""
                }`}
              />
              <span>Sync Portal</span>
            </button>
          )}
        </div>
      </header>

      {/* Interactive Multi-Agent Topology Stage */}
      <section className="apple-card overflow-x-auto">
        <div className="agent-dot-grid relative h-[470px] min-w-[1040px] w-full overflow-hidden">
          {/* Subtle Indigo Ambient Radial Glow behind Reconciliation Engine */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_50%_35%,rgba(88,86,214,0.09),transparent_56%)]"
          />

          {/* Stage Column Headers */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-3 grid grid-cols-3 px-10 text-center font-display text-[11px] font-medium tracking-[0.04em] uppercase text-[#86868B]"
          >
            <span>1 · Ingest &amp; Extract</span>
            <span>2 · Reconcile &amp; Govern</span>
            <span>3 · Act &amp; Synthesize</span>
          </div>

          {/* Synchronized SVG Pipeline Layer */}
          <svg
            viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
            className="pointer-events-none absolute inset-0 h-full w-full"
            preserveAspectRatio="none"
          >
            <defs>
              <filter
                id="indigoGlow"
                filterUnits="userSpaceOnUse"
                x="0"
                y="0"
                width={VIEW_W}
                height={VIEW_H}
              >
                <feGaussianBlur stdDeviation="2.5" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            {/* 1. Portal Sync -> Reconciliation Engine */}
            <path
              id="pipe-sync-reconcile"
              d="M 282 152 C 345 152, 375 140, 438 140"
              fill="none"
              stroke={pipeStroke(pipeState.syncToReconcile)}
              strokeWidth={pipeState.syncToReconcile === "hot" ? 2.75 : 1.5}
              filter={pipeState.syncToReconcile === "hot" ? "url(#indigoGlow)" : undefined}
              className={
                pipeState.syncToReconcile === "hot"
                  ? "agent-flow-line-fast"
                  : pipeState.syncToReconcile === "active"
                  ? "agent-flow-line"
                  : ""
              }
            />

            {/* 2. Multimodal Extractor -> Reconciliation Engine */}
            <path
              id="pipe-extract-reconcile"
              d="M 282 346 C 365 346, 355 166, 438 166"
              fill="none"
              stroke={pipeStroke(pipeState.extractToReconcile)}
              strokeWidth={pipeState.extractToReconcile === "hot" ? 2.75 : 1.5}
              filter={pipeState.extractToReconcile === "hot" ? "url(#indigoGlow)" : undefined}
              className={
                pipeState.extractToReconcile === "hot"
                  ? "agent-flow-line-fast"
                  : pipeState.extractToReconcile === "active"
                  ? "agent-flow-line"
                  : ""
              }
            />

            {/* 3. Reconciliation Engine -> Policy Guardrail Router */}
            <path
              id="pipe-reconcile-guardrail"
              d="M 560 210 L 560 288"
              fill="none"
              stroke={pipeStroke(pipeState.reconcileToGuardrail)}
              strokeWidth={pipeState.reconcileToGuardrail === "hot" ? 2.75 : 1.5}
              filter={pipeState.reconcileToGuardrail === "hot" ? "url(#indigoGlow)" : undefined}
              className={
                pipeState.reconcileToGuardrail === "hot"
                  ? "agent-flow-line-fast"
                  : pipeState.reconcileToGuardrail === "active"
                  ? "agent-flow-line"
                  : ""
              }
            />

            {/* 4. Reconciliation Engine -> Executive Brief Agent */}
            <path
              id="pipe-reconcile-brief"
              d="M 682 164 C 760 164, 760 334, 838 334"
              fill="none"
              stroke={pipeStroke(pipeState.reconcileToBrief)}
              strokeWidth={pipeState.reconcileToBrief === "hot" ? 2.75 : 1.5}
              filter={pipeState.reconcileToBrief === "hot" ? "url(#indigoGlow)" : undefined}
              className={
                pipeState.reconcileToBrief === "hot"
                  ? "agent-flow-line-fast"
                  : pipeState.reconcileToBrief === "active"
                  ? "agent-flow-line"
                  : ""
              }
            />

            {/* 5. Policy Guardrail Router -> Autopilot Mail Agent */}
            <path
              id="pipe-guardrail-autopilot"
              d="M 682 338 C 760 338, 760 156, 838 156"
              fill="none"
              stroke={pipeStroke(pipeState.guardrailToAutopilot)}
              strokeWidth={pipeState.guardrailToAutopilot === "hot" ? 2.75 : 1.5}
              filter={pipeState.guardrailToAutopilot === "hot" ? "url(#indigoGlow)" : undefined}
              className={
                pipeState.guardrailToAutopilot === "hot"
                  ? "agent-flow-line-fast"
                  : pipeState.guardrailToAutopilot === "active"
                  ? "agent-flow-line"
                  : ""
              }
            />

            {/* 6. Policy Guardrail Router -> Executive Brief Agent */}
            <path
              id="pipe-guardrail-brief"
              d="M 682 356 L 838 356"
              fill="none"
              stroke={pipeStroke(pipeState.guardrailToBrief)}
              strokeWidth={pipeState.guardrailToBrief === "hot" ? 2.75 : 1.5}
              filter={pipeState.guardrailToBrief === "hot" ? "url(#indigoGlow)" : undefined}
              className={
                pipeState.guardrailToBrief === "hot"
                  ? "agent-flow-line-fast"
                  : pipeState.guardrailToBrief === "active"
                  ? "agent-flow-line"
                  : ""
              }
            />

            {/* 7. Closed-Loop Return Arc: Autopilot Mail -> Reconciliation Engine */}
            <path
              id="pipe-closed-loop"
              d="M 960 94 C 960 22, 560 22, 560 94"
              fill="none"
              stroke={
                pipeState.closedLoopReturn === "hot"
                  ? "#34C759"
                  : pipeState.closedLoopReturn === "active"
                  ? "rgba(52, 199, 89, 0.28)"
                  : "rgba(88, 86, 214, 0.2)"
              }
              strokeWidth={pipeState.closedLoopReturn === "hot" ? 2.75 : 1.5}
              filter={pipeState.closedLoopReturn === "hot" ? "url(#indigoGlow)" : undefined}
              className={
                pipeState.closedLoopReturn === "hot"
                  ? "agent-flow-line-fast"
                  : "agent-flow-line"
              }
            />

            {/* Animated Signal Packets along Live Hot Pipelines */}
            {pipeState.syncToReconcile === "hot" && (
              <circle r="4" fill="#5856D6" filter="url(#indigoGlow)">
                <animateMotion
                  dur="1.1s"
                  repeatCount="indefinite"
                  path="M 282 152 C 345 152, 375 140, 438 140"
                />
              </circle>
            )}

            {pipeState.extractToReconcile === "hot" && (
              <circle r="4" fill="#5856D6" filter="url(#indigoGlow)">
                <animateMotion
                  dur="1.3s"
                  repeatCount="indefinite"
                  path="M 282 346 C 365 346, 355 166, 438 166"
                />
              </circle>
            )}

            {pipeState.reconcileToGuardrail === "hot" && (
              <circle r="3.5" fill="#5856D6" filter="url(#indigoGlow)">
                <animateMotion
                  dur="1.1s"
                  repeatCount="indefinite"
                  path="M 560 210 L 560 288"
                />
              </circle>
            )}

            {pipeState.guardrailToAutopilot === "hot" && (
              <circle r="4" fill="#5856D6" filter="url(#indigoGlow)">
                <animateMotion
                  dur="1.2s"
                  repeatCount="indefinite"
                  path="M 682 338 C 760 338, 760 156, 838 156"
                />
              </circle>
            )}

            {pipeState.reconcileToBrief === "hot" && (
              <circle r="3.5" fill="#5856D6" filter="url(#indigoGlow)">
                <animateMotion
                  dur="1.4s"
                  repeatCount="indefinite"
                  path="M 682 164 C 760 164, 760 334, 838 334"
                />
              </circle>
            )}

            {pipeState.guardrailToBrief === "hot" && (
              <circle r="3.5" fill="#5856D6" filter="url(#indigoGlow)">
                <animateMotion
                  dur="1.1s"
                  repeatCount="indefinite"
                  path="M 682 356 L 838 356"
                />
              </circle>
            )}

            {pipeState.closedLoopReturn === "hot" && (
              <circle r="4" fill="#34C759" filter="url(#indigoGlow)">
                <animateMotion
                  dur="1.5s"
                  repeatCount="indefinite"
                  path="M 960 94 C 960 22, 560 22, 560 94"
                />
              </circle>
            )}

            {/* Terminal Port Dots */}
            {[
              [282, 152],
              [282, 346],
              [438, 140],
              [438, 166],
              [560, 210],
              [560, 288],
              [682, 164],
              [682, 338],
              [682, 356],
              [838, 156],
              [838, 334],
              [838, 356],
              [560, 94],
              [960, 94],
            ].map(([px, py], i) => (
              <circle
                key={`port-${i}`}
                cx={px}
                cy={py}
                r="3.2"
                fill="#FFFFFF"
                stroke="#5856D6"
                strokeWidth="1.5"
              />
            ))}
          </svg>

          {/* Closed-Loop Return Arc Badge */}
          <div
            style={{ left: `${(760 / VIEW_W) * 100}%`, top: `${(34 / VIEW_H) * 100}%` }}
            className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 rounded border border-black/[0.06] bg-white/95 px-3 py-1 font-sans text-[11px] font-medium text-[#1D1D1F] shadow-sm backdrop-blur-sm"
          >
            IMAP Reply → PO Projection → Re-Detect
          </div>

          {/* Apple-style Origami Sheet Fold -> Smooth Full-Diagram Paper Airplane Flight */}
          {liveEmailDispatch.active && (
            <svg
              key={`flight-${liveEmailDispatch.key}`}
              viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
              preserveAspectRatio="none"
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-30 h-full w-full overflow-hidden"
            >
              <defs>
                <filter id="planeShadow" x="-50%" y="-50%" width="200%" height="200%">
                  <feDropShadow
                    dx="0"
                    dy="6"
                    stdDeviation="5"
                    floodColor="#1D1D1F"
                    floodOpacity="0.16"
                  />
                </filter>
              </defs>

              {/* Stage 1 (0s – 0.84s): Email Sheet pops out & folds origami wings inward */}
              <g transform="translate(960, 152)" filter="url(#planeShadow)">
                <g className="origami-sheet-pop">
                  <rect
                    x="-15"
                    y="-19"
                    width="30"
                    height="38"
                    rx="4"
                    fill="#FFFFFF"
                    stroke="#D1D1D6"
                    strokeWidth="1.1"
                  />
                  <rect x="-10" y="-12" width="14" height="2.4" rx="1.2" fill="#5856D6" />
                  <rect x="-10" y="-6" width="20" height="1.8" rx="0.9" fill="#C7C7CC" />
                  <rect x="-10" y="-1" width="17" height="1.8" rx="0.9" fill="#D1D1D6" />
                  <rect x="-10" y="4" width="19" height="1.8" rx="0.9" fill="#D1D1D6" />
                  <rect x="-10" y="9" width="12" height="1.8" rx="0.9" fill="#E5E5EA" />
                  <polygon
                    points="-15,-19 0,-2 -15,19"
                    fill="#ECECF4"
                    stroke="#D1D1D6"
                    strokeWidth="0.8"
                    className="origami-flap-left"
                  />
                  <polygon
                    points="15,-19 0,-2 15,19"
                    fill="#E3E3EE"
                    stroke="#D1D1D6"
                    strokeWidth="0.8"
                    className="origami-flap-right"
                  />
                </g>
              </g>

              {/* Stage 2 (0.76s – 3.16s): Sculpted Apple Origami Paper Airplane grand tour */}
              <g
                filter="url(#planeShadow)"
                style={{ opacity: planeFlying ? 1 : 0 }}
              >
                <animateMotion
                  ref={motionRef}
                  begin="indefinite"
                  dur="2.4s"
                  repeatCount="1"
                  fill="freeze"
                  rotate="auto"
                  calcMode="spline"
                  keyTimes="0;1"
                  keySplines="0.32 0 0.2 1"
                  path="M 960 152 C 940 70, 760 36, 560 44 S 110 75, 92 225 S 220 432, 540 428 S 995 390, 1065 245 S 1095 100, 1165 52"
                />
                {/* Upper crisp white wing */}
                <polygon
                  points="-18,-13 24,0 -11,-1"
                  fill="#FFFFFF"
                  stroke="#C7C7D2"
                  strokeWidth="0.9"
                  strokeLinejoin="round"
                />
                {/* Inner folded valley */}
                <polygon
                  points="-11,-1 24,0 -13,4"
                  fill="#E4E4F4"
                  stroke="#C7C7D2"
                  strokeWidth="0.6"
                  strokeLinejoin="round"
                />
                {/* Subtle indigo fuselage keel */}
                <polygon
                  points="-13,4 24,0 -9,8"
                  fill="#5856D6"
                  strokeLinejoin="round"
                />
                {/* Lower silver-white wing */}
                <polygon
                  points="-18,13 24,0 -9,8"
                  fill="#F2F2F7"
                  stroke="#C7C7D2"
                  strokeWidth="0.9"
                  strokeLinejoin="round"
                />
              </g>
            </svg>
          )}

          {/* Inbound Reply Envelope gliding along the closed-loop arc into Reconciliation Engine */}
          {liveInboundReply.active && (
            <svg
              key={`reply-${liveInboundReply.key}`}
              viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
              preserveAspectRatio="none"
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-30 h-full w-full overflow-hidden"
            >
              <defs>
                <filter id="replyShadow" x="-50%" y="-50%" width="200%" height="200%">
                  <feDropShadow dx="0" dy="4" stdDeviation="4" floodColor="#34C759" floodOpacity="0.35" />
                </filter>
              </defs>
              <g filter="url(#replyShadow)" className="agent-reply-fade">
                <animateMotion
                  ref={replyMotionRef}
                  begin="indefinite"
                  dur="1.7s"
                  repeatCount="1"
                  fill="freeze"
                  calcMode="spline"
                  keyTimes="0;1"
                  keySplines="0.4 0 0.2 1"
                  path="M 960 94 C 960 22, 560 22, 560 94"
                />
                <rect x="-14" y="-9" width="28" height="18" rx="4" fill="#FFFFFF" stroke="#34C759" strokeWidth="1.4" />
                <polyline
                  points="-13,-7 0,2 13,-7"
                  fill="none"
                  stroke="#34C759"
                  strokeWidth="1.4"
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              </g>
            </svg>
          )}

          {/* Transient inbound reply pill, top-left empty corner */}
          {liveInboundReply.active && (
            <div
              key={`reply-toast-${liveInboundReply.key}`}
              style={{ left: "16px", top: "14px" }}
              className="agent-reply-toast-in pointer-events-none absolute z-30 inline-flex items-center gap-1.5 rounded-full border border-[#34C759]/30 bg-white/95 px-3 py-1 font-sans text-[11px] font-medium text-[#1D1D1F] shadow-[0_6px_18px_rgba(52,199,89,0.2)] backdrop-blur-sm"
            >
              <Mail className="h-3 w-3 text-[#34C759]" />
              <span>
                {liveInboundReply.sender
                  ? `Reply from ${liveInboundReply.sender.split("@")[0]}`
                  : "Reply received"}
              </span>
            </div>
          )}

          {/* Post-Exit "Sent to ..." Popup in Empty Top-Right Corner */}
          {liveEmailDispatch.active && (
            <div
              key={`sent-${liveEmailDispatch.key}`}
              style={{ right: "16px", top: "14px" }}
              className="agent-sent-toast-in pointer-events-none absolute z-30 inline-flex items-center gap-1.5 rounded-full border border-[#5856D6]/25 bg-white/95 px-3 py-1 font-sans text-[11px] font-medium text-[#1D1D1F] shadow-[0_6px_18px_rgba(88,86,214,0.18)] backdrop-blur-sm"
            >
              <Send className="h-3 w-3 text-[#5856D6]" />
              <span>
                {liveEmailDispatch.recipient
                  ? `Sent to ${liveEmailDispatch.recipient.split("@")[0]}`
                  : "Sent"}
              </span>
            </div>
          )}

          {/* Interactive Agent Nodes */}
          {nodes.map((node) => {
            const Icon = node.icon;
            const selected = node.id === selectedId;
            const isWorking = node.status === "working";
            const isHero = node.id === "reconcile";

            return (
              <button
                key={node.id}
                type="button"
                aria-pressed={selected}
                onClick={() => setSelectedId(node.id)}
                style={{
                  left: `${(node.cx / VIEW_W) * 100}%`,
                  top: `${(node.cy / VIEW_H) * 100}%`,
                  width: `${(NODE_W / VIEW_W) * 100}%`,
                }}
                className={`group absolute flex h-[116px] -translate-x-1/2 -translate-y-1/2 flex-col justify-between rounded-lg border bg-white p-3.5 text-left transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/45 ${
                  selected
                    ? "border-[#5856D6] shadow-[0_0_0_3px_rgba(88,86,214,0.14),0_8px_20px_rgba(88,86,214,0.1)]"
                    : "border-black/[0.08] shadow-[0_2px_8px_rgba(0,0,0,0.04)] hover:border-[#5856D6]/50 hover:shadow-[0_6px_18px_rgba(0,0,0,0.07)]"
                }`}
              >
                {/* Hero Radar Ring when Central Engine is Active/Working */}
                {isHero && node.status !== "standby" && (
                  <span
                    aria-hidden="true"
                    className="agent-radar-pulse pointer-events-none absolute -inset-1 rounded-lg border border-[#5856D6]/40"
                  />
                )}

                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <div
                      className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md transition-colors ${
                        selected || isWorking
                          ? "bg-[#5856D6] text-white"
                          : "bg-[#5856D6]/10 text-[#5856D6]"
                      }`}
                    >
                      <Icon className="h-3.5 w-3.5" />
                    </div>
                    <div className="min-w-0">
                      <div className="truncate font-display text-[13px] font-semibold leading-tight text-[#1D1D1F]">
                        {node.name}
                      </div>
                      <div className="mt-1 text-[10px] font-medium text-[#6E6E73]">
                        {node.stage}
                      </div>
                    </div>
                  </div>

                  <span
                    className={`inline-flex shrink-0 items-center gap-1 rounded px-2 py-0.5 text-[10px] font-medium ${
                      isWorking
                        ? "bg-[#5856D6]/12 text-[#5856D6]"
                        : node.status === "active"
                        ? "bg-[#34C759]/12 text-[#1D8348]"
                        : "bg-black/[0.05] text-[#6E6E73]"
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        isWorking
                          ? "animate-pulse bg-[#5856D6]"
                          : node.status === "active"
                          ? "bg-[#34C759]"
                          : "bg-[#AEAEB2]"
                      }`}
                    />
                    {node.statusLabel}
                  </span>
                </div>

                {/* 2 Crisp Mono Metrics */}
                <div className="mt-3 grid grid-cols-2 gap-2 border-t border-black/[0.06] pt-3">
                  <div>
                    <div className="text-[10px] font-medium text-[#6E6E73]">
                      {node.primaryMetricLabel}
                    </div>
                    <div className="mt-1 truncate font-mono text-[13px] font-semibold tabular-nums text-[#1D1D1F]">
                      {node.primaryMetricValue}
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="text-[10px] font-medium text-[#6E6E73]">
                      {node.secondaryMetricLabel}
                    </div>
                    <div className="mt-1 truncate font-mono text-[13px] font-semibold tabular-nums text-[#5856D6]">
                      {node.secondaryMetricValue}
                    </div>
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* Bottom 2-Column Live Telemetry: Inspector + Execution Feed */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Selected Agent Inspector */}
        <section className="apple-card flex flex-col justify-between p-6">
          <div className="space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-8 w-8 items-center justify-center rounded-md bg-[#5856D6]/10 text-[#5856D6]">
                  <selectedNode.icon className="h-4 w-4" />
                </div>
                <div>
                  <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
                    {selectedNode.name}
                  </h2>
                  <p className="text-xs text-[#6E6E73]">{selectedNode.stage}</p>
                </div>
              </div>
              <span className="rounded bg-[#5856D6]/10 px-2 py-0.5 text-[11px] font-medium text-[#5856D6]">
                {selectedNode.statusLabel}
              </span>
            </div>

            <p className="text-[13px] leading-relaxed text-[#6E6E73]">
              {selectedNode.role}
            </p>

            {/* Live Contextual Breakdown for Selected Agent */}
            {selectedNode.id === "reconcile" && (
              <div className="space-y-3 border-t border-black/[0.06] pt-4">
                <div className="font-display text-[12px] font-semibold text-[#1D1D1F]">
                  Active Case Breakdown
                </div>
                <div className="grid grid-cols-2 divide-x divide-black/[0.06] rounded-lg bg-[#F5F5F7] sm:grid-cols-4">
                  {[
                    { key: "line_stop_risk", label: "Line-Stop" },
                    { key: "erp_governance", label: "ERP Gov" },
                    { key: "execution_gap", label: "Exec Gap" },
                    { key: "commercial_leakage", label: "Leakage" },
                  ].map((cat) => (
                    <div key={cat.key} className="px-3 py-2">
                      <div className="text-[11px] text-[#6E6E73]">
                        {cat.label}
                      </div>
                      <div className="mt-1 font-mono text-[15px] font-semibold tabular-nums text-[#1D1D1F]">
                        {dashboard?.by_type?.[cat.key] ?? 0}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {selectedNode.id === "sync" && (
              <div className="space-y-3 border-t border-black/[0.06] pt-4">
                <div className="flex items-center justify-between">
                  <span className="font-display text-[12px] font-semibold text-[#1D1D1F]">
                    Ingested ERP Tables
                  </span>
                  {stats.lastSyncAt && (
                    <span className="font-mono text-[11px] text-[#6E6E73]">
                      {formatTimeAgo(stats.lastSyncAt)}
                    </span>
                  )}
                </div>
                {Object.keys(stats.tables).length === 0 ? (
                  <p className="text-xs text-[#6E6E73]">
                    No portal sync recorded yet.
                  </p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(stats.tables).map(([tbl, count]) => (
                      <span
                        key={tbl}
                        className="rounded bg-[#F5F5F7] px-2 py-1 text-[11px] text-[#1D1D1F]"
                      >
                        <span className="font-medium">
                          {humanizeTableName(tbl)}:
                        </span>{" "}
                        <strong className="font-mono text-[#5856D6]">
                          {count}
                        </strong>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}

            {selectedNode.id === "extractor" && (
              <div className="space-y-2 border-t border-black/[0.06] pt-4">
                <div className="font-display text-[12px] font-semibold text-[#1D1D1F]">
                  Top Cited Cases
                </div>
                <div className="divide-y divide-black/[0.06]">
                  {cases.slice(0, 3).map((c) => (
                    <button
                      key={c.case_id}
                      type="button"
                      onClick={() => onJumpToCase(c.case_id)}
                      className="flex w-full items-center justify-between py-2 text-left text-xs transition-colors hover:text-[#5856D6]"
                    >
                      <span className="truncate font-medium text-[#1D1D1F]">
                        {c.title}
                      </span>
                      <span className="ml-2 shrink-0 font-mono text-[11px] text-[#5856D6]">
                        {c.evidence?.length ?? 0} proof
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {selectedNode.id === "guardrail" && (
              <div className="space-y-2 border-t border-black/[0.06] pt-4">
                <div className="font-display text-[12px] font-semibold text-[#1D1D1F]">
                  Active Policy Split
                </div>
                <div className="divide-y divide-black/[0.06]">
                  {policies.slice(0, 4).map((p) => (
                    <div
                      key={p.policy_key}
                      className="flex items-center justify-between py-2 text-xs"
                    >
                      <span className="truncate text-[#1D1D1F]">{p.label}</span>
                      <span
                        className={`shrink-0 rounded px-2 py-0.5 text-[10px] font-medium ${
                          p.autonomy_mode === "auto_act"
                            ? "bg-[#5856D6]/10 text-[#5856D6]"
                            : "bg-black/[0.05] text-[#6E6E73]"
                        }`}
                      >
                        {p.autonomy_mode === "auto_act"
                          ? "Auto-Act"
                          : "Approval"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {selectedNode.id === "autopilot" && (
              <div className="space-y-2 border-t border-black/[0.06] pt-4">
                <div className="font-display text-[12px] font-semibold text-[#1D1D1F]">
                  Auto-Act Eligible Queue ({stats.eligibleAutoCases.length})
                </div>
                {simulationEnd && (
                  <p className="text-xs text-[#5856D6]">
                    Checks within 10 minutes · Simulation cutoff: {berlinTime(simulationEnd)}
                  </p>
                )}
                {stats.eligibleAutoCases.length === 0 ? (
                  <p className="text-xs text-[#6E6E73]">
                    No automatic emails are due right now.
                  </p>
                ) : (
                  <div className="max-h-40 divide-y divide-black/[0.06] overflow-y-auto">
                    {stats.eligibleAutoCases.map((c) => (
                      <button
                        key={c.case_id}
                        type="button"
                        onClick={() => onJumpToCase(c.case_id)}
                        className="flex w-full items-center justify-between py-2 text-left text-xs transition-colors hover:text-[#5856D6]"
                      >
                        <span className="truncate font-medium text-[#1D1D1F]">
                          {c.agent_reason || c.title}
                        </span>
                        <span className="ml-2 shrink-0 text-[11px] font-medium text-[#5856D6]">
                          Inspect →
                        </span>
                      </button>
                    ))}
                  </div>
                )}
                {stats.heldAutoCases.length > 0 && (
                  <div>
                    <div className="text-xs font-semibold text-[#1D1D1F]">
                      Waiting or on hold ({stats.heldAutoCases.length})
                    </div>
                    <div className="max-h-40 divide-y divide-black/[0.06] overflow-y-auto">
                      {stats.heldAutoCases.map((c) => (
                        <button
                          key={c.case_id}
                          type="button"
                          onClick={() => onJumpToCase(c.case_id)}
                          className="block w-full py-2 text-left text-xs hover:text-[#5856D6]"
                        >
                          <span className="block truncate font-medium">{c.title}</span>
                          <span className="text-[11px] text-[#6E6E73]">{holdLabel(c)}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {selectedNode.id === "brief" && (
              <div className="grid grid-cols-2 divide-x divide-black/[0.06] border-t border-black/[0.06] pt-4">
                <div className="pr-4">
                  <div className="text-[11px] text-[#6E6E73]">
                    Line-Stop Exposure
                  </div>
                  <div className="mt-1 font-mono text-[15px] font-semibold tabular-nums text-[#1D1D1F]">
                    {formatEur(stats.exposureEur)}
                  </div>
                </div>
                <div className="pl-4">
                  <div className="text-[11px] text-[#6E6E73]">Estimated claims</div>
                  <div className="mt-1 font-mono text-[15px] font-semibold tabular-nums text-[#1D8348]">
                    {formatEur(stats.recoverableEur)}
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="mt-6 flex items-center justify-between border-t border-black/[0.06] pt-4">
            <span className="font-mono text-[11px] text-[#6E6E73]">
              {selectedNode.primaryMetricLabel}:{" "}
              {selectedNode.primaryMetricValue}
            </span>
            <button
              type="button"
              onClick={() => {
                if (selectedNode.id === "guardrail") onOpenTab("policies");
                else if (selectedNode.id === "brief") onOpenTab("brief");
                else onOpenTab("inbox");
              }}
              className="inline-flex items-center gap-1 text-xs font-medium text-[#5856D6] hover:underline"
            >
              <span>
                {selectedNode.id === "guardrail"
                  ? "Configure Policies"
                  : selectedNode.id === "brief"
                  ? "Open Brief"
                  : "Open Inbox"}
              </span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </section>

        {/* Live Execution Feed */}
        <section className="apple-card flex flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-black/[0.06] px-6 py-4">
            <div className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-[#5856D6]" />
              <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
                Live Execution Feed
              </h2>
            </div>
            <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
              {feedItems.length} events
            </span>
          </div>

          {feedItems.length === 0 ? (
            <div className="flex flex-1 items-center justify-center px-6 py-12 text-center text-xs text-[#6E6E73]">
              Use the top workspace menu to sync the portal, check inbox, or run
              Autopilot.
            </div>
          ) : (
            <div className="max-h-[300px] divide-y divide-black/[0.05] overflow-y-auto">
              {feedItems.map((item) => (
                <div
                  key={item.id}
                  className="flex items-start justify-between gap-3 px-6 py-3 text-xs transition-colors hover:bg-[#F5F5F7]/70"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded px-2 py-0.5 text-[10px] font-medium ${
                          item.isLive
                            ? "bg-[#5856D6]/10 text-[#5856D6]"
                            : "bg-[#F5F5F7] text-[#1D1D1F]"
                        }`}
                      >
                        {item.action}
                      </span>
                      <span className="font-medium text-[#6E6E73]">
                        {item.actor}
                      </span>
                      {item.count > 1 && (
                        <span className="rounded bg-[#F5F5F7] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#5856D6]">
                          ×{item.count}
                        </span>
                      )}
                    </div>
                    {item.summary && (
                      <div className="truncate text-[12px] text-[#1D1D1F]">
                        {item.caseId ? (
                          <button
                            type="button"
                            onClick={() => onJumpToCase(item.caseId!)}
                            className="text-left text-[#5856D6] hover:underline"
                          >
                            {item.summary}
                            {item.count > 1 ? ` (×${item.count})` : ""}
                          </button>
                        ) : (
                          <span>
                            {item.summary}
                            {item.count > 1 ? ` (×${item.count})` : ""}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                  <span className="shrink-0 font-mono text-[11px] tabular-nums text-[#6E6E73]">
                    {formatTimeAgo(item.timestamp)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

export default AgentTopologyView;
