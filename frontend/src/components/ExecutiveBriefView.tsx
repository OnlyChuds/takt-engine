"use client";

import React from "react";
import { ArrowRight, FileText, RefreshCw } from "lucide-react";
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
    return "bg-[#0071E3]";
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
    <div className="mx-auto max-w-5xl px-6 py-8">
      <article className="apple-card space-y-8 p-8 sm:p-10">
        {/* Memo Header */}
        <header className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-[#6E6E73]">
              <span className="font-semibold uppercase tracking-[0.06em] text-[#0071E3]">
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
              className="inline-flex items-center gap-1.5 rounded-full bg-[#F5F5F7] px-3.5 py-1.5 text-xs font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] disabled:cursor-not-allowed disabled:opacity-50 print:hidden"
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
            <div className="space-y-2.5 pt-1">
              <div className="h-8 w-96 max-w-full animate-pulse rounded-xl bg-[#F5F5F7]" />
              <div className="h-4 w-full max-w-2xl animate-pulse rounded-lg bg-[#F5F5F7]" />
              <div className="h-4 w-5/6 max-w-xl animate-pulse rounded-lg bg-[#F5F5F7]" />
            </div>
          ) : brief ? (
            <div className="space-y-2.5">
              <h1 className="text-[28px] font-semibold leading-[1.14] tracking-[-0.025em] text-[#1D1D1F] sm:text-[32px]">
                {brief.headline}
              </h1>
              <p className="max-w-4xl text-[15px] leading-relaxed text-[#6E6E73]">
                {brief.executive_summary}
              </p>
            </div>
          ) : (
            <div className="flex flex-col justify-between gap-4 rounded-2xl bg-[#F5F5F7] p-5 sm:flex-row sm:items-center">
              <div className="flex items-start gap-3.5">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-white text-[#0071E3] shadow-sm">
                  <FileText className="h-5 w-5" />
                </div>
                <div className="space-y-1">
                  <h1 className="text-[19px] font-semibold tracking-[-0.02em] text-[#1D1D1F]">
                    Executive brief ready when you are
                  </h1>
                  <p className="max-w-2xl text-[13px] leading-relaxed text-[#6E6E73]">
                    {briefError
                      ? "Configure GEMINI_API_KEY in .env and sync your portal to synthesize line-stop priorities, stock cover divergence, and commercial recovery."
                      : "Generate a synthesis of line-stop exposure, stock cover divergence, and commercial recovery across all active cases."}
                  </p>
                </div>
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

        {/* Bento 4-Column KPI Wells */}
        <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="rounded-2xl bg-[#F5F5F7] px-5 py-4">
            <div className="text-[12px] font-medium tracking-[-0.005em] text-[#6E6E73]">
              At-Risk Components
            </div>
            <div
              className={`mt-1.5 font-mono text-[26px] font-semibold tracking-[-0.02em] tabular-nums ${
                atRiskCount != null && atRiskCount > 0
                  ? "text-[#D70015]"
                  : "text-[#1D1D1F]"
              }`}
            >
              {atRiskCount ?? "—"}
            </div>
          </div>

          <div className="rounded-2xl bg-[#F5F5F7] px-5 py-4">
            <div className="text-[12px] font-medium tracking-[-0.005em] text-[#6E6E73]">
              Line-Stop Exposure
            </div>
            <div className="mt-1.5 font-mono text-[26px] font-semibold tracking-[-0.02em] tabular-nums text-[#1D1D1F]">
              {formatEur(lineStopExposure)}
            </div>
          </div>

          <div className="rounded-2xl bg-[#F5F5F7] px-5 py-4">
            <div className="text-[12px] font-medium tracking-[-0.005em] text-[#6E6E73]">
              Hard Recoverable Cash
            </div>
            <div className="mt-1.5 font-mono text-[26px] font-semibold tracking-[-0.02em] tabular-nums text-[#1D8348]">
              {formatEur(recoverableCash)}
            </div>
          </div>

          <div className="rounded-2xl bg-[#F5F5F7] px-5 py-4">
            <div className="text-[12px] font-medium tracking-[-0.005em] text-[#6E6E73]">
              Contract Spend at Risk
            </div>
            <div className="mt-1.5 font-mono text-[26px] font-semibold tracking-[-0.02em] tabular-nums text-[#1D1D1F]">
              {formatEur(spendAtRisk)}
            </div>
          </div>
        </section>

        {/* Section 1: Line-Down Priorities */}
        <section className="space-y-3">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-[0.05em] text-[#6E6E73]">
              1. Line-Down Priorities
            </h2>
            <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
              {priorities.length} flagged
            </span>
          </div>

          {priorities.length === 0 ? (
            <div className="rounded-2xl bg-[#F5F5F7] px-5 py-5 text-xs text-[#6E6E73]">
              {loading
                ? "Analyzing line-down priorities..."
                : "No immediate line-down priorities flagged yet."}
            </div>
          ) : (
            <ol className="divide-y divide-black/[0.06] overflow-hidden rounded-2xl border border-black/[0.06]">
              {priorities.map((item, idx) => (
                <li key={`${item.case_id}-${item.part_or_shipment}-${idx}`}>
                  <button
                    type="button"
                    onClick={() => onJumpToCase(item.case_id)}
                    className="group flex w-full flex-col justify-between gap-3 px-5 py-4 text-left transition-colors hover:bg-[#F5F5F7] sm:flex-row sm:items-center"
                  >
                    <div className="flex min-w-0 items-start gap-3">
                      <span className="pt-0.5 font-mono text-xs font-medium tabular-nums text-[#6E6E73]">
                        {idx + 1}.
                      </span>
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-[13px] font-semibold text-[#1D1D1F]">
                            {item.part_or_shipment}
                          </span>
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-[#F5F5F7] px-2 py-0.5 text-[11px] font-medium text-[#6E6E73]">
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${urgencyDotClass(
                                item.urgency
                              )}`}
                            />
                            {item.urgency}
                          </span>
                        </div>
                        <p className="text-[13px] text-[#1D1D1F]">
                          {item.recommended_option}
                        </p>
                        {item.trade_off && (
                          <p className="text-xs text-[#6E6E73]">
                            Trade-off: {item.trade_off}
                          </p>
                        )}
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-4 pl-6 sm:pl-0">
                      <div className="text-right font-mono text-xs tabular-nums">
                        <span className="text-[#6E6E73]">
                          ERP{" "}
                          {item.erp_cover_days != null
                            ? `${formatNumber(item.erp_cover_days)}d`
                            : "—"}
                        </span>
                        <span className="mx-1.5 text-[#6E6E73]">→</span>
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
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-[#0071E3] group-hover:underline">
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
            <h2 className="text-xs font-semibold uppercase tracking-[0.05em] text-[#6E6E73]">
              2. Stock Cover Truth Table (ERP vs. True Cover)
            </h2>
            <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
              {stockRows.length} tracked materials
            </span>
          </div>

          {stockRows.length === 0 ? (
            <div className="rounded-2xl bg-[#F5F5F7] px-5 py-5 text-xs text-[#6E6E73]">
              No material stock records loaded yet. Sync the portal to populate
              coverage.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-2xl border border-black/[0.06]">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-black/[0.06] bg-[#F5F5F7]/80 text-[11px] font-semibold uppercase tracking-wider text-[#6E6E73]">
                  <tr>
                    <th className="px-4 py-3">Material ID</th>
                    <th className="px-4 py-3">Description</th>
                    <th className="px-4 py-3 text-right">ERP Stock</th>
                    <th className="px-4 py-3 text-right">Safety Stock</th>
                    <th className="px-4 py-3 text-right">ERP Cover</th>
                    <th className="px-4 py-3 text-right">True Cover</th>
                    <th className="px-4 py-3 text-right">Case</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-black/[0.05] bg-white">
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
                          clickable ? "cursor-pointer hover:bg-[#F5F5F7]" : ""
                        }`}
                      >
                        <td className="whitespace-nowrap px-4 py-3.5 font-mono font-semibold text-[#1D1D1F]">
                          <span>{row.material_id}</span>
                          {row.abc_class && (
                            <span className="ml-2 text-[10px] font-normal text-[#6E6E73]">
                              {row.abc_class}
                            </span>
                          )}
                        </td>
                        <td className="max-w-xs truncate px-4 py-3.5 text-[#6E6E73]">
                          {row.description}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono tabular-nums text-[#6E6E73]">
                          {formatNumber(row.erp_stock)}
                          {row.uom ? (
                            <span className="ml-1 text-[10px] text-[#6E6E73]">
                              {row.uom}
                            </span>
                          ) : null}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono tabular-nums text-[#6E6E73]">
                          {formatNumber(row.safety_stock)}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono tabular-nums text-[#6E6E73]">
                          {row.days_of_cover_erp != null
                            ? `${formatNumber(row.days_of_cover_erp)}d`
                            : "—"}
                        </td>
                        <td
                          className={`whitespace-nowrap px-4 py-3.5 text-right font-mono font-semibold tabular-nums ${
                            coverDrop ? "text-[#D70015]" : "text-[#1D1D1F]"
                          }`}
                        >
                          {row.days_of_cover_true != null
                            ? `${formatNumber(row.days_of_cover_true)}d`
                            : "—"}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3.5 text-right">
                          {row.case_id ? (
                            <span className="inline-flex items-center gap-1 font-medium text-[#0071E3]">
                              <span>Open</span>
                              <ArrowRight className="h-3 w-3" />
                            </span>
                          ) : (
                            <span className="font-medium text-[#1D8348]">
                              OK
                            </span>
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
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <section className="space-y-3">
            <h2 className="text-xs font-semibold uppercase tracking-[0.05em] text-[#6E6E73]">
              3. Top Decisions Requiring Sign-Off
            </h2>

            {decisions.length === 0 ? (
              <div className="rounded-2xl bg-[#F5F5F7] px-5 py-5 text-xs text-[#6E6E73]">
                No pending executive sign-offs listed.
              </div>
            ) : (
              <ol className="divide-y divide-black/[0.06] overflow-hidden rounded-2xl border border-black/[0.06]">
                {decisions.map((decision, idx) => (
                  <li
                    key={`${decision.case_id}-${decision.decision_title}-${idx}`}
                  >
                    <button
                      type="button"
                      onClick={() => onJumpToCase(decision.case_id)}
                      className="group flex w-full items-start justify-between gap-3 px-5 py-4 text-left transition-colors hover:bg-[#F5F5F7]"
                    >
                      <div className="flex min-w-0 items-start gap-2.5">
                        <span className="pt-0.5 font-mono text-xs font-medium tabular-nums text-[#6E6E73]">
                          {idx + 1}.
                        </span>
                        <div className="min-w-0 space-y-1.5">
                          <div className="text-[13px] font-semibold text-[#1D1D1F]">
                            {decision.decision_title}
                          </div>
                          <div className="text-xs leading-relaxed text-[#6E6E73]">
                            {decision.recommendation}
                          </div>
                          {(decision.supplier_ask ||
                            decision.our_give ||
                            decision.validation_owner ||
                            decision.prerequisite) && (
                            <dl className="mt-2 grid grid-cols-1 gap-1.5 rounded-xl bg-[#F5F5F7] px-3 py-2.5 text-[11px]">
                              {decision.supplier_ask && (
                                <div>
                                  <span className="font-medium text-[#6E6E73]">
                                    Supplier Ask:{" "}
                                  </span>
                                  <span className="text-[#1D1D1F]">
                                    {decision.supplier_ask}
                                  </span>
                                </div>
                              )}
                              {decision.our_give && (
                                <div>
                                  <span className="font-medium text-[#6E6E73]">
                                    Our Give:{" "}
                                  </span>
                                  <span className="text-[#1D8348]">
                                    {decision.our_give}
                                  </span>
                                </div>
                              )}
                              {(decision.validation_owner ||
                                decision.prerequisite) && (
                                <div>
                                  <span className="font-medium text-[#6E6E73]">
                                    Pre-check:{" "}
                                  </span>
                                  <span className="text-[#6E6E73]">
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
                          <div className="text-[11px] text-[#6E6E73]">
                            Owner: {decision.owner || "Unassigned"} ·{" "}
                            <span className="font-mono">
                              {decision.case_id}
                            </span>
                          </div>
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-col items-end gap-1">
                        <span className="font-mono text-xs font-semibold tabular-nums text-[#1D1D1F]">
                          {formatEur(decision.impact_eur)}
                        </span>
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#0071E3] group-hover:underline">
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
              <h2 className="text-xs font-semibold uppercase tracking-[0.05em] text-[#6E6E73]">
                4. Commercial Recovery Breakdown
              </h2>
              <span className="font-mono text-xs font-semibold tabular-nums text-[#1D8348]">
                {formatEur(recovery?.total_recoverable_eur ?? recoverableCash)}
              </span>
            </div>

            {!recovery || recovery.breakdown.length === 0 ? (
              <div className="rounded-2xl bg-[#F5F5F7] px-5 py-5 text-xs text-[#6E6E73]">
                No commercial recovery breakdown rows available yet.
              </div>
            ) : (
              <div className="divide-y divide-black/[0.06] overflow-hidden rounded-2xl border border-black/[0.06]">
                {recovery.breakdown.map((row, idx) => (
                  <div
                    key={`${row.category}-${idx}`}
                    className="flex items-start justify-between gap-4 px-5 py-4"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="text-[13px] font-semibold text-[#1D1D1F]">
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
            )}
          </section>
        </div>
      </article>
    </div>
  );
}
