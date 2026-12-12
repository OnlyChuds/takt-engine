"use client";

import { useEffect, useRef, useState } from "react";
import {
  Download, ExternalLink, Eye, FileSpreadsheet, FileText, Loader2, X,
} from "lucide-react";
import { caseDocumentUrl, fetchWorkbook } from "@/lib/api";
import type { CaseDocument, WorkbookSheet } from "@/lib/types";

function isWorkbook(file: CaseDocument) {
  return file.filename.toLowerCase().endsWith(".xlsx");
}

function WorkbookPreview({ id }: { id: number }) {
  const [sheets, setSheets] = useState<WorkbookSheet[] | null>(null);
  const [index, setIndex] = useState(0);
  useEffect(() => {
    const request = new AbortController();
    fetchWorkbook(id, request.signal).then(setSheets).catch(() => {
      if (!request.signal.aborted) setSheets([]);
    });
    return () => request.abort();
  }, [id]);

  if (!sheets) return <Loader2 aria-label="Loading workbook" className="m-auto h-6 w-6 animate-spin text-[#5856D6]" />;
  const sheet = sheets[index];
  if (!sheet) return <p className="m-auto p-5 text-sm">Preview unavailable. Download the original workbook to view it.</p>;
  const [head, ...rows] = sheet.rows;
  return (
    <>
      <div className="flex shrink-0 gap-2 overflow-x-auto border-b bg-white px-4 py-2">
        {sheets.map((tab, i) => (
          <button
            type="button"
            key={tab.name}
            aria-pressed={index === i}
            onClick={() => setIndex(i)}
            className={`whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-semibold ${
              index === i ? "bg-[#E3F3EB] text-[#146740]" : "text-[#6E6E73] hover:bg-[#F5F5F7]"
            }`}
          >
            {tab.name}
          </button>
        ))}
      </div>
      {sheet.truncated && <p className="bg-amber-50 p-2 text-center text-xs">Partial preview. Download for all rows and columns.</p>}
      <div key={sheet.name} className="min-h-0 flex-1 overflow-auto">
        {head?.length === 1 ? (
          <div className="mx-auto my-6 max-w-2xl space-y-4 rounded-xl bg-white p-6 text-sm leading-relaxed shadow-sm">
            {sheet.rows.map(([text], i) => <p key={i} className="whitespace-pre-wrap break-words first:font-semibold">{text}</p>)}
          </div>
        ) : (
          <table aria-label={sheet.name} className="w-full whitespace-nowrap bg-white text-left text-xs tabular-nums">
            <thead className="sticky top-0 bg-[#173952] text-white">
              <tr>{head?.map((label, i) => <th key={i} className="px-4 py-3 font-semibold">{label}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((row, i) => {
                const total = i === rows.length - 1 && row[0]?.startsWith("Total:");
                return (
                  <tr key={i} className={total ? "bg-[#006E66] font-semibold text-white" : "even:bg-[#F0F8F7] hover:bg-indigo-50"}>
                    {row.map((text, j) => (
                      <td key={j} className="border-b border-black/[0.05] px-4 py-2.5">{text}</td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}

function Preview({ file, caption, onClose }: {
  file: CaseDocument;
  caption: string;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);
  const inline = caseDocumentUrl(file.id, true);
  return (
    <dialog
      ref={dialog}
      aria-label={file.filename}
      onCancel={onClose}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
      className="m-auto h-[90dvh] w-[96vw] max-w-6xl overflow-hidden rounded-2xl bg-[#F5F5F9] p-0 text-[#1D1D1F] shadow-2xl backdrop:bg-black/50"
    >
      <div className="flex h-full flex-col">
        <header className="flex shrink-0 items-center gap-2 border-b bg-white px-4 py-3">
          <div className="min-w-0 flex-1">
            <h2 className="break-all text-sm font-semibold">{file.filename}</h2>
            <p className="mt-1 break-all text-xs text-[#6E6E73]">{caption}</p>
          </div>
          {!isWorkbook(file) && (
            <a href={inline} target="_blank" rel="noopener noreferrer" aria-label="Open PDF in new tab" title="Open PDF in new tab" className="rounded-md p-2 hover:bg-black/5">
              <ExternalLink className="h-4 w-4" />
            </a>
          )}
          <a href={caseDocumentUrl(file.id)} download={file.filename} aria-label="Download original" className="flex items-center gap-2 rounded-md bg-[#5856D6] px-3 py-2 text-xs font-medium text-white hover:bg-[#4543BC]">
            <Download className="h-4 w-4" /><span className="hidden sm:inline">Download</span>
          </a>
          <button type="button" aria-label="Close preview" onClick={onClose} className="rounded-md p-2 hover:bg-black/5">
            <X className="h-4 w-4" />
          </button>
        </header>
        {isWorkbook(file) ? <WorkbookPreview id={file.id} /> : (
          <object type="application/pdf" data={`${inline}#view=FitH`} aria-label={file.filename} className="min-h-0 w-full flex-1">
            <p className="p-6 text-center text-sm">Your browser cannot display this PDF. <a className="text-[#5856D6] underline" href={inline} target="_blank" rel="noopener noreferrer">Open PDF</a></p>
          </object>
        )}
      </div>
    </dialog>
  );
}

export function DocumentLink({ file, recipient }: { file: CaseDocument; recipient?: string }) {
  const [open, setOpen] = useState(false);
  const excel = isWorkbook(file);
  const Icon = excel ? FileSpreadsheet : FileText;
  const caption = file.kind === "settlement" ? "Finance review · Not sent"
    : file.kind === "received" ? `Received${recipient ? ` from ${recipient}` : ""} · #${file.thread_id}`
    : `Sent${recipient ? ` to ${recipient}` : ""} · #${file.thread_id}`;
  return (
    <div className="flex min-w-0 items-center gap-1">
      <button
        type="button"
        className="group flex min-w-0 flex-1 items-center gap-3 rounded-lg p-2 text-left hover:bg-[#5856D6]/5"
        onClick={() => setOpen(true)}
        aria-label={`Preview ${file.filename}`}
        title={file.filename}
      >
        <span className={`flex w-10 shrink-0 flex-col items-center gap-1 rounded-lg py-1.5 text-[9px] font-bold ${
          excel ? "bg-[#E3F3EB] text-[#146740]" : "bg-[#FFF0F0] text-[#B72D30]"
        }`}>
          <Icon className="h-4 w-4" />{excel ? "XLSX" : "PDF"}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-semibold group-hover:text-[#5856D6]">{file.filename}</span>
          <span className="mt-1 block truncate text-xs text-[#6E6E73]" title={caption}>{caption}</span>
        </span>
        <Eye className="h-4 w-4 shrink-0 text-[#5856D6]" />
      </button>
      <a
        href={caseDocumentUrl(file.id)}
        download={file.filename}
        aria-label={`Download ${file.filename}`}
        title="Download original"
        className="shrink-0 rounded-md p-2 text-[#6E6E73] hover:bg-black/5 hover:text-[#5856D6]"
      >
        <Download className="h-4 w-4" />
      </a>
      {open && <Preview file={file} caption={caption} onClose={() => setOpen(false)} />}
    </div>
  );
}
