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
  PlugZap,
  Reply,
  Send,
} from "lucide-react";
import { DocumentLink } from "./DocumentLink";
import {
  approveCase,
  formatEur,
  formatNumber,
  formatTimeAgo,
  generateDraft,
  updateCaseStatus,
} from "@/lib/api";
import {
  humanizeAction,
  humanizeActor,
  humanizeStatus,
  humanizeTableName,
} from "@/lib/format";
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
  onOpenOnboard?: () => void;
}

function severityDotClass(severity: string): string {
  switch ((severity || "").toLowerCase()) {
    case "critical":
      return "bg-[#FF3B30]";
    case "high":
      return "bg-[#FF9500]";
    case "medium":
      return "bg-[#5856D6]";
    default:
      return "bg-[#AEAEB2]";
  }
}

function statusPillInfo(status: string): {
  label: string;
  pillClass: string;
} | null {
  switch ((status || "").toLowerCase()) {
    case "reply_received":
      return {
        label: "Reply received",
        pillClass: "bg-[#5856D6]/10 text-[#5856D6]",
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
      return null;
  }
}

function formatAuditDetailChips(
  details: Record<string, unknown>
): Array<{ label: string; value: string }> {
  const chips: Array<{ label: string; value: string }> = [];
  for (const [key, rawVal] of Object.entries(details || {})) {
    if (rawVal === null || rawVal === undefined || rawVal === "") continue;
    if (key === "tables" && typeof rawVal === "object") {
      const tblEntries = Object.entries(rawVal as Record<string, unknown>)
        .slice(0, 4)
        .map(([t, c]) => `${humanizeTableName(t)}: ${String(c)}`)
        .join(", ");
      if (tblEntries) chips.push({ label: "Tables", value: tblEntries });
      continue;
    }
    if (key === "old_status" || key === "new_status") {
      chips.push({
        label: key === "old_status" ? "From" : "To",
        value: humanizeStatus(String(rawVal)),
      });
      continue;
    }
    if (typeof rawVal === "object") {
      const nested = Object.entries(rawVal as Record<string, unknown>)
        .slice(0, 3)
        .map(([nk, nv]) => `${humanizeTableName(nk)}: ${String(nv)}`)
        .join(" · ");
      if (nested) {
        chips.push({ label: humanizeTableName(key), value: nested });
      }
      continue;
    }
    chips.push({
      label: humanizeTableName(key),
      value: String(rawVal),
    });
  }
  return chips;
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
    <div className="mt-3 space-y-3 rounded-lg bg-[#F5F5F7] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-display text-[12px] font-semibold text-[#1D1D1F]">
          {update.formal_shutdown_quote ? "Formal notice" : update.commitment_quote ? "Written commitment" : "Reply analysis"}
        </span>
        <div className="flex flex-wrap items-center gap-3 text-[11px] font-medium">
          {update.sentiment && (
            <span className="capitalize text-[#6E6E73]">
              {update.sentiment}
            </span>
          )}
          {update.resolves_case != null && (
            <span className="inline-flex items-center gap-2 text-[#1D1D1F]">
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
      {(update.formal_shutdown_quote || update.commitment_quote) && (
        <blockquote className="border-l-2 border-[#5856D6] pl-3 text-xs text-[#1D1D1F]">
          {update.formal_shutdown_quote || update.commitment_quote}
        </blockquote>
      )}

      <dl className="grid grid-cols-1 gap-x-4 gap-y-2 border-t border-black/[0.06] pt-3 text-xs sm:grid-cols-3">
        {update.response_due_date && (
          <div>
            <dt className="text-[10px] font-medium text-[#6E6E73]">Response due</dt>
            <dd className="mt-1 font-mono font-semibold">{update.response_due_date}</dd>
          </div>
        )}
        {update.new_promised_date && (
          <div>
            <dt className="text-[10px] font-medium text-[#6E6E73]">
              Promised Date
            </dt>
            <dd className="mt-1 font-mono font-semibold tabular-nums text-[#1D1D1F]">
              {update.new_promised_date}
            </dd>
          </div>
        )}
        {update.confirmed_qty != null && (
          <div>
            <dt className="text-[10px] font-medium text-[#6E6E73]">
              Confirmed Qty
            </dt>
            <dd className="mt-1 font-mono font-semibold tabular-nums text-[#1D1D1F]">
              {formatNumber(update.confirmed_qty)}
            </dd>
          </div>
        )}
        {update.shutdown_dates && (
          <div>
            <dt className="text-[10px] font-medium text-[#6E6E73]">
              Constraint Dates
            </dt>
            <dd className="mt-1 font-mono font-semibold text-[#B25000]">
              {update.shutdown_dates}
            </dd>
          </div>
        )}
        {update.dispute_response && (
          <div className="sm:col-span-3">
            <dt className="text-[10px] font-medium text-[#6E6E73]">
              Dispute Response
            </dt>
            <dd className="mt-1 text-xs text-[#1D1D1F]">
              {update.dispute_response}
            </dd>
          </div>
        )}
        {update.next_recommended_action && (
          <div className="sm:col-span-3">
            <dt className="text-[10px] font-medium text-[#6E6E73]">
              Suggested when received
            </dt>
            <dd className="mt-1 text-xs text-[#6E6E73]">
              {update.next_recommended_action}
            </dd>
          </div>
        )}
      </dl>

      {update.po_updates && update.po_updates.length > 0 && (
        <div className="border-t border-black/[0.06] pt-3">
          <div className="mb-2 font-display text-[11px] font-semibold text-[#6E6E73]">
            PO Updates ({update.po_updates.length})
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[11px]">
              <thead className="border-b border-black/[0.06] font-display text-[11px] font-semibold text-[#6E6E73]">
                <tr>
                  <th className="py-2 pr-3">PO</th>
                  <th className="px-3 py-2">Material</th>
                  <th className="px-3 py-2">Date</th>
                  <th className="px-3 py-2 text-right">Qty</th>
                  <th className="py-2 pl-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-black/[0.05]">
                {update.po_updates.map((po, idx) => (
                  <tr key={`${po.po_number}-${po.material_id || idx}`}>
                    <td className="py-2 pr-3 font-mono font-medium text-[#1D1D1F]">
                      {po.po_number}
                    </td>
                    <td className="px-3 py-2 font-mono text-[#6E6E73]">
                      {po.material_id || "—"}
                    </td>
                    <td className="px-3 py-2 font-mono tabular-nums text-[#1D1D1F]">
                      {po.confirmed_date || "—"}
                    </td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums text-[#6E6E73]">
                      {po.qty != null ? formatNumber(po.qty) : "—"}
                    </td>
                    <td className="py-2 pl-3 capitalize text-[#6E6E73]">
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
  onOpenOnboard,
}: CaseWorkbenchProps) {
  const [selectedOptionId, setSelectedOptionId] = useState<string | null>(null);
  const [draftTo, setDraftTo] = useState("");
  const [draftSubject, setDraftSubject] = useState("");
  const [draftBody, setDraftBody] = useState("");
  const [actor, setActor] = useState("");
  const [customInstruction, setCustomInstruction] = useState("");
  const [refineOpen, setRefineOpen] = useState(false);

  const [regenerating, setRegenerating] = useState(false);
  const [submittingMode, setSubmittingMode] = useState<"send" | "log" | null>(
    null
  );
  const [statusUpdating, setStatusUpdating] = useState<string | null>(null);
  const [confirmDismiss, setConfirmDismiss] = useState(false);
  const [auditOpen, setAuditOpen] = useState(false);

  const composerRef = useRef<HTMLElement | null>(null);
  const bodyTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const lastCaseIdRef = useRef<string | null>(null);
  const draftDirtyRef = useRef<boolean>(false);

  useEffect(() => {
    if (!caseDetail) {
      lastCaseIdRef.current = null;
      draftDirtyRef.current = false;
      setConfirmDismiss(false);
      setDraftTo("");
      setDraftSubject("");
      setDraftBody("");
      setActor("");
      setSelectedOptionId(null);
      setCustomInstruction("");
      setRefineOpen(false);
      return;
    }

    const isCaseChanged = lastCaseIdRef.current !== caseDetail.case_id;
    lastCaseIdRef.current = caseDetail.case_id;

    if (isCaseChanged || !draftDirtyRef.current) {
      setDraftTo(
        caseDetail.draft_to ?? caseDetail.supplier?.contact_email ?? ""
      );
      setDraftSubject(caseDetail.draft_subject ?? "");
      setDraftBody(caseDetail.draft_body ?? "");
      setActor(caseDetail.owner_name || "");
      draftDirtyRef.current = false;
    }

    if (isCaseChanged) {
      const rec = caseDetail.options?.find((o) => o.recommended);
      setSelectedOptionId(rec?.id ?? null);
      setCustomInstruction("");
      setAuditOpen(false);
      setRefineOpen(false);
      setConfirmDismiss(false);
    }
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
      <section className="flex-1 min-w-0 overflow-y-auto bg-white p-6">
        <div className="flex h-full min-h-[340px] flex-col items-center justify-center gap-3 text-[#6E6E73]">
          <Loader2 className="h-5 w-5 animate-spin text-[#5856D6]" />
          <p className="font-display text-[13px] font-medium">
            Loading workbench...
          </p>
        </div>
      </section>
    );
  }

  if (!caseDetail && totalCases === 0) {
    return (
      <section className="flex-1 min-w-0 overflow-y-auto bg-white">
        <div className="mx-auto flex min-h-full max-w-xl flex-col items-center justify-center px-8 py-16 text-center">
          <h1 className="font-display text-[24px] font-semibold leading-tight tracking-[-0.025em] text-[#1D1D1F]">
            Supply ground truth, reconciled.
          </h1>

          <p className="mt-3 text-[15px] leading-relaxed text-[#6E6E73]">
            Connect your portal and ERP exports to surface line-stop risks,
            contract leakage, and policy-governed supplier outreach.
          </p>

          {onOpenOnboard && (
            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                onClick={onOpenOnboard}
                className="apple-pill-primary inline-flex h-9 items-center gap-2 px-5 text-[13px] font-medium"
              >
                <PlugZap className="h-4 w-4" />
                <span>Connect Plant</span>
              </button>
            </div>
          )}
        </div>
      </section>
    );
  }

  if (!caseDetail) {
    return (
      <section className="flex-1 min-w-0 overflow-y-auto bg-white p-6">
        <div className="mx-auto flex h-full min-h-[360px] max-w-md flex-col items-center justify-center px-6 py-12 text-center">
          <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-lg bg-[#F5F5F7] text-[#6E6E73]">
            <Inbox className="h-5 w-5" />
          </div>
          <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
            Select a case
          </h2>
          <p className="mt-1 text-[13px] text-[#6E6E73]">
            Choose an item from the Queue to review proof and act.
          </p>
        </div>
      </section>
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
    setRefineOpen(true);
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
    const nextHint = caseDetail.recommended_action || msg.parsed_update?.next_recommended_action;
    setCustomInstruction(
      nextHint
        ? `Follow up on reply from ${msg.from_email}: ${nextHint}`
        : `Follow up on supplier reply from ${msg.from_email}`
    );
    setRefineOpen(true);
    composerRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    setTimeout(() => {
      bodyTextareaRef.current?.focus();
    }, 250);
  };

  const caseLabel = caseDetail.title || caseDetail.case_id;

  const handleStatusUpdate = async (nextStatus: "resolved" | "dismissed") => {
    const note = nextStatus === "resolved"
      ? window.prompt("What confirms resolution? Cite the decision, signed document or receipt.")?.trim()
      : undefined;
    if (nextStatus === "resolved" && !note) return;
    setStatusUpdating(nextStatus);
    try {
      await updateCaseStatus(caseDetail.case_id, {
        status: nextStatus,
        note,
        actor: actor.trim() || caseDetail.owner_name || undefined,
      });
      setConfirmDismiss(false);
      await onRefreshCase(caseDetail.case_id);
      onNotify(
        "success",
        `"${caseLabel}" marked as ${humanizeStatus(nextStatus)}.`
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

  const handleRegenerateDraft = async (overrideInstruction?: string) => {
    const instructionToUse =
      overrideInstruction !== undefined
        ? overrideInstruction
        : customInstruction;
    setRegenerating(true);
    try {
      const updated = await generateDraft(
        caseDetail.case_id,
        instructionToUse.trim() || undefined,
        draftTo.trim() || undefined
      );
      draftDirtyRef.current = false;
      setDraftTo(
        updated.draft_to ?? updated.supplier?.contact_email ?? draftTo
      );
      setDraftSubject(updated.draft_subject ?? "");
      setDraftBody(updated.draft_body ?? "");
      await onRefreshCase(caseDetail.case_id);
      onNotify("success", `Draft regenerated for "${caseLabel}".`);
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
      draftDirtyRef.current = false;
      await onRefreshCase(caseDetail.case_id);
      onNotify(
        "success",
        sendEmail
          ? `Approved and sent email for "${caseLabel}".`
          : `Approved decision for "${caseLabel}".`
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
  const isClosedCase =
    caseDetail.status === "resolved" || caseDetail.status === "dismissed";

  const evidenceCount = caseDetail.evidence?.length ?? 0;

  const supplierLabel =
    caseDetail.supplier?.name ||
    caseDetail.supplier_name ||
    caseDetail.supplier_id;
  const metaParts: Array<{ text: string; mono: boolean; bold?: boolean }> = [];
  if (caseDetail.material_id) {
    metaParts.push({ text: caseDetail.material_id, mono: true });
  }
  if (supplierLabel) {
    metaParts.push({ text: supplierLabel, mono: false });
  }
  if (caseDetail.po_number) {
    metaParts.push({ text: `PO ${caseDetail.po_number}`, mono: true });
  }
  metaParts.push({
    text:
      caseDetail.impact_eur > 0
        ? formatEur(caseDetail.impact_eur)
        : caseDetail.impact_label || "—",
    mono: true,
    bold: true,
  });

  return (
    <section className="flex-1 min-w-0 overflow-y-auto bg-white">
      <div className="mx-auto max-w-3xl space-y-6 p-6">
        {/* Flat Decluttered Header */}
        <header className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[#6E6E73]">
              <span className="inline-flex items-center gap-2 rounded bg-[#F5F5F7] px-2 py-1 text-[11px] font-semibold uppercase tracking-wide text-[#1D1D1F]">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${severityDotClass(
                    caseDetail.severity
                  )}`}
                />
                {caseDetail.severity}
              </span>
              {statusInfo && (
                <span
                  className={`rounded px-2 py-1 text-[11px] font-medium ${statusInfo.pillClass}`}
                >
                  {statusInfo.label}
                </span>
              )}
              {caseDetail.owner_name && (
                <span className="truncate text-[12px] text-[#6E6E73]">
                  {caseDetail.owner_name}
                </span>
              )}
              {loading && (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#5856D6]" />
              )}
            </div>

            <div className="flex shrink-0 items-center gap-2">
              {!isClosedCase && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => handleStatusUpdate("resolved")}
                  className="inline-flex items-center gap-2 whitespace-nowrap rounded-md bg-[#F5F5F7] px-3 py-2 text-xs font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {statusUpdating === "resolved" && (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  )}
                  Resolve
                </button>
              )}

              <button
                type="button"
                aria-pressed={evidenceOpen}
                onClick={onToggleEvidence}
                className={`inline-flex items-center gap-2 whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-colors ${
                  evidenceOpen
                    ? "bg-[#5856D6]/10 text-[#5856D6] hover:bg-[#5856D6]/15"
                    : "bg-[#F5F5F7] text-[#1D1D1F] hover:bg-[#EAEAEF]"
                }`}
              >
                <FileText className="h-3.5 w-3.5" />
                <span>Proof ({evidenceCount})</span>
              </button>
            </div>
          </div>

          <h1 className="font-display text-[24px] font-semibold leading-tight tracking-[-0.025em] text-[#1D1D1F]">
            {caseDetail.title}
          </h1>

          <p className="whitespace-pre-wrap text-[14px] leading-relaxed text-[#6E6E73]">
            {caseDetail.summary}
          </p>

          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-[#1D1D1F]">
            {metaParts.map((part, idx) => (
              <React.Fragment key={`${part.text}-${idx}`}>
                {idx > 0 && <span className="text-[#D2D2D7]">·</span>}
                <span
                  className={`${part.mono ? "font-mono" : "font-sans"} ${
                    part.bold ? "font-semibold" : ""
                  }`}
                >
                  {part.text}
                </span>
              </React.Fragment>
            ))}
          </div>
        </header>

        {caseDetail.status === "resolved" ? (
          <section className="rounded-lg bg-[#F5F5F7] px-4 py-3 text-[13px]">
            <h2 className="mb-1 font-semibold">Closure record</h2>
            {caseDetail.closure_record || "No supporting record found. Review the closure with the case owner."}
          </section>
        ) : !isClosedCase && caseDetail.recommended_action && (
          <section className="rounded-lg bg-[#5856D6]/5 px-4 py-3 text-[13px] leading-relaxed">
            <h2 className="mb-1 font-semibold text-[#4846B5]">Next action</h2>
            {caseDetail.recommended_action}
            {caseDetail.agent_reason && (
              <p className="mt-2 text-xs text-[#555560]">{caseDetail.agent_reason}</p>
            )}
            {caseDetail.finding && (
              <div className="mt-3 border-t border-[#5856D6]/10 pt-3">
                <h3 className="mb-1 text-xs font-semibold">Evidence check</h3>
                <p>{caseDetail.finding}</p>
                {caseDetail.checked_at && caseDetail.next_check_at && (
                  <p className="mt-1 text-[11px] tabular-nums text-[#555560]">
                    Checked {new Date(caseDetail.checked_at).toLocaleTimeString("en-GB", { timeZone: "Europe/Berlin" })}
                    {" · "}Next check {new Date(caseDetail.next_check_at).toLocaleTimeString("en-GB", { timeZone: "Europe/Berlin", timeZoneName: "short" })}
                  </p>
                )}
              </div>
            )}
          </section>
        )}

        {!isClosedCase && !!caseDetail.tasks?.length && (
          <details className="rounded-lg border border-black/[0.08] p-4 text-xs">
            <summary className="cursor-pointer text-sm font-semibold">
              Outstanding work ({caseDetail.tasks.length})
            </summary>
            {caseDetail.tasks.map((task) => (
              <div key={task.request_id} className="mt-3 border-t border-black/[0.06] pt-2 leading-relaxed">
                <strong>{task.owner} · {task.state}</strong>
                {task.due_date && ` · Due ${task.due_date}`}
                <p>#{task.request_id} · {task.deliverable}</p>
                <p className="text-[#555560]">{task.note}{task.evidence_id && ` (#${task.evidence_id})`}</p>
              </div>
            ))}
          </details>
        )}
        {!!caseDetail.documents?.length && (
          <section className="rounded-lg border border-black/[0.08] p-4">
            <h2 className="mb-2 text-sm font-semibold">Case documents</h2>
            {caseDetail.documents.map((doc) => (
              <DocumentLink
                key={doc.id}
                file={doc}
                recipient={caseDetail.threads.find((msg) => msg.id === doc.thread_id)?.[doc.kind === "received" ? "from_email" : "to_email"]}
              />
            ))}
          </section>
        )}

        {/* ERP vs Ground-Truth Cover Divergence */}
        {showCoverAlert && (
          <section className="rounded-lg border border-black/[0.06] bg-[#F5F5F7]/70 px-5 py-4">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
                  Cover Divergence
                </h2>
                <p className="mt-1 text-xs text-[#6E6E73]">
                  Physical receipts differ from ERP book stock.
                </p>
              </div>

              <div className="flex items-center gap-4 font-mono tabular-nums">
                <div>
                  <div className="text-[10px] font-medium text-[#6E6E73]">
                    ERP
                  </div>
                  <div className="text-[15px] font-semibold text-[#6E6E73]">
                    {formatNumber(caseDetail.days_of_cover_erp)}d
                  </div>
                </div>
                <ArrowRight className="h-3.5 w-3.5 text-[#6E6E73]" />
                <div>
                  <div className="text-[10px] font-medium text-[#6E6E73]">
                    True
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
                    <div className="text-[10px] font-medium text-[#6E6E73]">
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

        {/* Courses of Action — Flat Hairline Section, No Outer Card */}
        {orderedOptions.length > 0 && (
          <section className="space-y-3 border-t border-black/[0.06] pt-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
                Courses of Action
              </h2>
              {selectedOptionId && !isClosedCase && customInstruction.trim() && (
                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-[#6E6E73]">
                    Selected — click Regenerate to update draft
                  </span>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => {
                      void handleRegenerateDraft(customInstruction);
                    }}
                    className="inline-flex items-center gap-1 rounded-md bg-[#5856D6]/10 px-2.5 py-1 text-[11px] font-medium text-[#5856D6] transition-colors hover:bg-[#5856D6]/15 disabled:opacity-50"
                  >
                    {regenerating && (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    )}
                    Draft this option
                  </button>
                </div>
              )}
            </div>

            <div
              role="radiogroup"
              aria-label="Courses of action"
              className="divide-y divide-black/[0.06]"
            >
              {orderedOptions.map((opt, idx) => {
                const chosen = selectedOptionId === opt.id;
                return (
                  <button
                    key={opt.id || idx}
                    type="button"
                    role="radio"
                    aria-checked={chosen}
                    onClick={() => handleSelectOption(opt)}
                    className={`w-full px-4 py-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#5856D6]/40 ${
                      chosen ? "bg-[#5856D6]/[0.06]" : "hover:bg-[#F5F5F7]/50"
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      <span
                        className={`mt-1 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border transition-colors ${
                          chosen
                            ? "border-[#5856D6] bg-[#5856D6] text-white"
                            : "border-[#D2D2D7] bg-white"
                        }`}
                      >
                        {chosen && <Check className="h-3 w-3" />}
                      </span>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-display text-[14px] font-semibold text-[#1D1D1F]">
                            {opt.label}
                          </span>
                          {opt.recommended && (
                            <span className="inline-flex items-center rounded bg-[#34C759]/12 px-2 py-0.5 text-[10px] font-medium text-[#1D8348]">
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
                          <div className="font-mono text-[11px] font-medium text-[#1D1D1F]">
                            {opt.cost_or_impact}
                          </div>
                        )}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        )}

        {/* Chronological Live Thread & Extracted Commitment — Above Draft when active */}
        {sortedThreads.length > 0 && (
          <section
            id="case-thread"
            className="space-y-4 border-t border-black/[0.06] pt-6"
          >
            <div className="flex items-center justify-between">
              <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
                Live Thread &amp; Extracted Commitment
              </h2>
              <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
                {sortedThreads.length}
              </span>
            </div>

            <div className="divide-y divide-black/[0.06]">
              {sortedThreads.map((msg) => {
                const isInbound =
                  (msg.direction || "").toLowerCase() === "inbound";
                const isStakeholder =
                  isInbound &&
                  Boolean(caseDetail.owner_email) &&
                  msg.from_email?.toLowerCase() ===
                    caseDetail.owner_email?.toLowerCase();
                return (
                  <article
                    key={msg.id || msg.message_id}
                    className={`py-4 first:pt-0 last:pb-0 ${
                      isInbound
                        ? "border-l-2 border-l-[#5856D6] pl-3.5"
                        : ""
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span
                          className={`rounded px-2 py-0.5 text-[10px] font-semibold ${
                            isInbound
                              ? isStakeholder
                                ? "bg-[#FF9500]/12 text-[#B25000]"
                                : "bg-[#5856D6]/10 text-[#5856D6]"
                              : "bg-[#F5F5F7] text-[#6E6E73]"
                          }`}
                        >
                          {isInbound
                            ? isStakeholder
                              ? "Stakeholder"
                              : "Supplier"
                            : "Takt Agent"}
                        </span>
                        <span className="font-mono text-[11px] text-[#1D1D1F]">
                          {msg.from_email}
                        </span>
                        <span className="text-[#6E6E73]">→</span>
                        <span className="font-mono text-[11px] text-[#6E6E73]">
                          {msg.to_email}
                        </span>
                      </div>

                      <div className="flex items-center gap-3">
                        <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
                          {formatTimeAgo(msg.timestamp)}
                        </span>
                        {isInbound && (
                          <button
                            type="button"
                            onClick={() => handleDraftFollowUp(msg)}
                            className="inline-flex items-center gap-1 rounded-md bg-[#F5F5F7] px-3 py-1 text-[11px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF]"
                          >
                            <Reply className="h-3 w-3 text-[#6E6E73]" />
                            Reply
                          </button>
                        )}
                      </div>
                    </div>

                    {msg.subject && (
                      <div className="mt-2 font-display text-[13px] font-semibold text-[#1D1D1F]">
                        {msg.subject}
                      </div>
                    )}

                    <div className="mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-[#6E6E73]">
                      {msg.body}
                    </div>

                    {caseDetail.documents?.filter(
                      (doc) => doc.kind === (isInbound ? "received" : "sent") && doc.thread_id === msg.id
                    ).map((doc) => (
                      <DocumentLink key={doc.id} file={doc} recipient={isInbound ? msg.from_email : msg.to_email} />
                    ))}

                    {msg.parsed_update && (
                      <ExtractedCommitmentStrip update={msg.parsed_update} />
                    )}
                  </article>
                );
              })}
            </div>
          </section>
        )}

        {/* Inline Draft & Approval — Flat Hairline Section */}
        <section
          ref={composerRef}
          className="space-y-4 border-t border-black/[0.06] pt-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
              Draft &amp; Approval
            </h2>
            <div className="flex items-center gap-3">
              {!isClosedCase && (
                <button
                  type="button"
                  onClick={() => setRefineOpen((prev) => !prev)}
                  className="text-xs font-medium text-[#5856D6] hover:underline"
                >
                  {refineOpen ? "Hide instruction" : "Refine"}
                </button>
              )}
              <span className="text-[11px] font-medium text-[#6E6E73]">
                {isAutopilot ? "Autopilot" : "Human Approval"}
              </span>
            </div>
          </div>

          {isClosedCase && (
            <div className="rounded-lg border border-black/[0.06] bg-[#F5F5F7] px-4 py-3 text-xs text-[#6E6E73]">
              This case is{" "}
              <span className="font-semibold text-[#1D1D1F]">
                {humanizeStatus(caseDetail.status)}
              </span>
              . Composer actions are locked to prevent duplicate outreach.
            </div>
          )}

          {refineOpen && !isClosedCase && (
            <input
              type="text"
              value={customInstruction}
              onChange={(e) => setCustomInstruction(e.target.value)}
              placeholder="Instruction to refine draft (then click Regenerate)..."
              aria-label="Draft instruction"
              className="w-full rounded-md border border-black/[0.04] bg-[#F5F5F7] px-3 py-2 text-[13px] text-[#1D1D1F] placeholder:text-[#6E6E73]/80 transition-all focus:border-[#5856D6] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#5856D6]/12"
            />
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <label className="mb-1 block text-[11px] font-medium text-[#6E6E73]">
                To
              </label>
              <input
                type="text"
                disabled={isClosedCase}
                value={draftTo}
                onChange={(e) => {
                  draftDirtyRef.current = true;
                  setDraftTo(e.target.value);
                }}
                placeholder="recipient@supplier.example"
                className="w-full rounded-md border border-black/[0.04] bg-[#F5F5F7] px-3 py-2 font-mono text-xs text-[#1D1D1F] placeholder:text-[#6E6E73]/80 transition-all focus:border-[#5856D6] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#5856D6]/12 disabled:opacity-60"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-[#6E6E73]">
                Approver
              </label>
              <input
                type="text"
                disabled={isClosedCase}
                value={actor}
                onChange={(e) => {
                  draftDirtyRef.current = true;
                  setActor(e.target.value);
                }}
                placeholder="Approver"
                className="w-full rounded-md border border-black/[0.04] bg-[#F5F5F7] px-3 py-2 text-[13px] text-[#1D1D1F] placeholder:text-[#6E6E73]/80 transition-all focus:border-[#5856D6] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#5856D6]/12 disabled:opacity-60"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-medium text-[#6E6E73]">
              Subject
            </label>
            <input
              type="text"
              disabled={isClosedCase}
              value={draftSubject}
              onChange={(e) => {
                draftDirtyRef.current = true;
                setDraftSubject(e.target.value);
              }}
              placeholder="Subject"
              className="w-full rounded-md border border-black/[0.04] bg-[#F5F5F7] px-3 py-2 text-[13px] text-[#1D1D1F] placeholder:text-[#6E6E73]/80 transition-all focus:border-[#5856D6] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#5856D6]/12 disabled:opacity-60"
            />
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-medium text-[#6E6E73]">
              Message
            </label>
            {draftBody.includes("ERP schedule (") && (
              <p className="mb-2 text-xs text-[#1D8348]">
                The verified schedule below will be sent as an Excel attachment. The email will show only the summary.
              </p>
            )}
            <textarea
              ref={bodyTextareaRef}
              rows={6}
              disabled={isClosedCase}
              value={draftBody}
              onChange={(e) => {
                draftDirtyRef.current = true;
                setDraftBody(e.target.value);
              }}
              placeholder="Compose message..."
              className="w-full rounded-lg border border-black/[0.04] bg-[#F5F5F7] p-3 text-[13px] leading-relaxed text-[#1D1D1F] placeholder:text-[#6E6E73]/80 transition-all focus:border-[#5856D6] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#5856D6]/12 disabled:opacity-60"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            {confirmDismiss ? (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => handleStatusUpdate("dismissed")}
                  className="inline-flex items-center gap-2 rounded-md bg-[#FF3B30]/12 px-3 py-2 text-xs font-semibold text-[#D70015] transition-colors hover:bg-[#FF3B30]/20 disabled:opacity-50"
                >
                  {statusUpdating === "dismissed" && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  Confirm Dismiss
                </button>
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => setConfirmDismiss(false)}
                  className="rounded-md px-2 py-2 text-xs font-medium text-[#6E6E73] hover:text-[#1D1D1F]"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                disabled={isBusy || isClosedCase}
                onClick={() => setConfirmDismiss(true)}
                className="inline-flex items-center gap-2 rounded-md px-3 py-2 text-xs font-medium text-[#6E6E73] transition-colors hover:bg-[#F5F5F7] hover:text-[#1D1D1F] disabled:cursor-not-allowed disabled:opacity-45"
              >
                Dismiss
              </button>
            )}

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={isBusy || isClosedCase}
                onClick={() => {
                  void handleRegenerateDraft();
                }}
                className="inline-flex items-center gap-2 rounded-md bg-[#F5F5F7] px-3 py-2 text-xs font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] disabled:cursor-not-allowed disabled:opacity-45"
              >
                {regenerating && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                Regenerate
              </button>

              <button
                type="button"
                disabled={isBusy || isClosedCase || !draftBody.trim()}
                onClick={() => handleApprove(false)}
                className="inline-flex items-center gap-2 rounded-md bg-[#F5F5F7] px-3 py-2 text-xs font-medium text-[#6E6E73] transition-colors hover:bg-[#EAEAEF] hover:text-[#1D1D1F] disabled:cursor-not-allowed disabled:opacity-45"
              >
                {submittingMode === "log" && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                Approve Only
              </button>

              <button
                type="button"
                disabled={
                  isBusy || isClosedCase || !draftTo.trim() || !draftBody.trim()
                }
                onClick={() => handleApprove(true)}
                className="apple-pill-primary inline-flex items-center gap-2 px-4 py-2 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-45"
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

        {/* Audit Log — Flat Hairline Section */}
        {sortedAudit.length > 0 && (
          <section className="border-t border-black/[0.06] pt-4">
            <button
              type="button"
              onClick={() => setAuditOpen((prev) => !prev)}
              className="flex w-full items-center justify-between py-2 text-left transition-colors hover:text-[#1D1D1F]"
            >
              <div className="flex items-center gap-2 font-display text-[13px] font-medium text-[#6E6E73]">
                {auditOpen ? (
                  <ChevronDown className="h-3.5 w-3.5 text-[#6E6E73]" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5 text-[#6E6E73]" />
                )}
                <span>Audit Log</span>
              </div>
              <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
                {sortedAudit.length}
              </span>
            </button>

            {auditOpen && (
              <div className="mt-2 divide-y divide-black/[0.06]">
                {sortedAudit.map((entry) => {
                  const detailChips = formatAuditDetailChips(
                    entry.details || {}
                  );
                  return (
                    <div
                      key={entry.id}
                      className="flex flex-col justify-between gap-2 py-3 text-xs sm:flex-row sm:items-start"
                    >
                      <div className="min-w-0 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-[#1D1D1F]">
                            {humanizeActor(entry.actor)}
                          </span>
                          <span className="rounded bg-[#F5F5F7] px-2 py-0.5 text-[11px] font-medium text-[#424245]">
                            {humanizeAction(entry.action)}
                          </span>
                        </div>
                        {detailChips.length > 0 && (
                          <div className="flex flex-wrap gap-1.5">
                            {detailChips.map((chip, cIdx) => (
                              <span
                                key={`${chip.label}-${cIdx}`}
                                className="inline-flex items-center gap-1 rounded bg-[#F8F9FA] px-2 py-0.5 text-[11px] text-[#6E6E73]"
                              >
                                <span className="font-medium text-[#424245]">
                                  {chip.label}:
                                </span>
                                <span className="font-mono text-[#1D1D1F]">
                                  {chip.value}
                                </span>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                      <span className="shrink-0 font-mono text-[11px] tabular-nums text-[#6E6E73]">
                        {formatTimeAgo(entry.timestamp)}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        )}
      </div>
    </section>
  );
}

export default CaseWorkbench;
