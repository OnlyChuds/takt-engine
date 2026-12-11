"use client";

import React, { useMemo } from "react";
import { Search, X } from "lucide-react";
import { formatEur, formatNumber } from "@/lib/api";
import type { CaseSummary } from "@/lib/types";

export interface PriorityQueueProps {
  cases: CaseSummary[];
  selectedCaseId: string | null;
  onSelectCase: (caseId: string) => void;
  typeFilter: string;
  onTypeFilterChange: (val: string) => void;
  statusFilter: string;
  onStatusFilterChange: (val: string) => void;
  searchQuery: string;
  onSearchQueryChange: (val: string) => void;
}

const CATEGORY_TABS: Array<{ key: string; label: string }> = [
  { key: "all", label: "All" },
  { key: "line_stop_risk", label: "Line-Stop" },
  { key: "erp_governance", label: "ERP Gov" },
  { key: "execution_gap", label: "Exec Gap" },
  { key: "commercial_leakage", label: "Leakage" },
];

const STATUS_OPTIONS: Array<{ key: string; label: string }> = [
  { key: "all", label: "All Status" },
  { key: "active", label: "Active" },
  { key: "open", label: "Open" },
  { key: "resolved", label: "Resolved" },
];

function matchesStatusFilter(status: string, filter: string): boolean {
  const s = (status || "").toLowerCase();
  if (filter === "all" || !filter) return true;
  if (filter === "active") return s === "agent_sent" || s === "reply_received";
  if (filter === "open") return s === "open" || s === "awaiting_approval";
  if (filter === "resolved") {
    return s === "resolved" || s === "approved" || s === "dismissed";
  }
  return s === filter.toLowerCase();
}

function matchesSearch(c: CaseSummary, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const fields = [
    c.case_id,
    c.title,
    c.summary,
    c.supplier_id,
    c.supplier_name,
    c.material_id,
    c.po_number,
    c.owner_name,
    c.impact_label,
    c.case_type,
  ];
  return fields.some((f) => (f ? f.toLowerCase().includes(q) : false));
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

function formatStatusLabel(status: string): { label: string; toneClass: string } {
  const s = (status || "").toLowerCase();
  switch (s) {
    case "reply_received":
      return { label: "Reply received", toneClass: "text-[#2563EB]" };
    case "agent_sent":
      return { label: "Agent sent", toneClass: "text-[#4B5563]" };
    case "awaiting_approval":
      return { label: "Awaiting", toneClass: "text-[#D97706]" };
    case "resolved":
      return { label: "Resolved", toneClass: "text-[#059669]" };
    case "approved":
      return { label: "Approved", toneClass: "text-[#059669]" };
    case "dismissed":
      return { label: "Dismissed", toneClass: "text-[#6B7280]" };
    default:
      return { label: "Open", toneClass: "text-[#6B7280]" };
  }
}

export function PriorityQueue({
  cases,
  selectedCaseId,
  onSelectCase,
  typeFilter,
  onTypeFilterChange,
  statusFilter,
  onStatusFilterChange,
  searchQuery,
  onSearchQueryChange,
}: PriorityQueueProps) {
  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { all: 0 };
    for (const tab of CATEGORY_TABS) {
      if (tab.key !== "all") counts[tab.key] = 0;
    }
    for (const c of cases) {
      if (!matchesStatusFilter(c.status, statusFilter)) continue;
      if (!matchesSearch(c, searchQuery)) continue;
      counts.all += 1;
      counts[c.case_type] = (counts[c.case_type] || 0) + 1;
    }
    return counts;
  }, [cases, statusFilter, searchQuery]);

  const filteredCases = useMemo(() => {
    return cases.filter((c) => {
      if (typeFilter && typeFilter !== "all" && c.case_type !== typeFilter) {
        return false;
      }
      if (!matchesStatusFilter(c.status, statusFilter)) return false;
      if (!matchesSearch(c, searchQuery)) return false;
      return true;
    });
  }, [cases, typeFilter, statusFilter, searchQuery]);

  return (
    <aside className="flex h-full w-full lg:w-[320px] shrink-0 flex-col border-r border-[#E5E7EB] bg-white">
      {/* Compact Filter Header */}
      <div className="border-b border-[#E5E7EB] p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-[#6B7280]">
              Queue
            </span>
            <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
              {filteredCases.length}/{cases.length}
            </span>
          </div>

          <select
            aria-label="Filter by case status"
            value={statusFilter}
            onChange={(e) => onStatusFilterChange(e.target.value)}
            className="rounded-md border border-[#D1D5DB] bg-white px-2 py-1 text-[11px] font-medium text-[#111827] focus:border-[#111827] focus:outline-none"
          >
            {STATUS_OPTIONS.map((opt) => (
              <option key={opt.key} value={opt.key}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        {/* Search Input */}
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#6B7280]" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchQueryChange(e.target.value)}
            placeholder="Search supplier, part, PO..."
            aria-label="Filter cases"
            className="w-full rounded-md border border-[#D1D5DB] bg-white py-1.5 pl-8 pr-7 text-xs text-[#111827] placeholder:text-[#6B7280] focus:border-[#111827] focus:outline-none"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchQueryChange("")}
              aria-label="Clear search"
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-[#6B7280] hover:text-[#111827]"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        {/* Compact Category Tabs */}
        <div className="flex items-center gap-1 overflow-x-auto pb-0.5">
          {CATEGORY_TABS.map((tab) => {
            const active = typeFilter === tab.key;
            const count = categoryCounts[tab.key] ?? 0;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => onTypeFilterChange(tab.key)}
                className={`inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors ${
                  active
                    ? "bg-[#111827] text-white"
                    : "text-[#4B5563] hover:bg-[#F3F4F6] hover:text-[#111827]"
                }`}
              >
                <span>{tab.label}</span>
                <span
                  className={`font-mono text-[10px] tabular-nums ${
                    active ? "text-white/75" : "text-[#6B7280]"
                  }`}
                >
                  {count}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Hairline-Divided Case Rows */}
      <div className="flex-1 overflow-y-auto divide-y divide-[#E5E7EB]">
        {filteredCases.length === 0 ? (
          <div className="flex flex-col items-center justify-center px-4 py-12 text-center">
            <p className="text-xs font-medium text-[#4B5563]">
              No matching cases
            </p>
            <p className="mt-1 text-[11px] text-[#6B7280]">
              Adjust category, status, or search filters to inspect cases.
            </p>
          </div>
        ) : (
          filteredCases.map((item) => {
            const selected = item.case_id === selectedCaseId;
            const statusInfo = formatStatusLabel(item.status);
            const subjectLabel =
              item.supplier_name ||
              item.material_id ||
              item.supplier_id ||
              item.case_id;
            const impactText =
              item.impact_eur > 0
                ? formatEur(item.impact_eur)
                : item.impact_label || "—";
            const coverSnippet =
              item.days_of_cover_true != null
                ? ` · ${formatNumber(item.days_of_cover_true)}d cover`
                : "";

            return (
              <button
                key={item.case_id}
                type="button"
                onClick={() => onSelectCase(item.case_id)}
                className={`w-full text-left px-3.5 py-3 transition-colors border-l-2 ${
                  selected
                    ? "border-l-[#111827] bg-[#F3F4F6]"
                    : "border-l-transparent hover:bg-[#F8F9FA]"
                }`}
              >
                {/* Line 1: 6px dot + Supplier/Material + plain status */}
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${severityDotClass(
                        item.severity
                      )}`}
                      title={`Severity: ${item.severity}`}
                    />
                    <span className="truncate text-[11px] font-medium text-[#4B5563]">
                      {subjectLabel}
                    </span>
                  </div>
                  <span
                    className={`shrink-0 text-[11px] font-medium ${statusInfo.toneClass}`}
                  >
                    {statusInfo.label}
                  </span>
                </div>

                {/* Line 2: Crisp 1-2 line title */}
                <h3 className="mt-1 line-clamp-2 text-[13px] font-medium leading-snug text-[#111827]">
                  {item.title}
                </h3>

                {/* Line 3: Single muted mono impact metric */}
                <div className="mt-1.5 truncate font-mono text-[11px] tabular-nums text-[#6B7280]">
                  {impactText}
                  {coverSnippet}
                </div>
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
}

export default PriorityQueue;
