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
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="Connect Plant Workspace"
      onClick={(e) => {
        if (e.target === e.currentTarget && !saving) onClose();
      }}
    >
      <div className="w-full max-w-lg overflow-hidden rounded-lg border border-[#E5E7EB] bg-white shadow-xl">
        {/* Modal Header */}
        <div className="flex items-center justify-between border-b border-[#E5E7EB] px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold text-[#111827]">
              Connect Plant Workspace
            </h2>
            <p className="mt-0.5 text-xs text-[#6B7280]">
              Configure supplier portal connection and authorized sender address.
            </p>
          </div>

          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            aria-label="Close onboarding modal"
            className="rounded-md p-1 text-[#6B7280] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827] disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-5">
          {workspace?.configured && (
            <div className="flex items-center justify-between rounded-md border border-[#E5E7EB] bg-[#F8F9FA] px-3 py-2 text-xs text-[#111827]">
              <span className="inline-flex items-center gap-2 font-medium">
                <span className="h-1.5 w-1.5 rounded-full bg-[#059669]" />
                Workspace connected
              </span>
              {workspace.has_portal_token && workspace.portal_token && (
                <span className="font-mono text-[11px] text-[#6B7280]">
                  Token: {workspace.portal_token}
                </span>
              )}
            </div>
          )}

          <div className="space-y-1.5">
            <label
              htmlFor="onboard-company"
              className="block text-xs font-medium text-[#111827]"
            >
              Company / Plant Name <span className="text-[#DC2626]">*</span>
            </label>
            <input
              id="onboard-company"
              type="text"
              required
              value={companyName}
              onChange={(e) => setCompanyName(e.target.value)}
              placeholder="e.g. Precision Hydraulics GmbH"
              className="w-full rounded-md border border-[#D1D5DB] bg-white px-3 py-2 text-xs text-[#111827] placeholder-[#6B7280] focus:border-[#111827] focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="onboard-portal-url"
              className="block text-xs font-medium text-[#111827]"
            >
              Supplier Portal / ERP Drop URL
            </label>
            <input
              id="onboard-portal-url"
              type="url"
              value={portalUrl}
              onChange={(e) => setPortalUrl(e.target.value)}
              placeholder="https://portal.manufacturer.example"
              className="w-full rounded-md border border-[#D1D5DB] bg-white px-3 py-2 font-mono text-xs text-[#111827] placeholder-[#6B7280] focus:border-[#111827] focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label
                htmlFor="onboard-portal-token"
                className="block text-xs font-medium text-[#111827]"
              >
                Portal Bearer Token
              </label>
              {workspace?.has_portal_token && workspace.portal_token && (
                <span className="font-mono text-[11px] text-[#6B7280]">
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
                className="w-full rounded-md border border-[#D1D5DB] bg-white py-2 pl-3 pr-9 font-mono text-xs text-[#111827] placeholder-[#6B7280] focus:border-[#111827] focus:outline-none"
              />
              <button
                type="button"
                onClick={() => setShowToken((prev) => !prev)}
                aria-label={showToken ? "Hide token" : "Show token"}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#6B7280] hover:text-[#111827]"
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
              className="block text-xs font-medium text-[#111827]"
            >
              Registered Sender Email
            </label>
            <input
              id="onboard-mail-address"
              type="email"
              value={mailAddress}
              onChange={(e) => setMailAddress(e.target.value)}
              placeholder="procurement@plant.example"
              className="w-full rounded-md border border-[#D1D5DB] bg-white px-3 py-2 font-mono text-xs text-[#111827] placeholder-[#6B7280] focus:border-[#111827] focus:outline-none"
            />
            <p className="text-[11px] text-[#6B7280]">
              Must match an authorized sender in Portal Settings → Mail Senders.
            </p>
          </div>

          <label className="flex cursor-pointer items-center gap-2.5 rounded-md border border-[#E5E7EB] bg-[#F8F9FA] px-3 py-2.5 text-xs text-[#4B5563]">
            <input
              type="checkbox"
              checked={triggerSync}
              onChange={(e) => setTriggerSync(e.target.checked)}
              className="h-4 w-4 rounded border-[#D1D5DB] text-[#111827] focus:ring-[#111827]"
            />
            <span>
              Run checksum-gated portal sync &amp; extraction after saving
            </span>
          </label>

          {error && (
            <div className="rounded-md border border-[#FECACA] bg-[#FEF2F2] px-3 py-2 text-xs text-[#DC2626]">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-[#E5E7EB] pt-4">
            <button
              type="button"
              disabled={saving}
              onClick={onClose}
              className="rounded-md border border-[#D1D5DB] bg-white px-3.5 py-2 text-xs font-medium text-[#4B5563] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827] disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-2 rounded-md bg-[#111827] px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-[#1F2937] disabled:cursor-not-allowed disabled:opacity-50"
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
