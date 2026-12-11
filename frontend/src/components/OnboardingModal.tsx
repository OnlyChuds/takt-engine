"use client";

import React, { useEffect, useState } from "react";
import { Eye, EyeOff, Loader2, X } from "lucide-react";
import { saveOnboard } from "@/lib/api";
import type { WorkspaceConfig } from "@/lib/types";

interface OnboardingModalProps {
  open: boolean;
  workspace: WorkspaceConfig | null;
  onClose: () => void;
  onSaved: (triggerSync: boolean) => Promise<void>;
}

export function OnboardingModal({
  open,
  workspace,
  onClose,
  onSaved,
}: OnboardingModalProps) {
  const [companyName, setCompanyName] = useState("");
  const [portalUrl, setPortalUrl] = useState("");
  const [portalToken, setPortalToken] = useState("");
  const [mailAddress, setMailAddress] = useState("");
  const [triggerSync, setTriggerSync] = useState(true);
  const [showToken, setShowToken] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setCompanyName(workspace?.company_name || "");
    setPortalUrl(workspace?.portal_url || "");
    setPortalToken("");
    setMailAddress(workspace?.mail_address || "");
    setTriggerSync(true);
    setShowToken(false);
    setError(null);
  }, [open, workspace]);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !saving) {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, saving, onClose]);

  if (!open) return null;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmedCompany = companyName.trim();
    if (!trimmedCompany) {
      setError("Company or plant name is required.");
      return;
    }

    setSaving(true);
    setError(null);
    try {
      await saveOnboard({
        company_name: trimmedCompany,
        portal_url: portalUrl.trim() || undefined,
        portal_token: portalToken.trim() || undefined,
        mail_address: mailAddress.trim() || undefined,
        trigger_sync: triggerSync,
      });
      await onSaved(triggerSync);
      onClose();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to save workspace setup"
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/25 p-4 backdrop-blur-md"
      role="dialog"
      aria-modal="true"
      aria-label="Connect Plant Workspace"
      onClick={(e) => {
        if (e.target === e.currentTarget && !saving) onClose();
      }}
    >
      <div className="animate-apple-scale w-full max-w-lg overflow-hidden rounded-[24px] border border-black/[0.08] bg-white/95 shadow-[0_24px_70px_rgba(0,0,0,0.2)] backdrop-blur-2xl">
        {/* Modal Header */}
        <div className="flex items-start justify-between border-b border-black/[0.06] px-6 py-5">
          <div>
            <h2 className="text-[17px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
              Connect Plant Workspace
            </h2>
            <p className="mt-0.5 text-[13px] text-[#6E6E73]">
              Configure supplier portal connection and authorized sender address.
            </p>
          </div>

          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            aria-label="Close onboarding modal"
            className="rounded-full bg-[#F5F5F7] p-1.5 text-[#424245] transition-colors hover:bg-[#EAEAEF] hover:text-[#1D1D1F] disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-6">
          {workspace?.configured && (
            <div className="flex items-center justify-between rounded-2xl bg-[#F5F5F7] px-3.5 py-2.5 text-xs text-[#1D1D1F]">
              <span className="inline-flex items-center gap-2 font-medium">
                <span className="h-2 w-2 rounded-full bg-[#34C759]" />
                Workspace connected
              </span>
              {workspace.has_portal_token && workspace.portal_token && (
                <span className="font-mono text-[11px] text-[#6E6E73]">
                  Token: {workspace.portal_token}
                </span>
              )}
            </div>
          )}

          <div className="space-y-1.5">
            <label
              htmlFor="onboard-company"
              className="block text-xs font-medium text-[#1D1D1F]"
            >
              Company / Plant Name <span className="text-[#D70015]">*</span>
            </label>
            <input
              id="onboard-company"
              type="text"
              required
              value={companyName}
              onChange={(e) => setCompanyName(e.target.value)}
              placeholder="e.g. Precision Hydraulics GmbH"
              className="w-full rounded-xl border border-black/[0.06] bg-[#F5F5F7] px-3.5 py-2.5 text-[13px] text-[#1D1D1F] placeholder-[#6E6E73]/80 transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="onboard-portal-url"
              className="block text-xs font-medium text-[#1D1D1F]"
            >
              Supplier Portal / ERP Drop URL
            </label>
            <input
              id="onboard-portal-url"
              type="url"
              value={portalUrl}
              onChange={(e) => setPortalUrl(e.target.value)}
              placeholder="https://portal.manufacturer.example"
              className="w-full rounded-xl border border-black/[0.06] bg-[#F5F5F7] px-3.5 py-2.5 font-mono text-xs text-[#1D1D1F] placeholder-[#6E6E73]/80 transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label
                htmlFor="onboard-portal-token"
                className="block text-xs font-medium text-[#1D1D1F]"
              >
                Portal Bearer Token
              </label>
              {workspace?.has_portal_token && workspace.portal_token && (
                <span className="font-mono text-[11px] text-[#6E6E73]">
                  Current: {workspace.portal_token}
                </span>
              )}
            </div>
            <div className="relative">
              <input
                id="onboard-portal-token"
                type={showToken ? "text" : "password"}
                value={portalToken}
                onChange={(e) => setPortalToken(e.target.value)}
                placeholder={
                  workspace?.has_portal_token
                    ? "Leave blank to keep existing token"
                    : "Paste bearer token"
                }
                className="w-full rounded-xl border border-black/[0.06] bg-[#F5F5F7] py-2.5 pl-3.5 pr-10 font-mono text-xs text-[#1D1D1F] placeholder-[#6E6E73]/80 transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
              />
              <button
                type="button"
                onClick={() => setShowToken((prev) => !prev)}
                aria-label={showToken ? "Hide token" : "Show token"}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-[#6E6E73] hover:text-[#1D1D1F]"
              >
                {showToken ? (
                  <EyeOff className="h-4 w-4" />
                ) : (
                  <Eye className="h-4 w-4" />
                )}
              </button>
            </div>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="onboard-mail-address"
              className="block text-xs font-medium text-[#1D1D1F]"
            >
              Registered Sender Email
            </label>
            <input
              id="onboard-mail-address"
              type="email"
              value={mailAddress}
              onChange={(e) => setMailAddress(e.target.value)}
              placeholder="procurement@plant.example"
              className="w-full rounded-xl border border-black/[0.06] bg-[#F5F5F7] px-3.5 py-2.5 font-mono text-xs text-[#1D1D1F] placeholder-[#6E6E73]/80 transition-all focus:border-[#0071E3] focus:bg-white focus:outline-none focus:ring-4 focus:ring-[#0071E3]/10"
            />
            <p className="text-[11px] text-[#6E6E73]">
              Must match an authorized sender in Portal Settings → Mail Senders.
            </p>
          </div>

          <label className="flex cursor-pointer items-center gap-3 rounded-2xl border border-black/[0.04] bg-[#F5F5F7] px-3.5 py-3 text-xs text-[#424245]">
            <input
              type="checkbox"
              checked={triggerSync}
              onChange={(e) => setTriggerSync(e.target.checked)}
              className="h-4 w-4 rounded border-black/20 text-[#0071E3] focus:ring-[#0071E3]"
            />
            <span>
              Run checksum-gated portal sync &amp; extraction after saving
            </span>
          </label>

          {error && (
            <div className="rounded-xl border border-[#FF3B30]/20 bg-[#FF3B30]/[0.06] px-3.5 py-2 text-xs text-[#D70015]">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-black/[0.06] pt-4">
            <button
              type="button"
              disabled={saving}
              onClick={onClose}
              className="rounded-full bg-[#F5F5F7] px-4 py-2 text-xs font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="apple-pill-primary inline-flex items-center gap-2 px-5 py-2 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50"
            >
              {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              <span>{saving ? "Connecting..." : "Save & Connect"}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
