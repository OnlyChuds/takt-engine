"use client";

import React, { useEffect, useState } from "react";
import {
  ExternalLink,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  Loader2,
  Mail,
  Maximize2,
  MessageSquare,
  Search,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { fetchFilePreview, rawFileUrl } from "@/lib/api";
import {
  cleanEmailLocator,
  formatSourceLabel,
  humanizeStatus,
  isRawPreviewable,
} from "@/lib/format";
import type { CaseDetail, EvidenceItem, FilePreviewData } from "@/lib/types";

export interface EvidenceViewerProps {
  caseDetail: CaseDetail | null;
  onClose?: () => void;
  onOpenSearch?: (query: string) => void;
  onScrollToThread?: () => void;
}

type SourceKind = "email" | "image" | "pdf" | "tabular";

function detectSourceKind(sourceFile: string): SourceKind {
  const lower = (sourceFile || "").trim().toLowerCase();
  if (lower.startsWith("email:")) return "email";
  const cleanPath = lower.split("?")[0].split("#")[0];
  if (/\.(jpg|jpeg|png|webp|gif)$/.test(cleanPath)) return "image";
  if (/\.pdf$/.test(cleanPath)) return "pdf";
  return "tabular";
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

function renderJsonPreview(data: unknown) {
  if (Array.isArray(data)) {
    return (
      <div className="space-y-2">
        {data.slice(0, 6).map((item, idx) => (
          <div
            key={idx}
            className="rounded-md border border-black/[0.06] bg-white p-3 text-xs"
          >
            {typeof item === "object" && item !== null ? (
              renderJsonObject(item as Record<string, unknown>)
            ) : (
              <span className="font-mono text-[#1D1D1F]">{String(item)}</span>
            )}
          </div>
        ))}
      </div>
    );
  }
  if (typeof data === "object" && data !== null) {
    return (
      <div className="rounded-md border border-black/[0.06] bg-white p-3">
        {renderJsonObject(data as Record<string, unknown>)}
      </div>
    );
  }
  return (
    <pre className="whitespace-pre-wrap font-mono text-[11px] text-[#1D1D1F]">
      {String(data ?? "")}
    </pre>
  );
}

function renderJsonObject(obj: Record<string, unknown>) {
  const headline =
    typeof obj.headline === "string"
      ? obj.headline
      : typeof obj.title === "string"
      ? obj.title
      : null;
  const summary =
    typeof obj.summary === "string"
      ? obj.summary
      : typeof obj.body === "string"
      ? obj.body
      : typeof obj.impact === "string"
      ? obj.impact
      : null;
  const source =
    typeof obj.source === "string"
      ? obj.source
      : typeof obj.publisher === "string"
      ? obj.publisher
      : null;
  const published =
    typeof obj.date === "string"
      ? obj.date
      : typeof obj.published_at === "string"
      ? obj.published_at
      : typeof obj.timestamp === "string"
      ? obj.timestamp
      : null;

  const extraEntries = Object.entries(obj).filter(
    ([k, v]) =>
      !["headline", "title", "summary", "body", "impact", "source", "publisher", "date", "published_at", "timestamp"].includes(k) &&
      v !== null &&
      v !== undefined &&
      v !== ""
  );

  return (
    <div className="space-y-2 text-xs">
      {(source || published) && (
        <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-[#6E6E73]">
          {source && <span>{source}</span>}
          {source && published && <span>·</span>}
          {published && <span>{published}</span>}
        </div>
      )}
      {headline && (
        <div className="font-display text-[13px] font-semibold leading-snug text-[#1D1D1F]">
          {headline}
        </div>
      )}
      {summary && (
        <p className="text-[12px] leading-relaxed text-[#424245]">{summary}</p>
      )}
      {extraEntries.length > 0 && (
        <dl className="grid grid-cols-1 gap-1.5 border-t border-black/[0.06] pt-2">
          {extraEntries.slice(0, 8).map(([k, v]) => (
            <div key={k} className="flex items-baseline justify-between gap-2">
              <dt className="shrink-0 font-mono text-[10px] uppercase tracking-wide text-[#6E6E73]">
                {k.replace(/_/g, " ")}
              </dt>
              <dd className="min-w-0 truncate text-right font-mono text-[11px] text-[#1D1D1F]">
                {typeof v === "object" ? JSON.stringify(v) : String(v)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

export function EvidenceViewer({
  caseDetail,
  onClose,
  onOpenSearch,
  onScrollToThread,
}: EvidenceViewerProps) {
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [inlineZoom, setInlineZoom] = useState(1);
  const [lightboxZoom, setLightboxZoom] = useState(1);
  const [imgError, setImgError] = useState(false);
  const [lightboxImgError, setLightboxImgError] = useState(false);
  const [pdfError, setPdfError] = useState(false);

  const [previewData, setPreviewData] = useState<FilePreviewData | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const evidenceList: EvidenceItem[] = caseDetail?.evidence ?? [];
  const safeIndex = Math.min(selectedIndex, Math.max(0, evidenceList.length - 1));

  useEffect(() => {
    setSelectedIndex(0);
    setLightboxOpen(false);
    setInlineZoom(1);
    setLightboxZoom(1);
    setImgError(false);
    setLightboxImgError(false);
    setPdfError(false);
  }, [caseDetail?.case_id]);

  useEffect(() => {
    setInlineZoom(1);
    setImgError(false);
    setLightboxImgError(false);
    setPdfError(false);
  }, [safeIndex]);

  useEffect(() => {
    if (!lightboxOpen) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLightboxOpen(false);
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [lightboxOpen]);

  const activeEvidence: EvidenceItem | null = evidenceList[safeIndex] ?? null;
  const activeKind = activeEvidence
    ? detectSourceKind(activeEvidence.source_file)
    : null;
  const rawPreviewable = activeEvidence
    ? isRawPreviewable(activeEvidence.source_file)
    : false;

  useEffect(() => {
    if (
      !activeEvidence ||
      activeKind !== "tabular" ||
      !isRawPreviewable(activeEvidence.source_file)
    ) {
      setPreviewData(null);
      setPreviewLoading(false);
      setPreviewError(null);
      return;
    }

    let cancelled = false;
    setPreviewLoading(true);
    setPreviewError(null);
    setPreviewData(null);

    fetchFilePreview(activeEvidence.source_file, activeEvidence.locator)
      .then((res) => {
        if (!cancelled) setPreviewData(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setPreviewError(
            err instanceof Error ? err.message : "Preview unavailable"
          );
        }
      })
      .finally(() => {
        if (!cancelled) setPreviewLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeEvidence?.source_file, activeEvidence?.locator, activeKind, activeEvidence]);

  const confidenceBadge =
    activeEvidence && typeof activeEvidence.confidence === "number"
      ? activeEvidence.confidence >= 0.999
        ? "Deterministic"
        : `${Math.round(activeEvidence.confidence * 100)}% verified`
      : null;

  const headerLocator = activeEvidence
    ? activeKind === "email"
      ? cleanEmailLocator(activeEvidence.locator)
      : activeEvidence.locator
    : "";

  const displayErpValue = activeEvidence
    ? activeKind === "email" && activeEvidence.erp_value
      ? humanizeStatus(activeEvidence.erp_value)
      : activeEvidence.erp_value
    : "";

  const isValueMismatch = Boolean(
    activeEvidence?.erp_value &&
      activeEvidence?.doc_value &&
      activeEvidence.erp_value.trim().toLowerCase() !==
        activeEvidence.doc_value.trim().toLowerCase()
  );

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
                const selected = idx === safeIndex;
                const tabLabel = formatSourceLabel(ev.source_file, ev.locator);
                return (
                  <button
                    key={`${ev.source_file}-${ev.locator}-${idx}`}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    title={tabLabel}
                    onClick={() => setSelectedIndex(idx)}
                    className={`inline-flex shrink-0 items-center gap-2 rounded-md px-3 py-1 text-[11px] font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#5856D6]/35 ${
                      selected
                        ? "border border-[#5856D6]/20 bg-[#5856D6]/[0.09] text-[#5856D6]"
                        : "text-[#6E6E73] hover:bg-white/60 hover:text-[#1D1D1F]"
                    }`}
                  >
                    <SourceIcon kind={detectSourceKind(ev.source_file)} />
                    <span className="max-w-[140px] truncate">{tabLabel}</span>
                  </button>
                );
              })}
            </div>
          )}

          {activeEvidence && activeKind && (
            <div className="space-y-4 p-4">
              {/* Source Header + Confidence + Open raw / View in thread */}
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <SourceIcon kind={activeKind} />
                    <h3 className="truncate font-display text-[14px] font-semibold text-[#1D1D1F]">
                      {activeEvidence.label}
                    </h3>
                    {confidenceBadge && (
                      <span
                        className={`inline-flex shrink-0 items-center rounded px-1.5 py-0.5 font-mono text-[10px] font-medium ${
                          confidenceBadge === "Deterministic"
                            ? "bg-[#34C759]/12 text-[#1D8348]"
                            : "bg-[#5856D6]/10 text-[#5856D6]"
                        }`}
                      >
                        {confidenceBadge}
                      </span>
                    )}
                  </div>
                  <p className="mt-1 break-words font-mono text-[11px] text-[#6E6E73]">
                    {formatSourceLabel(
                      activeEvidence.source_file,
                      activeEvidence.locator
                    )}
                    {headerLocator && activeKind !== "email"
                      ? ` · ${headerLocator}`
                      : activeKind === "email" && headerLocator
                      ? ` · ${headerLocator}`
                      : ""}
                  </p>
                </div>

                {rawPreviewable ? (
                  <a
                    href={rawFileUrl(activeEvidence.source_file)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex shrink-0 items-center gap-1 rounded-md bg-[#F5F5F7] px-3 py-1 text-[11px] font-medium text-[#5856D6] transition-colors hover:bg-[#5856D6]/10"
                  >
                    <ExternalLink className="h-3 w-3" />
                    Open raw
                  </a>
                ) : activeKind === "email" && onScrollToThread ? (
                  <button
                    type="button"
                    onClick={onScrollToThread}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md bg-[#5856D6]/10 px-3 py-1 text-[11px] font-medium text-[#5856D6] transition-colors hover:bg-[#5856D6]/15"
                  >
                    <MessageSquare className="h-3 w-3" />
                    View in thread
                  </button>
                ) : null}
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
                        setLightboxImgError(false);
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
                          width: `${Math.round(inlineZoom * 100)}%`,
                        }}
                        className="h-auto max-w-none rounded-md object-contain transition-[width] duration-150"
                      />
                    )}
                  </div>
                </div>
              )}

              {activeKind === "pdf" && (
                <div className="overflow-hidden rounded-lg border border-black/[0.06] bg-[#F5F5F7] p-1">
                  {pdfError ? (
                    <div className="flex h-40 flex-col items-center justify-center gap-2 px-4 text-center text-xs text-[#6E6E73]">
                      <span>Inline PDF preview unavailable.</span>
                      {rawPreviewable && (
                        <a
                          href={rawFileUrl(activeEvidence.source_file)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="font-medium text-[#5856D6] hover:underline"
                        >
                          Open document in new tab
                        </a>
                      )}
                    </div>
                  ) : (
                    <iframe
                      src={rawFileUrl(activeEvidence.source_file)}
                      title={activeEvidence.label}
                      onError={() => setPdfError(true)}
                      className="h-72 w-full rounded-md bg-white"
                    />
                  )}
                </div>
              )}

              {activeKind === "tabular" && rawPreviewable && (
                <div className="overflow-hidden rounded-lg border border-black/[0.06] bg-[#F5F5F7] p-2">
                  {previewLoading ? (
                    <div className="flex h-28 items-center justify-center gap-2 text-xs text-[#6E6E73]">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-[#5856D6]" />
                      <span>Loading file preview...</span>
                    </div>
                  ) : previewError ? (
                    <div className="px-3 py-4 text-center text-xs text-[#6E6E73]">
                      Inline preview unavailable ({previewError})
                    </div>
                  ) : previewData?.kind === "table" && previewData.rows ? (
                    <div className="space-y-1.5">
                      <div className="max-h-60 overflow-auto rounded-md border border-black/[0.06] bg-white">
                        <table className="w-full border-collapse text-left font-mono text-[11px]">
                          {previewData.headers &&
                            previewData.headers.length > 0 && (
                              <thead className="sticky top-0 border-b border-black/[0.06] bg-[#F8F9FA] text-[10px] font-semibold text-[#6E6E73]">
                                <tr>
                                  {previewData.headers.map((h, i) => (
                                    <th
                                      key={i}
                                      className="whitespace-nowrap px-2.5 py-1.5"
                                    >
                                      {h}
                                    </th>
                                  ))}
                                </tr>
                              </thead>
                            )}
                          <tbody className="divide-y divide-black/[0.04]">
                            {previewData.rows.map((row, rIdx) => {
                              const isHighlighted =
                                previewData.highlighted_row != null &&
                                rIdx === previewData.highlighted_row;
                              return (
                                <tr
                                  key={rIdx}
                                  className={
                                    isHighlighted
                                      ? "bg-[#5856D6]/[0.09] font-medium text-[#1D1D1F]"
                                      : "text-[#424245] hover:bg-[#F8F9FA]"
                                  }
                                >
                                  {row.map((cell, cIdx) => (
                                    <td
                                      key={cIdx}
                                      className={`whitespace-nowrap px-2.5 py-1.5 tabular-nums ${
                                        isHighlighted && cIdx === 0
                                          ? "border-l-2 border-l-[#5856D6]"
                                          : ""
                                      }`}
                                    >
                                      {cell === null || cell === undefined
                                        ? "—"
                                        : String(cell)}
                                    </td>
                                  ))}
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                      {(previewData.truncated ||
                        previewData.total_rows != null) && (
                        <div className="flex items-center justify-between px-1 font-mono text-[10px] text-[#6E6E73]">
                          <span>
                            Showing {previewData.rows.length}
                            {previewData.total_rows != null
                              ? ` of ${previewData.total_rows}`
                              : ""}{" "}
                            rows
                          </span>
                          {previewData.highlighted_row != null && (
                            <span className="text-[#5856D6]">
                              Matched row highlighted
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                  ) : previewData?.kind === "document" ? (
                    <div className="max-h-64 space-y-2.5 overflow-y-auto rounded-md border border-black/[0.06] bg-white p-3 text-xs leading-relaxed text-[#1D1D1F]">
                      {(previewData.paragraphs || []).map((p, idx) => (
                        <p key={idx} className="whitespace-pre-wrap">
                          {p}
                        </p>
                      ))}
                      {(previewData.tables || []).map((tbl, tIdx) => (
                        <div
                          key={tIdx}
                          className="overflow-x-auto rounded border border-black/[0.06]"
                        >
                          <table className="w-full border-collapse text-left font-mono text-[10px]">
                            <tbody className="divide-y divide-black/[0.05]">
                              {tbl.map((r, rIdx) => (
                                <tr key={rIdx}>
                                  {r.map((cell, cIdx) => (
                                    <td
                                      key={cIdx}
                                      className="whitespace-nowrap px-2 py-1 text-[#1D1D1F]"
                                    >
                                      {cell ?? "—"}
                                    </td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ))}
                    </div>
                  ) : previewData?.kind === "json" ? (
                    <div className="max-h-64 overflow-y-auto">
                      {renderJsonPreview(previewData.data)}
                    </div>
                  ) : previewData?.text ? (
                    <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded-md border border-black/[0.06] bg-white p-3 font-mono text-[11px] leading-relaxed text-[#1D1D1F]">
                      {previewData.text}
                    </pre>
                  ) : null}
                </div>
              )}

              {/* Flat Hairline-Divided ERP / Case State vs Ground Truth */}
              {(activeEvidence.erp_value || activeEvidence.doc_value) && (
                <div className="grid grid-cols-2 divide-x divide-black/[0.06] border-y border-black/[0.06] py-3">
                  <div className="pr-3">
                    <div className="font-display text-[11px] font-semibold text-[#6E6E73]">
                      {activeKind === "email" ? "Case State" : "ERP"}
                    </div>
                    <div className="mt-1 break-words font-mono text-xs font-medium tabular-nums text-[#6E6E73]">
                      {displayErpValue || "—"}
                    </div>
                  </div>
                  <div className="pl-3">
                    <div className="flex items-center gap-1.5 font-display text-[11px] font-semibold text-[#1D1D1F]">
                      <span>Ground Truth</span>
                      {isValueMismatch && (
                        <span className="h-1.5 w-1.5 rounded-full bg-[#5856D6]" />
                      )}
                    </div>
                    <div
                      className={`mt-1 break-words font-mono text-xs font-semibold tabular-nums ${
                        isValueMismatch ? "text-[#5856D6]" : "text-[#1D1D1F]"
                      }`}
                    >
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
                  {formatSourceLabel(
                    activeEvidence.source_file,
                    activeEvidence.locator
                  )}{" "}
                  · {activeEvidence.locator}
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
                {rawPreviewable && (
                  <a
                    href={rawFileUrl(activeEvidence.source_file)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-md bg-[#F5F5F7] px-3 py-2 text-xs font-medium text-[#5856D6] hover:bg-[#5856D6]/10"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    Open raw
                  </a>
                )}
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
              {lightboxImgError ? (
                <div className="flex h-full min-h-[240px] flex-col items-center justify-center gap-2 text-center text-xs text-[#6E6E73]">
                  <span>Full-resolution scan could not be loaded.</span>
                </div>
              ) : (
                <img
                  src={rawFileUrl(activeEvidence.source_file)}
                  alt={activeEvidence.label}
                  onError={() => setLightboxImgError(true)}
                  style={{
                    width: `${Math.round(lightboxZoom * 100)}%`,
                  }}
                  className="mx-auto h-auto max-w-none rounded-lg border border-black/[0.06] bg-white shadow-sm transition-[width] duration-150"
                />
              )}
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}

export default EvidenceViewer;
