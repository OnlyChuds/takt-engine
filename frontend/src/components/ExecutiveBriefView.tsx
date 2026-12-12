"use client";

import React from "react";
import { ArrowRight, RefreshCw } from "lucide-react";
import { formatEur, formatNumber, formatTimeAgo } from "@/lib/api";
import { humanizeUrgency } from "@/lib/format";
import type {
  DashboardData,
  ExecutiveBrief,
  StockSummaryItem,
} from "@/lib/types";

interface ExecutiveBriefViewProps {
  brief: ExecutiveBrief | null;
  dashboard: DashboardData | null;
  loading: boolean;
  briefError?: string | null;
  onRefreshBrief: () => void;
  onJumpToCase: (caseId: string) => void;
}

function isTrueCoverBelowErp(row: StockSummaryItem): boolean {
  return (
    row.days_of_cover_true != null &&
    row.days_of_cover_erp != null &&
    row.days_of_cover_true < row.days_of_cover_erp
  );
}

function urgencyDotClass(urgency: string): string {
  const norm = (urgency || "").toLowerCase();
  if (norm.includes("critical") || norm.includes("immediate")) {
    return "bg-[#FF3B30]";
  }
  if (norm.includes("high") || norm.includes("urgent")) {
    return "bg-[#FF9500]";
  }
  if (norm.includes("medium")) {
    return "bg-[#5856D6]";
  }
  return "bg-[#AEAEB2]";
}

export function ExecutiveBriefView({
  brief,
  dashboard,
  loading,
  briefError = null,
  onRefreshBrief,
  onJumpToCase,
}: ExecutiveBriefViewProps) {
  const asOfDate = dashboard?.as_of_date || brief?.metrics?.as_of_date || "—";
  const atRiskCount =
    dashboard?.at_risk_parts ?? brief?.metrics?.at_risk_parts ?? null;
  const lineStopExposure =
    dashboard?.line_stop_exposure_eur ?? brief?.metrics?.line_stop_exposure_eur;
  const recoverableCash =
    dashboard?.recoverable_eur ?? brief?.metrics?.recoverable_eur;
  const spendAtRisk =
    dashboard?.spend_at_risk_eur ?? brief?.metrics?.spend_at_risk_eur;

  const stockRows = dashboard?.stock_summary ?? [];
  const priorities = brief?.line_down_priorities ?? [];
  const decisions = brief?.top_decisions ?? [];
  const recovery = brief?.commercial_recovery_summary;

  return (
    <div className="mx-auto max-w-5xl space-y-6 px-6 py-6">
      {/* Open Canvas Header (No Giant Outer Wrapper Card) */}
      <header className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-xs text-[#6E6E73]">
            <span className="font-display font-semibold text-[#5856D6]">
              Executive Brief
            </span>
            <span>·</span>
            <span className="font-mono tabular-nums">{asOfDate}</span>
            {brief?.generated_at && (
              <>
                <span>·</span>
                <span>{formatTimeAgo(brief.generated_at)}</span>
              </>
            )}
            {brief?.cached && (
              <>
                <span>·</span>
                <button
                  type="button"
                  onClick={onRefreshBrief}
                  disabled={loading}
                  className="rounded bg-[#F5F5F7] px-2 py-0.5 text-[11px] font-medium text-[#5856D6] transition-colors hover:bg-[#5856D6]/10 disabled:opacity-50"
                >
                  Cached · Refresh
                </button>
              </>
            )}
          </div>

          <button
            type="button"
            onClick={onRefreshBrief}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-md bg-white px-3 py-2 text-xs font-medium text-[#1D1D1F] shadow-sm ring-1 ring-black/[0.06] transition-colors hover:bg-[#F5F5F7] disabled:cursor-not-allowed disabled:opacity-50 print:hidden"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 text-[#6E6E73] ${
                loading ? "animate-spin" : ""
              }`}
            />
            <span>{loading ? "Refreshing..." : "Refresh"}</span>
          </button>
        </div>

        {loading && !brief ? (
          <div className="space-y-3 pt-1">
            <div className="h-8 w-96 max-w-full animate-pulse rounded-lg bg-white" />
            <div className="h-4 w-full max-w-2xl animate-pulse rounded-md bg-white" />
          </div>
        ) : brief ? (
          <div className="space-y-2">
            <h1 className="font-display text-[24px] font-semibold leading-tight tracking-[-0.025em] text-[#1D1D1F]">
              {brief.headline}
            </h1>
            <p className="max-w-4xl text-[15px] leading-relaxed text-[#6E6E73]">
              {brief.executive_summary}
            </p>
          </div>
        ) : (
          <div className="apple-card flex flex-col justify-between gap-4 px-6 py-4 sm:flex-row sm:items-center">
            <div className="space-y-1">
              <h1 className="font-display text-[24px] font-semibold leading-tight tracking-[-0.025em] text-[#1D1D1F]">
                Executive Brief Unavailable
              </h1>
              <p className="max-w-2xl text-[13px] text-[#6E6E73]">
                {briefError
                  ? briefError
                  : "Generate an executive synthesis across all active cases."}
              </p>
            </div>
            <button
              type="button"
              onClick={onRefreshBrief}
              disabled={loading}
              className="apple-pill-primary shrink-0 px-4 py-2 text-xs font-medium"
            >
              Generate Brief
            </button>
          </div>
        )}
      </header>

      {/* Single-Level 4-Card KPI Strip */}
      <section className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div className="apple-card px-5 py-4">
          <div className="font-display text-[12px] font-medium text-[#6E6E73]">
            At-Risk Parts
          </div>
          <div
            className={`mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums ${
              atRiskCount != null && atRiskCount > 0
                ? "text-[#D70015]"
                : "text-[#1D1D1F]"
            }`}
          >
            {atRiskCount ?? "—"}
          </div>
        </div>

        <div className="apple-card px-5 py-4">
          <div className="font-display text-[12px] font-medium text-[#6E6E73]">
            Line-Stop Exposure
          </div>
          <div className="mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums text-[#1D1D1F]">
            {formatEur(lineStopExposure)}
          </div>
        </div>

        <div className="apple-card px-5 py-4">
          <div className="font-display text-[12px] font-medium text-[#6E6E73]">
            Estimated claims
          </div>
          <div className="mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums text-[#1D8348]">
            {formatEur(recoverableCash)}
          </div>
        </div>

        <div className="apple-card px-5 py-4">
          <div className="font-display text-[12px] font-medium text-[#6E6E73]">
            Spend at Risk
          </div>
          <div className="mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums text-[#1D1D1F]">
            {formatEur(spendAtRisk)}
          </div>
        </div>
      </section>

      {/* Line-Down Priorities (shown when populated or loading) */}
      {(loading || priorities.length > 0) && (
        <section className="space-y-3">
          <div className="flex items-baseline justify-between gap-2 px-1">
            <h2 className="font-display text-[15px] font-semibold text-[#1D1D1F]">
              Line-Down Priorities
            </h2>
            <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
              {priorities.length}
            </span>
          </div>

          {loading && priorities.length === 0 ? (
            <div className="apple-card px-5 py-4 text-xs text-[#6E6E73]">
              Analyzing priorities...
            </div>
          ) : (
            <ol className="apple-card divide-y divide-black/[0.06] overflow-hidden">
              {priorities.map((item, idx) => (
                <li key={`${item.case_id}-${item.part_or_shipment}-${idx}`}>
                  <button
                    type="button"
                    onClick={() => onJumpToCase(item.case_id)}
                    className="group flex w-full flex-col justify-between gap-3 px-5 py-4 text-left transition-colors hover:bg-[#F5F5F7] sm:flex-row sm:items-center"
                  >
                    <div className="flex min-w-0 items-start gap-3">
                      <span className="pt-1 font-mono text-xs font-medium tabular-nums text-[#6E6E73]">
                        {idx + 1}.
                      </span>
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-[13px] font-semibold text-[#1D1D1F]">
                            {item.part_or_shipment}
                          </span>
                          <span className="inline-flex items-center gap-2 rounded bg-[#F5F5F7] px-2 py-0.5 text-[11px] font-medium text-[#6E6E73]">
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${urgencyDotClass(
                                item.urgency
                              )}`}
                            />
                            {humanizeUrgency(item.urgency)}
                          </span>
                        </div>
                        <p className="text-[13px] text-[#1D1D1F]">
                          {item.recommended_option}
                        </p>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-4 pl-6 sm:pl-0">
                      <div className="text-right font-mono text-xs tabular-nums">
                        <span className="text-[#6E6E73]">
                          {item.erp_cover_days != null
                            ? `${formatNumber(item.erp_cover_days)}d`
                            : "—"}
                        </span>
                        <span className="mx-2 text-[#6E6E73]">→</span>
                        <span
                          className={`font-semibold ${
                            item.true_cover_days != null &&
                            item.erp_cover_days != null &&
                            item.true_cover_days < item.erp_cover_days
                              ? "text-[#D70015]"
                              : "text-[#1D1D1F]"
                          }`}
                        >
                          {item.true_cover_days != null
                            ? `${formatNumber(item.true_cover_days)}d`
                            : "—"}
                        </span>
                      </div>
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-[#5856D6] group-hover:underline">
                        <span>Open</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </span>
                    </div>
                  </button>
                </li>
              ))}
            </ol>
          )}
        </section>
      )}

      {/* Single-Level 5-Column Stock Cover Truth Table */}
      <section className="space-y-3">
        <div className="flex items-baseline justify-between gap-2 px-1">
          <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
            Stock Cover Truth
          </h2>
          <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
            {stockRows.length}
          </span>
        </div>

        {stockRows.length === 0 ? (
          <div className="apple-card px-5 py-6 text-center text-xs text-[#6E6E73]">
            No stock records loaded.
          </div>
        ) : (
          <div className="apple-card overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-black/[0.06] bg-[#F5F5F7]/70 font-display text-[12px] font-semibold text-[#6E6E73]">
                <tr>
                  <th className="px-5 py-3">Material</th>
                  <th className="px-5 py-3">Description</th>
                  <th className="px-5 py-3 text-right">ERP Cover</th>
                  <th className="px-5 py-3 text-right">True Cover</th>
                  <th className="px-5 py-3 text-right">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-black/[0.05] bg-white">
                {stockRows.map((row) => {
                  const coverDrop = isTrueCoverBelowErp(row);
                  const clickable = Boolean(row.case_id);
                  return (
                    <tr
                      key={row.material_id}
                      tabIndex={clickable ? 0 : undefined}
                      onClick={() => {
                        if (row.case_id) onJumpToCase(row.case_id);
                      }}
                      onKeyDown={(e) => {
                        if (
                          clickable &&
                          (e.key === "Enter" || e.key === " ")
                        ) {
                          e.preventDefault();
                          if (row.case_id) onJumpToCase(row.case_id);
                        }
                      }}
                      className={`transition-colors ${
                        clickable
                          ? "cursor-pointer hover:bg-[#F5F5F7] focus-visible:bg-[#5856D6]/[0.06] focus-visible:outline-none"
                          : ""
                      }`}
                    >
                      <td className="whitespace-nowrap px-5 py-3 font-mono font-semibold text-[#1D1D1F]">
                        {row.material_id}
                      </td>
                      <td className="px-5 py-3 text-[#6E6E73]">
                        {row.description}
                      </td>
                      <td className="whitespace-nowrap px-5 py-3 text-right font-mono tabular-nums text-[#6E6E73]">
                        {row.days_of_cover_erp != null
                          ? `${formatNumber(row.days_of_cover_erp)}d`
                          : "—"}
                      </td>
                      <td
                        className={`whitespace-nowrap px-5 py-3 text-right font-mono font-semibold tabular-nums ${
                          coverDrop ? "text-[#D70015]" : "text-[#1D1D1F]"
                        }`}
                      >
                        {row.days_of_cover_true != null
                          ? `${formatNumber(row.days_of_cover_true)}d`
                          : "—"}
                      </td>
                      <td className="whitespace-nowrap px-5 py-3 text-right">
                        {row.case_id ? (
                          <span className="inline-flex items-center gap-1 font-medium text-[#5856D6]">
                            <span>Open</span>
                            <ArrowRight className="h-3 w-3" />
                          </span>
                        ) : (
                          <span className="font-medium text-[#1D8348]">OK</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Top Decisions + Commercial Recovery (shown when populated) */}
      {(decisions.length > 0 || (recovery && recovery.breakdown.length > 0)) && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          {decisions.length > 0 && (
            <section className="space-y-3">
              <h2 className="px-1 font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
                Decisions Requiring Sign-Off
              </h2>

              <ol className="apple-card divide-y divide-black/[0.06] overflow-hidden">
                {decisions.map((decision, idx) => (
                  <li
                    key={`${decision.case_id}-${decision.decision_title}-${idx}`}
                  >
                    <button
                      type="button"
                      onClick={() => onJumpToCase(decision.case_id)}
                      className="group flex w-full items-start justify-between gap-3 px-5 py-4 text-left transition-colors hover:bg-[#F5F5F7]"
                    >
                      <div className="flex min-w-0 items-start gap-3">
                        <span className="pt-1 font-mono text-xs font-medium tabular-nums text-[#6E6E73]">
                          {idx + 1}.
                        </span>
                        <div className="min-w-0 space-y-2">
                          <div className="font-display text-[14px] font-semibold text-[#1D1D1F]">
                            {decision.decision_title}
                          </div>
                          <div className="text-xs leading-relaxed text-[#6E6E73]">
                            {decision.recommendation}
                          </div>
                          {(decision.supplier_ask ||
                            decision.our_give ||
                            decision.validation_owner ||
                            decision.prerequisite) && (
                            <dl className="mt-2 space-y-1 text-[11px]">
                              {decision.supplier_ask && (
                                <div>
                                  <span className="font-medium text-[#6E6E73]">
                                    Ask:{" "}
                                  </span>
                                  <span className="text-[#1D1D1F]">
                                    {decision.supplier_ask}
                                  </span>
                                </div>
                              )}
                              {decision.our_give && (
                                <div>
                                  <span className="font-medium text-[#6E6E73]">
                                    Give:{" "}
                                  </span>
                                  <span className="text-[#1D8348]">
                                    {decision.our_give}
                                  </span>
                                </div>
                              )}
                              {decision.validation_owner && (
                                <div>
                                  <span className="font-medium text-[#6E6E73]">
                                    Validation Owner:{" "}
                                  </span>
                                  <span className="text-[#1D1D1F]">
                                    {decision.validation_owner}
                                  </span>
                                </div>
                              )}
                              {decision.prerequisite && (
                                <div>
                                  <span className="font-medium text-[#6E6E73]">
                                    Prerequisite:{" "}
                                  </span>
                                  <span className="text-[#6E6E73]">
                                    {decision.prerequisite}
                                  </span>
                                </div>
                              )}
                            </dl>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-col items-end gap-1">
                        <span className="font-mono text-xs font-semibold tabular-nums text-[#1D1D1F]">
                          {formatEur(decision.impact_eur)}
                        </span>
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#5856D6] group-hover:underline">
                          Open <ArrowRight className="h-3 w-3" />
                        </span>
                      </div>
                    </button>
                  </li>
                ))}
              </ol>
            </section>
          )}

          {recovery && recovery.breakdown.length > 0 && (
            <section className="space-y-3">
              <div className="flex items-baseline justify-between gap-2 px-1">
                <h2 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
                  Open commercial claims
                </h2>
                <span className="font-mono text-xs font-semibold tabular-nums text-[#1D8348]">
                  {formatEur(recovery.total_recoverable_eur ?? recoverableCash)}
                </span>
              </div>

              <div className="apple-card divide-y divide-black/[0.06] overflow-hidden">
                {recovery.breakdown.map((row, idx) => (
                  <div
                    key={`${row.category}-${idx}`}
                    className="flex items-start justify-between gap-4 px-5 py-4"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="font-display text-[14px] font-semibold text-[#1D1D1F]">
                        {row.category}
                      </div>
                      <div className="text-xs text-[#6E6E73]">{row.action}</div>
                    </div>
                    <div className="shrink-0 font-mono text-xs font-semibold tabular-nums text-[#1D8348]">
                      {formatEur(row.amount_eur)}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
