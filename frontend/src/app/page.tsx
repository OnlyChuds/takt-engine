"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import {
  fetchAutopilotStatus,
  fetchBrief,
  fetchCaseDetail,
  fetchCases,
  fetchDashboard,
  fetchOnboard,
  fetchPolicies,
  formatEur,
  patchPolicy,
  pollMail,
  setAutopilotEnabled,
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
import { AgentTopologyView } from "@/components/AgentTopologyView";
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
  const [briefError, setBriefError] = useState<string | null>(null);
  const [policies, setPolicies] = useState<PolicyItem[]>([]);
  const [workspace, setWorkspace] = useState<WorkspaceConfig | null>(null);

  const [typeFilter, setTypeFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [evidenceOpen, setEvidenceOpen] = useState<boolean>(true);

  const [initialLoading, setInitialLoading] = useState<boolean>(true);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [briefLoading, setBriefLoading] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [autopilotEnabled, setAutopilotEnabledState] = useState<boolean>(true);
  const [simulationEnd, setSimulationEnd] = useState<string | null>(null);

  const [sseConnected, setSseConnected] = useState<boolean>(false);
  const [recentEvents, setRecentEvents] = useState<SseEvent[]>([]);

  const [searchOpen, setSearchOpen] = useState<boolean>(false);
  const [searchInitialQuery, setSearchInitialQuery] = useState<string>("");
  const [onboardOpen, setOnboardOpen] = useState<boolean>(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const selectedCaseIdRef = useRef<string | null>(null);
  const briefAttemptedRef = useRef<boolean>(false);
  const toastIdRef = useRef<number>(0);

  useEffect(() => {
    selectedCaseIdRef.current = selectedCaseId;
  }, [selectedCaseId]);

  const notify = useCallback(
    (kind: "success" | "error" | "info", message: string) => {
      const id = ++toastIdRef.current;
      setToasts((prev) => {
        const deduped = prev.filter((t) => t.message !== message);
        return [...deduped.slice(-2), { id, kind, message }];
      });
      setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 4500);
    },
    []
  );

  const loadCoreData = useCallback(async () => {
    try {
      const [dashRes, casesRes, polRes, wsRes, autoRes] = await Promise.all([
        fetchDashboard(),
        fetchCases(),
        fetchPolicies(),
        fetchOnboard(),
        fetchAutopilotStatus().catch(() => null),
      ]);
      setDashboard(dashRes);
      setCases(casesRes);
      setPolicies(polRes);
      setWorkspace(wsRes);
      if (autoRes !== null) {
        setAutopilotEnabledState(autoRes.enabled);
        setSimulationEnd(autoRes.simulation_ends_at ?? null);
      }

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
    } finally {
      setInitialLoading(false);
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
      briefAttemptedRef.current = true;
      setBriefLoading(true);
      setBriefError(null);
      try {
        const res = await fetchBrief(refresh);
        setBrief(res);
      } catch (err) {
        const msg =
          err instanceof Error
            ? err.message
            : "Executive brief generation requires an active Gemini key in .env.";
        setBriefError(msg);
        if (refresh) {
          notify("info", "Brief unavailable until Gemini API key is configured");
        }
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
    if (
      activeTab === "brief" &&
      !brief &&
      !briefLoading &&
      !briefAttemptedRef.current
    ) {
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
    let refreshTimer: ReturnType<typeof setTimeout> | null = null;
    let pendingDetailCid: string | null = null;

    const timer = setTimeout(() => {
      initialDone = true;
    }, 1000);

    const unsubscribe = subscribeEvents(
      (evt: SseEvent) => {
        if (!initialDone) return;
        setRecentEvents((prev) => [evt, ...prev].slice(0, 25));
        if (evt.type === "autopilot_toggled" && typeof evt.payload?.enabled === "boolean") {
          setAutopilotEnabledState(evt.payload.enabled);
        }
        if (evt.type === "brief_generated" && evt.payload?.regenerated) {
          fetchBrief(false)
            .then((fresh) => setBrief(fresh))
            .catch(() => undefined);
        }
        if (
          [
            "sync_completed",
            "evidence_reviewed",
            "email_sent",
            "email_reply_received",
            "policy_updated",
            "autopilot_toggled",
            "case_status_changed",
            "case_draft_generated",
          ].includes(evt.type)
        ) {
          if (evt.type === "sync_completed") {
            briefAttemptedRef.current = false;
          }
          const evtCid = evt.payload?.case_id;
          if (evt.type === "evidence_reviewed" || evt.type === "autopilot_toggled") {
            pendingDetailCid = selectedCaseIdRef.current;
          }
          if (
            typeof evtCid === "string" &&
            evtCid === selectedCaseIdRef.current
          ) {
            pendingDetailCid = evtCid;
          }
          if (refreshTimer) {
            clearTimeout(refreshTimer);
          }
          refreshTimer = setTimeout(() => {
            refreshTimer = null;
            const detailCid = pendingDetailCid;
            pendingDetailCid = null;
            loadCoreData();
            if (detailCid && detailCid === selectedCaseIdRef.current) {
              loadCaseDetail(detailCid);
            }
          }, 350);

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
      if (refreshTimer) {
        clearTimeout(refreshTimer);
      }
      unsubscribe();
    };
  }, [loadCoreData, loadCaseDetail, notify]);

  const handleSync = async () => {
    setBusyAction("sync");
    try {
      const res = await triggerSync(true, false);
      const count = (res as { cases_count?: number }).cases_count;
      briefAttemptedRef.current = false;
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

  const handleToggleAutopilot = async () => {
    const next = !autopilotEnabled;
    setBusyAction("autopilot");
    try {
      const res = await setAutopilotEnabled(next);
      setAutopilotEnabledState(res.enabled);
      notify(
        res.enabled ? "success" : "info",
        res.enabled
          ? "Autopilot enabled — running continuously"
          : "Autopilot paused"
      );
    } catch (err) {
      notify(
        "error",
        err instanceof Error ? err.message : "Failed to toggle Autopilot"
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

  const hasAtRisk = Boolean(dashboard?.at_risk_parts && dashboard.at_risk_parts > 0);

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-[#F5F5F9] text-[#1D1D1F]">
      <TopBar
        activeTab={activeTab}
        onTabChange={setActiveTab}
        dashboard={dashboard}
        workspace={workspace}
        sseConnected={sseConnected}
        busyAction={busyAction}
        autopilotEnabled={autopilotEnabled}
        onSync={handleSync}
        onToggleAutopilot={handleToggleAutopilot}
        onPollMail={handlePollMail}
        onOpenSearch={() => {
          setSearchInitialQuery("");
          setSearchOpen(true);
        }}
        onOpenOnboard={() => setOnboardOpen(true)}
      />

      <main className="flex flex-1 min-h-0 flex-col overflow-hidden">
        {activeTab === "inbox" && (
          <div className="mx-auto flex w-full max-w-[1440px] flex-1 min-h-0 flex-col gap-4 px-6 py-4">
            {/* 4-Card KPI Strip */}
            <div className="shrink-0 grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div className="apple-card px-5 py-4">
                <div className="font-display text-[12px] font-medium text-[#6E6E73]">
                  Line-Stop
                </div>
                <div
                  className={`mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums ${
                    hasAtRisk ? "text-[#D70015]" : "text-[#1D1D1F]"
                  }`}
                >
                  {dashboard?.at_risk_parts ?? "—"}
                </div>
              </div>

              <div className="apple-card px-5 py-4">
                <div className="font-display text-[12px] font-medium text-[#6E6E73]">
                  Est. claims
                </div>
                <div className="mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums text-[#1D8348]">
                  {formatEur(dashboard?.recoverable_eur)}
                </div>
                {dashboard?.agent_performance?.settlements_pending_review != null && (
                  <div className="mt-1 text-[11px] text-[#6E6E73]">
                    Finance review: {dashboard.agent_performance.settlements_pending_review}
                  </div>
                )}
              </div>

              <div className="apple-card px-5 py-4">
                <div className="font-display text-[12px] font-medium text-[#6E6E73]">
                  At Risk
                </div>
                <div className="mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums text-[#1D1D1F]">
                  {formatEur(dashboard?.spend_at_risk_eur)}
                </div>
              </div>

              <div className="apple-card px-5 py-4">
                <div className="font-display text-[12px] font-medium text-[#6E6E73]">
                  Threads
                </div>
                <div
                  className={`mt-1 font-mono text-[24px] font-semibold tracking-[-0.025em] tabular-nums ${
                    dashboard?.active_threads && dashboard.active_threads > 0
                      ? "text-[#5856D6]"
                      : "text-[#1D1D1F]"
                  }`}
                >
                  {dashboard?.active_threads ?? "—"}
                </div>
                {dashboard?.agent_performance && (
                  <div className="mt-1 text-[11px] font-medium text-[#6E6E73] tabular-nums">
                    {dashboard.agent_performance.documented_closures ?? "—"}/{dashboard.agent_performance.resolved_cases} closures documented
                    {dashboard.agent_performance.commitment_flags != null && (
                      <div>{dashboard.agent_performance.commitments_secured} supplier quotes · {dashboard.agent_performance.commitment_flags} flagged cases</div>
                    )}
                  </div>
                )}
              </div>
            </div>

            {/* Unified Single-Level 3-Pane Split Workspace (Zero Nested Cards) */}
            <div className="apple-card flex flex-1 min-h-0 w-full flex-col lg:flex-row overflow-hidden divide-y lg:divide-y-0 lg:divide-x divide-black/[0.06]">
              <PriorityQueue
                cases={cases}
                loading={initialLoading}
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
                loading={initialLoading || detailLoading}
                evidenceOpen={evidenceOpen}
                onToggleEvidence={() => setEvidenceOpen((prev) => !prev)}
                onRefreshCase={async (cid) => {
                  await Promise.all([loadCoreData(), loadCaseDetail(cid)]);
                }}
                onNotify={notify}
                totalCases={cases.length}
                busyAction={busyAction}
                onOpenOnboard={() => setOnboardOpen(true)}
                onSync={handleSync}
              />
              {evidenceOpen && cases.length > 0 && (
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
          </div>
        )}

        {activeTab === "agents" && (
          <div className="h-full overflow-y-auto">
            <AgentTopologyView
              simulationEnd={simulationEnd}
              dashboard={dashboard}
              cases={cases}
              policies={policies}
              workspace={workspace}
              busyAction={busyAction}
              recentEvents={recentEvents}
              onJumpToCase={handleJumpToCase}
              onOpenTab={setActiveTab}
            />
          </div>
        )}

        {activeTab === "brief" && (
          <div className="h-full overflow-y-auto">
            <ExecutiveBriefView
              brief={brief}
              dashboard={dashboard}
              loading={briefLoading}
              briefError={briefError}
              onRefreshBrief={() => loadBrief(true)}
              onJumpToCase={handleJumpToCase}
            />
          </div>
        )}

        {activeTab === "policies" && (
          <div className="h-full overflow-y-auto">
            <PolicyGuardrailsView
              policies={policies}
              loading={initialLoading}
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
          briefAttemptedRef.current = false;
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

      {/* Apple Notification Banners */}
      {toasts.length > 0 && (
        <div className="fixed bottom-6 right-6 z-50 flex max-w-sm flex-col gap-2">
          {toasts.map((t) => (
            <div
              key={t.id}
              className="animate-apple-fade flex items-start gap-3 rounded-lg border border-black/[0.08] bg-white/95 px-4 py-3 text-xs text-[#1D1D1F] shadow-[0_12px_36px_rgba(0,0,0,0.12)] backdrop-blur-2xl"
            >
              <span
                className={`mt-1 h-2 w-2 shrink-0 rounded-full ${
                  t.kind === "success"
                    ? "bg-[#34C759]"
                    : t.kind === "error"
                    ? "bg-[#FF3B30]"
                    : "bg-[#5856D6]"
                }`}
              />
              <span className="flex-1 leading-relaxed text-[#1D1D1F]">
                {t.message}
              </span>
              <button
                type="button"
                onClick={() =>
                  setToasts((prev) => prev.filter((item) => item.id !== t.id))
                }
                aria-label="Dismiss notification"
                className="rounded-md p-1 text-[#6E6E73] hover:bg-black/[0.06] hover:text-[#1D1D1F]"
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
