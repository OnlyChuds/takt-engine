"""Multimodal/multilingual priority document extractor with strict checksum gating and RAG indexing."""

from __future__ import annotations

import asyncio
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import openpyxl

from backend.app.extract.gemini_client import GeminiClient
from backend.app.store.db import TaktDB, utc_now_iso
from backend.app.store.events import event_bus

MULTIMODAL_EXTS = {".pdf", ".jpg", ".jpeg", ".png"}
DRAFT_CONTRACT_RE = re.compile(
    r"(?:^|[_\-\s.])(redline|draft|proposed|markup)(?:$|[_\-\s.])",
    re.IGNORECASE,
)


def _is_draft_contract_path(rel_path: str | None) -> bool:
    if not rel_path:
        return False
    return bool(DRAFT_CONTRACT_RE.search(Path(rel_path).stem))


def _as_bool_int(val: Any) -> int | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (int, float)):
        return 1 if val else 0
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "y"):
        return 1
    if s in ("false", "0", "no", "n"):
        return 0
    return None


def _as_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", ".")
    m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
    if not m:
        return None
    num = float(m.group(0))
    if "%" in s and num > 1.0:
        return num / 100.0
    return num


def _as_int(val: Any) -> int | None:
    f = _as_float(val)
    return int(round(f)) if f is not None else None


def _parse_scan_qty(val: Any) -> float | None:
    """Parse delivery-note quantities preserving thousands dots/spaces/commas (e.g. '80.000' -> 80000)."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    # Strip unit words if accidentally included (keep digits, spaces, dots, commas)
    m = re.search(r"\d[\d\s.,]*\d|\d+", s)
    if not m:
        return None
    token = m.group(0).replace(" ", "")
    # European/Asian thousands separators: e.g. 80.000, 68.687, 1.400, 80,000, 15.300
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", token):
        return float(re.sub(r"[.,]", "", token))
    # Mixed comma-thousands with dot decimal or dot-thousands with comma decimal
    if "," in token and "." in token:
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
        return float(token)
    if "," in token:
        parts = token.split(",")
        if len(parts) == 2 and len(parts[1]) == 3:
            return float("".join(parts))
        return float(token.replace(",", "."))
    return float(token)


def _postprocess_receiving_scan(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize multi-line receiving scan quantities and top-level backward-compatible fields."""
    raw_lines = data.get("lines")
    norm_lines: list[dict[str, Any]] = []
    if isinstance(raw_lines, list):
        for ln in raw_lines:
            if not isinstance(ln, dict):
                continue
            p_raw = ln.get("printed_qty_raw") if ln.get("printed_qty_raw") is not None else ln.get("printed_qty")
            h_raw = ln.get("handwritten_qty_raw") if ln.get("handwritten_qty_raw") is not None else ln.get("handwritten_qty")
            p_qty = _parse_scan_qty(p_raw)
            h_qty = _parse_scan_qty(h_raw)
            has_hw = bool(ln.get("has_handwritten_correction")) and h_qty is not None
            eff = h_qty if has_hw else (p_qty if p_qty is not None else h_qty)
            norm_lines.append(
                {
                    **ln,
                    "printed_qty": p_qty,
                    "handwritten_qty": h_qty if has_hw else None,
                    "final_effective_qty": eff,
                    "has_handwritten_correction": has_hw,
                }
            )
    if norm_lines:
        data["lines"] = norm_lines
        first = norm_lines[0]
        data["material_id"] = data.get("material_id") or first.get("material_id")
        data["description"] = data.get("description") or first.get("description")
        data["printed_qty"] = first.get("printed_qty")
        data["handwritten_qty"] = first.get("handwritten_qty")
        data["final_effective_qty"] = first.get("final_effective_qty")
        data["has_handwritten_correction"] = any(ln["has_handwritten_correction"] for ln in norm_lines)
        data["uom"] = data.get("uom") or first.get("uom")
    else:
        p_qty = _parse_scan_qty(data.get("printed_qty_raw") or data.get("printed_qty"))
        h_qty = _parse_scan_qty(data.get("handwritten_qty_raw") or data.get("handwritten_qty"))
        has_hw = bool(data.get("has_handwritten_correction")) and h_qty is not None
        data["printed_qty"] = p_qty
        data["handwritten_qty"] = h_qty if has_hw else None
        data["final_effective_qty"] = h_qty if has_hw else p_qty
        data["has_handwritten_correction"] = has_hw
    return data


def _xlsx_to_text(path: Path) -> str:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    sections: list[str] = []
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            lines: list[str] = [f"### Sheet: {name}"]
            for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                cells = [str(c).strip() if c is not None else "" for c in row]
                if any(cells):
                    lines.append(f"Row {row_idx}: " + " | ".join(cells))
            if len(lines) > 1:
                sections.append("\n".join(lines))
    finally:
        wb.close()
    return "\n\n".join(sections)


def _docx_to_text(path: Path) -> str:
    """Extract readable paragraphs and tables from a .docx file using stdlib zipfile + XML."""
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as zf:
        raw_xml = zf.read("word/document.xml")
    root = ET.fromstring(raw_xml)
    lines: list[str] = []
    for p in root.iter(f"{ns}p"):
        txt = "".join(t.text or "" for t in p.iter(f"{ns}t")).strip()
        if txt:
            lines.append(txt)
    return "\n".join(lines)[:20000]


def _select_priority_files(db: TaktDB) -> tuple[list[dict[str, Any]], int]:
    """Select priority documents from synced_files, skipping already-extracted ones."""
    all_rows = db.conn.execute(
        "SELECT path, sha256, file_role, supplier_id, extraction_status FROM synced_files ORDER BY path"
    ).fetchall()

    # Anomalous or active-stock delivery notes for receiving_scan selection
    gr_anom_rows = db.conn.execute(
        """
        SELECT DISTINCT delivery_note, gr_number
        FROM goods_receipts
        WHERE TRIM(COALESCE(delivery_note, '')) != ''
          AND (
            qty_ordered IS NULL
            OR qty_ordered != qty_received
            OR TRIM(COALESCE(remark, '')) != ''
            OR TRIM(COALESCE(po_number, '')) IN ('', '-')
            OR gr_number IN (SELECT DISTINCT batch FROM stock_batches WHERE TRIM(COALESCE(batch, '')) != '')
          )
        """
    ).fetchall()
    priority_dns = {r["delivery_note"].strip().lower() for r in gr_anom_rows if r["delivery_note"]}

    # Open/awaiting PO numbers for order_confirmation selection
    open_po_rows = db.conn.execute(
        """
        SELECT DISTINCT po_number
        FROM purchase_orders
        WHERE status IN ('open', 'awaiting_approval')
          AND TRIM(COALESCE(po_number, '')) != ''
        """
    ).fetchall()
    open_pos = {r["po_number"].strip() for r in open_po_rows if r["po_number"]}

    # Latest OA PDF per supplier
    oas_by_supplier: dict[str, list[Any]] = {}
    for r in all_rows:
        if r["file_role"] == "order_confirmation" and r["supplier_id"]:
            oas_by_supplier.setdefault(r["supplier_id"], []).append(r)

    latest_oa_paths: set[str] = set()
    for sup_id, rows in oas_by_supplier.items():
        def _oa_sort_key(row: Any) -> tuple[int, str]:
            nums = [int(x) for x in re.findall(r"\d{7,}", Path(row["path"]).stem)]
            return (max(nums) if nums else 0, row["path"])
        latest = max(rows, key=_oa_sort_key)
        latest_oa_paths.add(latest["path"])

    selected: list[dict[str, Any]] = []
    skipped_done = 0

    for r in all_rows:
        role = r["file_role"]
        path_str = r["path"]
        stem_low = Path(path_str).stem.lower()
        include = False

        if role in (
            "contract",
            "contract_amendment_draft",
            "policy",
            "org_chart",
            "notice",
            "inspection_report",
            "market_news",
            "ecn",
            "sourcing_memo",
        ):
            include = True
        elif role == "receiving_scan":
            if any(dn == stem_low or stem_low.endswith("_" + dn) or dn in stem_low for dn in priority_dns):
                include = True
        elif role == "order_confirmation":
            if path_str in latest_oa_paths or any(po in Path(path_str).name for po in open_pos):
                include = True

        if not include:
            continue
        if r["extraction_status"] == "done":
            skipped_done += 1
            continue
        selected.append(
            {
                "path": path_str,
                "file_role": role,
                "supplier_id": r["supplier_id"],
            }
        )

    return selected, skipped_done


def _build_prompt(role: str, rel_path: str, supplier_id: str | None, extra_text: str = "") -> str:
    header = (
        f"You are extracting ground-truth procurement evidence from `{rel_path}`"
        f"{f' (supplier {supplier_id})' if supplier_id else ''}.\n"
        "Return ONLY a valid JSON object matching the exact schema below. "
        "Translate field summaries to English if needed, EXCEPT preserve verbatim quotes in their original language (plus brief English clarification in brackets only if helpful, or keep original verbatim text intact). "
        "Use null when a field is genuinely absent.\n\n"
    )

    if role in ("contract", "contract_amendment_draft"):
        draft_fields = ""
        if role == "contract_amendment_draft":
            draft_fields = (
                '  "is_proposed_amendment": true,\n'
                '  "waives_prior_claims": boolean,\n'
                '  "waiver_clause_quote": string|null,\n'
            )
        return header + (
            "Extract ALL commercial, delivery, penalty, price-change, renewal, release, and annex pricing/cross-reference terms.\n"
            "Note on rates: express percentages as decimals (e.g. 2% -> 0.02, 10% -> 0.10).\n"
            "Do NOT put renewal/signature deadlines into conditional_release_date (conditional_release_date is ONLY for temporary quality/PPAP conditional supplier releases).\n"
            + (
                "This document is a PROPOSED/REDLINE AMENDMENT. Set `waives_prior_claims=true` if it settles or waives prior liquidated damages or delay/commercial claims upon signature, and copy the exact clause into `waiver_clause_quote`.\n"
                if role == "contract_amendment_draft"
                else ""
            )
            + "Required JSON schema:\n"
            "{\n"
            '  "contract_no": string|null,\n'
            '  "effective_date": "YYYY-MM-DD"|null,\n'
            '  "expiry_date": "YYYY-MM-DD"|null,\n'
            '  "renewal_deadline": "YYYY-MM-DD"|null,\n'
            '  "incoterm": string|null,\n'
            '  "payment_terms": string|null,\n'
            '  "price_change_rule": string|null,\n'
            '  "price_notice_days": int|null,\n'
            '  "price_fixed_calendar_year": boolean,\n'
            '  "price_requires_written_agreement": boolean,\n'
            '  "ld_rate_per_week": float|null,\n'
            '  "ld_cap": float|null,\n'
            '  "ld_claim_window_months": int|null,\n'
            '  "ack_days": int|null,\n'
            '  "conditional_release_date": "YYYY-MM-DD"|null,\n'
            '  "conditional_days_limit": int|null,\n'
            '  "rush_order_clause": "verbatim summary including exact covered/excluded product categories"|null,\n'
            '  "shutdown_notice_deadline": "MM-DD" or "YYYY-MM-DD"|null,\n'
            '  "force_majeure_notes": string|null,\n'
            + draft_fields
            + '  "annex_prices": [{"material_id": string|null, "supplier_part_no": string|null, "description": string|null, "unit_price": float|null, "currency": string|null, "moq": int|null, "lead_time_days": int|null}],\n'
            '  "part_xref": {"<supplier_part_no>": "<buyer_part_id>"},\n'
            '  "verbatim_clauses": [{"section": string, "title": string, "quote": string}],\n'
            '  "language": string,\n'
            '  "confidence": float\n'
            "}\n"
        )

    if role in ("policy", "org_chart"):
        return header + (
            "Extract approval authority limits, conditional supplier release rules, air-freight limits, vacant/acting roles, key personnel, and verbatim policy quotes.\n"
            "Required JSON schema:\n"
            "{\n"
            '  "doc_type": "policy"|"org_chart",\n'
            '  "approval_limits": object|list,\n'
            '  "conditional_release_days_limit": int|null,\n'
            '  "air_freight_limit_eur": float|null,\n'
            '  "vacant_roles": [{"role": string, "status": string, "note": string|null}],\n'
            '  "key_people": [{"name": string, "role": string}],\n'
            '  "verbatim_quotes": [{"locator": string, "quote": string}],\n'
            '  "language": string,\n'
            '  "confidence": float\n'
            "}\n"
        )

    if role == "notice":
        body = (
            "Classify this supplier notice (downtime/shutdown, price list update, or other) regardless of language (Polish, Chinese, Korean, German, English, etc.).\n"
            "Required JSON schema:\n"
            "{\n"
            '  "notice_kind": "downtime"|"price_list"|"other",\n'
            '  "language": string,\n'
            '  "effective_date": "YYYY-MM-DD"|null,\n'
            '  "start_datetime": string|null,\n'
            '  "end_datetime": string|null,\n'
            '  "cutoff_datetime": string|null,\n'
            '  "affected_lines": [string],\n'
            '  "available_capacity": string|null,\n'
            '  "price_changes": [{"part_code": string|null, "description": string|null, "old_price": float|null, "new_price": float|null, "currency": string|null, "valid_from": "YYYY-MM-DD"|null, "reason": string|null}],\n'
            '  "summary": string,\n'
            '  "verbatim_quotes": [{"locator": string, "quote": string}],\n'
            '  "confidence": float\n'
            "}\n"
        )
        if extra_text:
            body += f"\nSpreadsheet Content:\n{extra_text}\n"
        return header + body

    if role == "ecn":
        body = (
            "Extract ALL engineering change notice (ECN) entries, effective dates, old/new drawing revisions, part disposition rules, and written supplier confirmation requirements.\n"
            "Required JSON schema:\n"
            "{\n"
            '  "doc_type": "ecn",\n'
            '  "effective_date": "YYYY-MM-DD"|null,\n'
            '  "requires_supplier_written_confirmation": boolean,\n'
            '  "changes": [{"ecn_id": string, "material_id": string|null, "description": string|null, "old_rev": string|null, "new_rev": string|null, "disposition": string|null, "reason": string|null}],\n'
            '  "summary": string,\n'
            '  "verbatim_quotes": [{"locator": string, "quote": string}],\n'
            '  "language": string,\n'
            '  "confidence": float\n'
            "}\n"
        )
        if extra_text:
            body += f"\nDocument Text:\n{extra_text}\n"
        return header + body

    if role == "sourcing_memo":
        body = (
            "Extract sourcing / volume award memo rules, minimum share constraints, and every dual-sourced part with its annual volume and current supplier share splits.\n"
            "Required JSON schema:\n"
            "{\n"
            '  "doc_type": "sourcing_memo",\n'
            '  "author": string|null,\n'
            '  "date": "YYYY-MM-DD"|null,\n'
            '  "min_share_pct": float|null,\n'
            '  "parts": [{"material_id": string|null, "description": string|null, "annual_volume": int|null, "current_splits": [{"supplier_name": string, "share_pct": float}]}],\n'
            '  "rules": [string],\n'
            '  "summary": string,\n'
            '  "verbatim_quotes": [{"locator": string, "quote": string}],\n'
            '  "language": string,\n'
            '  "confidence": float\n'
            "}\n"
        )
        if extra_text:
            body += f"\nMemo Text:\n{extra_text}\n"
        return header + body

    if role == "inspection_report":
        return header + (
            "Extract quality inspection details, AQL test counts, defect counts, ERP booking status, and required remediation actions.\n"
            "Required JSON schema:\n"
            "{\n"
            '  "gr_number": string|null,\n'
            '  "po_number": string|null,\n'
            '  "supplier_id": string|null,\n'
            '  "material_id": string|null,\n'
            '  "lot_size": int|null,\n'
            '  "sample_size": int|null,\n'
            '  "defective_count": int|null,\n'
            '  "aql_passed": boolean,\n'
            '  "booked_status": string|null,\n'
            '  "required_action": string|null,\n'
            '  "verbatim_quotes": [{"locator": string, "quote": string}],\n'
            '  "language": string,\n'
            '  "confidence": float\n'
            "}\n"
        )

    if role == "receiving_scan":
        return header + (
            "Examine BOTH printed text AND any handwritten strike-throughs or handwritten quantity corrections on this delivery note / receiving slip.\n"
            "CRITICAL RULES:\n"
            "1. Extract EVERY line item row in the table into `lines` (many delivery notes have 2+ material rows).\n"
            "2. Copy quantity strings VERBATIM into `printed_qty_raw` (e.g. '80.000', '15.300', '68.687', '22 000', '2.800'). Do NOT convert dots to decimals.\n"
            "3. Set `has_handwritten_correction=true` and `handwritten_qty_raw` ONLY when a printed line quantity is visibly crossed out or altered by hand (e.g. '80.000' crossed out with '8 000' written below). Do NOT confuse carton/package counts (Opak./박스/件数), weights, or company stamps with handwritten quantity corrections!\n"
            "Required JSON schema:\n"
            "{\n"
            '  "delivery_note": string|null,\n'
            '  "date": "YYYY-MM-DD"|null,\n'
            '  "po_number": string|null,\n'
            '  "supplier_name": string|null,\n'
            '  "signer": string|null,\n'
            '  "language": string,\n'
            '  "lines": [\n'
            "    {\n"
            '      "material_id": string|null,\n'
            '      "description": string|null,\n'
            '      "printed_qty_raw": string|null,\n'
            '      "handwritten_qty_raw": string|null,\n'
            '      "has_handwritten_correction": boolean,\n'
            '      "uom": string|null,\n'
            '      "notes": string|null\n'
            "    }\n"
            "  ],\n"
            '  "verbatim_quotes": [{"locator": string, "quote": string}],\n'
            '  "confidence": float\n'
            "}\n"
        )

    # order_confirmation
    return header + (
        "Extract order confirmation header terms, incoterms, payment terms, special/small-print notes, and line items.\n"
        "Required JSON schema:\n"
        "{\n"
        '  "oa_number": string|null,\n'
        '  "po_number": string|null,\n'
        '  "order_date": "YYYY-MM-DD"|null,\n'
        '  "incoterm": string|null,\n'
        '  "payment_terms": string|null,\n'
        '  "special_terms_text": string|null,\n'
        '  "lines": [{"item": string|null, "material_id": string|null, "description": string|null, "qty": float|null, "unit_price": float|null, "currency": string|null, "confirmed_date": "YYYY-MM-DD"|null}],\n'
        '  "language": string,\n'
        '  "verbatim_quotes": [{"locator": string, "quote": string}],\n'
        '  "confidence": float\n'
        "}\n"
    )


def _normalize_quotes(role: str, data: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if role in ("contract", "contract_amendment_draft"):
        for c in data.get("verbatim_clauses") or []:
            if not isinstance(c, dict):
                continue
            quote = str(c.get("quote") or "").strip()
            if not quote:
                continue
            sec = str(c.get("section") or "").strip()
            title = str(c.get("title") or "").strip()
            locator = " - ".join(x for x in (sec, title) if x) or "clause"
            out.append({"locator": locator, "section": sec, "title": title, "quote": quote})
    else:
        for q in data.get("verbatim_quotes") or []:
            if not isinstance(q, dict):
                continue
            quote = str(q.get("quote") or "").strip()
            if not quote:
                continue
            locator = str(q.get("locator") or "document").strip()
            out.append({"locator": locator, "quote": quote})
    return out


def _build_rag_chunks(
    role: str,
    rel_path: str,
    supplier_id: str | None,
    data: dict[str, Any],
    quotes: list[dict[str, str]],
) -> list[dict[str, str]]:
    chunks: list[dict[str, str]] = []

    if role == "market_news":
        for idx, item in enumerate(data.get("items") or [], start=1):
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or f"item #{idx}")
            pub = str(item.get("published_at") or "").strip()
            src = str(item.get("source") or "Market Feed").strip()
            head = str(item.get("headline") or "").strip()
            summ = str(item.get("summary") or "").strip()
            regions = ", ".join(str(r) for r in (item.get("regions") or []) if r)
            tags = ", ".join(str(t) for t in (item.get("tags") or []) if t)
            content = f"[{pub} | {src}] {head}. {summ}".strip()
            meta = "; ".join(x for x in (f"regions: {regions}" if regions else "", f"tags: {tags}" if tags else "") if x)
            if meta:
                content = f"{content} ({meta})"
            if content:
                chunks.append({"locator": item_id, "content": content})
        if not chunks:
            chunks.append({"locator": "summary", "content": f"Document: {rel_path} (market_news)"})
        return chunks

    summary_parts = [f"Document: {rel_path}", f"Type: {role}"]
    if supplier_id:
        summary_parts.append(f"Supplier: {supplier_id}")
    for key in (
        "contract_no", "oa_number", "po_number", "delivery_note", "gr_number",
        "notice_kind", "effective_date", "expiry_date", "renewal_deadline",
        "incoterm", "payment_terms", "price_change_rule", "rush_order_clause",
        "special_terms_text", "required_action", "summary",
        "waives_prior_claims", "waiver_clause_quote",
    ):
        val = data.get(key)
        if val not in (None, "", []):
            summary_parts.append(f"{key}: {val}")
    if role == "receiving_scan":
        summary_parts.append(
            f"printed_qty={data.get('printed_qty')}, handwritten_qty={data.get('handwritten_qty')}, "
            f"final_effective_qty={data.get('final_effective_qty')}, correction={data.get('has_handwritten_correction')}"
        )
    if role == "notice" and data.get("price_changes"):
        summary_parts.append("price_changes: " + json.dumps(data["price_changes"], ensure_ascii=False))
    if role == "ecn" and data.get("changes"):
        summary_parts.append("changes: " + json.dumps(data["changes"], ensure_ascii=False))
    if role == "sourcing_memo":
        if data.get("parts"):
            summary_parts.append("parts: " + json.dumps(data["parts"], ensure_ascii=False))
        if data.get("rules"):
            summary_parts.append("rules: " + json.dumps(data["rules"], ensure_ascii=False))
    if role in ("policy", "org_chart"):
        if data.get("vacant_roles"):
            summary_parts.append("vacant_roles: " + json.dumps(data["vacant_roles"], ensure_ascii=False))
        if data.get("approval_limits"):
            summary_parts.append("approval_limits: " + json.dumps(data["approval_limits"], ensure_ascii=False))

    chunks.append({"locator": "summary", "content": "\n".join(summary_parts)})

    for q in quotes:
        loc = q.get("locator") or "quote"
        txt = q.get("quote") or ""
        if txt:
            chunks.append({"locator": loc, "content": f"[{loc}] {txt}"})

    return chunks


def _upsert_contract_terms(
    db: TaktDB,
    supplier_id: str,
    data: dict[str, Any],
    rel_path: str,
) -> None:
    db.conn.execute(
        """
        INSERT INTO contract_terms (
            supplier_id, contract_no, effective_date, expiry_date, renewal_deadline,
            incoterm, payment_terms, price_change_rule, price_notice_days,
            price_fixed_calendar_year, price_requires_written_agreement,
            ld_rate_per_week, ld_cap, ld_claim_window_months, ack_days,
            conditional_release_date, conditional_days_limit, rush_order_clause,
            shutdown_notice_deadline, force_majeure_notes,
            annex_prices_json, part_xref_json, verbatim_clauses_json, source_file
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(supplier_id) DO UPDATE SET
            contract_no = excluded.contract_no,
            effective_date = excluded.effective_date,
            expiry_date = excluded.expiry_date,
            renewal_deadline = excluded.renewal_deadline,
            incoterm = excluded.incoterm,
            payment_terms = excluded.payment_terms,
            price_change_rule = excluded.price_change_rule,
            price_notice_days = excluded.price_notice_days,
            price_fixed_calendar_year = excluded.price_fixed_calendar_year,
            price_requires_written_agreement = excluded.price_requires_written_agreement,
            ld_rate_per_week = excluded.ld_rate_per_week,
            ld_cap = excluded.ld_cap,
            ld_claim_window_months = excluded.ld_claim_window_months,
            ack_days = excluded.ack_days,
            conditional_release_date = excluded.conditional_release_date,
            conditional_days_limit = excluded.conditional_days_limit,
            rush_order_clause = excluded.rush_order_clause,
            shutdown_notice_deadline = excluded.shutdown_notice_deadline,
            force_majeure_notes = excluded.force_majeure_notes,
            annex_prices_json = excluded.annex_prices_json,
            part_xref_json = excluded.part_xref_json,
            verbatim_clauses_json = excluded.verbatim_clauses_json,
            source_file = excluded.source_file
        """,
        (
            supplier_id,
            data.get("contract_no"),
            data.get("effective_date"),
            data.get("expiry_date"),
            data.get("renewal_deadline"),
            data.get("incoterm"),
            data.get("payment_terms"),
            data.get("price_change_rule"),
            _as_int(data.get("price_notice_days")),
            _as_bool_int(data.get("price_fixed_calendar_year")),
            _as_bool_int(data.get("price_requires_written_agreement")),
            _as_float(data.get("ld_rate_per_week")),
            _as_float(data.get("ld_cap")),
            _as_int(data.get("ld_claim_window_months")),
            _as_int(data.get("ack_days")),
            data.get("conditional_release_date"),
            _as_int(data.get("conditional_days_limit")),
            data.get("rush_order_clause"),
            data.get("shutdown_notice_deadline"),
            data.get("force_majeure_notes"),
            json.dumps(data.get("annex_prices") or [], ensure_ascii=False),
            json.dumps(data.get("part_xref") or {}, ensure_ascii=False),
            json.dumps(data.get("verbatim_clauses") or [], ensure_ascii=False),
            rel_path,
        ),
    )


def _reconcile_active_contract_terms(db: TaktDB) -> int:
    """Restore any contract_terms row overwritten by a draft/redline from the supplier's active contract."""
    rows = db.conn.execute("SELECT supplier_id, source_file FROM contract_terms").fetchall()
    restored = 0
    with db.conn:
        for row in rows:
            sid = row["supplier_id"]
            src = row["source_file"]
            if not _is_draft_contract_path(src):
                continue
            active = db.conn.execute(
                """
                SELECT source_file, extracted_json
                FROM extracted_documents
                WHERE supplier_id = ? AND doc_type = 'contract'
                ORDER BY updated_at DESC
                """,
                (sid,),
            ).fetchall()
            chosen = next(
                (a for a in active if not _is_draft_contract_path(a["source_file"])),
                None,
            )
            if chosen:
                try:
                    data = json.loads(chosen["extracted_json"] or "{}")
                except (ValueError, TypeError):
                    data = {}
                if isinstance(data, dict):
                    _upsert_contract_terms(db, sid, data, chosen["source_file"])
                    restored += 1
                    continue
            db.conn.execute("DELETE FROM contract_terms WHERE supplier_id = ?", (sid,))
    return restored


def _persist_extraction(
    db: TaktDB,
    rel_path: str,
    role: str,
    supplier_id: str | None,
    data: dict[str, Any],
    model_used: str,
    chunks_with_emb: list[dict[str, Any]],
) -> int:
    now = utc_now_iso()
    quotes = _normalize_quotes(role, data)

    po_number = data.get("po_number")
    if not po_number and role == "order_confirmation":
        m = re.search(r"(\d{9,10})", Path(rel_path).stem)
        if m:
            po_number = m.group(1)

    delivery_note = data.get("delivery_note")
    if not delivery_note and role == "receiving_scan":
        stem = Path(rel_path).stem
        delivery_note = stem.split("_", 1)[1] if "_" in stem else stem

    gr_number = data.get("gr_number")
    if not gr_number and delivery_note:
        row = db.conn.execute(
            "SELECT gr_number FROM goods_receipts WHERE delivery_note = ? LIMIT 1",
            (str(delivery_note),),
        ).fetchone()
        if row:
            gr_number = row["gr_number"]

    effective_date = data.get("effective_date") or data.get("order_date") or data.get("date")
    confidence = _as_float(data.get("confidence"))

    with db.conn:
        db.conn.execute(
            """
            INSERT INTO extracted_documents (
                source_file, doc_type, supplier_id, po_number, delivery_note, gr_number,
                language, effective_date, expiry_date, renewal_deadline,
                extracted_json, verbatim_quotes_json, confidence, model_used, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_file) DO UPDATE SET
                doc_type = excluded.doc_type,
                supplier_id = excluded.supplier_id,
                po_number = excluded.po_number,
                delivery_note = excluded.delivery_note,
                gr_number = excluded.gr_number,
                language = excluded.language,
                effective_date = excluded.effective_date,
                expiry_date = excluded.expiry_date,
                renewal_deadline = excluded.renewal_deadline,
                extracted_json = excluded.extracted_json,
                verbatim_quotes_json = excluded.verbatim_quotes_json,
                confidence = excluded.confidence,
                model_used = excluded.model_used,
                updated_at = excluded.updated_at
            """,
            (
                rel_path,
                role,
                supplier_id or data.get("supplier_id"),
                str(po_number) if po_number else None,
                str(delivery_note) if delivery_note else None,
                str(gr_number) if gr_number else None,
                data.get("language"),
                effective_date,
                data.get("expiry_date"),
                data.get("renewal_deadline"),
                json.dumps(data, ensure_ascii=False),
                json.dumps(quotes, ensure_ascii=False),
                confidence,
                model_used,
                now,
            ),
        )

        if role == "contract" and supplier_id and not _is_draft_contract_path(rel_path):
            _upsert_contract_terms(db, supplier_id, data, rel_path)

        db.conn.execute(
            """
            UPDATE synced_files
            SET extracted_at = ?, extraction_status = 'done', extraction_json = ?
            WHERE path = ?
            """,
            (now, json.dumps(data, ensure_ascii=False), rel_path),
        )

    return db.replace_doc_chunks(
        source_file=rel_path,
        supplier_id=supplier_id or data.get("supplier_id"),
        doc_type=role,
        chunks=chunks_with_emb,
    )


async def _extract_one(
    item: dict[str, Any],
    root: Path,
    db: TaktDB,
    gemini: GeminiClient,
    sem: asyncio.Semaphore,
) -> tuple[bool, int, str | None]:
    rel_path = item["path"]
    role = item["file_role"]
    supplier_id = item["supplier_id"]
    abs_path = root / rel_path

    async with sem:
        try:
            ext = abs_path.suffix.lower()
            if role == "market_news" and ext == ".json":
                raw = json.loads(abs_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                    items = [x for x in raw["items"] if isinstance(x, dict)]
                elif isinstance(raw, dict):
                    items = [raw]
                elif isinstance(raw, list):
                    items = [x for x in raw if isinstance(x, dict)]
                else:
                    items = []
                data = {
                    "doc_type": "market_news",
                    "items": items,
                    "language": "en",
                    "confidence": 1.0,
                }
                model_used = "deterministic-json"
            else:
                if ext == ".xlsx":
                    extra_text = _xlsx_to_text(abs_path)
                    prompt = _build_prompt(role, rel_path, supplier_id, extra_text=extra_text)
                    files = None
                elif ext == ".docx":
                    extra_text = _docx_to_text(abs_path)
                    prompt = _build_prompt(role, rel_path, supplier_id, extra_text=extra_text)
                    files = None
                elif ext in MULTIMODAL_EXTS:
                    prompt = _build_prompt(role, rel_path, supplier_id)
                    files = [abs_path]
                else:
                    extra_text = abs_path.read_text(encoding="utf-8", errors="replace")[:20000]
                    prompt = _build_prompt(role, rel_path, supplier_id, extra_text=extra_text)
                    files = None

                use_reasoning = role in ("contract", "contract_amendment_draft", "policy", "org_chart", "inspection_report", "ecn", "sourcing_memo")
                max_tokens = 8192 if role in ("contract", "contract_amendment_draft") else 4096
                data, model_used = await gemini.generate_json(
                    prompt=prompt,
                    files=files,
                    reasoning=use_reasoning,
                    max_output_tokens=max_tokens,
                    temperature=0.0,
                )
                if isinstance(data, list):
                    data = data[0] if data and isinstance(data[0], dict) else {}
                elif not isinstance(data, dict):
                    data = {}
                if role == "receiving_scan":
                    data = _postprocess_receiving_scan(data)

            quotes = _normalize_quotes(role, data)
            raw_chunks = _build_rag_chunks(role, rel_path, supplier_id, data, quotes)

            # Compute 768-dim embeddings for each chunk
            embeddings = await asyncio.gather(
                *(gemini.embed_text(ch["content"]) for ch in raw_chunks)
            )
            chunks_with_emb = [
                {
                    "locator": ch["locator"],
                    "content": ch["content"],
                    "embedding": emb,
                }
                for ch, emb in zip(raw_chunks, embeddings)
            ]

            inserted_chunks = _persist_extraction(
                db=db,
                rel_path=rel_path,
                role=role,
                supplier_id=supplier_id,
                data=data,
                model_used=model_used,
                chunks_with_emb=chunks_with_emb,
            )
            return True, inserted_chunks, None
        except Exception as exc:  # noqa: BLE001
            with db.conn:
                db.conn.execute(
                    "UPDATE synced_files SET extraction_status = 'error' WHERE path = ?",
                    (rel_path,),
                )
            return False, 0, f"{rel_path}: {exc}"


async def extract_priority_documents(
    db: TaktDB,
    gemini: GeminiClient,
    data_dir: str | Path = "acme-data",
    concurrency: int = 2,
) -> dict[str, Any]:
    """Extract priority multimodal/multilingual documents once (checksum-gated) and index RAG chunks."""
    root = Path(data_dir)
    selected, skipped_done = _select_priority_files(db)
    sem = asyncio.Semaphore(max(1, concurrency))

    results = await asyncio.gather(
        *(_extract_one(item, root, db, gemini, sem) for item in selected)
    )

    extracted = sum(1 for ok, _, _ in results if ok)
    chunks_indexed = sum(n for ok, n, _ in results if ok)
    errors = [err for ok, _, err in results if not ok and err]
    restored_contracts = _reconcile_active_contract_terms(db)

    db.log_audit(
        case_id=None,
        actor="doc_extractor",
        action="extract_priority_documents",
        details={
            "selected": len(selected),
            "skipped_done": skipped_done,
            "extracted": extracted,
            "chunks_indexed": chunks_indexed,
            "restored_contracts": restored_contracts,
            "errors": errors,
        },
    )
    event_bus.publish(
        "extract_completed",
        {
            "selected": len(selected),
            "extracted": extracted,
            "chunks_indexed": chunks_indexed,
        },
    )

    return {
        "selected": len(selected),
        "skipped_done": skipped_done,
        "extracted": extracted,
        "chunks_indexed": chunks_indexed,
        "errors": errors,
    }
