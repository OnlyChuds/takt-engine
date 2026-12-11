"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Inbox, Search, X } from "lucide-react";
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
      return "bg-[#FF3B30]";
    case "high":
      return "bg-[#FF9500]";
    case "medium":
      return "bg-[#0071E3]";
    default:
      return "bg-[#AEAEB2]";
  }
}

function formatStatusLabel(status: string): {
  label: string;
  pillClass: string;
} {
  const s = (status || "").toLowerCase();
  switch (s) {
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
    case "awaiting_approval":
      return {
        label: "Awaiting",
        pillClass: "bg-[#FF9500]/12 text-[#B25000]",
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
        pillClass: "bg-black/[0.05] text-[#6E6E73]",
      };
    default:
      return {
        label: "Open",
        pillClass: "bg-black/[0.05] text-[#6E6E73]",
      };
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
  const [statusMenuOpen, setStatusMenuOpen] = useState(false);
  const statusMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!statusMenuOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (
        statusMenuRef.current &&
        !statusMenuRef.current.contains(e.target as Node)
      ) {
        setStatusMenuOpen(false);
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setStatusMenuOpen(false);
    };
    document.addEventListener("mousedown", handleOutside);
    window.addEventListener("keydown", handleEsc);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      window.removeEventListener("keydown", handleEsc);
    };
  }, [statusMenuOpen]);

  const activeStatusLabel =
    STATUS_OPTIONS.find((opt) => opt.key === statusFilter)?.label ||
    "All Status";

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
    <aside className="apple-card flex h-full w-full lg:w-[348px] shrink-0 flex-col overflow-hidden">
      {/* Filter Header */}
      <div className="border-b border-black/[0.06] px-4 pt-3.5 pb-3 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-baseline gap-2">
            <span className="text-[13px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
              Queue
            </span>
            <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
              {filteredCases.length}/{cases.length}
            </span>
          </div>

          {/* Custom Apple Pill Menu (no double native select triangles) */}
          <div ref={statusMenuRef} className="relative">
            <button
              type="button"
              aria-label="Filter by case status"
              aria-expanded={statusMenuOpen}
              onClick={() => setStatusMenuOpen((prev) => !prev)}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#F5F5F7] px-3 py-1 text-[12px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF]"
            >
              <span>{activeStatusLabel}</span>
              <ChevronDown className="h-3 w-3 text-[#6E6E73]" />
            </button>

            {statusMenuOpen && (
              <div className="animate-apple-scale absolute right-0 z-30 mt-1.5 w-36 overflow-hidden rounded-2xl border border-black/[0.08] bg-white/95 p-1 shadow-[0_12px_36px_rgba(0,0,0,0.12)] backdrop-blur-2xl">
                {STATUS_OPTIONS.map((opt) => {
                  const selected = statusFilter === opt.key;
                  return (
                    <button
                      key={opt.key}
                      type="button"
                      onClick={() => {
                        onStatusFilterChange(opt.key);
                        setStatusMenuOpen(false);
                      }}
                      className={`flex w-full items-center justify-between rounded-xl px-2.5 py-1.5 text-left text-[12px] font-medium transition-colors ${
                        selected
                          ? "bg-[#0071E3] text-white"
                          : "text-[#1D1D1F] hover:bg-[#F5F5F7]"
                      }`}
                    >
                      <span>{opt.label}</span>
                      {selected && <Check className="h-3 w-3" />}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* Apple-style Search Input */}
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#6E6E73]" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchQueryChange(e.target.value)}
            placeholder="Search supplier, part, PO..."
            aria-label="Filter cases"
            className="w-full rounded-xl border border-black/[0.04] bg-[#F5F5F7] py-1.5 pl-8 pr-8 text-[13px] text-[#1D1D1F] placeholder:text-[#6E6E73]/80 transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchQueryChange("")}
              aria-label="Clear search"
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-[#6E6E73] hover:bg-black/[0.06] hover:text-[#1D1D1F]"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        {/* Cleanly Wrapped Pill Category Tabs (Zero Clipping / Zero Scrollbar) */}
        <div className="flex flex-wrap items-center gap-1.5">
          {CATEGORY_TABS.map((tab) => {
            const active = typeFilter === tab.key;
            const count = categoryCounts[tab.key] ?? 0;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => onTypeFilterChange(tab.key)}
                className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-all ${
                  active
                    ? "bg-[#1D1D1F] text-white shadow-sm"
                    : "bg-[#F5F5F7] text-[#424245] hover:bg-[#EAEAEF] hover:text-[#1D1D1F]"
                }`}
              >
                <span>{tab.label}</span>
                <span
                  className={`font-mono text-[10px] tabular-nums ${
                    active ? "text-white/75" : "text-[#6E6E73]"
                  }`}
                >
                  {count}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Apple Mail-Style Inset List Rows */}
      <div className="flex-1 overflow-y-auto p-2 space-y-1">
        {filteredCases.length === 0 ? (
          <div className="flex h-full min-h-[220px] flex-col items-center justify-center px-5 py-10 text-center">
            <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-2xl bg-[#F5F5F7] text-[#6E6E73]">
              <Inbox className="h-5 w-5" />
            </div>
            <p className="text-[13px] font-semibold text-[#1D1D1F]">
              {cases.length === 0 ? "Queue is clear" : "No matching cases"}
            </p>
            <p className="mt-1 max-w-[220px] text-[12px] leading-relaxed text-[#6E6E73]">
              {cases.length === 0
                ? "Connect a plant workspace or sync your portal to surface active supply discrepancies."
                : "Adjust category, status, or search filters to inspect cases."}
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
                className={`w-full rounded-xl px-3 py-2.5 text-left transition-all ${
                  selected
                    ? "bg-[#0071E3]/[0.08] ring-1 ring-[#0071E3]/25"
                    : "hover:bg-[#F5F5F7]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${severityDotClass(
                        item.severity
                      )}`}
                      title={`Severity: ${item.severity}`}
                    />
                    <span className="truncate text-[11px] font-medium text-[#6E6E73]">
                      {subjectLabel}
                    </span>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${statusInfo.pillClass}`}
                  >
                    {statusInfo.label}
                  </span>
                </div>

                <h3 className="mt-1.5 line-clamp-2 text-[13px] font-semibold leading-snug tracking-[-0.01em] text-[#1D1D1F]">
                  {item.title}
                </h3>

                <div className="mt-1.5 truncate font-mono text-[11px] tabular-nums text-[#6E6E73]">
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
