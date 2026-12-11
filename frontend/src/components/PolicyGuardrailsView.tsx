"use client";

import React, { useEffect, useState } from "react";
import { Check, Loader2 } from "lucide-react";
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
      className={`p-5 transition-opacity ${
        isEnabled ? "opacity-100" : "opacity-60"
      }`}
    >
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        {/* Left: Policy Title & Concise Description */}
        <div className="max-w-xl space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-[#111827]">
              {policy.label}
            </h3>
            {savedFlash && (
              <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#059669]">
                <Check className="h-3 w-3" />
                Saved
              </span>
            )}
          </div>
          <p className="text-xs leading-relaxed text-[#4B5563]">
            {policy.description}
          </p>
          {policy.updated_at && (
            <div className="font-mono text-[10px] text-[#6B7280]">
              Updated {formatTimeAgo(policy.updated_at)}
            </div>
          )}
        </div>

        {/* Right: Segmented Mode Switch + EUR Threshold + Neutral Toggle */}
        <div className="flex flex-wrap items-center gap-3 shrink-0">
          <div
            role="group"
            aria-label={`Autonomy mode for ${policy.label}`}
            className="inline-flex rounded-md border border-[#E5E7EB] bg-[#F3F4F6] p-0.5"
          >
            <button
              type="button"
              disabled={saving}
              onClick={() => applyPatch({ autonomy_mode: "auto_act" })}
              className={`rounded px-2.5 py-1 text-xs font-medium transition-colors ${
                policy.autonomy_mode === "auto_act"
                  ? "bg-[#111827] text-white"
                  : "text-[#4B5563] hover:text-[#111827]"
              }`}
            >
              Auto-Act
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => applyPatch({ autonomy_mode: "human_approve" })}
              className={`rounded px-2.5 py-1 text-xs font-medium transition-colors ${
                policy.autonomy_mode === "human_approve"
                  ? "bg-[#111827] text-white"
                  : "text-[#4B5563] hover:text-[#111827]"
              }`}
            >
              Require Approval
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            <div className="relative">
              <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 font-mono text-xs text-[#6B7280]">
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
                className="w-28 rounded-md border border-[#D1D5DB] bg-white py-1.5 pl-6 pr-2 font-mono text-xs tabular-nums text-[#111827] focus:border-[#111827] focus:outline-none"
              />
            </div>

            {isDirty && (
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveThreshold()}
                className="inline-flex items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2.5 py-1.5 text-xs font-medium text-[#111827] hover:bg-[#F3F4F6] disabled:opacity-50"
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
            className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors focus:outline-none focus:ring-2 focus:ring-[#111827]/20 disabled:cursor-not-allowed disabled:opacity-50 ${
              isEnabled ? "bg-[#111827]" : "bg-[#D1D5DB]"
            }`}
          >
            <span
              className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white transition-transform ${
                isEnabled ? "translate-x-[18px]" : "translate-x-[3px]"
              }`}
            />
          </button>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded-md border border-[#FECACA] bg-[#FEF2F2] px-3 py-2 text-xs text-[#DC2626]">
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
    <div className="mx-auto max-w-5xl p-6 space-y-5">
      <header className="space-y-1">
        <h1 className="text-lg font-semibold text-[#111827]">
          Autonomy Policies
        </h1>
        <p className="text-xs leading-relaxed text-[#4B5563]">
          Configure per-category execution rules and EUR escalation caps. Cases
          at or below the threshold in Auto-Act mode dispatch automatically;
          all other cases pause in the Inbox for human approval.
        </p>
      </header>

      {policies.length === 0 ? (
        <div className="rounded-lg border border-dashed border-[#D1D5DB] bg-white p-8 text-center text-xs text-[#6B7280]">
          No autonomy policies configured in this workspace yet.
        </div>
      ) : (
        <div className="divide-y divide-[#E5E7EB] overflow-hidden rounded-lg border border-[#E5E7EB] bg-white">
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
