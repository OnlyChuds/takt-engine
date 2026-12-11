"use client";

import React from "react";
import { ArrowRight, RefreshCw } from "lucide-react";
import { formatEur, formatNumber, formatTimeAgo } from "@/lib/api";
import type {
  DashboardData,
  ExecutiveBrief,
  StockSummaryItem,
} from "@/lib/types";

interface ExecutiveBriefViewProps {
  brief: ExecutiveBrief | null;
  dashboard: DashboardData | null;
  loading: boolean;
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
    return "bg-[#DC2626]";
  }
  if (norm.includes("high") || norm.includes("urgent")) {
    return "bg-[#D97706]";
  }
  if (norm.includes("medium")) {
    return "bg-[#2563EB]";
  }
  return "bg-[#6B7280]";
}

export function ExecutiveBriefView({
  brief,
  dashboard,
  loading,
  onRefreshBrief,
  onJumpToCase,
}: ExecutiveBriefViewProps) {
  const asOfDate = brief?.metrics?.as_of_date || dashboard?.as_of_date || "—";
  const atRiskCount =
    brief?.metrics?.at_risk_parts ?? dashboard?.at_risk_parts ?? null;
  const lineStopExposure =
    brief?.metrics?.line_stop_exposure_eur ?? dashboard?.line_stop_exposure_eur;
  const recoverableCash =
    brief?.metrics?.recoverable_eur ?? dashboard?.recoverable_eur;
  const spendAtRisk =
    brief?.metrics?.spend_at_risk_eur ?? dashboard?.spend_at_risk_eur;

  const stockRows = dashboard?.stock_summary ?? [];
  const priorities = brief?.line_down_priorities ?? [];
  const decisions = brief?.top_decisions ?? [];
  const recovery = brief?.commercial_recovery_summary;

  return (
    <div className="mx-auto max-w-5xl p-6">
      <article className="rounded-lg border border-[#E5E7EB] bg-white p-6 sm:p-8 space-y-8">
        {/* Memo Header */}
        <header className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-[#6B7280]">
              <span className="font-semibold uppercase tracking-wider text-[#111827]">
                Executive Supply Brief
              </span>
              <span>·</span>
              <span className="font-mono tabular-nums">As of {asOfDate}</span>
              {brief?.generated_at && (
                <>
                  <span>·</span>
                  <span>Updated {formatTimeAgo(brief.generated_at)}</span>
                </>
              )}
            </div>

            <button
              type="button"
              onClick={onRefreshBrief}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 text-xs font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6] disabled:cursor-not-allowed disabled:opacity-50 print:hidden"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 text-[#6B7280] ${
                  loading ? "animate-spin" : ""
                }`}
              />
              <span>{loading ? "Refreshing..." : "Refresh"}</span>
            </button>
          </div>

          {loading && !brief ? (
            <div className="space-y-2.5 pt-1">
              <div className="h-7 w-96 max-w-full animate-pulse rounded bg-[#F3F4F6]" />
              <div className="h-4 w-full max-w-2xl animate-pulse rounded bg-[#F3F4F6]" />
              <div className="h-4 w-5/6 max-w-xl animate-pulse rounded bg-[#F3F4F6]" />
            </div>
          ) : brief ? (
            <div className="space-y-2">
              <h1 className="text-xl font-semibold tracking-tight text-[#111827] sm:text-2xl">
                {brief.headline}
              </h1>
              <p className="max-w-4xl text-sm leading-relaxed text-[#4B5563]">
                {brief.executive_summary}
              </p>
            </div>
          ) : (
            <div className="space-y-1">
              <h1 className="text-lg font-semibold text-[#111827]">
                Executive brief not yet generated
              </h1>
              <p className="text-sm text-[#6B7280]">
                Generate a synthesis of line-stop exposure, stock cover
                divergence, and commercial recovery across all active cases.
              </p>
            </div>
          )}
        </header>

        {/* Flat 4-Column Executive KPI Bar */}
        <section className="grid grid-cols-2 lg:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-[#E5E7EB] border-y border-[#E5E7EB]">
          <div className="py-4 sm:pr-4">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
              At-Risk Components
            </div>
            <div
              className={`mt-1.5 font-mono text-2xl font-semibold tabular-nums ${
                atRiskCount != null && atRiskCount > 0
                  ? "text-[#DC2626]"
                  : "text-[#111827]"
              }`}
            >
              {atRiskCount ?? "—"}
            </div>
          </div>

          <div className="py-4 sm:px-4">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
              Line-Stop Exposure
            </div>
            <div className="mt-1.5 font-mono text-2xl font-semibold tabular-nums text-[#111827]">
              {formatEur(lineStopExposure)}
            </div>
          </div>

          <div className="py-4 sm:px-4">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
              Hard Recoverable Cash
            </div>
            <div className="mt-1.5 font-mono text-2xl font-semibold tabular-nums text-[#059669]">
              {formatEur(recoverableCash)}
            </div>
          </div>

          <div className="py-4 sm:pl-4">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
              Contract Spend at Risk
            </div>
            <div className="mt-1.5 font-mono text-2xl font-semibold tabular-nums text-[#111827]">
              {formatEur(spendAtRisk)}
            </div>
          </div>
        </section>

        {/* Section 1: Line-Down Priorities */}
        <section className="space-y-3">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-[#6B7280]">
              1. Line-Down Priorities
            </h2>
            <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
              {priorities.length} flagged
            </span>
          </div>

          {priorities.length === 0 ? (
            <div className="rounded-lg border border-dashed border-[#D1D5DB] bg-[#F8F9FA] px-4 py-5 text-xs text-[#6B7280]">
              {loading
                ? "Analyzing line-down priorities..."
                : "No immediate line-down priorities flagged in this brief."}
            </div>
          ) : (
            <ol className="divide-y divide-[#E5E7EB] overflow-hidden rounded-lg border border-[#E5E7EB]">
              {priorities.map((item, idx) => (
                <li key={`${item.case_id}-${item.part_or_shipment}-${idx}`}>
                  <button
                    type="button"
                    onClick={() => onJumpToCase(item.case_id)}
                    className="group flex w-full flex-col sm:flex-row sm:items-center justify-between gap-3 px-4 py-3.5 text-left transition-colors hover:bg-[#F8F9FA]"
                  >
                    <div className="flex items-start gap-3 min-w-0">
                      <span className="font-mono text-xs font-medium tabular-nums text-[#6B7280] pt-0.5">
                        {idx + 1}.
                      </span>
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-[#111827]">
                            {item.part_or_shipment}
                          </span>
                          <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[#4B5563]">
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${urgencyDotClass(
                                item.urgency
                              )}`}
                            />
                            {item.urgency}
                          </span>
                        </div>
                        <p className="text-xs text-[#111827]">
                          {item.recommended_option}
                        </p>
                        {item.trade_off && (
                          <p className="text-[11px] text-[#6B7280]">
                            Trade-off: {item.trade_off}
                          </p>
                        )}
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-4 pl-6 sm:pl-0">
                      <div className="text-right font-mono text-xs tabular-nums">
                        <span className="text-[#6B7280]">
                          ERP{" "}
                          {item.erp_cover_days != null
                            ? `${formatNumber(item.erp_cover_days)}d`
                            : "—"}
                        </span>
                        <span className="mx-1.5 text-[#6B7280]">→</span>
                        <span
                          className={`font-semibold ${
                            item.true_cover_days != null &&
                            item.erp_cover_days != null &&
                            item.true_cover_days < item.erp_cover_days
                              ? "text-[#DC2626]"
                              : "text-[#111827]"
                          }`}
                        >
                          {item.true_cover_days != null
                            ? `${formatNumber(item.true_cover_days)}d`
                            : "—"}
                        </span>
                      </div>
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-[#4B5563] group-hover:text-[#111827]">
                        <span>Open Case</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </span>
                    </div>
                  </button>
                </li>
              ))}
            </ol>
          )}
        </section>

        {/* Section 2: Stock Cover Truth Table */}
        <section className="space-y-3">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-[#6B7280]">
              2. Stock Cover Truth Table (ERP vs. True Cover)
            </h2>
            <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
              {stockRows.length} tracked materials
            </span>
          </div>

          {stockRows.length === 0 ? (
            <div className="rounded-lg border border-dashed border-[#D1D5DB] bg-[#F8F9FA] px-4 py-6 text-center text-xs text-[#6B7280]">
              No material stock records loaded yet. Sync the portal to populate
              coverage.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-[#E5E7EB]">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#E5E7EB] bg-[#F8F9FA] text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
                  <tr>
                    <th className="px-4 py-2.5">Material ID</th>
                    <th className="px-4 py-2.5">Description</th>
                    <th className="px-4 py-2.5 text-right">ERP Stock</th>
                    <th className="px-4 py-2.5 text-right">Safety Stock</th>
                    <th className="px-4 py-2.5 text-right">ERP Cover</th>
                    <th className="px-4 py-2.5 text-right">True Cover</th>
                    <th className="px-4 py-2.5 text-right">Case</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E5E7EB] bg-white">
                  {stockRows.map((row) => {
                    const coverDrop = isTrueCoverBelowErp(row);
                    const clickable = Boolean(row.case_id);
                    return (
                      <tr
                        key={row.material_id}
                        onClick={() => {
                          if (row.case_id) onJumpToCase(row.case_id);
                        }}
                        className={`transition-colors ${
                          clickable
                            ? "cursor-pointer hover:bg-[#F8F9FA]"
                            : ""
                        }`}
                      >
                        <td className="whitespace-nowrap px-4 py-2.5 font-mono font-medium text-[#111827]">
                          <span>{row.material_id}</span>
                          {row.abc_class && (
                            <span className="ml-2 text-[10px] text-[#6B7280]">
                              {row.abc_class}
                            </span>
                          )}
                        </td>
                        <td className="max-w-xs truncate px-4 py-2.5 text-[#4B5563]">
                          {row.description}
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right font-mono tabular-nums text-[#4B5563]">
                          {formatNumber(row.erp_stock)}
                          {row.uom ? (
                            <span className="ml-1 text-[10px] text-[#6B7280]">
                              {row.uom}
                            </span>
                          ) : null}
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right font-mono tabular-nums text-[#6B7280]">
                          {formatNumber(row.safety_stock)}
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right font-mono tabular-nums text-[#4B5563]">
                          {row.days_of_cover_erp != null
                            ? `${formatNumber(row.days_of_cover_erp)}d`
                            : "—"}
                        </td>
                        <td
                          className={`whitespace-nowrap px-4 py-2.5 text-right font-mono font-semibold tabular-nums ${
                            coverDrop ? "text-[#DC2626]" : "text-[#111827]"
                          }`}
                        >
                          {row.days_of_cover_true != null
                            ? `${formatNumber(row.days_of_cover_true)}d`
                            : "—"}
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right">
                          {row.case_id ? (
                            <span className="inline-flex items-center gap-1 font-medium text-[#111827]">
                              <span>Open</span>
                              <ArrowRight className="h-3 w-3" />
                            </span>
                          ) : (
                            <span className="text-[#059669]">OK</span>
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

        {/* Section 3 & 4: Top Decisions + Commercial Recovery */}
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
          <section className="space-y-3">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-[#6B7280]">
              3. Top Decisions Requiring Sign-Off
            </h2>

            {decisions.length === 0 ? (
              <div className="rounded-lg border border-dashed border-[#D1D5DB] bg-[#F8F9FA] px-4 py-5 text-xs text-[#6B7280]">
                No pending executive sign-offs listed.
              </div>
            ) : (
              <ol className="divide-y divide-[#E5E7EB] overflow-hidden rounded-lg border border-[#E5E7EB]">
                {decisions.map((decision, idx) => (
                  <li key={`${decision.case_id}-${decision.decision_title}-${idx}`}>
                    <button
                      type="button"
                      onClick={() => onJumpToCase(decision.case_id)}
                      className="group flex w-full items-start justify-between gap-3 px-4 py-3.5 text-left transition-colors hover:bg-[#F8F9FA]"
                    >
                      <div className="flex items-start gap-2.5 min-w-0">
                        <span className="font-mono text-xs font-medium tabular-nums text-[#6B7280] pt-0.5">
                          {idx + 1}.
                        </span>
                        <div className="space-y-1 min-w-0">
                          <div className="text-xs font-semibold text-[#111827]">
                            {decision.decision_title}
                          </div>
                          <div className="text-xs text-[#4B5563]">
                            {decision.recommendation}
                          </div>
                          {(decision.supplier_ask ||
                            decision.our_give ||
                            decision.validation_owner ||
                            decision.prerequisite) && (
                            <dl className="mt-1.5 grid grid-cols-1 gap-1 rounded border border-[#E5E7EB] bg-[#F8F9FA] px-2.5 py-2 text-[11px]">
                              {decision.supplier_ask && (
                                <div>
                                  <span className="font-medium text-[#6B7280]">
                                    Supplier Ask:{" "}
                                  </span>
                                  <span className="text-[#111827]">
                                    {decision.supplier_ask}
                                  </span>
                                </div>
                              )}
                              {decision.our_give && (
                                <div>
                                  <span className="font-medium text-[#6B7280]">
                                    Our Give:{" "}
                                  </span>
                                  <span className="text-[#059669]">
                                    {decision.our_give}
                                  </span>
                                </div>
                              )}
                              {(decision.validation_owner ||
                                decision.prerequisite) && (
                                <div>
                                  <span className="font-medium text-[#6B7280]">
                                    Pre-check:{" "}
                                  </span>
                                  <span className="text-[#4B5563]">
                                    {[
                                      decision.validation_owner,
                                      decision.prerequisite,
                                    ]
                                      .filter(Boolean)
                                      .join(" — ")}
                                  </span>
                                </div>
                              )}
                            </dl>
                          )}
                          <div className="text-[11px] text-[#6B7280]">
                            Owner: {decision.owner || "Unassigned"} ·{" "}
                            <span className="font-mono">{decision.case_id}</span>
                          </div>
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-col items-end gap-1">
                        <span className="font-mono text-xs font-semibold tabular-nums text-[#111827]">
                          {formatEur(decision.impact_eur)}
                        </span>
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#4B5563] group-hover:text-[#111827]">
                          Open Case <ArrowRight className="h-3 w-3" />
                        </span>
                      </div>
                    </button>
                  </li>
                ))}
              </ol>
            )}
          </section>

          <section className="space-y-3">
            <div className="flex items-baseline justify-between gap-2">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-[#6B7280]">
                4. Commercial Recovery Breakdown
              </h2>
              <span className="font-mono text-xs font-semibold tabular-nums text-[#059669]">
                {formatEur(recovery?.total_recoverable_eur ?? recoverableCash)}
              </span>
            </div>

            {!recovery || recovery.breakdown.length === 0 ? (
              <div className="rounded-lg border border-dashed border-[#D1D5DB] bg-[#F8F9FA] px-4 py-5 text-xs text-[#6B7280]">
                No commercial recovery breakdown rows available yet.
              </div>
            ) : (
              <div className="divide-y divide-[#E5E7EB] overflow-hidden rounded-lg border border-[#E5E7EB]">
                {recovery.breakdown.map((row, idx) => (
                  <div
                    key={`${row.category}-${idx}`}
                    className="flex items-start justify-between gap-4 px-4 py-3.5"
                  >
                    <div className="space-y-0.5 min-w-0">
                      <div className="text-xs font-semibold text-[#111827]">
                        {row.category}
                      </div>
                      <div className="text-xs text-[#4B5563]">{row.action}</div>
                    </div>
                    <div className="shrink-0 font-mono text-xs font-semibold tabular-nums text-[#059669]">
                      {formatEur(row.amount_eur)}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </article>
    </div>
  );
}
