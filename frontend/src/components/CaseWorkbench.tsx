"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  FileText,
  Inbox,
  Loader2,
  MailCheck,
  PlugZap,
  RefreshCw,
  Reply,
  Scale,
  Send,
} from "lucide-react";
import {
  approveCase,
  formatEur,
  formatNumber,
  formatTimeAgo,
  generateDraft,
  updateCaseStatus,
} from "@/lib/api";
import type {
  CaseDetail,
  CaseOption,
  EmailThreadItem,
  ParsedReplyUpdate,
} from "@/lib/types";

export interface CaseWorkbenchProps {
  caseDetail: CaseDetail | null;
  loading: boolean;
  evidenceOpen: boolean;
  onToggleEvidence: () => void;
  onRefreshCase: (caseId: string) => Promise<void>;
  onNotify: (kind: "success" | "error" | "info", message: string) => void;
  totalCases?: number;
  busyAction?: string | null;
  onOpenOnboard?: () => void;
  onSync?: () => void;
  onOpenBrief?: () => void;
  onOpenSearch?: () => void;
  onOpenPolicies?: () => void;
}

function severityDotClass(severity: string): string {
  switch ((severity || "").toLowerCase()) {
    case "critical":
      return "bg-[#FF3B30]";
    case "high":
      return "bg-[#FF9500]";
    case "medium":
      return "bg-[#0071E3]";
    default:
      return "bg-[#AEAEB2]";
  }
}

function statusPillInfo(status: string): { label: string; pillClass: string } {
  switch ((status || "").toLowerCase()) {
    case "reply_received":
      return {
        label: "Reply received",
        pillClass: "bg-[#0071E3]/10 text-[#0071E3]",
      };
    case "agent_sent":
      return {
        label: "Agent sent",
        pillClass: "bg-black/[0.05] text-[#6E6E73]",
      };
    case "resolved":
      return {
        label: "Resolved",
        pillClass: "bg-[#34C759]/12 text-[#1D8348]",
      };
    case "approved":
      return {
        label: "Approved",
        pillClass: "bg-[#34C759]/12 text-[#1D8348]",
      };
    case "dismissed":
      return {
        label: "Dismissed",
        pillClass: "bg-black/[0.05] text-[#86868B]",
      };
    case "awaiting_approval":
      return {
        label: "Awaiting approval",
        pillClass: "bg-[#FF9500]/12 text-[#B25000]",
      };
    default:
      return {
        label: "Open",
        pillClass: "bg-black/[0.05] text-[#6E6E73]",
      };
  }
}

function ExtractedCommitmentStrip({ update }: { update: ParsedReplyUpdate }) {
  const hasDetails =
    update.summary_en ||
    update.sentiment ||
    update.new_promised_date ||
    update.confirmed_qty != null ||
    update.shutdown_dates ||
    update.dispute_response ||
    update.resolves_case != null;

  if (!hasDetails) return null;

  return (
    <div className="mt-3.5 space-y-2.5 rounded-2xl border border-black/[0.05] bg-[#F5F5F7] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-[0.04em] text-[#6E6E73]">
          Extracted Commitment
        </span>
        <div className="flex flex-wrap items-center gap-3 text-[11px] font-medium">
          {update.sentiment && (
            <span className="capitalize text-[#6E6E73]">
              Sentiment:{" "}
              <span className="text-[#1D1D1F]">{update.sentiment}</span>
            </span>
          )}
          {update.resolves_case != null && (
            <span className="inline-flex items-center gap-1.5 text-[#1D1D1F]">
              <span
                className={`h-2 w-2 rounded-full ${
                  update.resolves_case ? "bg-[#34C759]" : "bg-[#FF9500]"
                }`}
              />
              {update.resolves_case ? "Resolves Case" : "Follow-up Needed"}
            </span>
          )}
        </div>
      </div>

      {update.summary_en && (
        <p className="text-[13px] leading-relaxed text-[#6E6E73]">
          {update.summary_en}
        </p>
      )}

      <dl className="grid grid-cols-1 gap-x-4 gap-y-2 border-t border-black/[0.06] pt-2.5 text-xs sm:grid-cols-3">
        {update.new_promised_date && (
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
              Promised Date
            </dt>
            <dd className="mt-0.5 font-mono font-semibold tabular-nums text-[#1D1D1F]">
              {update.new_promised_date}
            </dd>
          </div>
        )}
        {update.confirmed_qty != null && (
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
              Confirmed Qty
            </dt>
            <dd className="mt-0.5 font-mono font-semibold tabular-nums text-[#1D1D1F]">
              {formatNumber(update.confirmed_qty)}
            </dd>
          </div>
        )}
        {update.shutdown_dates && (
          <div>
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
              Constraint Dates
            </dt>
            <dd className="mt-0.5 font-mono font-semibold text-[#B25000]">
              {update.shutdown_dates}
            </dd>
          </div>
        )}
        {update.dispute_response && (
          <div className="sm:col-span-3">
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
              Dispute Response
            </dt>
            <dd className="mt-0.5 text-xs text-[#1D1D1F]">
              {update.dispute_response}
            </dd>
          </div>
        )}
        {update.next_recommended_action && (
          <div className="sm:col-span-3">
            <dt className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
              Resolution / Next Action
            </dt>
            <dd className="mt-0.5 text-xs text-[#6E6E73]">
              {update.next_recommended_action}
            </dd>
          </div>
        )}
      </dl>

      {update.po_updates && update.po_updates.length > 0 && (
        <div className="border-t border-black/[0.06] pt-2.5">
          <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
            Projected PO Schedule Updates ({update.po_updates.length})
          </div>
          <div className="overflow-x-auto rounded-xl border border-black/[0.06] bg-white">
            <table className="w-full text-left text-[11px]">
              <thead className="border-b border-black/[0.06] bg-[#F5F5F7]/70 text-[10px] uppercase tracking-wider text-[#86868B]">
                <tr>
                  <th className="px-3 py-1.5">PO</th>
                  <th className="px-3 py-1.5">Material</th>
                  <th className="px-3 py-1.5">Date</th>
                  <th className="px-3 py-1.5 text-right">Qty</th>
                  <th className="px-3 py-1.5">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-black/[0.05]">
                {update.po_updates.map((po, idx) => (
                  <tr key={`${po.po_number}-${po.material_id || idx}`}>
                    <td className="px-3 py-1.5 font-mono font-medium text-[#1D1D1F]">
                      {po.po_number}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[#6E6E73]">
                      {po.material_id || "—"}
                    </td>
                    <td className="px-3 py-1.5 font-mono tabular-nums text-[#1D1D1F]">
                      {po.confirmed_date || "—"}
                    </td>
                    <td className="px-3 py-1.5 text-right font-mono tabular-nums text-[#6E6E73]">
                      {po.qty != null ? formatNumber(po.qty) : "—"}
                    </td>
                    <td className="px-3 py-1.5 capitalize text-[#6E6E73]">
                      {po.delivery_status || "confirmed"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

export function CaseWorkbench({
  caseDetail,
  loading,
  evidenceOpen,
  onToggleEvidence,
  onRefreshCase,
  onNotify,
  totalCases = 0,
  busyAction = null,
  onOpenOnboard,
  onSync,
  onOpenBrief,
  onOpenSearch,
  onOpenPolicies,
}: CaseWorkbenchProps) {
  const [selectedOptionId, setSelectedOptionId] = useState<string | null>(null);
  const [draftTo, setDraftTo] = useState("");
  const [draftSubject, setDraftSubject] = useState("");
  const [draftBody, setDraftBody] = useState("");
  const [actor, setActor] = useState("");
  const [customInstruction, setCustomInstruction] = useState("");

  const [regenerating, setRegenerating] = useState(false);
  const [submittingMode, setSubmittingMode] = useState<"send" | "log" | null>(
    null
  );
  const [statusUpdating, setStatusUpdating] = useState<string | null>(null);
  const [auditOpen, setAuditOpen] = useState(false);

  const composerRef = useRef<HTMLElement | null>(null);
  const bodyTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (!caseDetail) {
      setDraftTo("");
      setDraftSubject("");
      setDraftBody("");
      setActor("");
      setSelectedOptionId(null);
      setCustomInstruction("");
      return;
    }
    setDraftTo(
      caseDetail.draft_to ?? caseDetail.supplier?.contact_email ?? ""
    );
    setDraftSubject(caseDetail.draft_subject ?? "");
    setDraftBody(caseDetail.draft_body ?? "");
    setActor(caseDetail.owner_name || "");
    const rec = caseDetail.options?.find((o) => o.recommended);
    setSelectedOptionId(rec?.id ?? null);
    setAuditOpen(false);
  }, [
    caseDetail?.case_id,
    caseDetail?.updated_at,
    caseDetail?.draft_to,
    caseDetail?.draft_subject,
    caseDetail?.draft_body,
    caseDetail?.owner_name,
    caseDetail?.supplier?.contact_email,
    caseDetail,
  ]);

  const orderedOptions = useMemo(() => {
    if (!caseDetail?.options) return [];
    const rec = caseDetail.options.filter((o) => o.recommended);
    const rest = caseDetail.options.filter((o) => !o.recommended);
    return [...rec, ...rest];
  }, [caseDetail?.options]);

  const sortedThreads = useMemo<EmailThreadItem[]>(() => {
    if (!caseDetail?.threads) return [];
    return [...caseDetail.threads].sort(
      (a, b) =>
        new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
    );
  }, [caseDetail?.threads]);

  const sortedAudit = useMemo(() => {
    if (!caseDetail?.audit_log) return [];
    return [...caseDetail.audit_log].sort(
      (a, b) =>
        new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime()
    );
  }, [caseDetail?.audit_log]);

  if (loading && !caseDetail) {
    return (
      <main className="apple-card flex-1 min-w-0 overflow-y-auto p-6">
        <div className="flex h-full min-h-[340px] flex-col items-center justify-center gap-3 text-[#6E6E73]">
          <Loader2 className="h-5 w-5 animate-spin text-[#0071E3]" />
          <p className="text-[13px] font-medium">Loading case workbench...</p>
        </div>
      </main>
    );
  }

  if (!caseDetail && totalCases === 0) {
    return (
      <main className="apple-card relative flex-1 min-w-0 overflow-y-auto">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 h-72 bg-[radial-gradient(ellipse_at_top,rgba(0,113,227,0.065),transparent_70%)]"
        />
        <div className="relative mx-auto flex min-h-full max-w-3xl flex-col items-center justify-center px-8 py-12 text-center">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-[#0071E3]/[0.08] px-3 py-1 text-[11px] font-semibold tracking-[0.06em] uppercase text-[#0071E3]">
            Takt Ground-Truth Engine
          </span>

          <h1 className="mt-4 text-[32px] font-semibold leading-[1.12] tracking-[-0.03em] text-[#1D1D1F] sm:text-[38px]">
            Supply ground truth, reconciled.
          </h1>

          <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-[#6E6E73]">
            Connect your supplier portal and nightly ERP exports to detect
            line-stop risks, audit commercial contract terms, and execute
            policy-governed supplier outreach automatically.
          </p>

          <div className="mt-7 flex flex-wrap items-center justify-center gap-3">
            {onOpenOnboard && (
              <button
                type="button"
                onClick={onOpenOnboard}
                className="apple-pill-primary inline-flex items-center gap-2 px-5 py-2.5 text-[14px] font-medium"
              >
                <PlugZap className="h-4 w-4" />
                <span>Connect Plant</span>
              </button>
            )}
            {onSync && (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={onSync}
                className="inline-flex items-center gap-2 rounded-full bg-[#F5F5F7] px-5 py-2.5 text-[14px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-4 w-4 text-[#6E6E73] ${
                    busyAction === "sync" ? "animate-spin" : ""
                  }`}
                />
                <span>Sync Portal</span>
              </button>
            )}
          </div>

          {/* Generic 3-Column Interactive Bento Capability Strip */}
          <div className="mt-10 grid w-full grid-cols-1 gap-3.5 text-left md:grid-cols-3">
            <button
              type="button"
              onClick={onOpenBrief}
              className="group flex flex-col justify-between rounded-2xl border border-black/[0.05] bg-[#F5F5F7]/80 p-5 text-left transition-all hover:bg-[#F5F5F7] hover:shadow-[0_4px_14px_rgba(0,0,0,0.04)]"
            >
              <div>
                <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-white text-[#FF3B30] shadow-sm">
                  <Activity className="h-4 w-4" />
                </div>
                <h2 className="mt-3.5 text-[14px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
                  Line-Stop Protection
                </h2>
                <p className="mt-1 text-[12px] leading-relaxed text-[#6E6E73]">
                  Recompute true days of stock cover from physical receiving
                  scans, inspection holds, and carrier status.
                </p>
              </div>
              <span className="mt-3.5 inline-flex items-center gap-1 text-[12px] font-medium text-[#0071E3]">
                <span>View 1-page brief</span>
                <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-0.5" />
              </span>
            </button>

            <button
              type="button"
              onClick={onOpenSearch}
              className="group flex flex-col justify-between rounded-2xl border border-black/[0.05] bg-[#F5F5F7]/80 p-5 text-left transition-all hover:bg-[#F5F5F7] hover:shadow-[0_4px_14px_rgba(0,0,0,0.04)]"
            >
              <div>
                <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-white text-[#0071E3] shadow-sm">
                  <Scale className="h-4 w-4" />
                </div>
                <h2 className="mt-3.5 text-[14px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
                  Contract &amp; Price Audits
                </h2>
                <p className="mt-1 text-[12px] leading-relaxed text-[#6E6E73]">
                  Cross-check PO lines against signed contracts and annexes with
                  verbatim clause citations.
                </p>
              </div>
              <span className="mt-3.5 inline-flex items-center gap-1 text-[12px] font-medium text-[#0071E3]">
                <span>Search clauses (⌘K)</span>
                <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-0.5" />
              </span>
            </button>

            <button
              type="button"
              onClick={onOpenPolicies}
              className="group flex flex-col justify-between rounded-2xl border border-black/[0.05] bg-[#F5F5F7]/80 p-5 text-left transition-all hover:bg-[#F5F5F7] hover:shadow-[0_4px_14px_rgba(0,0,0,0.04)]"
            >
              <div>
                <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-white text-[#34C759] shadow-sm">
                  <MailCheck className="h-4 w-4" />
                </div>
                <h2 className="mt-3.5 text-[14px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
                  Policy-Governed Loop
                </h2>
                <p className="mt-1 text-[12px] leading-relaxed text-[#6E6E73]">
                  Automate routine order chases while routing commercial disputes
                  through 1-click human sign-off.
                </p>
              </div>
              <span className="mt-3.5 inline-flex items-center gap-1 text-[12px] font-medium text-[#0071E3]">
                <span>Manage guardrails</span>
                <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-0.5" />
              </span>
            </button>
          </div>
        </div>
      </main>
    );
  }

  if (!caseDetail) {
    return (
      <main className="apple-card flex-1 min-w-0 overflow-y-auto p-6">
        <div className="mx-auto flex h-full min-h-[360px] max-w-md flex-col items-center justify-center px-6 py-12 text-center">
          <div className="mb-3.5 flex h-11 w-11 items-center justify-center rounded-2xl bg-[#F5F5F7] text-[#86868B]">
            <Inbox className="h-5 w-5" />
          </div>
          <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
            Select a case from the Queue
          </h2>
          <p className="mt-1.5 text-[13px] leading-relaxed text-[#6E6E73]">
            Inspect inventory cover gaps, review supplier correspondence, and
            approve outbound actions.
          </p>
        </div>
      </main>
    );
  }

  const autonomyMode =
    caseDetail.policy?.autonomy_mode ??
    caseDetail.autonomy_mode ??
    "human_approve";
  const isAutopilot = autonomyMode === "auto_act";
  const statusInfo = statusPillInfo(caseDetail.status);

  const showCoverAlert =
    caseDetail.days_of_cover_erp != null &&
    caseDetail.days_of_cover_true != null &&
    Math.abs(caseDetail.days_of_cover_erp - caseDetail.days_of_cover_true) >
      0.05;

  const coverDelta =
    caseDetail.days_of_cover_erp != null &&
    caseDetail.days_of_cover_true != null
      ? caseDetail.days_of_cover_true - caseDetail.days_of_cover_erp
      : null;

  const isNegativeDelta = coverDelta != null && coverDelta < 0;

  const handleSelectOption = (opt: CaseOption) => {
    setSelectedOptionId(opt.id);
    setCustomInstruction(
      `Execute option "${opt.label}" (${opt.cost_or_impact}). Address trade-off: ${opt.trade_off}`
    );
  };

  const handleDraftFollowUp = (msg: EmailThreadItem) => {
    if (msg.from_email) setDraftTo(msg.from_email);
    if (msg.subject) {
      setDraftSubject(
        msg.subject.toLowerCase().startsWith("re:")
          ? msg.subject
          : `Re: ${msg.subject}`
      );
    }
    const nextHint = msg.parsed_update?.next_recommended_action;
    setCustomInstruction(
      nextHint
        ? `Follow up on reply from ${msg.from_email}: ${nextHint}`
        : `Follow up on supplier reply from ${msg.from_email}`
    );
    composerRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    setTimeout(() => {
      bodyTextareaRef.current?.focus();
    }, 250);
  };

  const handleStatusUpdate = async (nextStatus: "resolved" | "dismissed") => {
    setStatusUpdating(nextStatus);
    try {
      await updateCaseStatus(caseDetail.case_id, {
        status: nextStatus,
        actor: actor.trim() || caseDetail.owner_name || undefined,
      });
      await onRefreshCase(caseDetail.case_id);
      onNotify(
        "success",
        `Case ${caseDetail.case_id} marked as ${nextStatus}.`
      );
    } catch (err) {
      onNotify(
        "error",
        err instanceof Error ? err.message : "Failed to update case status"
      );
    } finally {
      setStatusUpdating(null);
    }
  };

  const handleRegenerateDraft = async () => {
    setRegenerating(true);
    try {
      const updated = await generateDraft(
        caseDetail.case_id,
        customInstruction.trim() || undefined,
        draftTo.trim() || undefined
      );
      setDraftTo(
        updated.draft_to ?? updated.supplier?.contact_email ?? draftTo
      );
      setDraftSubject(updated.draft_subject ?? "");
      setDraftBody(updated.draft_body ?? "");
      await onRefreshCase(caseDetail.case_id);
      onNotify("success", `Draft regenerated for ${caseDetail.case_id}.`);
    } catch (err) {
      onNotify(
        "error",
        err instanceof Error ? err.message : "Failed to regenerate draft"
      );
    } finally {
      setRegenerating(false);
    }
  };

  const handleApprove = async (sendEmail: boolean) => {
    setSubmittingMode(sendEmail ? "send" : "log");
    try {
      await approveCase(caseDetail.case_id, {
        actor: actor.trim() || undefined,
        draft_to: draftTo.trim() || undefined,
        draft_subject: draftSubject.trim() || undefined,
        draft_body: draftBody,
        send_email: sendEmail,
      });
      await onRefreshCase(caseDetail.case_id);
      onNotify(
        "success",
        sendEmail
          ? `Approved and sent email for ${caseDetail.case_id}.`
          : `Approved and logged decision for ${caseDetail.case_id}.`
      );
    } catch (err) {
      onNotify(
        "error",
        err instanceof Error ? err.message : "Failed to approve case"
      );
    } finally {
      setSubmittingMode(null);
    }
  };

  const isBusy =
    regenerating || submittingMode !== null || statusUpdating !== null;

  const evidenceCount = caseDetail.evidence?.length ?? 0;

  return (
    <main className="apple-card flex-1 min-w-0 overflow-y-auto">
      <div className="mx-auto max-w-4xl space-y-6 p-6 sm:p-7">
        {/* Header */}
        <header className="space-y-3.5 border-b border-black/[0.06] pb-6">
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[#6E6E73]">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-[#F5F5F7] px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-[#1D1D1F]">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${severityDotClass(
                    caseDetail.severity
                  )}`}
                />
                {caseDetail.severity}
              </span>
              <span className="font-mono text-[11px] text-[#86868B]">
                {caseDetail.case_id}
              </span>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${statusInfo.pillClass}`}
              >
                {statusInfo.label}
              </span>
              <span className="truncate text-[12px] text-[#6E6E73]">
                {caseDetail.owner_name || "Unassigned"}
              </span>
              {loading && (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#0071E3]" />
              )}
            </div>

            <div className="flex shrink-0 items-center gap-2">
              {caseDetail.status !== "resolved" && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => handleStatusUpdate("resolved")}
                  className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full bg-[#F5F5F7] px-3 py-1.5 text-xs font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {statusUpdating === "resolved" && (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  )}
                  Mark Resolved
                </button>
              )}

              <button
                type="button"
                onClick={onToggleEvidence}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors ${
                  evidenceOpen
                    ? "bg-[#1D1D1F] text-white"
                    : "bg-[#F5F5F7] text-[#1D1D1F] hover:bg-[#EAEAEF]"
                }`}
              >
                <FileText className="h-3.5 w-3.5" />
                <span>Source Proof ({evidenceCount})</span>
              </button>
            </div>
          </div>

          <div>
            <h1 className="text-[22px] font-semibold leading-snug tracking-[-0.02em] text-[#1D1D1F]">
              {caseDetail.title}
            </h1>
            <p className="mt-2 whitespace-pre-wrap text-[14px] leading-relaxed text-[#6E6E73]">
              {caseDetail.summary}
            </p>
          </div>

          {/* Rounded Metadata Strip */}
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-2xl bg-[#F5F5F7] px-4 py-2.5 text-xs">
            {caseDetail.material_id && (
              <div>
                <span className="text-[#86868B]">Material </span>
                <span className="font-mono font-semibold text-[#1D1D1F]">
                  {caseDetail.material_id}
                </span>
              </div>
            )}
            {(caseDetail.supplier?.name ||
              caseDetail.supplier_name ||
              caseDetail.supplier_id) && (
              <div>
                <span className="text-[#86868B]">Supplier </span>
                <span className="font-semibold text-[#1D1D1F]">
                  {caseDetail.supplier?.name ||
                    caseDetail.supplier_name ||
                    caseDetail.supplier_id}
                </span>
                {caseDetail.supplier?.preferred_language && (
                  <span className="ml-1.5 font-mono text-[10px] uppercase text-[#86868B]">
                    ({caseDetail.supplier.preferred_language})
                  </span>
                )}
              </div>
            )}
            {caseDetail.po_number && (
              <div>
                <span className="text-[#86868B]">PO </span>
                <span className="font-mono font-semibold text-[#1D1D1F]">
                  {caseDetail.po_number}
                </span>
              </div>
            )}
            <div>
              <span className="text-[#86868B]">Impact </span>
              <span className="font-mono font-semibold tabular-nums text-[#1D1D1F]">
                {caseDetail.impact_eur > 0
                  ? formatEur(caseDetail.impact_eur)
                  : caseDetail.impact_label || "—"}
              </span>
              {caseDetail.impact_eur > 0 && caseDetail.impact_label && (
                <span className="ml-1.5 text-[#86868B]">
                  ({caseDetail.impact_label})
                </span>
              )}
            </div>
          </div>
        </header>

        {/* ERP vs Ground-Truth Cover Divergence */}
        {showCoverAlert && (
          <section
            className={`rounded-2xl border px-5 py-4 ${
              isNegativeDelta
                ? "border-[#FF3B30]/20 bg-[#FF3B30]/[0.05]"
                : "border-black/[0.06] bg-[#F5F5F7]"
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <div className="flex items-center gap-2 text-[13px] font-semibold text-[#1D1D1F]">
                  <span
                    className={`h-2 w-2 rounded-full ${
                      isNegativeDelta ? "bg-[#FF3B30]" : "bg-[#34C759]"
                    }`}
                  />
                  <span>ERP vs. Ground-Truth Cover Divergence</span>
                </div>
                <p className="mt-0.5 text-xs text-[#6E6E73]">
                  Reconciled physical dock &amp; supplier receipts differ from
                  ERP book stock.
                </p>
              </div>

              <div className="flex items-center gap-4 font-mono tabular-nums">
                <div>
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
                    ERP Cover
                  </div>
                  <div className="text-[15px] font-semibold text-[#6E6E73]">
                    {formatNumber(caseDetail.days_of_cover_erp)}d
                  </div>
                </div>
                <ArrowRight className="h-3.5 w-3.5 text-[#86868B]" />
                <div>
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
                    True Cover
                  </div>
                  <div
                    className={`text-[15px] font-semibold ${
                      isNegativeDelta ? "text-[#D70015]" : "text-[#1D8348]"
                    }`}
                  >
                    {formatNumber(caseDetail.days_of_cover_true)}d
                  </div>
                </div>
                {coverDelta != null && (
                  <div className="border-l border-black/[0.08] pl-4">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
                      Delta
                    </div>
                    <div
                      className={`text-[15px] font-semibold ${
                        isNegativeDelta ? "text-[#D70015]" : "text-[#1D8348]"
                      }`}
                    >
                      {coverDelta > 0 ? "+" : ""}
                      {formatNumber(coverDelta)}d
                    </div>
                  </div>
                )}
              </div>
            </div>
          </section>
        )}

        {/* Decision & Options */}
        {(caseDetail.recommended_action || orderedOptions.length > 0) && (
          <section className="space-y-3.5 rounded-2xl border border-black/[0.06] bg-white p-5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-xs font-semibold uppercase tracking-[0.04em] text-[#86868B]">
                Decision &amp; Courses of Action
              </h2>
              <span className="text-[11px] text-[#86868B]">
                Select an option to guide the draft
              </span>
            </div>

            {caseDetail.recommended_action && (
              <div className="rounded-xl border-l-[3px] border-[#0071E3] bg-[#F5F5F7] px-4 py-3 text-[13px] text-[#1D1D1F]">
                <span className="font-semibold">Recommended: </span>
                <span className="text-[#6E6E73]">
                  {caseDetail.recommended_action}
                </span>
              </div>
            )}

            {orderedOptions.length > 0 && (
              <div className="divide-y divide-black/[0.06] overflow-hidden rounded-2xl border border-black/[0.06]">
                {orderedOptions.map((opt, idx) => {
                  const chosen = selectedOptionId === opt.id;
                  return (
                    <button
                      key={opt.id || idx}
                      type="button"
                      onClick={() => handleSelectOption(opt)}
                      className={`w-full px-4 py-3.5 text-left transition-colors ${
                        chosen
                          ? "bg-[#0071E3]/[0.06]"
                          : "bg-white hover:bg-[#F5F5F7]"
                      }`}
                    >
                      <div className="flex items-start gap-3">
                        <span
                          className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border transition-colors ${
                            chosen
                              ? "border-[#0071E3] bg-[#0071E3] text-white"
                              : "border-[#D2D2D7] bg-white"
                          }`}
                        >
                          {chosen && <Check className="h-2.5 w-2.5" />}
                        </span>
                        <div className="min-w-0 flex-1 space-y-1.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-[13px] font-semibold text-[#1D1D1F]">
                              {opt.label}
                            </span>
                            {opt.recommended && (
                              <span className="inline-flex items-center rounded-full bg-[#34C759]/12 px-2 py-0.5 text-[10px] font-medium text-[#1D8348]">
                                Recommended
                              </span>
                            )}
                          </div>
                          {opt.trade_off && (
                            <p className="text-xs leading-relaxed text-[#6E6E73]">
                              {opt.trade_off}
                            </p>
                          )}
                          {opt.cost_or_impact && (
                            <div className="pt-0.5">
                              <span className="inline-flex items-center rounded-lg bg-[#F5F5F7] px-2.5 py-1 font-mono text-[11px] font-medium text-[#1D1D1F]">
                                {opt.cost_or_impact}
                              </span>
                            </div>
                          )}
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>
        )}

        {/* Inline Draft & 1-Click Approval Composer */}
        <section
          ref={composerRef}
          className="space-y-4 rounded-2xl border border-black/[0.06] bg-white p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-[0.04em] text-[#86868B]">
              Draft &amp; 1-Click Approval
            </h2>
            <span className="text-[11px] text-[#6E6E73]">
              {caseDetail.policy?.label ? `${caseDetail.policy.label} · ` : ""}
              <span className="font-semibold text-[#1D1D1F]">
                {isAutopilot ? "Autopilot Eligible" : "Requires Human Approval"}
              </span>
            </span>
          </div>

          <input
            type="text"
            value={customInstruction}
            onChange={(e) => setCustomInstruction(e.target.value)}
            placeholder="Optional instruction to refine draft (tone, split delivery, contract clause)..."
            aria-label="Draft instruction"
            className="w-full rounded-xl border border-transparent bg-[#F5F5F7] px-3.5 py-2 text-[13px] text-[#1D1D1F] placeholder:text-[#86868B] transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
          />

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <label className="mb-1.5 block text-[11px] font-medium text-[#6E6E73]">
                Recipient (To)
              </label>
              <input
                type="text"
                value={draftTo}
                onChange={(e) => setDraftTo(e.target.value)}
                placeholder="recipient@supplier.example"
                className="w-full rounded-xl border border-transparent bg-[#F5F5F7] px-3.5 py-2 font-mono text-xs text-[#1D1D1F] placeholder:text-[#86868B] transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-[11px] font-medium text-[#6E6E73]">
                Approver
              </label>
              <input
                type="text"
                value={actor}
                onChange={(e) => setActor(e.target.value)}
                placeholder="Approver name"
                className="w-full rounded-xl border border-transparent bg-[#F5F5F7] px-3.5 py-2 text-[13px] text-[#1D1D1F] placeholder:text-[#86868B] transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
              />
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-[11px] font-medium text-[#6E6E73]">
              Subject
            </label>
            <input
              type="text"
              value={draftSubject}
              onChange={(e) => setDraftSubject(e.target.value)}
              placeholder="Email subject line"
              className="w-full rounded-xl border border-transparent bg-[#F5F5F7] px-3.5 py-2 text-[13px] text-[#1D1D1F] placeholder:text-[#86868B] transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-[11px] font-medium text-[#6E6E73]">
              Message Body
            </label>
            <textarea
              ref={bodyTextareaRef}
              rows={6}
              value={draftBody}
              onChange={(e) => setDraftBody(e.target.value)}
              placeholder="Compose or regenerate supplier communication..."
              className="w-full rounded-2xl border border-transparent bg-[#F5F5F7] p-3.5 text-[13px] leading-relaxed text-[#1D1D1F] placeholder:text-[#86868B] transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-black/[0.06] pt-3.5">
            <button
              type="button"
              disabled={isBusy || caseDetail.status === "dismissed"}
              onClick={() => handleStatusUpdate("dismissed")}
              className="inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium text-[#86868B] transition-colors hover:bg-[#F5F5F7] hover:text-[#1D1D1F] disabled:cursor-not-allowed disabled:opacity-45"
            >
              {statusUpdating === "dismissed" && (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              )}
              Dismiss
            </button>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={isBusy}
                onClick={handleRegenerateDraft}
                className="inline-flex items-center gap-1.5 rounded-full bg-[#F5F5F7] px-3.5 py-1.5 text-xs font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] disabled:cursor-not-allowed disabled:opacity-45"
              >
                {regenerating && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                Regenerate
              </button>

              <button
                type="button"
                disabled={isBusy || !draftBody.trim()}
                onClick={() => handleApprove(false)}
                className="inline-flex items-center gap-1.5 rounded-full bg-[#F5F5F7] px-3.5 py-1.5 text-xs font-medium text-[#6E6E73] transition-colors hover:bg-[#EAEAEF] hover:text-[#1D1D1F] disabled:cursor-not-allowed disabled:opacity-45"
              >
                {submittingMode === "log" && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                Log Approval
              </button>

              <button
                type="button"
                disabled={isBusy || !draftTo.trim() || !draftBody.trim()}
                onClick={() => handleApprove(true)}
                className="apple-pill-primary inline-flex items-center gap-1.5 px-4 py-1.5 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-45"
              >
                {submittingMode === "send" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Send className="h-3.5 w-3.5" />
                )}
                Approve &amp; Send
              </button>
            </div>
          </div>
        </section>

        {/* Chronological Email Thread */}
        <section className="overflow-hidden rounded-2xl border border-black/[0.06] bg-white">
          <div className="flex items-center justify-between border-b border-black/[0.06] px-5 py-3.5">
            <h2 className="text-xs font-semibold uppercase tracking-[0.04em] text-[#86868B]">
              Email Thread
            </h2>
            <span className="font-mono text-[11px] tabular-nums text-[#86868B]">
              {sortedThreads.length}{" "}
              {sortedThreads.length === 1 ? "message" : "messages"}
            </span>
          </div>

          {sortedThreads.length === 0 ? (
            <div className="px-5 py-8 text-center text-xs text-[#86868B]">
              No outbound or inbound messages logged yet.
            </div>
          ) : (
            <div className="divide-y divide-black/[0.06]">
              {sortedThreads.map((msg) => {
                const isInbound =
                  (msg.direction || "").toLowerCase() === "inbound";
                return (
                  <article key={msg.id || msg.message_id} className="p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span
                          className={`h-2 w-2 rounded-full ${
                            isInbound ? "bg-[#0071E3]" : "bg-[#AEAEB2]"
                          }`}
                        />
                        <span
                          className={`font-semibold ${
                            isInbound ? "text-[#0071E3]" : "text-[#6E6E73]"
                          }`}
                        >
                          {isInbound ? "Inbound reply" : "Outbound"}
                        </span>
                        <span className="font-mono text-[11px] text-[#1D1D1F]">
                          {msg.from_email}
                        </span>
                        <span className="text-[#86868B]">→</span>
                        <span className="font-mono text-[11px] text-[#86868B]">
                          {msg.to_email}
                        </span>
                      </div>

                      <div className="flex items-center gap-3">
                        <span className="font-mono text-[11px] tabular-nums text-[#86868B]">
                          {formatTimeAgo(msg.timestamp)}
                        </span>
                        {isInbound && (
                          <button
                            type="button"
                            onClick={() => handleDraftFollowUp(msg)}
                            className="inline-flex items-center gap-1 rounded-full bg-[#F5F5F7] px-2.5 py-1 text-[11px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF]"
                          >
                            <Reply className="h-3 w-3 text-[#6E6E73]" />
                            Draft follow-up
                          </button>
                        )}
                      </div>
                    </div>

                    {msg.subject && (
                      <div className="mt-2.5 text-[13px] font-semibold text-[#1D1D1F]">
                        {msg.subject}
                      </div>
                    )}

                    <div className="mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-[#6E6E73]">
                      {msg.body}
                    </div>

                    {msg.parsed_update && (
                      <ExtractedCommitmentStrip update={msg.parsed_update} />
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>

        {/* Collapsed-by-default Audit Log */}
        <section className="overflow-hidden rounded-2xl border border-black/[0.06] bg-white">
          <button
            type="button"
            onClick={() => setAuditOpen((prev) => !prev)}
            className="flex w-full items-center justify-between px-5 py-3.5 text-left transition-colors hover:bg-[#F5F5F7]"
          >
            <div className="flex items-center gap-2 text-xs font-medium text-[#6E6E73]">
              {auditOpen ? (
                <ChevronDown className="h-3.5 w-3.5 text-[#86868B]" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 text-[#86868B]" />
              )}
              <span>{auditOpen ? "Hide audit log" : "Show audit log"}</span>
            </div>
            <span className="font-mono text-[11px] tabular-nums text-[#86868B]">
              {sortedAudit.length}
            </span>
          </button>

          {auditOpen && (
            <div className="divide-y divide-black/[0.06] border-t border-black/[0.06]">
              {sortedAudit.length === 0 ? (
                <div className="px-5 py-4 text-xs text-[#86868B]">
                  No audit entries recorded yet.
                </div>
              ) : (
                sortedAudit.map((entry) => (
                  <div
                    key={entry.id}
                    className="flex flex-col justify-between gap-2 px-5 py-3 text-xs sm:flex-row sm:items-start"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-[#1D1D1F]">
                          {entry.actor}
                        </span>
                        <span className="font-mono text-[11px] text-[#86868B]">
                          {entry.action}
                        </span>
                      </div>
                      {entry.details &&
                        Object.keys(entry.details).length > 0 && (
                          <pre className="overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-[#86868B]">
                            {JSON.stringify(entry.details)}
                          </pre>
                        )}
                    </div>
                    <span className="shrink-0 font-mono text-[11px] tabular-nums text-[#86868B]">
                      {formatTimeAgo(entry.timestamp)}
                    </span>
                  </div>
                ))
              )}
            </div>
          )}
        </section>
      </div>
    </main>
  );
}

export default CaseWorkbench;
