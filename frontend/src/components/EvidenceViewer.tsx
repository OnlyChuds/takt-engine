"use client";

import React, { useEffect, useState } from "react";
import {
  ExternalLink,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  Mail,
  Maximize2,
  Search,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { rawFileUrl } from "@/lib/api";
import type { CaseDetail, EvidenceItem } from "@/lib/types";

export interface EvidenceViewerProps {
  caseDetail: CaseDetail | null;
  onClose?: () => void;
  onOpenSearch?: (query: string) => void;
}

type SourceKind = "email" | "image" | "pdf" | "tabular";

function detectSourceKind(sourceFile: string): SourceKind {
  const lower = (sourceFile || "").trim().toLowerCase();
  if (lower.startsWith("email:")) return "email";
  const cleanPath = lower.split("?")[0].split("#")[0];
  if (/\.(jpg|jpeg|png|webp)$/.test(cleanPath)) return "image";
  if (/\.pdf$/.test(cleanPath)) return "pdf";
  return "tabular";
}

function formatConfidence(val: number | null | undefined): string {
  if (val == null || Number.isNaN(val)) return "";
  const pct = val <= 1 ? val * 100 : val;
  return `${Math.round(pct)}% verified`;
}

function shortFileName(sourceFile: string): string {
  if (!sourceFile) return "Source";
  if (sourceFile.startsWith("email:")) return sourceFile;
  const parts = sourceFile.split("/");
  return parts[parts.length - 1] || sourceFile;
}

function SourceIcon({ kind }: { kind: SourceKind }) {
  const cls = "h-3.5 w-3.5 shrink-0 text-[#6E6E73]";
  switch (kind) {
    case "email":
      return <Mail className={cls} />;
    case "image":
      return <ImageIcon className={cls} />;
    case "pdf":
      return <FileText className={cls} />;
    default:
      return <FileSpreadsheet className={cls} />;
  }
}

export function EvidenceViewer({
  caseDetail,
  onClose,
  onOpenSearch,
}: EvidenceViewerProps) {
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [inlineZoom, setInlineZoom] = useState(1);
  const [lightboxZoom, setLightboxZoom] = useState(1);

  const evidenceList: EvidenceItem[] = caseDetail?.evidence ?? [];

  useEffect(() => {
    setSelectedIndex(0);
    setLightboxOpen(false);
    setInlineZoom(1);
    setLightboxZoom(1);
  }, [caseDetail?.case_id]);

  useEffect(() => {
    setInlineZoom(1);
  }, [selectedIndex]);

  useEffect(() => {
    if (!lightboxOpen) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLightboxOpen(false);
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [lightboxOpen]);

  const activeEvidence: EvidenceItem | null =
    evidenceList[selectedIndex] ?? evidenceList[0] ?? null;

  const activeKind = activeEvidence
    ? detectSourceKind(activeEvidence.source_file)
    : null;

  return (
    <aside className="apple-card flex h-full w-full xl:w-[400px] shrink-0 flex-col overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-black/[0.06] px-4 py-3.5">
        <div className="flex items-baseline gap-2">
          <h2 className="text-[13px] font-semibold tracking-[-0.01em] text-[#1D1D1F]">
            Source Proof
          </h2>
          {caseDetail && (
            <span className="font-mono text-[11px] tabular-nums text-[#86868B]">
              {evidenceList.length}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {onOpenSearch && caseDetail && (
            <button
              type="button"
              onClick={() =>
                onOpenSearch(
                  caseDetail.material_id ||
                    caseDetail.supplier_name ||
                    caseDetail.supplier_id ||
                    caseDetail.po_number ||
                    ""
                )
              }
              className="inline-flex items-center gap-1 rounded-full bg-[#F5F5F7] px-2.5 py-1 text-[11px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF]"
            >
              <Search className="h-3 w-3 text-[#6E6E73]" />
              <span>Clauses</span>
            </button>
          )}
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label="Close source proof drawer"
              className="rounded-full p-1 text-[#86868B] transition-colors hover:bg-[#F5F5F7] hover:text-[#1D1D1F]"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {!caseDetail ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6 py-12 text-center">
          <p className="text-[13px] font-semibold text-[#1D1D1F]">
            No case selected
          </p>
          <p className="mt-1 text-[12px] text-[#86868B]">
            Select a case to inspect scans, contract PDFs, and verbatim quotes.
          </p>
        </div>
      ) : evidenceList.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6 py-12 text-center">
          <p className="text-[13px] font-medium text-[#6E6E73]">
            No source citations attached
          </p>
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto">
          {evidenceList.length > 1 && (
            <div className="flex flex-wrap items-center gap-1.5 border-b border-black/[0.06] bg-[#F5F5F7]/70 px-3.5 py-2.5">
              {evidenceList.map((ev, idx) => {
                const selected = idx === selectedIndex;
                return (
                  <button
                    key={`${ev.source_file}-${ev.locator}-${idx}`}
                    type="button"
                    onClick={() => setSelectedIndex(idx)}
                    className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium transition-all ${
                      selected
                        ? "bg-white text-[#1D1D1F] shadow-sm ring-1 ring-black/[0.06]"
                        : "text-[#6E6E73] hover:bg-white/60 hover:text-[#1D1D1F]"
                    }`}
                  >
                    <SourceIcon kind={detectSourceKind(ev.source_file)} />
                    <span className="max-w-[125px] truncate">
                      {shortFileName(ev.source_file)}
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {activeEvidence && activeKind && (
            <div className="space-y-4 p-4">
              <div>
                <div className="flex items-center gap-1.5">
                  <SourceIcon kind={activeKind} />
                  <h3 className="text-[13px] font-semibold text-[#1D1D1F]">
                    {activeEvidence.label}
                  </h3>
                </div>
                <p className="mt-1 break-all font-mono text-[11px] text-[#86868B]">
                  {activeEvidence.source_file} · {activeEvidence.locator}
                  {formatConfidence(activeEvidence.confidence)
                    ? ` · ${formatConfidence(activeEvidence.confidence)}`
                    : ""}
                </p>
              </div>

              {activeKind === "image" && (
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() =>
                          setInlineZoom((z) =>
                            Math.max(1, +(z - 0.25).toFixed(2))
                          )
                        }
                        disabled={inlineZoom <= 1}
                        aria-label="Zoom out preview"
                        className="rounded-full bg-[#F5F5F7] p-1.5 text-[#1D1D1F] hover:bg-[#EAEAEF] disabled:opacity-40"
                      >
                        <ZoomOut className="h-3.5 w-3.5" />
                      </button>
                      <span className="px-1.5 font-mono text-[11px] tabular-nums text-[#6E6E73]">
                        {Math.round(inlineZoom * 100)}%
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setInlineZoom((z) =>
                            Math.min(3, +(z + 0.25).toFixed(2))
                          )
                        }
                        disabled={inlineZoom >= 3}
                        aria-label="Zoom in preview"
                        className="rounded-full bg-[#F5F5F7] p-1.5 text-[#1D1D1F] hover:bg-[#EAEAEF] disabled:opacity-40"
                      >
                        <ZoomIn className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <a
                        href={rawFileUrl(activeEvidence.source_file)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 rounded-full bg-[#F5F5F7] px-2.5 py-1 text-[11px] font-medium text-[#1D1D1F] hover:bg-[#EAEAEF]"
                      >
                        <ExternalLink className="h-3 w-3 text-[#6E6E73]" />
                        Open raw
                      </a>
                      <button
                        type="button"
                        onClick={() => {
                          setLightboxZoom(1);
                          setLightboxOpen(true);
                        }}
                        className="inline-flex items-center gap-1 rounded-full bg-[#1D1D1F] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-[#333336]"
                      >
                        <Maximize2 className="h-3 w-3" />
                        Quick Look
                      </button>
                    </div>
                  </div>

                  <div className="max-h-72 overflow-auto rounded-2xl border border-black/[0.06] bg-[#F5F5F7] p-2.5">
                    <img
                      src={rawFileUrl(activeEvidence.source_file)}
                      alt={activeEvidence.label}
                      style={{
                        transform: `scale(${inlineZoom})`,
                        transformOrigin: "top left",
                      }}
                      className="h-auto w-full rounded-xl object-contain transition-transform duration-150"
                    />
                  </div>
                </div>
              )}

              {activeKind === "pdf" && (
                <div className="space-y-2">
                  <div className="overflow-hidden rounded-2xl border border-black/[0.06] bg-[#F5F5F7] p-1.5">
                    <iframe
                      src={rawFileUrl(activeEvidence.source_file)}
                      title={activeEvidence.label}
                      className="h-72 w-full rounded-xl bg-white"
                    />
                  </div>
                  <div className="flex justify-end">
                    <a
                      href={rawFileUrl(activeEvidence.source_file)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-full bg-[#F5F5F7] px-3 py-1 text-[11px] font-medium text-[#0071E3] transition-colors hover:bg-[#EAEAEF]"
                    >
                      <ExternalLink className="h-3 w-3" />
                      Open PDF in new tab
                    </a>
                  </div>
                </div>
              )}

              {activeKind === "tabular" && (
                <div className="flex items-center justify-between gap-2 rounded-2xl border border-black/[0.06] bg-[#F5F5F7] p-3.5">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <FileSpreadsheet className="h-4 w-4 shrink-0 text-[#6E6E73]" />
                    <div className="min-w-0">
                      <div className="truncate font-mono text-xs font-medium text-[#1D1D1F]">
                        {shortFileName(activeEvidence.source_file)}
                      </div>
                      <div className="font-mono text-[11px] text-[#86868B]">
                        {activeEvidence.locator}
                      </div>
                    </div>
                  </div>
                  <a
                    href={rawFileUrl(activeEvidence.source_file)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex shrink-0 items-center gap-1 rounded-full bg-white px-3 py-1 text-[11px] font-medium text-[#0071E3] shadow-sm transition-colors hover:bg-black/[0.03]"
                  >
                    <ExternalLink className="h-3 w-3" />
                    Open raw
                  </a>
                </div>
              )}

              {/* Side-by-Side ERP Value vs Document Truth */}
              {(activeEvidence.erp_value || activeEvidence.doc_value) && (
                <div className="grid grid-cols-2 divide-x divide-black/[0.06] overflow-hidden rounded-2xl border border-black/[0.06] bg-[#F5F5F7]">
                  <div className="px-3.5 py-2.5">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
                      ERP Value
                    </div>
                    <div className="mt-1 break-words font-mono text-xs font-medium tabular-nums text-[#6E6E73]">
                      {activeEvidence.erp_value || "—"}
                    </div>
                  </div>
                  <div className="bg-white px-3.5 py-2.5">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-[#86868B]">
                      Document Truth
                    </div>
                    <div className="mt-1 break-words font-mono text-xs font-semibold tabular-nums text-[#1D1D1F]">
                      {activeEvidence.doc_value || "—"}
                    </div>
                  </div>
                </div>
              )}

              {/* Verbatim Quote Block */}
              {activeEvidence.verbatim_quote && (
                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[#86868B]">
                    Verbatim Quote
                  </div>
                  <blockquote className="rounded-2xl border-l-[3px] border-[#0071E3] bg-[#F5F5F7] px-3.5 py-3 font-mono text-xs leading-relaxed text-[#1D1D1F] whitespace-pre-wrap break-words">
                    {activeEvidence.verbatim_quote}
                  </blockquote>
                </div>
              )}

              {onOpenSearch && activeEvidence.verbatim_quote && (
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() =>
                      onOpenSearch(
                        activeEvidence.doc_value ||
                          activeEvidence.label ||
                          activeEvidence.source_file
                      )
                    }
                    className="inline-flex items-center gap-1 text-xs font-medium text-[#0071E3] hover:underline"
                  >
                    <Search className="h-3 w-3" />
                    Search related clauses
                  </button>
                </div>
              )}

              {evidenceList.length > 1 && (
                <div className="space-y-2 border-t border-black/[0.06] pt-3.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[#86868B]">
                    All Attached Sources ({evidenceList.length})
                  </div>
                  <div className="divide-y divide-black/[0.06] overflow-hidden rounded-2xl border border-black/[0.06]">
                    {evidenceList.map((ev, idx) => {
                      const selected = idx === selectedIndex;
                      return (
                        <button
                          key={`${ev.source_file}-${ev.locator}-${idx}`}
                          type="button"
                          onClick={() => setSelectedIndex(idx)}
                          className={`flex w-full items-start gap-2.5 px-3.5 py-2.5 text-left transition-colors ${
                            selected
                              ? "bg-[#0071E3]/[0.07]"
                              : "bg-white hover:bg-[#F5F5F7]"
                          }`}
                        >
                          <SourceIcon kind={detectSourceKind(ev.source_file)} />
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-xs font-medium text-[#1D1D1F]">
                              {ev.label}
                            </div>
                            <div className="truncate font-mono text-[10px] text-[#86868B]">
                              {shortFileName(ev.source_file)} · {ev.locator}
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Apple Quick Look Lightbox Modal */}
      {lightboxOpen && activeEvidence && activeKind === "image" && (
        <div
          className="fixed inset-0 z-50 flex flex-col bg-black/45 p-6 backdrop-blur-xl"
          onClick={() => setLightboxOpen(false)}
        >
          <div
            className="animate-apple-scale mx-auto flex h-full w-full max-w-6xl flex-col overflow-hidden rounded-[22px] border border-white/20 bg-white shadow-[0_24px_70px_rgba(0,0,0,0.3)]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3 border-b border-black/[0.06] bg-white/90 px-5 py-3 backdrop-blur-xl">
              <div className="min-w-0">
                <div className="truncate text-[13px] font-semibold text-[#1D1D1F]">
                  {activeEvidence.label}
                </div>
                <div className="truncate font-mono text-[11px] text-[#86868B]">
                  {activeEvidence.source_file} · {activeEvidence.locator}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() =>
                    setLightboxZoom((z) =>
                      Math.max(0.5, +(z - 0.25).toFixed(2))
                    )
                  }
                  aria-label="Zoom out full scan"
                  className="rounded-full bg-[#F5F5F7] p-1.5 text-[#1D1D1F] hover:bg-[#EAEAEF]"
                >
                  <ZoomOut className="h-4 w-4" />
                </button>
                <span className="min-w-[44px] text-center font-mono text-xs tabular-nums text-[#1D1D1F]">
                  {Math.round(lightboxZoom * 100)}%
                </span>
                <button
                  type="button"
                  onClick={() =>
                    setLightboxZoom((z) => Math.min(4, +(z + 0.25).toFixed(2)))
                  }
                  aria-label="Zoom in full scan"
                  className="rounded-full bg-[#F5F5F7] p-1.5 text-[#1D1D1F] hover:bg-[#EAEAEF]"
                >
                  <ZoomIn className="h-4 w-4" />
                </button>
                <a
                  href={rawFileUrl(activeEvidence.source_file)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-full bg-[#F5F5F7] px-3 py-1.5 text-xs font-medium text-[#0071E3] hover:bg-[#EAEAEF]"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  Open raw
                </a>
                <button
                  type="button"
                  onClick={() => setLightboxOpen(false)}
                  aria-label="Close lightbox"
                  className="rounded-full bg-[#F5F5F7] p-1.5 text-[#6E6E73] hover:bg-[#EAEAEF] hover:text-[#1D1D1F]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-auto bg-[#F5F5F7] p-6">
              <img
                src={rawFileUrl(activeEvidence.source_file)}
                alt={activeEvidence.label}
                style={{
                  transform: `scale(${lightboxZoom})`,
                  transformOrigin: "top left",
                }}
                className="mx-auto max-w-none rounded-xl border border-black/[0.06] bg-white shadow-sm transition-transform duration-150"
              />
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}

export default EvidenceViewer;
