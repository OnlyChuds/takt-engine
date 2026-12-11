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
  const cls = "h-3.5 w-3.5 shrink-0 text-[#6B7280]";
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
    <aside className="flex h-full w-full xl:w-[400px] shrink-0 flex-col border-l border-[#E5E7EB] bg-white">
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-[#E5E7EB] px-4 py-3">
        <div className="flex items-baseline gap-1.5">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-[#111827]">
            Source Proof
          </h2>
          {caseDetail && (
            <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
              ({evidenceList.length})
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
              className="inline-flex items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2 py-1 text-[11px] font-medium text-[#4B5563] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827]"
            >
              <Search className="h-3 w-3 text-[#6B7280]" />
              <span>Search related clauses</span>
            </button>
          )}
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label="Close source proof drawer"
              className="rounded-md p-1 text-[#6B7280] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827]"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {!caseDetail ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6 py-12 text-center">
          <p className="text-xs font-medium text-[#4B5563]">No case selected</p>
          <p className="mt-1 text-[11px] text-[#6B7280]">
            Select a case to inspect scans, contract PDFs, and verbatim quotes.
          </p>
        </div>
      ) : evidenceList.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6 py-12 text-center">
          <p className="text-xs font-medium text-[#4B5563]">
            No source citations attached
          </p>
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto">
          {/* File Selector Tabs when multiple sources exist */}
          {evidenceList.length > 1 && (
            <div className="flex items-center gap-1 overflow-x-auto border-b border-[#E5E7EB] bg-[#F8F9FA] px-3 py-2">
              {evidenceList.map((ev, idx) => {
                const selected = idx === selectedIndex;
                return (
                  <button
                    key={`${ev.source_file}-${ev.locator}-${idx}`}
                    type="button"
                    onClick={() => setSelectedIndex(idx)}
                    className={`inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      selected
                        ? "bg-white text-[#111827] border border-[#D1D5DB]"
                        : "text-[#6B7280] hover:bg-white/70 hover:text-[#111827]"
                    }`}
                  >
                    <SourceIcon kind={detectSourceKind(ev.source_file)} />
                    <span className="max-w-[130px] truncate">
                      {shortFileName(ev.source_file)}
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {activeEvidence && activeKind && (
            <div className="p-4 space-y-4">
              {/* Source Title + Quiet Mono Metadata Line */}
              <div>
                <div className="flex items-center gap-1.5">
                  <SourceIcon kind={activeKind} />
                  <h3 className="text-xs font-semibold text-[#111827]">
                    {activeEvidence.label}
                  </h3>
                </div>
                <p className="mt-1 break-all font-mono text-[11px] text-[#6B7280]">
                  {activeEvidence.source_file} · {activeEvidence.locator}
                  {formatConfidence(activeEvidence.confidence)
                    ? ` · ${formatConfidence(activeEvidence.confidence)}`
                    : ""}
                </p>
              </div>

              {/* Natural Document Frame */}
              {activeKind === "image" && (
                <div className="space-y-2">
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
                        className="rounded-md border border-[#D1D5DB] bg-white p-1 text-[#4B5563] hover:bg-[#F3F4F6] disabled:opacity-40"
                      >
                        <ZoomOut className="h-3.5 w-3.5" />
                      </button>
                      <span className="px-1 font-mono text-[11px] tabular-nums text-[#6B7280]">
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
                        className="rounded-md border border-[#D1D5DB] bg-white p-1 text-[#4B5563] hover:bg-[#F3F4F6] disabled:opacity-40"
                      >
                        <ZoomIn className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <a
                        href={rawFileUrl(activeEvidence.source_file)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2 py-1 text-[11px] font-medium text-[#4B5563] hover:bg-[#F3F4F6] hover:text-[#111827]"
                      >
                        <ExternalLink className="h-3 w-3" />
                        Open raw
                      </a>
                      <button
                        type="button"
                        onClick={() => {
                          setLightboxZoom(1);
                          setLightboxOpen(true);
                        }}
                        className="inline-flex items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2 py-1 text-[11px] font-medium text-[#111827] hover:bg-[#F3F4F6]"
                      >
                        <Maximize2 className="h-3 w-3" />
                        Expand
                      </button>
                    </div>
                  </div>

                  <div className="max-h-72 overflow-auto rounded-lg border border-[#E5E7EB] bg-[#F8F9FA] p-2">
                    <img
                      src={rawFileUrl(activeEvidence.source_file)}
                      alt={activeEvidence.label}
                      style={{
                        transform: `scale(${inlineZoom})`,
                        transformOrigin: "top left",
                      }}
                      className="h-auto w-full rounded object-contain transition-transform duration-150"
                    />
                  </div>
                </div>
              )}

              {activeKind === "pdf" && (
                <div className="space-y-2">
                  <div className="overflow-hidden rounded-lg border border-[#E5E7EB] bg-[#F8F9FA] p-1">
                    <iframe
                      src={rawFileUrl(activeEvidence.source_file)}
                      title={activeEvidence.label}
                      className="h-72 w-full rounded bg-white"
                    />
                  </div>
                  <div className="flex justify-end">
                    <a
                      href={rawFileUrl(activeEvidence.source_file)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-md border border-[#D1D5DB] bg-white px-2.5 py-1 text-[11px] font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6]"
                    >
                      <ExternalLink className="h-3 w-3 text-[#6B7280]" />
                      Open raw
                    </a>
                  </div>
                </div>
              )}

              {activeKind === "tabular" && (
                <div className="flex items-center justify-between gap-2 rounded-lg border border-[#E5E7EB] bg-[#F8F9FA] p-3">
                  <div className="flex items-center gap-2 min-w-0">
                    <FileSpreadsheet className="h-4 w-4 shrink-0 text-[#6B7280]" />
                    <div className="min-w-0">
                      <div className="truncate font-mono text-xs text-[#111827]">
                        {shortFileName(activeEvidence.source_file)}
                      </div>
                      <div className="font-mono text-[11px] text-[#6B7280]">
                        {activeEvidence.locator}
                      </div>
                    </div>
                  </div>
                  <a
                    href={rawFileUrl(activeEvidence.source_file)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2.5 py-1 text-[11px] font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6]"
                  >
                    <ExternalLink className="h-3 w-3 text-[#6B7280]" />
                    Open raw
                  </a>
                </div>
              )}

              {/* Side-by-Side ERP Value vs Document Truth */}
              {(activeEvidence.erp_value || activeEvidence.doc_value) && (
                <div className="grid grid-cols-2 divide-x divide-[#E5E7EB] overflow-hidden rounded-lg border border-[#E5E7EB] bg-[#F8F9FA]">
                  <div className="px-3 py-2">
                    <div className="text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
                      ERP Value
                    </div>
                    <div className="mt-0.5 break-words font-mono text-xs font-medium tabular-nums text-[#4B5563]">
                      {activeEvidence.erp_value || "—"}
                    </div>
                  </div>
                  <div className="px-3 py-2 bg-white">
                    <div className="text-[10px] font-medium uppercase tracking-wider text-[#6B7280]">
                      Document Truth
                    </div>
                    <div className="mt-0.5 break-words font-mono text-xs font-semibold tabular-nums text-[#111827]">
                      {activeEvidence.doc_value || "—"}
                    </div>
                  </div>
                </div>
              )}

              {/* Verbatim Quote Block */}
              {activeEvidence.verbatim_quote && (
                <div className="space-y-1.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#6B7280]">
                    Verbatim Quote
                  </div>
                  <blockquote className="border-l-2 border-[#111827] bg-[#F8F9FA] px-3 py-2.5 font-mono text-xs leading-relaxed text-[#111827] whitespace-pre-wrap break-words">
                    {activeEvidence.verbatim_quote}
                  </blockquote>
                </div>
              )}

              {/* Footer Action + All Citations List */}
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
                    className="inline-flex items-center gap-1 text-xs font-medium text-[#4B5563] hover:text-[#111827]"
                  >
                    <Search className="h-3 w-3" />
                    Search related clauses
                  </button>
                </div>
              )}

              {evidenceList.length > 1 && (
                <div className="border-t border-[#E5E7EB] pt-3 space-y-2">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#6B7280]">
                    All Attached Sources ({evidenceList.length})
                  </div>
                  <div className="divide-y divide-[#E5E7EB] overflow-hidden rounded-lg border border-[#E5E7EB]">
                    {evidenceList.map((ev, idx) => {
                      const selected = idx === selectedIndex;
                      return (
                        <button
                          key={`${ev.source_file}-${ev.locator}-${idx}`}
                          type="button"
                          onClick={() => setSelectedIndex(idx)}
                          className={`flex w-full items-start gap-2 px-3 py-2 text-left transition-colors ${
                            selected ? "bg-[#F3F4F6]" : "bg-white hover:bg-[#F8F9FA]"
                          }`}
                        >
                          <SourceIcon kind={detectSourceKind(ev.source_file)} />
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-xs font-medium text-[#111827]">
                              {ev.label}
                            </div>
                            <div className="truncate font-mono text-[10px] text-[#6B7280]">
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

      {/* Full Scan Lightbox Modal */}
      {lightboxOpen && activeEvidence && activeKind === "image" && (
        <div
          className="fixed inset-0 z-50 flex flex-col bg-black/40 p-4 backdrop-blur-[2px]"
          onClick={() => setLightboxOpen(false)}
        >
          <div
            className="flex items-center justify-between gap-3 rounded-t-lg border border-b-0 border-[#E5E7EB] bg-white px-4 py-2.5 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="min-w-0">
              <div className="truncate text-xs font-semibold text-[#111827]">
                {activeEvidence.label}
              </div>
              <div className="truncate font-mono text-[11px] text-[#6B7280]">
                {activeEvidence.source_file} · {activeEvidence.locator}
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() =>
                  setLightboxZoom((z) => Math.max(0.5, +(z - 0.25).toFixed(2)))
                }
                aria-label="Zoom out full scan"
                className="rounded-md border border-[#D1D5DB] bg-white p-1.5 text-[#4B5563] hover:bg-[#F3F4F6]"
              >
                <ZoomOut className="h-4 w-4" />
              </button>
              <span className="min-w-[44px] text-center font-mono text-xs tabular-nums text-[#111827]">
                {Math.round(lightboxZoom * 100)}%
              </span>
              <button
                type="button"
                onClick={() =>
                  setLightboxZoom((z) => Math.min(4, +(z + 0.25).toFixed(2)))
                }
                aria-label="Zoom in full scan"
                className="rounded-md border border-[#D1D5DB] bg-white p-1.5 text-[#4B5563] hover:bg-[#F3F4F6]"
              >
                <ZoomIn className="h-4 w-4" />
              </button>
              <a
                href={rawFileUrl(activeEvidence.source_file)}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2.5 py-1.5 text-xs font-medium text-[#111827] hover:bg-[#F3F4F6]"
              >
                <ExternalLink className="h-3.5 w-3.5 text-[#6B7280]" />
                Open raw
              </a>
              <button
                type="button"
                onClick={() => setLightboxOpen(false)}
                aria-label="Close lightbox"
                className="rounded-md border border-[#D1D5DB] bg-white p-1.5 text-[#6B7280] hover:bg-[#F3F4F6] hover:text-[#111827]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          <div
            className="flex-1 overflow-auto rounded-b-lg border border-[#E5E7EB] bg-[#F8F9FA] p-6 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <img
              src={rawFileUrl(activeEvidence.source_file)}
              alt={activeEvidence.label}
              style={{
                transform: `scale(${lightboxZoom})`,
                transformOrigin: "top left",
              }}
              className="mx-auto max-w-none rounded border border-[#E5E7EB] bg-white transition-transform duration-150"
            />
          </div>
        </div>
      )}
    </aside>
  );
}

export default EvidenceViewer;
