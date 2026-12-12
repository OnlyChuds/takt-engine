"use client";

import React from "react";
import { Loader2 } from "lucide-react";
import type { DashboardData } from "@/lib/types";

export type ActiveTab = "inbox" | "agents" | "brief" | "policies";

interface TopBarProps {
  activeTab: ActiveTab;
  onTabChange: (tab: ActiveTab) => void;
  dashboard: DashboardData | null;
  busyAction: string | null;
  autopilotEnabled: boolean;
  onToggleAutopilot: () => void;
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
  busyAction,
  autopilotEnabled,
  onToggleAutopilot,
}: TopBarProps) {
  return (
    <header className="sticky top-0 z-30 shrink-0 border-b border-black/[0.06] bg-white/80 px-3 py-2 backdrop-blur-2xl backdrop-saturate-[180%] lg:h-14 lg:px-6 lg:py-0">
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
        </div>

        {/* Center: Flat Underline Tabs */}
        <nav
          aria-label="Primary views"
          role="tablist"
          className="order-last col-span-full flex max-w-full items-center gap-1 justify-self-center overflow-x-auto lg:order-none lg:col-span-1 lg:h-full"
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
                className={`relative inline-flex h-9 lg:h-full items-center gap-1.5 px-3 text-[13px] transition-colors whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35 ${
                  active
                    ? "font-semibold text-[#1D1D1F] after:absolute after:inset-x-2 after:bottom-0 after:h-[2px] after:rounded-full after:bg-[#5856D6]"
                    : "font-medium text-[#6E6E73] hover:text-[#1D1D1F]"
                }`}
              >
                <span>{tab.label}</span>
                {tab.id === "inbox" && dashboard && dashboard.total_cases > 0 && (
                  <span
                    className={`font-mono text-[11px] tabular-nums ${
                      active ? "text-[#5856D6]" : "text-[#8E8E93]"
                    }`}
                  >
                    {dashboard.total_cases}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Right: Autopilot Toggle */}
        <div className="flex shrink-0 items-center justify-self-end">
          <button
            type="button"
            role="switch"
            aria-checked={autopilotEnabled}
            aria-label={`Autopilot ${autopilotEnabled ? "on" : "off"}`}
            onClick={onToggleAutopilot}
            disabled={busyAction === "autopilot"}
            className="inline-flex h-8 items-center gap-2 rounded-md px-1 text-[13px] font-medium text-[#1D1D1F] transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/40 disabled:cursor-not-allowed disabled:opacity-60"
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
