"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { ExternalLink, FileSearch, Loader2, Search, X } from "lucide-react";
import { rawFileUrl, searchClauses } from "@/lib/api";
import {
  cleanEmailLocator,
  formatSourceLabel,
  humanizeTableName,
  isRawPreviewable,
} from "@/lib/format";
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
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastSearchedQueryRef = useRef<string>("");

  const runSearch = useCallback(async (q: string) => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    const trimmed = q.trim();
    lastSearchedQueryRef.current = trimmed;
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
    if (!open) {
      lastSearchedQueryRef.current = "";
      return;
    }
    setQuery(initialQuery);
    if (initialQuery.trim()) {
      void runSearch(initialQuery);
    } else {
      lastSearchedQueryRef.current = "";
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
      lastSearchedQueryRef.current = "";
      setHits([]);
      setHasSearched(false);
      return;
    }
    if (trimmed === lastSearchedQueryRef.current) {
      return;
    }
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      void runSearch(trimmed);
    }, 260);
    return () => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
    };
  }, [open, query, runSearch]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/25 p-4 pt-16 backdrop-blur-md"
      role="dialog"
      aria-modal="true"
      aria-label="Search Contracts and Documents"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="animate-apple-scale flex max-h-[82vh] w-full max-w-2xl flex-col overflow-hidden rounded-lg border border-black/[0.08] bg-white/95 shadow-[0_24px_70px_rgba(0,0,0,0.2)] backdrop-blur-2xl">
        {/* Search Input Header */}
        <div className="border-b border-black/[0.06] px-5 py-4">
          <div className="flex items-center gap-3">
            <Search className="h-5 w-5 shrink-0 text-[#5856D6]" />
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
              placeholder="Search clauses, specs, emails..."
              className="w-full bg-transparent text-[16px] text-[#1D1D1F] placeholder-[#6E6E73]/80 focus:outline-none"
            />
            {loading && (
              <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[#5856D6]" />
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close clause search"
              className="rounded-md bg-[#F5F5F7] p-2 text-[#424245] transition-colors hover:bg-[#EAEAEF] hover:text-[#1D1D1F]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            {SUGGESTED_CHIPS.map((chip) => (
              <button
                key={chip}
                type="button"
                onClick={() => {
                  setQuery(chip);
                  void runSearch(chip);
                }}
                className="rounded bg-[#F5F5F7] px-3 py-1 text-[11px] font-medium text-[#424245] transition-colors hover:bg-[#5856D6] hover:text-white"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>

        {/* Results Body */}
        <div className="flex-1 overflow-y-auto">
          {error && (
            <div className="m-5 rounded-lg border border-black/[0.06] bg-[#F5F5F7] px-4 py-3 text-xs text-[#D70015]">
              {error}
            </div>
          )}

          {!error && !hasSearched && (
            <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
              <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-[#5856D6]/10 text-[#5856D6]">
                <FileSearch className="h-5 w-5" />
              </div>
              <h2 className="font-display text-[15px] font-semibold text-[#1D1D1F]">
                Search Ground-Truth Documents
              </h2>
            </div>
          )}

          {!error && hasSearched && !loading && hits.length === 0 && (
            <div className="px-6 py-12 text-center text-[13px] text-[#6E6E73]">
              No matches for{" "}
              <span className="font-mono font-medium text-[#1D1D1F]">
                &ldquo;{query.trim()}&rdquo;
              </span>
              .
            </div>
          )}

          {hits.length > 0 && (
            <div className="divide-y divide-black/[0.06]">
              {hits.map((hit) => {
                const canOpenRaw = isRawPreviewable(hit.source_file);
                const cleanLoc = cleanEmailLocator(hit.locator);
                return (
                  <div
                    key={`${hit.id}-${hit.source_file}-${hit.locator}`}
                    className="space-y-3 p-5 transition-colors hover:bg-[#F5F5F7]/70"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span className="rounded bg-[#F5F5F7] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-[#6E6E73]">
                          {humanizeTableName(hit.doc_type)}
                        </span>
                        <span className="font-mono text-xs font-medium text-[#1D1D1F]">
                          {formatSourceLabel(hit.source_file, hit.locator)}
                        </span>
                        {cleanLoc && (
                          <span className="font-mono text-[11px] text-[#6E6E73]">
                            {cleanLoc}
                          </span>
                        )}
                      </div>

                      {canOpenRaw && (
                        <a
                          href={rawFileUrl(hit.source_file)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 rounded-md bg-[#F5F5F7] px-3 py-1 text-[11px] font-medium text-[#5856D6] transition-colors hover:bg-[#5856D6]/10"
                        >
                          <span>Open raw</span>
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>

                    <p className="whitespace-pre-wrap rounded-lg bg-[#F5F5F7] px-4 py-3 font-mono text-xs leading-relaxed text-[#1D1D1F]">
                      {hit.content}
                    </p>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Minimal Footer */}
        <div className="flex items-center justify-between border-t border-black/[0.06] bg-[#F5F5F7]/80 px-5 py-2 font-mono text-[11px] text-[#6E6E73]">
          <span>{hasSearched ? `${hits.length} results` : "⌘K"}</span>
          <span>ESC</span>
        </div>
      </div>
    </div>
  );
}
