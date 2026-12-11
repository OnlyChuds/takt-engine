"use client";

import React, { useEffect, useState } from "react";
import { Check, Loader2, ShieldCheck } from "lucide-react";
import { formatTimeAgo } from "@/lib/api";
import type { PolicyItem } from "@/lib/types";

interface PolicyGuardrailsViewProps {
  policies: PolicyItem[];
  onUpdatePolicy: (
    policyKey: string,
    patch: { autonomy_mode?: string; threshold_eur?: number; enabled?: boolean }
  ) => Promise<void>;
}

interface PolicyRowProps {
  policy: PolicyItem;
  onUpdatePolicy: PolicyGuardrailsViewProps["onUpdatePolicy"];
}

function PolicyRow({ policy, onUpdatePolicy }: PolicyRowProps) {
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
        {/* Left: Title & Description */}
        <div className="max-w-xl space-y-0.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="text-[15px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
              {policy.label}
            </h3>
            {savedFlash && (
              <span className="inline-flex items-center gap-1 rounded-full bg-[#34C759]/12 px-2 py-0.5 text-[11px] font-medium text-[#1D8348]">
                <Check className="h-3 w-3" />
                Saved
              </span>
            )}
          </div>
          <p className="text-[13px] leading-relaxed text-[#424245]">
            {policy.description}
          </p>
          {policy.updated_at && (
            <div className="pt-0.5 font-mono text-[11px] text-[#6E6E73]">
              Updated {formatTimeAgo(policy.updated_at)}
            </div>
          )}
        </div>

        {/* Right: Apple Segmented Control + EUR Threshold + iOS Green Switch */}
        <div className="flex shrink-0 flex-wrap items-center gap-3">
          <div
            role="group"
            aria-label={`Autonomy mode for ${policy.label}`}
            className="inline-flex rounded-full bg-black/[0.055] p-0.5"
          >
            <button
              type="button"
              disabled={saving}
              onClick={() => applyPatch({ autonomy_mode: "auto_act" })}
              className={`rounded-full px-3.5 py-1 text-[12px] font-medium transition-all ${
                policy.autonomy_mode === "auto_act"
                  ? "bg-white text-[#1D1D1F] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                  : "text-[#424245] hover:text-[#1D1D1F]"
              }`}
            >
              Auto-Act
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => applyPatch({ autonomy_mode: "human_approve" })}
              className={`rounded-full px-3.5 py-1 text-[12px] font-medium transition-all ${
                policy.autonomy_mode === "human_approve"
                  ? "bg-white text-[#1D1D1F] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                  : "text-[#424245] hover:text-[#1D1D1F]"
              }`}
            >
              Require Approval
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            <div className="relative">
              <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 font-mono text-xs text-[#6E6E73]">
                €
              </span>
              <input
                id={`threshold-${policy.policy_key}`}
                aria-label={`EUR threshold for ${policy.label}`}
                type="number"
                min={0}
                step={100}
                value={thresholdInput}
                onChange={(e) => setThresholdInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void handleSaveThreshold();
                  }
                }}
                onBlur={() => {
                  if (isDirty && !saving) {
                    void handleSaveThreshold();
                  }
                }}
                className="w-28 rounded-xl border border-black/[0.08] bg-[#F5F5F7] py-1.5 pl-7 pr-2.5 font-mono text-xs tabular-nums text-[#1D1D1F] transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
              />
            </div>

            {isDirty && (
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveThreshold()}
                className="apple-pill-primary inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium disabled:opacity-50"
              >
                {saving && <Loader2 className="h-3 w-3 animate-spin" />}
                Save
              </button>
            )}
          </div>

          {/* Authentic iOS Green Toggle Switch */}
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
        <div className="mt-3 rounded-xl border border-[#FF3B30]/20 bg-[#FF3B30]/[0.06] px-3.5 py-2 text-xs text-[#D70015]">
          {error}
        </div>
      )}
    </div>
  );
}

export function PolicyGuardrailsView({
  policies,
  onUpdatePolicy,
}: PolicyGuardrailsViewProps) {
  return (
    <div className="mx-auto max-w-5xl space-y-5 px-6 py-7">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-[#0071E3]">
          <ShieldCheck className="h-3.5 w-3.5" />
          <span>Governance</span>
        </div>
        <h1 className="text-[28px] font-semibold tracking-[-0.025em] text-[#1D1D1F]">
          Autonomy Policies
        </h1>
        <p className="max-w-2xl text-[14px] leading-relaxed text-[#6E6E73]">
          Configure per-category execution rules and EUR escalation caps. Cases
          at or below the threshold in Auto-Act mode dispatch automatically;
          all other cases pause in the Inbox for human approval.
        </p>
      </header>

      {policies.length === 0 ? (
        <div className="apple-card p-10 text-center text-[13px] text-[#6E6E73]">
          No autonomy policies configured in this workspace yet.
        </div>
      ) : (
        <div className="apple-card divide-y divide-black/[0.06] overflow-hidden">
          {policies.map((policy) => (
            <PolicyRow
              key={policy.policy_key}
              policy={policy}
              onUpdatePolicy={onUpdatePolicy}
            />
          ))}
        </div>
      )}
    </div>
  );
}
