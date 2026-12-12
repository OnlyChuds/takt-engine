"use client";

import React, { useEffect, useMemo, useState } from "react";
import { Check, Loader2 } from "lucide-react";
import type { CaseSummary, PolicyItem } from "@/lib/types";

interface PolicyGuardrailsViewProps {
  policies: PolicyItem[];
  cases?: CaseSummary[];
  loading?: boolean;
  onUpdatePolicy: (
    policyKey: string,
    patch: { autonomy_mode?: string; threshold_eur?: number; enabled?: boolean }
  ) => Promise<void>;
}

interface PolicyRowProps {
  policy: PolicyItem;
  activeCaseCount?: number;
  onUpdatePolicy: PolicyGuardrailsViewProps["onUpdatePolicy"];
}

function PolicyRow({
  policy,
  activeCaseCount,
  onUpdatePolicy,
}: PolicyRowProps) {
  const [thresholdInput, setThresholdInput] = useState<string>(
    String(policy.threshold_eur ?? 0)
  );
  const [saving, setSaving] = useState(false);
  const [savedFlash, setSavedFlash] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setThresholdInput(String(policy.threshold_eur ?? 0));
  }, [policy.threshold_eur]);

  const isEnabled = Boolean(policy.enabled);
  const parsedInput = Number(thresholdInput);
  const isDirty =
    thresholdInput.trim() !== "" &&
    !Number.isNaN(parsedInput) &&
    parsedInput !== policy.threshold_eur;

  async function applyPatch(patch: {
    autonomy_mode?: string;
    threshold_eur?: number;
    enabled?: boolean;
  }) {
    setSaving(true);
    setError(null);
    try {
      await onUpdatePolicy(policy.policy_key, patch);
      setSavedFlash(true);
      setTimeout(() => setSavedFlash(false), 1600);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to update policy"
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveThreshold() {
    const num = Number(thresholdInput);
    if (thresholdInput.trim() === "" || Number.isNaN(num) || num < 0) {
      setError("Enter a valid non-negative EUR threshold.");
      return;
    }
    await applyPatch({ threshold_eur: num });
  }

  return (
    <div
      className={`px-6 py-4 transition-opacity ${
        isEnabled ? "opacity-100" : "opacity-55"
      }`}
    >
      <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
        {/* Left: Apple Display Title & Description */}
        <div className="max-w-xl space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="font-display text-[15px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
              {policy.label}
            </h3>
            {typeof activeCaseCount === "number" && (
              <span className="rounded bg-[#F5F5F7] px-2 py-0.5 font-mono text-[11px] tabular-nums text-[#6E6E73]">
                {activeCaseCount} {activeCaseCount === 1 ? "case" : "cases"}
              </span>
            )}
            {savedFlash && (
              <span className="inline-flex items-center gap-1 rounded bg-[#34C759]/12 px-2 py-0.5 text-[11px] font-medium text-[#1D8348]">
                <Check className="h-3 w-3" />
                Saved
              </span>
            )}
          </div>
          <p className="text-[13px] leading-relaxed text-[#6E6E73]">
            {policy.description}
          </p>
        </div>

        {/* Right: Segmented Control + EUR Threshold + iOS Switch */}
        <div className="flex shrink-0 flex-wrap items-center gap-3">
          <div
            role="group"
            aria-label={`Autonomy mode for ${policy.label}`}
            className="inline-flex rounded-lg bg-black/[0.055] p-1"
          >
            <button
              type="button"
              aria-pressed={policy.autonomy_mode === "auto_act"}
              disabled={saving || !isEnabled}
              onClick={() => applyPatch({ autonomy_mode: "auto_act" })}
              className={`rounded-md px-3 py-1 text-[12px] font-medium transition-all disabled:cursor-not-allowed ${
                policy.autonomy_mode === "auto_act"
                  ? "bg-white font-semibold text-[#5856D6] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                  : "text-[#424245] hover:text-[#1D1D1F]"
              }`}
            >
              Auto-Act
            </button>
            <button
              type="button"
              aria-pressed={policy.autonomy_mode !== "auto_act"}
              disabled={saving || !isEnabled}
              onClick={() => applyPatch({ autonomy_mode: "human_approve" })}
              className={`rounded-md px-3 py-1 text-[12px] font-medium transition-all disabled:cursor-not-allowed ${
                policy.autonomy_mode === "human_approve"
                  ? "bg-white font-semibold text-[#5856D6] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                  : "text-[#424245] hover:text-[#1D1D1F]"
              }`}
            >
              Require Approval
            </button>
          </div>

          <div className="flex items-start gap-2">
            <div className="space-y-1">
              <label
                htmlFor={`threshold-${policy.policy_key}`}
                className="block text-[10px] font-medium text-[#6E6E73]"
              >
                Max Auto-Act (€)
              </label>
              <div className="relative">
                <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 font-mono text-xs text-[#6E6E73]">
                  €
                </span>
                <input
                  id={`threshold-${policy.policy_key}`}
                  aria-label={`Max Auto-Act EUR threshold for ${policy.label}`}
                  type="number"
                  min={0}
                  step={100}
                  disabled={saving || !isEnabled}
                  value={thresholdInput}
                  onChange={(e) => setThresholdInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void handleSaveThreshold();
                    }
                  }}
                  className="w-28 rounded-md border border-black/[0.08] bg-[#F5F5F7] py-1.5 pl-8 pr-3 font-mono text-xs tabular-nums text-[#1D1D1F] transition-all focus:border-[#5856D6] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#5856D6]/12 disabled:cursor-not-allowed"
                />
              </div>
              <span className="block text-[10px] text-[#86868B]">
                0 = no cap
              </span>
            </div>

            {isDirty && isEnabled && (
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveThreshold()}
                className="mt-5 apple-pill-primary inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium disabled:opacity-50"
              >
                {saving && <Loader2 className="h-3 w-3 animate-spin" />}
                Save
              </button>
            )}
          </div>

          <button
            type="button"
            role="switch"
            aria-checked={isEnabled}
            aria-label={`Toggle ${policy.label}`}
            disabled={saving}
            onClick={() => applyPatch({ enabled: !isEnabled })}
            className={`relative inline-flex h-[26px] w-[44px] shrink-0 cursor-pointer items-center rounded-full transition-colors duration-200 focus:outline-none focus:ring-4 focus:ring-[#34C759]/20 disabled:cursor-not-allowed disabled:opacity-50 ${
              isEnabled ? "bg-[#34C759]" : "bg-[#E5E5EA]"
            }`}
          >
            <span
              className={`inline-block h-[22px] w-[22px] transform rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,0.22)] transition-transform duration-200 ${
                isEnabled ? "translate-x-[20px]" : "translate-x-[2px]"
              }`}
            />
          </button>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-black/[0.06] bg-[#F5F5F7] px-4 py-2 text-xs text-[#D70015]">
          {error}
        </div>
      )}
    </div>
  );
}

export function PolicyGuardrailsView({
  policies,
  cases = [],
  loading = false,
  onUpdatePolicy,
}: PolicyGuardrailsViewProps) {
  const autoActCount = policies.filter(
    (p) => Boolean(p.enabled) && p.autonomy_mode === "auto_act"
  ).length;
  const approvalCount = policies.filter(
    (p) => Boolean(p.enabled) && p.autonomy_mode !== "auto_act"
  ).length;

  const activeCaseCountsByPolicy = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const c of cases) {
      if (c.status === "resolved" || c.status === "dismissed") continue;
      if (c.autonomy_policy_key) {
        counts[c.autonomy_policy_key] =
          (counts[c.autonomy_policy_key] || 0) + 1;
      }
    }
    return counts;
  }, [cases]);

  return (
    <div className="mx-auto max-w-5xl space-y-6 px-6 py-6">
      <header className="flex flex-col justify-between gap-2 px-1 sm:flex-row sm:items-end">
        <div className="space-y-1">
          <h1 className="font-display text-[24px] font-semibold leading-tight tracking-[-0.025em] text-[#1D1D1F]">
            Autonomy Policies
          </h1>
          <p className="text-[14px] text-[#6E6E73]">
            Set execution rules and EUR escalation thresholds per category.
          </p>
        </div>
        {policies.length > 0 && (
          <div className="flex items-center gap-2 font-mono text-[12px] tabular-nums text-[#6E6E73]">
            <span className="font-semibold text-[#5856D6]">
              {autoActCount} Auto-Act
            </span>
            <span>·</span>
            <span>{approvalCount} Require Approval</span>
          </div>
        )}
      </header>

      {loading && policies.length === 0 ? (
        <div className="apple-card divide-y divide-black/[0.06] overflow-hidden">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={idx} className="animate-pulse space-y-2 px-6 py-4">
              <div className="h-4 w-48 rounded bg-[#F5F5F7]" />
              <div className="h-3 w-80 max-w-full rounded bg-[#F5F5F7]" />
            </div>
          ))}
        </div>
      ) : policies.length === 0 ? (
        <div className="apple-card p-10 text-center text-[13px] text-[#6E6E73]">
          No autonomy policies configured yet.
        </div>
      ) : (
        <div className="apple-card divide-y divide-black/[0.06] overflow-hidden">
          {policies.map((policy) => (
            <PolicyRow
              key={policy.policy_key}
              policy={policy}
              activeCaseCount={
                cases.length > 0
                  ? activeCaseCountsByPolicy[policy.policy_key] ?? 0
                  : undefined
              }
              onUpdatePolicy={onUpdatePolicy}
            />
          ))}
        </div>
      )}
    </div>
  );
}
