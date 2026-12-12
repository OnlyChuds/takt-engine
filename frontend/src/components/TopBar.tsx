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

export type ActiveTab = "inbox" | "agents" | "brief" | "policies";

interface TopBarProps {
  activeTab: ActiveTab;
  onTabChange: (tab: ActiveTab) => void;
  dashboard: DashboardData | null;
  workspace: WorkspaceConfig | null;
  sseConnected: boolean;
  busyAction: string | null;
  autopilotEnabled: boolean;
  onSync: () => void;
  onToggleAutopilot: () => void;
  onPollMail: () => void;
  onOpenSearch: () => void;
  onOpenOnboard: () => void;
}

const TABS: Array<{ id: ActiveTab; label: string }> = [
  { id: "inbox", label: "Inbox" },
  { id: "agents", label: "Agents" },
  { id: "brief", label: "Brief" },
  { id: "policies", label: "Policies" },
];

export function TopBar({
  activeTab,
  onTabChange,
  dashboard,
  workspace,
  sseConnected,
  busyAction,
  autopilotEnabled,
  onSync,
  onToggleAutopilot,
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
    <header className="sticky top-0 z-30 shrink-0 border-b border-black/[0.06] bg-white/80 px-3 py-2 backdrop-blur-2xl backdrop-saturate-[180%] lg:h-14 lg:px-6">
      <div className="mx-auto grid h-full max-w-[1440px] grid-cols-[1fr_auto] items-center gap-2 lg:grid-cols-[1fr_auto_1fr] lg:gap-4">
        {/* Left: Brand mark + Apple Display Title */}
        <div className="flex shrink-0 items-center gap-3">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#5856D6] text-white shadow-[0_1px_2px_rgba(88,86,214,0.28)]">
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
          <span className="font-display text-[16px] font-semibold tracking-[-0.025em] text-[#1D1D1F]">
            Takt
          </span>
          <button
            type="button"
            onClick={onOpenOnboard}
            title="Configure plant workspace"
            className="hidden sm:inline-flex items-center gap-1.5 rounded-md border border-black/[0.06] bg-[#F8F9FA] px-2.5 py-1 text-[11px] font-medium text-[#424245] transition-colors hover:border-[#5856D6]/30 hover:bg-white hover:text-[#1D1D1F] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35"
          >
            <span className="max-w-[150px] truncate">
              {workspace?.company_name || "Pilot Plant"}
            </span>
          </button>
        </div>

        {/* Center: Segmented Control */}
        <nav
          aria-label="Primary views"
          role="tablist"
          className="order-last col-span-full flex max-w-full items-center justify-self-center overflow-x-auto rounded-lg bg-black/[0.045] p-1 lg:order-none lg:col-span-1"
        >
          {TABS.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onTabChange(tab.id)}
                className={`inline-flex items-center gap-2 rounded-md px-3 py-1 text-[13px] font-medium transition-all duration-200 whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35 ${
                  active
                    ? "bg-white font-semibold text-[#5856D6] shadow-[0_1px_3px_rgba(0,0,0,0.08),0_1px_1px_rgba(0,0,0,0.04)]"
                    : "text-[#6E6E73] hover:text-[#1D1D1F]"
                }`}
              >
                <span>{tab.label}</span>
                {tab.id === "inbox" && dashboard && dashboard.total_cases > 0 && (
                  <span
                    className={`rounded px-2 py-0.5 font-mono text-[10px] tabular-nums leading-none ${
                      active
                        ? "bg-[#5856D6]/10 text-[#5856D6]"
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

        {/* Right: Live Sync Status, Compact ⌘K button, Workspace Popover Menu, Autopilot CTA */}
        <div className="flex shrink-0 items-center gap-2 lg:justify-self-end">
          <div
            title={sseConnected ? "Live SSE stream connected" : "Reconnecting live stream"}
            className="hidden md:inline-flex h-8 items-center gap-2 rounded-md border border-black/[0.06] bg-[#F8F9FA] px-2.5 text-[11px] font-medium text-[#6E6E73]"
          >
            <span className="relative flex h-2 w-2">
              {sseConnected && (
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#34C759] opacity-75" />
              )}
              <span
                className={`relative inline-flex h-2 w-2 rounded-full ${
                  sseConnected ? "bg-[#34C759]" : "bg-[#FF9500]"
                }`}
              />
            </span>
            {dashboard?.as_of_date ? (
              <span className="font-mono text-[11px] tabular-nums text-[#1D1D1F]">
                {dashboard.as_of_date}
              </span>
            ) : (
              <span>{sseConnected ? "Live" : "Syncing"}</span>
            )}
          </div>
          <button
            type="button"
            onClick={onOpenSearch}
            aria-label="Search clauses (Command K)"
            className="inline-flex h-8 items-center gap-2 rounded-md bg-black/[0.045] px-3 text-[12px] font-medium text-[#6E6E73] transition-colors hover:bg-black/[0.08] hover:text-[#1D1D1F] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35"
          >
            <Search className="h-3.5 w-3.5 text-[#6E6E73]" />
            <kbd className="font-mono text-[11px] text-[#6E6E73]">⌘K</kbd>
          </button>

          <div ref={menuRef} className="relative">
            <button
              type="button"
              onClick={() => setMenuOpen((prev) => !prev)}
              aria-label="Workspace actions menu"
              aria-expanded={menuOpen}
              className="inline-flex h-8 w-8 items-center justify-center rounded-md bg-black/[0.045] text-[#6E6E73] transition-colors hover:bg-black/[0.08] hover:text-[#1D1D1F] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35"
            >
              {busyAction === "sync" || busyAction === "poll" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#5856D6]" />
              ) : (
                <MoreHorizontal className="h-4 w-4" />
              )}
            </button>

            {menuOpen && (
              <div className="animate-apple-scale absolute right-0 z-40 mt-2 w-60 overflow-hidden rounded-lg border border-black/[0.08] bg-white/95 p-2 shadow-[0_16px_48px_rgba(0,0,0,0.12)] backdrop-blur-2xl">
                <div className="flex items-center justify-between rounded-md bg-[#F5F5F7] px-3 py-2">
                  <span className="inline-flex items-center gap-2 text-[11px] font-medium text-[#1D1D1F]">
                    <span
                      className={`h-2 w-2 rounded-full ${
                        sseConnected ? "bg-[#34C759]" : "bg-[#FF9500]"
                      }`}
                    />
                    {sseConnected ? "Live Sync" : "Reconnecting"}
                  </span>
                  {dashboard?.as_of_date && (
                    <span className="font-mono text-[10px] tabular-nums text-[#6E6E73]">
                      {dashboard.as_of_date}
                    </span>
                  )}
                </div>

                <div className="mt-1 space-y-1">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => {
                      setMenuOpen(false);
                      onSync();
                    }}
                    className="group flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#5856D6] hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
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
                    className="group flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#5856D6] hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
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
                    className="group flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#5856D6] hover:text-white"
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
            role="switch"
            aria-checked={autopilotEnabled}
            aria-label={`Autopilot ${autopilotEnabled ? "on" : "off"}`}
            onClick={onToggleAutopilot}
            disabled={busyAction === "autopilot"}
            className="inline-flex h-8 items-center gap-2.5 rounded-full border border-black/[0.08] bg-black/[0.04] pl-3 pr-1.5 text-[13px] font-medium text-[#1D1D1F] transition-colors hover:bg-black/[0.07] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/40 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busyAction === "autopilot" && (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[#5856D6]" />
            )}
            <span className={autopilotEnabled ? "text-[#1D1D1F]" : "text-[#6E6E73]"}>
              Autopilot
            </span>
            <span
              aria-hidden="true"
              className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full p-0.5 transition-colors duration-200 ${
                autopilotEnabled ? "bg-[#34C759]" : "bg-black/[0.15]"
              }`}
            >
              <span
                className={`h-4 w-4 rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,0.25)] transition-transform duration-200 ${
                  autopilotEnabled ? "translate-x-4" : "translate-x-0"
                }`}
              />
            </span>
          </button>
        </div>
      </div>
    </header>
  );
}
