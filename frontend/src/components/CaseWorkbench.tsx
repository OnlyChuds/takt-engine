"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  FileText,
  Inbox,
  Loader2,
  Reply,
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
}

function severityDotClass(severity: string): string {
  switch ((severity || "").toLowerCase()) {
    case "critical":
      return "bg-[#DC2626]";
    case "high":
      return "bg-[#D97706]";
    case "medium":
      return "bg-[#2563EB]";
    default:
      return "bg-[#9CA3AF]";
  }
}

function statusTextLabel(status: string): { label: string; className: string } {
  switch ((status || "").toLowerCase()) {
    case "reply_received":
      return { label: "Reply received", className: "text-[#2563EB]" };
    case "agent_sent":
      return { label: "Agent sent", className: "text-[#4B5563]" };
    case "resolved":
      return { label: "Resolved", className: "text-[#059669]" };
    case "approved":
      return { label: "Approved", className: "text-[#059669]" };
    case "dismissed":
      return { label: "Dismissed", className: "text-[#6B7280]" };
    case "awaiting_approval":
      return { label: "Awaiting approval", className: "text-[#D97706]" };
    default:
      return { label: "Open", className: "text-[#6B7280]" };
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
    <div className="mt-3 rounded-md border border-[#E5E7EB] bg-[#F8F9FA] p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-[#4B5563]">
          Extracted Commitment
        </span>
        <div className="flex flex-wrap items-center gap-3 text-[11px] font-medium">
          {update.sentiment && (
            <span className="text-[#4B5563] capitalize">
              Sentiment: <span className="text-[#111827]">{update.sentiment}</span>
            </span>
          )}
          {update.resolves_case != null && (
            <span className="inline-flex items-center gap-1.5 text-[#111827]">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  update.resolves_case ? "bg-[#059669]" : "bg-[#D97706]"
                }`}
              />
              {update.resolves_case ? "Resolves Case" : "Follow-up Needed"}
            </span>
          )}
        </div>
      </div>

      {update.summary_en && (
        <p className="text-xs leading-relaxed text-[#4B5563]">
          {update.summary_en}
        </p>
      )}

      <dl className="grid grid-cols-1 sm:grid-cols-3 gap-x-4 gap-y-2 border-t border-[#E5E7EB] pt-2 text-xs">
        {update.new_promised_date && (
          <div>
            <dt className="text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
              Promised Date
            </dt>
            <dd className="mt-0.5 font-mono font-semibold tabular-nums text-[#111827]">
              {update.new_promised_date}
            </dd>
          </div>
        )}
        {update.confirmed_qty != null && (
          <div>
            <dt className="text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
              Confirmed Qty
            </dt>
            <dd className="mt-0.5 font-mono font-semibold tabular-nums text-[#111827]">
              {formatNumber(update.confirmed_qty)}
            </dd>
          </div>
        )}
        {update.shutdown_dates && (
          <div>
            <dt className="text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
              Constraint Dates
            </dt>
            <dd className="mt-0.5 font-mono font-semibold text-[#D97706]">
              {update.shutdown_dates}
            </dd>
          </div>
        )}
        {update.dispute_response && (
          <div className="sm:col-span-3">
            <dt className="text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
              Dispute Response
            </dt>
            <dd className="mt-0.5 text-xs text-[#111827]">
              {update.dispute_response}
            </dd>
          </div>
        )}
        {update.next_recommended_action && (
          <div className="sm:col-span-3">
            <dt className="text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
              Resolution / Next Action
            </dt>
            <dd className="mt-0.5 text-xs text-[#4B5563]">
              {update.next_recommended_action}
            </dd>
          </div>
        )}
      </dl>

      {update.po_updates && update.po_updates.length > 0 && (
        <div className="border-t border-[#E5E7EB] pt-2">
          <div className="mb-1.5 text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
            Projected PO Schedule Updates ({update.po_updates.length})
          </div>
          <div className="overflow-x-auto rounded border border-[#E5E7EB] bg-white">
            <table className="w-full text-left text-[11px]">
              <thead className="border-b border-[#E5E7EB] bg-[#F8F9FA] text-[10px] uppercase tracking-wider text-[#6B7280]">
                <tr>
                  <th className="px-2.5 py-1.5">PO</th>
                  <th className="px-2.5 py-1.5">Material</th>
                  <th className="px-2.5 py-1.5">Date</th>
                  <th className="px-2.5 py-1.5 text-right">Qty</th>
                  <th className="px-2.5 py-1.5">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E5E7EB]">
                {update.po_updates.map((po, idx) => (
                  <tr key={`${po.po_number}-${po.material_id || idx}`}>
                    <td className="px-2.5 py-1 font-mono font-medium text-[#111827]">
                      {po.po_number}
                    </td>
                    <td className="px-2.5 py-1 font-mono text-[#4B5563]">
                      {po.material_id || "—"}
                    </td>
                    <td className="px-2.5 py-1 font-mono tabular-nums text-[#111827]">
                      {po.confirmed_date || "—"}
                    </td>
                    <td className="px-2.5 py-1 text-right font-mono tabular-nums text-[#4B5563]">
                      {po.qty != null ? formatNumber(po.qty) : "—"}
                    </td>
                    <td className="px-2.5 py-1 text-[#4B5563] capitalize">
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
}: CaseWorkbenchProps) {
  const [selectedOptionId, setSelectedOptionId] = useState<string | null>(null);
  const [draftTo, setDraftTo] = useState("");
  const [draftSubject, setDraftSubject] = useState("");
  const [draftBody, setDraftBody] = useState("");
  const [actor, setActor] = useState("");
  const [customInstruction, setCustomInstruction] = useState("");

  const [regenerating, setRegenerating] = useState(false);
  const [submittingMode, setSubmittingMode] = useState<
    "send" | "log" | null
  >(null);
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
      <main className="flex-1 min-w-0 overflow-y-auto bg-[#F8F9FA] p-6">
        <div className="flex h-full min-h-[320px] flex-col items-center justify-center gap-2.5 text-[#6B7280]">
          <Loader2 className="h-5 w-5 animate-spin text-[#111827]" />
          <p className="text-xs font-medium">Loading case workbench...</p>
        </div>
      </main>
    );
  }

  if (!caseDetail) {
    return (
      <main className="flex-1 min-w-0 overflow-y-auto bg-[#F8F9FA] p-6">
        <div className="mx-auto flex h-full min-h-[360px] max-w-lg flex-col items-center justify-center rounded-lg border border-dashed border-[#D1D5DB] bg-white px-6 py-12 text-center">
          <Inbox className="mb-3 h-7 w-7 text-[#6B7280]" />
          <h2 className="text-sm font-semibold text-[#111827]">
            Select a case from the Queue
          </h2>
          <p className="mt-1 text-xs text-[#6B7280]">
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
  const statusInfo = statusTextLabel(caseDetail.status);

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
    <main className="flex-1 min-w-0 overflow-y-auto bg-[#F8F9FA]">
      <div className="mx-auto max-w-4xl p-6 space-y-5">
        {/* Flat Header Strip */}
        <header className="space-y-3 border-b border-[#E5E7EB] pb-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-[#6B7280]">
              <span className="inline-flex items-center gap-1.5 font-semibold uppercase tracking-wider text-[#111827]">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${severityDotClass(
                    caseDetail.severity
                  )}`}
                />
                {caseDetail.severity}
              </span>
              <span>·</span>
              <span className="font-mono text-[#4B5563]">
                {caseDetail.case_id}
              </span>
              <span>·</span>
              <span className={`font-medium ${statusInfo.className}`}>
                {statusInfo.label}
              </span>
              <span>·</span>
              <span>Owner: {caseDetail.owner_name || "Unassigned"}</span>
              {loading && (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#6B7280]" />
              )}
            </div>

            <div className="flex items-center gap-2">
              {caseDetail.status !== "resolved" && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => handleStatusUpdate("resolved")}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[#D1D5DB] bg-white px-2.5 py-1.5 text-xs font-medium text-[#4B5563] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827] disabled:cursor-not-allowed disabled:opacity-50"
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
                className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                  evidenceOpen
                    ? "border-[#111827] bg-[#111827] text-white"
                    : "border-[#D1D5DB] bg-white text-[#111827] hover:bg-[#F3F4F6]"
                }`}
              >
                <FileText className="h-3.5 w-3.5" />
                <span>Source Proof ({evidenceCount})</span>
              </button>
            </div>
          </div>

          <div>
            <h1 className="text-lg font-semibold leading-snug text-[#111827]">
              {caseDetail.title}
            </h1>
            <p className="mt-1.5 text-sm leading-relaxed text-[#4B5563] whitespace-pre-wrap">
              {caseDetail.summary}
            </p>
          </div>

          {/* Inline Hairline-Divided Key Facts Row */}
          <div className="flex flex-wrap items-center divide-x divide-[#E5E7EB] pt-1 text-xs">
            {caseDetail.material_id && (
              <div className="pr-3.5 py-0.5">
                <span className="text-[#6B7280]">Material </span>
                <span className="font-mono font-medium text-[#111827]">
                  {caseDetail.material_id}
                </span>
              </div>
            )}
            {(caseDetail.supplier?.name ||
              caseDetail.supplier_name ||
              caseDetail.supplier_id) && (
              <div className="px-3.5 first:pl-0 py-0.5">
                <span className="text-[#6B7280]">Supplier </span>
                <span className="font-medium text-[#111827]">
                  {caseDetail.supplier?.name ||
                    caseDetail.supplier_name ||
                    caseDetail.supplier_id}
                </span>
                {caseDetail.supplier?.preferred_language && (
                  <span className="ml-1.5 font-mono text-[10px] uppercase text-[#6B7280]">
                    ({caseDetail.supplier.preferred_language})
                  </span>
                )}
              </div>
            )}
            {caseDetail.po_number && (
              <div className="px-3.5 first:pl-0 py-0.5">
                <span className="text-[#6B7280]">PO </span>
                <span className="font-mono font-medium text-[#111827]">
                  {caseDetail.po_number}
                </span>
              </div>
            )}
            <div className="pl-3.5 first:pl-0 py-0.5">
              <span className="text-[#6B7280]">Impact </span>
              <span className="font-mono font-semibold tabular-nums text-[#111827]">
                {caseDetail.impact_eur > 0
                  ? formatEur(caseDetail.impact_eur)
                  : caseDetail.impact_label || "—"}
              </span>
              {caseDetail.impact_eur > 0 && caseDetail.impact_label && (
                <span className="ml-1.5 text-[#6B7280]">
                  ({caseDetail.impact_label})
                </span>
              )}
            </div>
          </div>
        </header>

        {/* ERP vs Ground-Truth Cover Divergence Callout */}
        {showCoverAlert && (
          <section
            className={`rounded-lg border px-4 py-3 ${
              isNegativeDelta
                ? "border-[#FECACA] bg-[#FEF2F2]"
                : "border-[#E5E7EB] bg-white"
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <div className="flex items-center gap-2 text-xs font-semibold text-[#111827]">
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      isNegativeDelta ? "bg-[#DC2626]" : "bg-[#059669]"
                    }`}
                  />
                  <span>ERP vs. Ground-Truth Cover Divergence</span>
                </div>
                <p className="mt-0.5 text-xs text-[#4B5563]">
                  Reconciled physical dock &amp; supplier receipts differ from
                  ERP book stock.
                </p>
              </div>

              <div className="flex items-center gap-4 font-mono tabular-nums">
                <div>
                  <div className="text-[10px] uppercase tracking-wider text-[#6B7280]">
                    ERP Cover
                  </div>
                  <div className="text-sm font-semibold text-[#4B5563]">
                    {formatNumber(caseDetail.days_of_cover_erp)}d
                  </div>
                </div>
                <ArrowRight className="h-3.5 w-3.5 text-[#6B7280]" />
                <div>
                  <div className="text-[10px] uppercase tracking-wider text-[#6B7280]">
                    True Cover
                  </div>
                  <div
                    className={`text-sm font-semibold ${
                      isNegativeDelta ? "text-[#DC2626]" : "text-[#059669]"
                    }`}
                  >
                    {formatNumber(caseDetail.days_of_cover_true)}d
                  </div>
                </div>
                {coverDelta != null && (
                  <div className="border-l border-[#E5E7EB] pl-4">
                    <div className="text-[10px] uppercase tracking-wider text-[#6B7280]">
                      Delta
                    </div>
                    <div
                      className={`text-sm font-semibold ${
                        isNegativeDelta ? "text-[#DC2626]" : "text-[#059669]"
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
          <section className="rounded-lg border border-[#E5E7EB] bg-white p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-[#6B7280]">
                Decision &amp; Courses of Action
              </h2>
              <span className="text-[11px] text-[#6B7280]">
                Select an option to guide the draft
              </span>
            </div>

            {caseDetail.recommended_action && (
              <div className="border-l-2 border-[#111827] bg-[#F8F9FA] px-3.5 py-2.5 text-xs text-[#111827]">
                <span className="font-semibold">Recommended: </span>
                <span className="text-[#4B5563]">
                  {caseDetail.recommended_action}
                </span>
              </div>
            )}

            {orderedOptions.length > 0 && (
              <div className="divide-y divide-[#E5E7EB] overflow-hidden rounded-lg border border-[#E5E7EB]">
                {orderedOptions.map((opt, idx) => {
                  const chosen = selectedOptionId === opt.id;
                  return (
                    <button
                      key={opt.id || idx}
                      type="button"
                      onClick={() => handleSelectOption(opt)}
                      className={`w-full text-left px-4 py-3 transition-colors ${
                        chosen
                          ? "bg-[#F3F4F6]"
                          : "bg-white hover:bg-[#F8F9FA]"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="flex items-start gap-2.5 min-w-0">
                          <span
                            className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                              chosen
                                ? "border-[#111827] bg-[#111827] text-white"
                                : "border-[#D1D5DB] bg-white"
                            }`}
                          >
                            {chosen && <Check className="h-2.5 w-2.5" />}
                          </span>
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span
                                className={`text-xs ${
                                  opt.recommended || chosen
                                    ? "font-semibold text-[#111827]"
                                    : "font-medium text-[#111827]"
                                }`}
                              >
                                {opt.label}
                              </span>
                              {opt.recommended && (
                                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#059669]">
                                  <span className="h-1.5 w-1.5 rounded-full bg-[#059669]" />
                                  Recommended
                                </span>
                              )}
                            </div>
                            {opt.trade_off && (
                              <p className="mt-0.5 text-xs text-[#6B7280]">
                                {opt.trade_off}
                              </p>
                            )}
                          </div>
                        </div>

                        <span className="shrink-0 font-mono text-xs font-medium tabular-nums text-[#111827]">
                          {opt.cost_or_impact}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>
        )}

        {/* Inline Draft & 1-Click Approval Box */}
        <section
          ref={composerRef}
          className="rounded-lg border border-[#E5E7EB] bg-white p-5 space-y-3.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-[#6B7280]">
              Draft &amp; 1-Click Approval
            </h2>
            <span className="text-[11px] text-[#6B7280]">
              {caseDetail.policy?.label
                ? `${caseDetail.policy.label} · `
                : ""}
              <span className="font-medium text-[#111827]">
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
            className="w-full rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 text-xs text-[#111827] placeholder:text-[#6B7280] focus:border-[#111827] focus:outline-none"
          />

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="sm:col-span-2">
              <label className="mb-1 block text-[11px] font-medium text-[#6B7280]">
                Recipient (To)
              </label>
              <input
                type="text"
                value={draftTo}
                onChange={(e) => setDraftTo(e.target.value)}
                placeholder="recipient@supplier.example"
                className="w-full rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 font-mono text-xs text-[#111827] placeholder:text-[#6B7280] focus:border-[#111827] focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-[#6B7280]">
                Approver
              </label>
              <input
                type="text"
                value={actor}
                onChange={(e) => setActor(e.target.value)}
                placeholder="Approver name"
                className="w-full rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 text-xs text-[#111827] placeholder:text-[#6B7280] focus:border-[#111827] focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-medium text-[#6B7280]">
              Subject
            </label>
            <input
              type="text"
              value={draftSubject}
              onChange={(e) => setDraftSubject(e.target.value)}
              placeholder="Email subject line"
              className="w-full rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 text-xs text-[#111827] placeholder:text-[#6B7280] focus:border-[#111827] focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-medium text-[#6B7280]">
              Message Body
            </label>
            <textarea
              ref={bodyTextareaRef}
              rows={6}
              value={draftBody}
              onChange={(e) => setDraftBody(e.target.value)}
              placeholder="Compose or regenerate supplier communication..."
              className="w-full rounded-md border border-[#D1D5DB] bg-white p-3 text-xs leading-relaxed text-[#111827] placeholder:text-[#6B7280] focus:border-[#111827] focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E5E7EB] pt-3">
            <button
              type="button"
              disabled={isBusy || caseDetail.status === "dismissed"}
              onClick={() => handleStatusUpdate("dismissed")}
              className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-[#6B7280] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827] disabled:cursor-not-allowed disabled:opacity-45"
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
                className="inline-flex items-center gap-1.5 rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 text-xs font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6] disabled:cursor-not-allowed disabled:opacity-45"
              >
                {regenerating && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Regenerate
              </button>

              <button
                type="button"
                disabled={isBusy || !draftBody.trim()}
                onClick={() => handleApprove(false)}
                className="inline-flex items-center gap-1.5 rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 text-xs font-medium text-[#4B5563] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827] disabled:cursor-not-allowed disabled:opacity-45"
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
                className="inline-flex items-center gap-1.5 rounded-md bg-[#111827] px-3.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#1F2937] disabled:cursor-not-allowed disabled:opacity-45"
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
        <section className="rounded-lg border border-[#E5E7EB] bg-white overflow-hidden">
          <div className="flex items-center justify-between border-b border-[#E5E7EB] px-5 py-3">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-[#6B7280]">
              Email Thread
            </h2>
            <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
              {sortedThreads.length}{" "}
              {sortedThreads.length === 1 ? "message" : "messages"}
            </span>
          </div>

          {sortedThreads.length === 0 ? (
            <div className="px-5 py-8 text-center text-xs text-[#6B7280]">
              No outbound or inbound messages logged yet.
            </div>
          ) : (
            <div className="divide-y divide-[#E5E7EB]">
              {sortedThreads.map((msg) => {
                const isInbound =
                  (msg.direction || "").toLowerCase() === "inbound";
                return (
                  <article key={msg.id || msg.message_id} className="p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${
                            isInbound ? "bg-[#2563EB]" : "bg-[#9CA3AF]"
                          }`}
                        />
                        <span
                          className={`font-medium ${
                            isInbound ? "text-[#2563EB]" : "text-[#4B5563]"
                          }`}
                        >
                          {isInbound ? "Inbound reply" : "Outbound"}
                        </span>
                        <span className="font-mono text-[11px] text-[#111827]">
                          {msg.from_email}
                        </span>
                        <span className="text-[#6B7280]">→</span>
                        <span className="font-mono text-[11px] text-[#6B7280]">
                          {msg.to_email}
                        </span>
                      </div>

                      <div className="flex items-center gap-3">
                        <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
                          {formatTimeAgo(msg.timestamp)}
                        </span>
                        {isInbound && (
                          <button
                            type="button"
                            onClick={() => handleDraftFollowUp(msg)}
                            className="inline-flex items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2 py-1 text-[11px] font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6]"
                          >
                            <Reply className="h-3 w-3 text-[#6B7280]" />
                            Draft follow-up
                          </button>
                        )}
                      </div>
                    </div>

                    {msg.subject && (
                      <div className="mt-2 text-xs font-semibold text-[#111827]">
                        {msg.subject}
                      </div>
                    )}

                    <div className="mt-2 text-xs leading-relaxed text-[#4B5563] whitespace-pre-wrap">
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
        <section className="rounded-lg border border-[#E5E7EB] bg-white overflow-hidden">
          <button
            type="button"
            onClick={() => setAuditOpen((prev) => !prev)}
            className="flex w-full items-center justify-between px-5 py-3 text-left transition-colors hover:bg-[#F8F9FA]"
          >
            <div className="flex items-center gap-2 text-xs font-medium text-[#4B5563]">
              {auditOpen ? (
                <ChevronDown className="h-3.5 w-3.5 text-[#6B7280]" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 text-[#6B7280]" />
              )}
              <span>
                {auditOpen ? "Hide audit log" : "Show audit log"}
              </span>
            </div>
            <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
              {sortedAudit.length}
            </span>
          </button>

          {auditOpen && (
            <div className="border-t border-[#E5E7EB] divide-y divide-[#E5E7EB]">
              {sortedAudit.length === 0 ? (
                <div className="px-5 py-4 text-xs text-[#6B7280]">
                  No audit entries recorded yet.
                </div>
              ) : (
                sortedAudit.map((entry) => (
                  <div
                    key={entry.id}
                    className="flex flex-col sm:flex-row sm:items-start justify-between gap-2 px-5 py-3 text-xs"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-[#111827]">
                          {entry.actor}
                        </span>
                        <span className="font-mono text-[11px] text-[#6B7280]">
                          {entry.action}
                        </span>
                      </div>
                      {entry.details &&
                        Object.keys(entry.details).length > 0 && (
                          <pre className="overflow-x-auto font-mono text-[11px] text-[#6B7280] whitespace-pre-wrap">
                            {JSON.stringify(entry.details)}
                          </pre>
                        )}
                    </div>
                    <span className="shrink-0 font-mono text-[11px] tabular-nums text-[#6B7280]">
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
