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
    <header className="sticky top-0 z-30 h-14 shrink-0 border-b border-black/[0.06] bg-white/80 px-5 backdrop-blur-2xl backdrop-saturate-[180%]">
      <div className="mx-auto flex h-full max-w-[1600px] items-center justify-between gap-4">
        {/* Left: Brand squircle + Workspace */}
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-[#1D1D1F] text-white shadow-[0_1px_2px_rgba(0,0,0,0.16)]">
            <svg
              viewBox="0 0 20 20"
              className="h-3.5 w-3.5"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.1"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M2 10h3.5l2-5.5 3.5 11 2-5.5H18" />
            </svg>
          </div>
          <span className="text-[15px] font-semibold tracking-[-0.02em] text-[#1D1D1F]">
            Takt
          </span>
          <span className="hidden md:inline text-[#D2D2D7]">/</span>
          <span className="hidden md:inline truncate max-w-[210px] text-[13px] font-normal text-[#86868B]">
            {workspace?.company_name || "Supply Ground Truth"}
          </span>
        </div>

        {/* Center: Apple Pill Segmented Control */}
        <nav
          aria-label="Primary views"
          className="flex items-center rounded-full bg-black/[0.045] p-1"
        >
          {TABS.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onTabChange(tab.id)}
                className={`inline-flex items-center gap-1.5 rounded-full px-4 py-1 text-[13px] font-medium transition-all duration-200 whitespace-nowrap ${
                  active
                    ? "bg-white text-[#1D1D1F] shadow-[0_1px_3px_rgba(0,0,0,0.08),0_1px_1px_rgba(0,0,0,0.04)]"
                    : "text-[#6E6E73] hover:text-[#1D1D1F]"
                }`}
              >
                <span>{tab.label}</span>
                {tab.id === "inbox" && dashboard && dashboard.total_cases > 0 && (
                  <span
                    className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] tabular-nums leading-none ${
                      active
                        ? "bg-[#F5F5F7] text-[#1D1D1F]"
                        : "bg-black/[0.06] text-[#6E6E73]"
                    }`}
                  >
                    {dashboard.total_cases}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Right: Spotlight ⌘K, Workspace Popover Menu, Apple Blue Run Autopilot */}
        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={onOpenSearch}
            className="inline-flex h-8 items-center gap-1.5 rounded-full bg-black/[0.045] px-3 text-[12px] font-medium text-[#6E6E73] transition-colors hover:bg-black/[0.08] hover:text-[#1D1D1F]"
          >
            <Search className="h-3.5 w-3.5 text-[#86868B]" />
            <span className="hidden sm:inline text-[#6E6E73]">Search</span>
            <kbd className="font-mono text-[11px] text-[#86868B]">⌘K</kbd>
          </button>

          <div ref={menuRef} className="relative">
            <button
              type="button"
              onClick={() => setMenuOpen((prev) => !prev)}
              aria-label="Workspace actions menu"
              aria-expanded={menuOpen}
              className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.045] text-[#6E6E73] transition-colors hover:bg-black/[0.08] hover:text-[#1D1D1F]"
            >
              {busyAction === "sync" || busyAction === "poll" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#0071E3]" />
              ) : (
                <MoreHorizontal className="h-4 w-4" />
              )}
            </button>

            {menuOpen && (
              <div className="animate-apple-scale absolute right-0 z-40 mt-2 w-64 overflow-hidden rounded-2xl border border-black/[0.08] bg-white/95 p-1.5 shadow-[0_16px_48px_rgba(0,0,0,0.12)] backdrop-blur-2xl">
                <div className="flex items-center justify-between rounded-xl bg-[#F5F5F7] px-3 py-2">
                  <span className="inline-flex items-center gap-2 text-[11px] font-medium text-[#1D1D1F]">
                    <span
                      className={`h-2 w-2 rounded-full ${
                        sseConnected ? "bg-[#34C759]" : "bg-[#FF9500]"
                      }`}
                    />
                    {sseConnected ? "Live Sync Connected" : "Reconnecting"}
                  </span>
                  {dashboard?.as_of_date && (
                    <span className="font-mono text-[10px] tabular-nums text-[#86868B]">
                      {dashboard.as_of_date}
                    </span>
                  )}
                </div>

                <div className="mt-1 space-y-0.5">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => {
                      setMenuOpen(false);
                      onSync();
                    }}
                    className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#0071E3] hover:text-white disabled:cursor-not-allowed disabled:opacity-50 group"
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 text-[#6E6E73] group-hover:text-white ${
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
                    className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#0071E3] hover:text-white disabled:cursor-not-allowed disabled:opacity-50 group"
                  >
                    <Mail className="h-3.5 w-3.5 text-[#6E6E73] group-hover:text-white" />
                    <span>Check Inbox</span>
                  </button>

                  <div className="my-1 border-t border-black/[0.06]" />

                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onOpenOnboard();
                    }}
                    className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#0071E3] hover:text-white group"
                  >
                    <PlugZap className="h-3.5 w-3.5 text-[#6E6E73] group-hover:text-white" />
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
            className="apple-pill-primary inline-flex h-8 items-center gap-1.5 px-4 text-[13px] font-medium disabled:cursor-not-allowed disabled:opacity-50"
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
