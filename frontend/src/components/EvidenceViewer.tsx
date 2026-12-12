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
  const [imgError, setImgError] = useState(false);

  const evidenceList: EvidenceItem[] = caseDetail?.evidence ?? [];

  useEffect(() => {
    setSelectedIndex(0);
    setLightboxOpen(false);
    setInlineZoom(1);
    setLightboxZoom(1);
    setImgError(false);
  }, [caseDetail?.case_id]);

  useEffect(() => {
    setInlineZoom(1);
    setImgError(false);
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
    <aside className="flex h-full w-full lg:w-[320px] xl:w-[380px] shrink-0 flex-col bg-white">
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-black/[0.06] px-4 py-3">
        <div className="flex items-baseline gap-2">
          <h2 className="font-display text-[14px] font-semibold tracking-[-0.015em] text-[#1D1D1F]">
            Source Proof
          </h2>
          {caseDetail && (
            <span className="font-mono text-[11px] tabular-nums text-[#6E6E73]">
              {evidenceList.length}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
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
              className="inline-flex items-center gap-1 rounded-md bg-[#F5F5F7] px-3 py-1 text-[11px] font-medium text-[#1D1D1F] transition-colors hover:bg-[#EAEAEF] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35"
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
              className="rounded-md p-1 text-[#6E6E73] transition-colors hover:bg-[#F5F5F7] hover:text-[#1D1D1F] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {!caseDetail ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6 py-12 text-center">
          <p className="font-display text-[13px] font-semibold text-[#1D1D1F]">
            No case selected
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
            <div
              role="tablist"
              aria-label="Attached evidence files"
              className="flex flex-wrap items-center gap-2 border-b border-black/[0.06] bg-[#F5F5F7]/60 px-4 py-2"
            >
              {evidenceList.map((ev, idx) => {
                const selected = idx === selectedIndex;
                return (
                  <button
                    key={`${ev.source_file}-${ev.locator}-${idx}`}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    title={ev.source_file}
                    onClick={() => setSelectedIndex(idx)}
                    className={`inline-flex shrink-0 items-center gap-2 rounded-md px-3 py-1 text-[11px] font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35 ${
                      selected
                        ? "border border-[#5856D6]/20 bg-[#5856D6]/[0.09] text-[#5856D6]"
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
              {/* Single Consistent Source Header + Open raw */}
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <SourceIcon kind={activeKind} />
                    <h3 className="truncate font-display text-[14px] font-semibold text-[#1D1D1F]">
                      {activeEvidence.label}
                    </h3>
                  </div>
                  <p className="mt-1 break-words font-mono text-[11px] text-[#6E6E73]">
                    {shortFileName(activeEvidence.source_file)} ·{" "}
                    {activeEvidence.locator}
                  </p>
                </div>

                <a
                  href={rawFileUrl(activeEvidence.source_file)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex shrink-0 items-center gap-1 rounded-md bg-[#F5F5F7] px-3 py-1 text-[11px] font-medium text-[#5856D6] transition-colors hover:bg-[#5856D6]/10"
                >
                  <ExternalLink className="h-3 w-3" />
                  Open raw
                </a>
              </div>

              {activeKind === "image" && (
                <div className="space-y-3">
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
                        className="rounded-md bg-[#F5F5F7] p-2 text-[#1D1D1F] hover:bg-[#EAEAEF] disabled:opacity-40"
                      >
                        <ZoomOut className="h-3.5 w-3.5" />
                      </button>
                      <span className="px-2 font-mono text-[11px] tabular-nums text-[#6E6E73]">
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
                        className="rounded-md bg-[#F5F5F7] p-2 text-[#1D1D1F] hover:bg-[#EAEAEF] disabled:opacity-40"
                      >
                        <ZoomIn className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setLightboxZoom(1);
                        setLightboxOpen(true);
                      }}
                      className="inline-flex items-center gap-2 rounded-md bg-[#5856D6]/10 px-3 py-1 text-[11px] font-medium text-[#5856D6] transition-colors hover:bg-[#5856D6]/15"
                    >
                      <Maximize2 className="h-3 w-3" />
                      Quick Look
                    </button>
                  </div>

                  <div className="max-h-72 overflow-auto rounded-lg border border-black/[0.06] bg-[#F5F5F7] p-2">
                    {imgError ? (
                      <div className="flex h-36 flex-col items-center justify-center gap-2 text-center text-xs text-[#6E6E73]">
                        <span>Preview unavailable for this scan.</span>
                      </div>
                    ) : (
                      <img
                        src={rawFileUrl(activeEvidence.source_file)}
                        alt={activeEvidence.label}
                        onError={() => setImgError(true)}
                        style={{
                          transform: `scale(${inlineZoom})`,
                          transformOrigin: "top left",
                        }}
                        className="h-auto w-full rounded-md object-contain transition-transform duration-150"
                      />
                    )}
                  </div>
                </div>
              )}

              {activeKind === "pdf" && (
                <div className="overflow-hidden rounded-lg border border-black/[0.06] bg-[#F5F5F7] p-1">
                  <iframe
                    src={rawFileUrl(activeEvidence.source_file)}
                    title={activeEvidence.label}
                    className="h-72 w-full rounded-md bg-white"
                  />
                </div>
              )}

              {/* Flat Hairline-Divided ERP vs Ground Truth (No Extra Box) */}
              {(activeEvidence.erp_value || activeEvidence.doc_value) && (
                <div className="grid grid-cols-2 divide-x divide-black/[0.06] border-y border-black/[0.06] py-3">
                  <div className="pr-3">
                    <div className="font-display text-[11px] font-semibold text-[#6E6E73]">
                      ERP
                    </div>
                    <div className="mt-1 break-words font-mono text-xs font-medium tabular-nums text-[#6E6E73]">
                      {activeEvidence.erp_value || "—"}
                    </div>
                  </div>
                  <div className="pl-3">
                    <div className="font-display text-[11px] font-semibold text-[#1D1D1F]">
                      Ground Truth
                    </div>
                    <div className="mt-1 break-words font-mono text-xs font-semibold tabular-nums text-[#1D1D1F]">
                      {activeEvidence.doc_value || "—"}
                    </div>
                  </div>
                </div>
              )}

              {/* Verbatim Quote */}
              {activeEvidence.verbatim_quote && (
                <div className="space-y-2">
                  <div className="font-display text-[11px] font-semibold text-[#6E6E73]">
                    Quote
                  </div>
                  <blockquote className="rounded-lg bg-[#5856D6]/[0.045] px-4 py-3 font-mono text-xs leading-relaxed text-[#1D1D1F] whitespace-pre-wrap break-words">
                    {activeEvidence.verbatim_quote}
                  </blockquote>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Apple Quick Look Lightbox Modal */}
      {lightboxOpen && activeEvidence && activeKind === "image" && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={activeEvidence.label}
          className="fixed inset-0 z-50 flex flex-col bg-black/45 p-6 backdrop-blur-xl"
          onClick={() => setLightboxOpen(false)}
        >
          <div
            className="animate-apple-scale mx-auto flex h-full w-full max-w-6xl flex-col overflow-hidden rounded-lg border border-white/20 bg-white shadow-[0_24px_70px_rgba(0,0,0,0.3)]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3 border-b border-black/[0.06] bg-white/90 px-5 py-3 backdrop-blur-xl">
              <div className="min-w-0">
                <div className="truncate font-display text-[14px] font-semibold text-[#1D1D1F]">
                  {activeEvidence.label}
                </div>
                <div className="truncate font-mono text-[11px] text-[#6E6E73]">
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
                  className="rounded-md bg-[#F5F5F7] p-2 text-[#1D1D1F] hover:bg-[#EAEAEF]"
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
                  className="rounded-md bg-[#F5F5F7] p-2 text-[#1D1D1F] hover:bg-[#EAEAEF]"
                >
                  <ZoomIn className="h-4 w-4" />
                </button>
                <a
                  href={rawFileUrl(activeEvidence.source_file)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-md bg-[#F5F5F7] px-3 py-2 text-xs font-medium text-[#5856D6] hover:bg-[#5856D6]/10"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  Open raw
                </a>
                <button
                  type="button"
                  onClick={() => setLightboxOpen(false)}
                  aria-label="Close lightbox"
                  className="rounded-md bg-[#F5F5F7] p-2 text-[#6E6E73] hover:bg-[#EAEAEF] hover:text-[#1D1D1F]"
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
                className="mx-auto max-w-none rounded-lg border border-black/[0.06] bg-white shadow-sm transition-transform duration-150"
              />
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}

export default EvidenceViewer;
