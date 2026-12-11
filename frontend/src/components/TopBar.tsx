"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Loader2,
  Mail,
  MoreHorizontal,
  PlugZap,
  RefreshCw,
  Search,
} from "lucide-react";
import type { DashboardData, WorkspaceConfig } from "@/lib/types";

export type ActiveTab = "inbox" | "brief" | "policies";

interface TopBarProps {
  activeTab: ActiveTab;
  onTabChange: (tab: ActiveTab) => void;
  dashboard: DashboardData | null;
  workspace: WorkspaceConfig | null;
  sseConnected: boolean;
  busyAction: string | null;
  onSync: () => void;
  onRunAutopilot: () => void;
  onPollMail: () => void;
  onOpenSearch: () => void;
  onOpenOnboard: () => void;
}

const TABS: Array<{ id: ActiveTab; label: string }> = [
  { id: "inbox", label: "Inbox" },
  { id: "brief", label: "1-Page Brief" },
  { id: "policies", label: "Policies" },
];

export function TopBar({
  activeTab,
  onTabChange,
  dashboard,
  workspace,
  sseConnected,
  busyAction,
  onSync,
  onRunAutopilot,
  onPollMail,
  onOpenSearch,
  onOpenOnboard,
}: TopBarProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const isBusy = busyAction !== null;

  useEffect(() => {
    if (!menuOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", handleClickOutside);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [menuOpen]);

  return (
    <header className="sticky top-0 z-30 h-[52px] shrink-0 border-b border-[#E5E7EB] bg-white px-4">
      <div className="flex h-full items-center justify-between gap-4">
        {/* Left: Brand mark + Workspace + Underline Tabs */}
        <div className="flex h-full items-center gap-6 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <svg
              viewBox="0 0 20 20"
              className="h-4 w-4 text-[#111827] shrink-0"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M2 10h3.5l2-5.5 3.5 11 2-5.5H18" />
            </svg>
            <span className="text-[15px] font-semibold tracking-tight text-[#111827]">
              Takt
            </span>
            <span className="hidden sm:inline truncate max-w-[200px] text-xs text-[#6B7280]">
              / {workspace?.company_name || "Supply Ground Truth"}
            </span>
          </div>

          <nav aria-label="Primary views" className="flex h-full items-center gap-5">
            {TABS.map((tab) => {
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => onTabChange(tab.id)}
                  className={`relative flex h-full items-center gap-1.5 border-b-2 text-xs font-medium transition-colors whitespace-nowrap ${
                    active
                      ? "border-[#111827] text-[#111827]"
                      : "border-transparent text-[#6B7280] hover:text-[#111827]"
                  }`}
                >
                  <span>{tab.label}</span>
                  {tab.id === "inbox" && dashboard && dashboard.total_cases > 0 && (
                    <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
                      {dashboard.total_cases}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
        </div>

        {/* Right: Max 3 controls (⌘K, ⋯ Workspace Menu, Run Autopilot) */}
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={onOpenSearch}
            className="inline-flex items-center gap-1.5 rounded-md border border-[#D1D5DB] bg-white px-2.5 py-1.5 text-xs font-medium text-[#4B5563] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827]"
          >
            <Search className="h-3.5 w-3.5 text-[#6B7280]" />
            <span className="font-mono text-[11px]">⌘K</span>
          </button>

          <div ref={menuRef} className="relative">
            <button
              type="button"
              onClick={() => setMenuOpen((prev) => !prev)}
              aria-label="Workspace actions menu"
              aria-expanded={menuOpen}
              className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[#D1D5DB] bg-white text-[#4B5563] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827]"
            >
              {busyAction === "sync" || busyAction === "poll" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#111827]" />
              ) : (
                <MoreHorizontal className="h-4 w-4" />
              )}
            </button>

            {menuOpen && (
              <div className="absolute right-0 mt-1.5 w-60 overflow-hidden rounded-lg border border-[#E5E7EB] bg-white shadow-lg z-40">
                <div className="flex items-center justify-between border-b border-[#E5E7EB] bg-[#F8F9FA] px-3 py-2">
                  <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[#4B5563]">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        sseConnected ? "bg-[#059669]" : "bg-[#D97706]"
                      }`}
                    />
                    {sseConnected ? "Connected" : "Reconnecting"}
                  </span>
                  {dashboard?.as_of_date && (
                    <span className="font-mono text-[10px] tabular-nums text-[#6B7280]">
                      {dashboard.as_of_date}
                    </span>
                  )}
                </div>

                <div className="py-1">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => {
                      setMenuOpen(false);
                      onSync();
                    }}
                    className="flex w-full items-center gap-2.5 px-3 py-2 text-left text-xs font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 text-[#6B7280] ${
                        busyAction === "sync" ? "animate-spin" : ""
                      }`}
                    />
                    <span>Sync Portal</span>
                  </button>

                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => {
                      setMenuOpen(false);
                      onPollMail();
                    }}
                    className="flex w-full items-center gap-2.5 px-3 py-2 text-left text-xs font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <Mail className="h-3.5 w-3.5 text-[#6B7280]" />
                    <span>Check Inbox</span>
                  </button>

                  <div className="my-1 border-t border-[#E5E7EB]" />

                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenOnboard();
                    }}
                    className="flex w-full items-center gap-2.5 px-3 py-2 text-left text-xs font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6]"
                  >
                    <PlugZap className="h-3.5 w-3.5 text-[#6B7280]" />
                    <span>Connect Plant</span>
                  </button>
                </div>
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={onRunAutopilot}
            disabled={isBusy}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#111827] px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#1F2937] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busyAction === "autopilot" && (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            )}
            <span>Run Autopilot</span>
          </button>
        </div>
      </div>
    </header>
  );
}
