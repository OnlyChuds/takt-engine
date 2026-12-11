"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import {
  fetchBrief,
  fetchCaseDetail,
  fetchCases,
  fetchDashboard,
  fetchOnboard,
  fetchPolicies,
  formatEur,
  patchPolicy,
  pollMail,
  runAutopilot,
  subscribeEvents,
  triggerSync,
} from "@/lib/api";
import type {
  CaseDetail,
  CaseSummary,
  DashboardData,
  ExecutiveBrief,
  PolicyItem,
  SseEvent,
  WorkspaceConfig,
} from "@/lib/types";
import { TopBar, type ActiveTab } from "@/components/TopBar";
import { PriorityQueue } from "@/components/PriorityQueue";
import { CaseWorkbench } from "@/components/CaseWorkbench";
import { EvidenceViewer } from "@/components/EvidenceViewer";
import { ExecutiveBriefView } from "@/components/ExecutiveBriefView";
import { PolicyGuardrailsView } from "@/components/PolicyGuardrailsView";
import { ClauseSearchModal } from "@/components/ClauseSearchModal";
import { OnboardingModal } from "@/components/OnboardingModal";

interface ToastItem {
  id: number;
  kind: "success" | "error" | "info";
  message: string;
}

export default function TaktCommandCenter() {
  const [activeTab, setActiveTab] = useState<ActiveTab>("inbox");
  const [dashboard, setDashboard] = useState<DashboardData | null>(null);
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null);
  const [caseDetail, setCaseDetail] = useState<CaseDetail | null>(null);
  const [brief, setBrief] = useState<ExecutiveBrief | null>(null);
  const [policies, setPolicies] = useState<PolicyItem[]>([]);
  const [workspace, setWorkspace] = useState<WorkspaceConfig | null>(null);

  const [typeFilter, setTypeFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [evidenceOpen, setEvidenceOpen] = useState<boolean>(true);

  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [briefLoading, setBriefLoading] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const [sseConnected, setSseConnected] = useState<boolean>(false);

  const [searchOpen, setSearchOpen] = useState<boolean>(false);
  const [searchInitialQuery, setSearchInitialQuery] = useState<string>("");
  const [onboardOpen, setOnboardOpen] = useState<boolean>(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const selectedCaseIdRef = useRef<string | null>(null);
  useEffect(() => {
    selectedCaseIdRef.current = selectedCaseId;
  }, [selectedCaseId]);

  const notify = useCallback(
    (kind: "success" | "error" | "info", message: string) => {
      const id = Date.now() + Math.floor(Math.random() * 1000);
      setToasts((prev) => [...prev.slice(-3), { id, kind, message }]);
      setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 5000);
    },
    []
  );

  const loadCoreData = useCallback(async () => {
    try {
      const [dashRes, casesRes, polRes, wsRes] = await Promise.all([
        fetchDashboard(),
        fetchCases(),
        fetchPolicies(),
        fetchOnboard(),
      ]);
      setDashboard(dashRes);
      setCases(casesRes);
      setPolicies(polRes);
      setWorkspace(wsRes);

      setSelectedCaseId((prev) => {
        if (prev && casesRes.some((c) => c.case_id === prev)) return prev;
        const prioritized =
          casesRes.find(
            (c) =>
              c.status === "reply_received" || c.status === "agent_sent"
          ) || casesRes[0];
        return prioritized ? prioritized.case_id : null;
      });
    } catch (err) {
      notify(
        "error",
        err instanceof Error ? err.message : "Failed to load Takt backend"
      );
    }
  }, [notify]);

  const loadCaseDetail = useCallback(
    async (cid: string) => {
      setDetailLoading(true);
      try {
        const detail = await fetchCaseDetail(cid);
        setCaseDetail(detail);
      } catch (err) {
        notify(
          "error",
          err instanceof Error ? err.message : `Failed to load case ${cid}`
        );
      } finally {
        setDetailLoading(false);
      }
    },
    [notify]
  );

  const loadBrief = useCallback(
    async (refresh = false) => {
      setBriefLoading(true);
      try {
        const res = await fetchBrief(refresh);
        setBrief(res);
      } catch (err) {
        notify(
          "error",
          err instanceof Error ? err.message : "Failed to load executive brief"
        );
      } finally {
        setBriefLoading(false);
      }
    },
    [notify]
  );

  useEffect(() => {
    loadCoreData();
  }, [loadCoreData]);

  useEffect(() => {
    if (selectedCaseId) {
      loadCaseDetail(selectedCaseId);
    } else {
      setCaseDetail(null);
    }
  }, [selectedCaseId, loadCaseDetail]);

  useEffect(() => {
    if (activeTab === "brief" && !brief && !briefLoading) {
      loadBrief(false);
    }
  }, [activeTab, brief, briefLoading, loadBrief]);

  // Global Cmd+K / Ctrl+K shortcut for Hybrid RAG Clause Search
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchInitialQuery("");
        setSearchOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Live SSE Event Stream (uses selectedCaseIdRef so switching cases never recreates EventSource)
  useEffect(() => {
    let initialDone = false;
    const timer = setTimeout(() => {
      initialDone = true;
    }, 1000);

    const unsubscribe = subscribeEvents(
      (evt: SseEvent) => {
        if (!initialDone) return;
        if (
          [
            "sync_completed",
            "email_sent",
            "email_reply_received",
            "policy_updated",
            "case_status_changed",
            "case_draft_generated",
          ].includes(evt.type)
        ) {
          loadCoreData();
          const evtCid = evt.payload?.case_id;
          if (
            typeof evtCid === "string" &&
            evtCid === selectedCaseIdRef.current
          ) {
            loadCaseDetail(evtCid);
          }
          if (evt.type === "email_reply_received") {
            notify(
              "info",
              `Inbound reply ingested for ${String(evtCid || "case")}`
            );
          }
        }
      },
      (connected) => setSseConnected(connected)
    );

    return () => {
      clearTimeout(timer);
      unsubscribe();
    };
  }, [loadCoreData, loadCaseDetail, notify]);

  const handleSync = async () => {
    setBusyAction("sync");
    try {
      const res = await triggerSync(true, false);
      const count = (res as { cases_count?: number }).cases_count;
      notify(
        "success",
        `Portal synced & reconciled (${count ?? cases.length} active cases)`
      );
      await loadCoreData();
      if (selectedCaseId) await loadCaseDetail(selectedCaseId);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Sync failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunAutopilot = async () => {
    setBusyAction("autopilot");
    try {
      const res = await runAutopilot(false, 3);
      notify(
        res.processed.length > 0 ? "success" : "info",
        res.processed.length > 0
          ? `Autopilot sent ${res.processed.length} supplier chase(s)`
          : "No open auto-act supplier chases eligible right now"
      );
      await loadCoreData();
      if (selectedCaseId) await loadCaseDetail(selectedCaseId);
    } catch (err) {
      notify(
        "error",
        err instanceof Error ? err.message : "Autopilot run failed"
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handlePollMail = async () => {
    setBusyAction("poll");
    try {
      const res = await pollMail();
      notify(
        res.processed > 0 ? "success" : "info",
        res.processed > 0
          ? `Ingested ${res.processed} new supplier reply(ies)`
          : `Checked ${res.fetched} messages — no new unseen supplier replies`
      );
      await loadCoreData();
      if (selectedCaseId) await loadCaseDetail(selectedCaseId);
    } catch (err) {
      notify(
        "error",
        err instanceof Error ? err.message : "IMAP mail poll failed"
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleUpdatePolicy = async (
    policyKey: string,
    patch: { autonomy_mode?: string; threshold_eur?: number; enabled?: boolean }
  ) => {
    try {
      const updated = await patchPolicy(policyKey, patch);
      setPolicies((prev) =>
        prev.map((p) => (p.policy_key === policyKey ? updated : p))
      );
      await loadCoreData();
      if (selectedCaseId) await loadCaseDetail(selectedCaseId);
      notify("success", `Updated policy "${updated.label}"`);
    } catch (err) {
      notify(
        "error",
        err instanceof Error ? err.message : "Policy update failed"
      );
    }
  };

  const handleJumpToCase = (caseId: string) => {
    setTypeFilter("all");
    setStatusFilter("all");
    setSearchQuery("");
    setSelectedCaseId(caseId);
    setActiveTab("inbox");
  };

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-[#F8F9FA] text-[#111827]">
      <TopBar
        activeTab={activeTab}
        onTabChange={setActiveTab}
        dashboard={dashboard}
        workspace={workspace}
        sseConnected={sseConnected}
        busyAction={busyAction}
        onSync={handleSync}
        onRunAutopilot={handleRunAutopilot}
        onPollMail={handlePollMail}
        onOpenSearch={() => {
          setSearchInitialQuery("");
          setSearchOpen(true);
        }}
        onOpenOnboard={() => setOnboardOpen(true)}
      />

      <main className="flex-1 min-h-0 flex flex-col overflow-hidden">
        {activeTab === "inbox" && (
          <>
            {/* Editorial 4-Column Hairline KPI Strip */}
            <div className="shrink-0 border-b border-[#E5E7EB] bg-white">
              <div className="grid grid-cols-2 sm:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-[#E5E7EB]">
                <div className="px-4 py-2.5 flex items-baseline justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
                    Line-Stop Risks
                  </span>
                  <span
                    className={`font-mono text-sm font-semibold tabular-nums ${
                      dashboard?.at_risk_parts && dashboard.at_risk_parts > 0
                        ? "text-[#DC2626]"
                        : "text-[#111827]"
                    }`}
                  >
                    {dashboard?.at_risk_parts ?? "—"}
                  </span>
                </div>

                <div className="px-4 py-2.5 flex items-baseline justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
                    Hard Recoverable
                  </span>
                  <span className="font-mono text-sm font-semibold tabular-nums text-[#059669]">
                    {formatEur(dashboard?.recoverable_eur)}
                  </span>
                </div>

                <div className="px-4 py-2.5 flex items-baseline justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
                    Spend at Risk
                  </span>
                  <span className="font-mono text-sm font-semibold tabular-nums text-[#111827]">
                    {formatEur(dashboard?.spend_at_risk_eur)}
                  </span>
                </div>

                <div className="px-4 py-2.5 flex items-baseline justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-[#6B7280]">
                    Active Threads
                  </span>
                  <span className="font-mono text-sm font-semibold tabular-nums text-[#111827]">
                    {dashboard?.active_threads ?? "—"}
                  </span>
                </div>
              </div>
            </div>

            <div className="flex flex-1 min-h-0 w-full overflow-hidden">
              <PriorityQueue
                cases={cases}
                selectedCaseId={selectedCaseId}
                onSelectCase={setSelectedCaseId}
                typeFilter={typeFilter}
                onTypeFilterChange={setTypeFilter}
                statusFilter={statusFilter}
                onStatusFilterChange={setStatusFilter}
                searchQuery={searchQuery}
                onSearchQueryChange={setSearchQuery}
              />
              <CaseWorkbench
                caseDetail={caseDetail}
                loading={detailLoading}
                evidenceOpen={evidenceOpen}
                onToggleEvidence={() => setEvidenceOpen((prev) => !prev)}
                onRefreshCase={async (cid) => {
                  await Promise.all([loadCoreData(), loadCaseDetail(cid)]);
                }}
                onNotify={notify}
              />
              {evidenceOpen && (
                <EvidenceViewer
                  caseDetail={caseDetail}
                  onClose={() => setEvidenceOpen(false)}
                  onOpenSearch={(q) => {
                    setSearchInitialQuery(q);
                    setSearchOpen(true);
                  }}
                />
              )}
            </div>
          </>
        )}

        {activeTab === "brief" && (
          <div className="h-full overflow-y-auto">
            <ExecutiveBriefView
              brief={brief}
              dashboard={dashboard}
              loading={briefLoading}
              onRefreshBrief={() => loadBrief(true)}
              onJumpToCase={handleJumpToCase}
            />
          </div>
        )}

        {activeTab === "policies" && (
          <div className="h-full overflow-y-auto">
            <PolicyGuardrailsView
              policies={policies}
              onUpdatePolicy={handleUpdatePolicy}
            />
          </div>
        )}
      </main>

      <ClauseSearchModal
        open={searchOpen}
        onClose={() => setSearchOpen(false)}
        initialQuery={searchInitialQuery}
      />

      <OnboardingModal
        open={onboardOpen}
        workspace={workspace}
        onClose={() => setOnboardOpen(false)}
        onSaved={async (didSync) => {
          await loadCoreData();
          if (selectedCaseId) await loadCaseDetail(selectedCaseId);
          notify(
            "success",
            didSync
              ? "Plant workspace connected and synced"
              : "Plant workspace configuration saved"
          );
        }}
      />

      {/* Live Toast Stack */}
      {toasts.length > 0 && (
        <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm">
          {toasts.map((t) => (
            <div
              key={t.id}
              className="flex items-start gap-2.5 rounded-lg border border-[#E5E7EB] bg-white px-3.5 py-2.5 text-xs text-[#111827] shadow-lg"
            >
              <span
                className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${
                  t.kind === "success"
                    ? "bg-[#059669]"
                    : t.kind === "error"
                    ? "bg-[#DC2626]"
                    : "bg-[#2563EB]"
                }`}
              />
              <span className="flex-1 leading-relaxed text-[#111827]">
                {t.message}
              </span>
              <button
                type="button"
                onClick={() =>
                  setToasts((prev) => prev.filter((item) => item.id !== t.id))
                }
                aria-label="Dismiss notification"
                className="text-[#6B7280] hover:text-[#111827]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
