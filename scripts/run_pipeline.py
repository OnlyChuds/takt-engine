#!/usr/bin/env python3
"""End-to-end Takt pipeline CLI: portal sync -> multimodal extraction -> 4-category detectors."""

from __future__ import annotations

import argparse
import asyncio
import inspect
import sys
import time
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.detect.detector import run_detectors
from backend.app.store.db import DEFAULT_DB_PATH, TaktDB


def _invoke_stage(fn: Callable[..., Any], **kwargs: Any) -> Any:
    """Invoke a sync or async pipeline stage passing only parameters it accepts."""
    sig = inspect.signature(fn)
    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    filtered = kwargs if accepts_var_kw else {k: v for k, v in kwargs.items() if k in params}
    result = fn(**filtered)
    if inspect.isawaitable(result):
        return asyncio.run(result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the Takt end-to-end sync, extraction, and deterministic detection pipeline."
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        help="Fetch incremental files from the live Portal API instead of local snapshot.",
    )
    parser.add_argument(
        "--skip-extract",
        action="store_true",
        help="Skip Gemini multimodal document extraction stage.",
    )
    parser.add_argument(
        "--reset-extract",
        action="store_true",
        help="Reset all synced_files to 'pending' so extraction re-runs on every document.",
    )
    parser.add_argument(
        "--db",
        type=str,
        default=None,
        help=f"Override SQLite DB path (default: {DEFAULT_DB_PATH}).",
    )
    args = parser.parse_args()

    from backend.app.extract.doc_extractor import extract_priority_documents
    from backend.app.extract.gemini_client import GeminiClient
    from backend.app.sync.portal_sync import sync_from_portal

    total_t0 = time.perf_counter()
    db = TaktDB(db_path=args.db)
    try:
        # Stage 1: Sync
        t0 = time.perf_counter()
        sync_kwargs: dict[str, Any] = {
            "db": db,
            "fetch_remote": args.remote,
            "remote": args.remote,
            "use_remote": args.remote,
        }
        sync_res = _invoke_stage(sync_from_portal, **sync_kwargs)
        sync_sec = time.perf_counter() - t0
        print(f"[1/3 sync]     {sync_sec:.2f}s  result={sync_res}")

        if args.reset_extract:
            with db.conn:
                cur = db.conn.execute(
                    "UPDATE synced_files SET extraction_status = 'pending', extracted_at = NULL"
                )
            print(f"[reset]        Reset {cur.rowcount} synced_files rows to pending.")

        # Stage 2: Extract
        if args.skip_extract:
            print("[2/3 extract]  skipped (--skip-extract)")
        else:
            t1 = time.perf_counter()
            gemini = GeminiClient()
            ext_res = _invoke_stage(extract_priority_documents, db=db, gemini=gemini)
            ext_sec = time.perf_counter() - t1
            print(f"[2/3 extract]  {ext_sec:.2f}s  result={ext_res}")

        doc_count = db.conn.execute("SELECT COUNT(*) FROM extracted_documents").fetchone()[0]
        chunk_count = db.conn.execute("SELECT COUNT(*) FROM doc_chunks").fetchone()[0]
        contract_count = db.conn.execute("SELECT COUNT(*) FROM contract_terms").fetchone()[0]
        print(
            f"[store]        extracted_documents={doc_count}, contract_terms={contract_count}, doc_chunks={chunk_count}"
        )

        # Stage 3: Detect
        t2 = time.perf_counter()
        cases = run_detectors(db)
        det_sec = time.perf_counter() - t2
        total_sec = time.perf_counter() - total_t0
        print(f"[3/3 detect]   {det_sec:.2f}s  detected_cases={len(cases)}  total={total_sec:.2f}s")

        # Summary of detected cases
        print("\n=== Detected Cases ===")
        if not cases:
            print("  (none)")
        else:
            by_type: dict[str, int] = {}
            total_impact = 0.0
            for c in cases:
                by_type[c["case_type"]] = by_type.get(c["case_type"], 0) + 1
                total_impact += float(c.get("impact_eur") or 0.0)
                print(
                    f"  [{c['severity'].upper():8s}] [{c['case_type']:18s}] {c['case_id']:34s} | "
                    f"impact={c.get('impact_label') or '-':32s} | "
                    f"policy={c['autonomy_policy_key']:17s} | "
                    f"owner={c.get('owner_name') or '-'}"
                )
                print(f"             {c['title']}")
            print(
                f"\nTotals: {len(cases)} cases | by_type={by_type} | cumulative_impact_eur=€{total_impact:,.2f}"
            )
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
