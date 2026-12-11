"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { ExternalLink, FileSearch, Loader2, Search, X } from "lucide-react";
import { rawFileUrl, searchClauses } from "@/lib/api";
import type { SearchHit } from "@/lib/types";

interface ClauseSearchModalProps {
  open: boolean;
  onClose: () => void;
  initialQuery?: string;
}

const SUGGESTED_CHIPS = [
  "liquidated damages",
  "shutdown",
  "conditional release",
  "price changes",
  "AQL",
];

export function ClauseSearchModal({
  open,
  onClose,
  initialQuery = "",
}: ClauseSearchModalProps) {
  const [query, setQuery] = useState(initialQuery);
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hasSearched, setHasSearched] = useState(false);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const requestSeqRef = useRef(0);

  const runSearch = useCallback(async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed) {
      setHits([]);
      setHasSearched(false);
      setError(null);
      return;
    }

    const seq = ++requestSeqRef.current;
    setLoading(true);
    setError(null);
    setHasSearched(true);

    try {
      const results = await searchClauses(trimmed);
      if (seq === requestSeqRef.current) {
        setHits(results);
      }
    } catch (err) {
      if (seq === requestSeqRef.current) {
        setError(
          err instanceof Error ? err.message : "Clause search failed"
        );
        setHits([]);
      }
    } finally {
      if (seq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setQuery(initialQuery);
    if (initialQuery.trim()) {
      void runSearch(initialQuery);
    } else {
      setHits([]);
      setHasSearched(false);
      setError(null);
    }
    const timer = setTimeout(() => {
      inputRef.current?.focus();
    }, 20);
    return () => clearTimeout(timer);
  }, [open, initialQuery, runSearch]);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (!trimmed) {
      setHits([]);
      setHasSearched(false);
      return;
    }
    const timer = setTimeout(() => {
      void runSearch(trimmed);
    }, 260);
    return () => clearTimeout(timer);
  }, [open, query, runSearch]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 p-4 pt-16 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="Search Contracts and Documents"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[80vh] w-full max-w-2xl flex-col overflow-hidden rounded-lg border border-[#E5E7EB] bg-white shadow-xl">
        {/* Search Input Header */}
        <div className="border-b border-[#E5E7EB] p-4">
          <div className="flex items-center gap-3">
            <Search className="h-4 w-4 shrink-0 text-[#6B7280]" />
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void runSearch(query);
                }
              }}
              placeholder="Search contract clauses, quality specs, emails, or delivery terms..."
              className="w-full bg-transparent text-sm text-[#111827] placeholder-[#6B7280] focus:outline-none"
            />
            {loading && (
              <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[#111827]" />
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close clause search"
              className="rounded-md p-1 text-[#6B7280] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-medium text-[#6B7280]">
              Try:
            </span>
            {SUGGESTED_CHIPS.map((chip) => (
              <button
                key={chip}
                type="button"
                onClick={() => {
                  setQuery(chip);
                  void runSearch(chip);
                }}
                className="rounded-md bg-[#F3F4F6] px-2 py-0.5 font-mono text-[11px] text-[#4B5563] transition-colors hover:bg-[#E5E7EB] hover:text-[#111827]"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>

        {/* Results Body */}
        <div className="flex-1 overflow-y-auto">
          {error && (
            <div className="m-4 rounded-md border border-[#FECACA] bg-[#FEF2F2] p-3 text-xs text-[#DC2626]">
              {error}
            </div>
          )}

          {!error && !hasSearched && (
            <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
              <FileSearch className="mb-2 h-7 w-7 text-[#6B7280]" />
              <div className="text-sm font-medium text-[#111827]">
                Search Ground-Truth Documents
              </div>
              <p className="mt-1 max-w-md text-xs text-[#6B7280]">
                Query across contracts, quality agreements, supplier emails, and
                compliance records with page and clause locators.
              </p>
            </div>
          )}

          {!error && hasSearched && !loading && hits.length === 0 && (
            <div className="px-6 py-10 text-center text-xs text-[#6B7280]">
              No matching clauses or document chunks found for{" "}
              <span className="font-mono text-[#111827]">
                &ldquo;{query.trim()}&rdquo;
              </span>
              .
            </div>
          )}

          {hits.length > 0 && (
            <div className="divide-y divide-[#E5E7EB]">
              {hits.map((hit) => (
                <div
                  key={`${hit.id}-${hit.source_file}-${hit.locator}`}
                  className="p-4 space-y-2 hover:bg-[#F8F9FA]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[#6B7280]">
                        {hit.doc_type}
                      </span>
                      <span className="text-[#D1D5DB]">·</span>
                      <span className="font-mono text-xs font-medium text-[#111827]">
                        {hit.source_file}
                      </span>
                      {hit.locator && (
                        <span className="font-mono text-[11px] text-[#6B7280]">
                          {hit.locator}
                        </span>
                      )}
                      {hit.supplier_id && (
                        <span className="font-mono text-[11px] text-[#6B7280]">
                          {hit.supplier_id}
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-3">
                      <span className="font-mono text-[11px] tabular-nums text-[#6B7280]">
                        {hit.score.toFixed(3)}
                      </span>
                      <a
                        href={rawFileUrl(hit.source_file)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 rounded-md border border-[#D1D5DB] bg-white px-2 py-1 text-[11px] font-medium text-[#111827] transition-colors hover:bg-[#F3F4F6]"
                      >
                        <span>Open raw</span>
                        <ExternalLink className="h-3 w-3 text-[#6B7280]" />
                      </a>
                    </div>
                  </div>

                  <p className="whitespace-pre-wrap rounded-md border border-[#E5E7EB] bg-[#F8F9FA] p-3 font-mono text-xs leading-relaxed text-[#4B5563]">
                    {hit.content}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-[#E5E7EB] bg-[#F8F9FA] px-4 py-2 text-[11px] text-[#6B7280]">
          <span>
            {hasSearched
              ? `${hits.length} ${hits.length === 1 ? "result" : "results"}`
              : "Ready"}
          </span>
          <span className="font-mono">ESC to close</span>
        </div>
      </div>
    </div>
  );
}
