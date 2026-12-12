"""Receive case documents as evidence only. Never project their cells into orders."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from pypdf import PdfReader

from backend.app.comms.recipients import recipient_identity
from backend.app.store.db import TaktDB


def _rows(data: bytes) -> list[tuple[Any, ...]]:
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        members = package.infolist()
        if (len(members) > 512 or sum(i.file_size for i in members) > 24_000_000
                or any(i.filename.lower().endswith(".bin") or "externallinks/" in i.filename.lower()
                       for i in members)):
            raise ValueError("Unsupported workbook")
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        if not 1 <= len(book.worksheets) <= 16:
            raise ValueError("Unexpected sheet count")
        rows = []
        for sheet in book.worksheets:
            if not sheet.max_row or not sheet.max_column or sheet.max_row > 5000 or sheet.max_column > 100:
                raise ValueError("Unexpected worksheet size")
            if sheet.title == "Schedule":
                rows = list(sheet.values)
        return rows
    finally:
        book.close()


def _day(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    return value.isoformat() if isinstance(value, date) else str(value)


def reconcile_revision(original: bytes, rows: list[tuple[Any, ...]], revisions: set[str]) -> tuple[str, str]:
    """Check the immutable columns and supplier response fields against the *sent* workbook."""
    baseline = _rows(original)
    if not rows or not baseline or rows[0] != baseline[0] or len(rows[0]) != 7:
        return "exception", "Unrecognized revision schedule or changed columns."
    expected = {(str(r[0]), str(r[1])): r for r in baseline[1:]}
    if not revisions or not expected or len(expected) != len(baseline)-1:
        return "exception", "Cannot verify original revision scope."
    seen = set()
    totals: dict[str, int] = {}
    for row in rows[1:]:
        key = str(row[0]), str(row[1])
        source = expected.get(key)
        if (not source or key in seen or row[2] != source[2] or _day(row[3]) != _day(source[3])
                or row[4] != source[4] or isinstance(row[4], bool)):
            return "exception", "Extra, duplicate or altered order line. Compare with the sent workbook."
        seen.add(key)
        rev = re.sub(r"^rev(?:ision)?[. ]*", "", str(row[5]).strip(), flags=re.I).upper()
        qty = row[6]
        if (rev not in revisions or type(qty) not in (float, int) or not 0 <= qty <= source[4] or int(qty) != qty):
            return "exception", f"Check revision and units made for PO {key[0]}/{key[1]}."
        totals[rev] = totals.get(rev, 0) + int(qty)
    if seen != expected.keys():
        return "exception", f"Missing {len(expected)-len(seen)} requested line(s)."
    breakdown = ", ".join(f"Rev. {rev}: {qty:,}" for rev, qty in sorted(totals.items()))
    return "matched", f"{len(seen)} lines matched. Supplier-reported units made: {breakdown}. Buyer review required."


VALID_CURRENCIES = frozenset({
    "EUR", "USD", "CNY", "RMB", "GBP", "CHF", "JPY", "KRW", "INR", "PLN",
    "CAD", "AUD", "SEK", "NOK", "DKK", "CZK", "MXN", "SGD", "HKD", "TWD",
})
VALID_INCOTERMS = frozenset({
    "EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP",
})
_PLACEHOLDER_RE = re.compile(r"^(?:tbd|tba|n/?a|none|pending|unknown|-+)$", re.I)


def _rfq(original: bytes, rows: list[tuple[Any, ...]]) -> tuple[str, str, list[dict[str, Any]], list[str]]:
    sent = _rows(original)
    if not sent or not rows or len(rows[0]) != 10 or rows[0] != sent[0]:
        return "exception", "Quotation needs review: expected the original RFQ columns.", [], [
            "Quotation needs review: expected the original RFQ columns."
        ]
    keys = {(r[0], str(r[1]), r[2]) for r in sent[1:]}
    if len(rows) != len(sent) or {(r[0], str(r[1]), r[2]) for r in rows[1:]} != keys:
        return "exception", "Quotation quantities, year or material do not match the issued RFQ.", [], [
            "Quotation quantities, year or material do not match the issued RFQ."
        ]
    tiers: list[dict[str, Any]] = []
    exceptions: list[str] = []
    for idx, r in enumerate(rows[1:], 2):
        price = r[3] if type(r[3]) in (int, float) else None
        currency = str(r[4] or "").strip().upper()
        term = str(r[5] or "").strip()
        freight = str(r[6] or "").strip()
        lead = r[7] if type(r[7]) in (int, float) else None
        cap = r[8] if type(r[8]) in (int, float) else None
        valid_str = _day(r[9]) if r[9] is not None else ""
        qty = r[2] if type(r[2]) in (int, float) else 0
        tiers.append({
            "material_id": str(r[0]),
            "year": str(r[1]),
            "indicative_qty": qty,
            "unit_price": float(price) if price is not None else None,
            "currency": currency,
            "delivery_term": term,
            "freight_duty_basis": freight,
            "lead_time_days": float(lead) if lead is not None else None,
            "firm_monthly_capacity": float(cap) if cap is not None else None,
            "valid_until": valid_str,
            "source_cells": f"Schedule!D{idx}:J{idx}",
        })
        if any(str(cell or "").lstrip().startswith("=") for cell in r):
            exceptions.append(f"Row {idx}: spreadsheet formula rejected.")
            continue
        if price is None or price <= 0:
            exceptions.append(f"Row {idx}: invalid unit price.")
        if currency not in VALID_CURRENCIES:
            exceptions.append(f"Row {idx}: unrecognized currency {currency or 'blank'}.")
        term_code = re.split(r"[\s,/(-]+", term.upper(), maxsplit=1)[0] if term else ""
        if not term or _PLACEHOLDER_RE.match(term) or term_code not in VALID_INCOTERMS:
            exceptions.append(f"Row {idx}: invalid delivery term {term or 'blank'}.")
        if not freight or _PLACEHOLDER_RE.match(freight):
            exceptions.append(f"Row {idx}: missing freight / duty basis ({freight or 'blank'}).")
        if lead is None or lead <= 0:
            exceptions.append(f"Row {idx}: invalid lead time.")
        if cap is None or cap <= 0:
            exceptions.append(f"Row {idx}: invalid firm monthly capacity.")
        elif qty > 0:
            monthly_req = round(float(qty) / 12.0, 1)
            if float(cap) < monthly_req:
                exceptions.append(
                    f"Row {idx} ({qty:,.0f}/yr ≈ {monthly_req:,.0f}/mo): firm monthly capacity {cap:,.0f} is short by {monthly_req - float(cap):,.0f}/mo."
                )
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", valid_str):
            exceptions.append(f"Row {idx}: invalid validity date {valid_str or 'blank'}.")
        else:
            try:
                if date.fromisoformat(valid_str) < date.today():
                    exceptions.append(f"Row {idx}: quote expired on {valid_str}.")
            except ValueError:
                exceptions.append(f"Row {idx}: invalid calendar date {valid_str}.")
    if exceptions:
        summary = f"RFQ exceptions ({len(exceptions)}): " + "; ".join(exceptions[:3])
        return "exception", summary, tiers, exceptions
    return "matched", f"{len(keys)} quoted tiers matched the RFQ. Verify landed costs and capacity; no award approved.", tiers, []


_CUR_ALT = "|".join(sorted(VALID_CURRENCIES, key=len, reverse=True))
_RFQ_PRICE_PCT_RE = re.compile(
    rf"\b({_CUR_ALT})\s*([\d,]+(?:\.\d+)?)\b(?:(?!(?:{_CUR_ALT})\b)[^%\n]){{0,80}}?\b(\d{{1,3}})\s*%",
    re.I,
)
_RFQ_PCT_PRICE_RE = re.compile(
    rf"\b(\d{{1,3}})\s*%[^%\n]{{0,100}}?\b({_CUR_ALT})\s*([\d,]+(?:\.\d+)?)\b",
    re.I,
)
_INCOTERM_RE = re.compile(r"\b(EXW|FCA|FAS|FOB|CFR|CIF|CPT|CIP|DAP|DPU|DDP)\b", re.I)


def extract_prose_rfq(
    body: str, material: str, year: str, volume: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Deterministically parse tiered RFQ pricing and capacity from email prose when no .xlsx was attached."""
    clean = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message)", body or "")[0]
    by_pct: dict[int, tuple[float, str]] = {}
    for clause in re.split(r"(?<!\d)\.(?!\d)|\n+", clean):
        for cur, raw_price, raw_pct in _RFQ_PRICE_PCT_RE.findall(clause):
            pct = int(raw_pct)
            price = float(raw_price.replace(",", ""))
            if 0 < pct <= 100 and price > 0 and pct not in by_pct:
                by_pct[pct] = (price, cur.upper())
        for raw_pct, cur, raw_price in _RFQ_PCT_PRICE_RE.findall(clause):
            pct = int(raw_pct)
            price = float(raw_price.replace(",", ""))
            if 0 < pct <= 100 and price > 0 and pct not in by_pct:
                by_pct[pct] = (price, cur.upper())
    if not by_pct:
        return [], []
    term_m = _INCOTERM_RE.search(clean)
    term = term_m.group(1).upper() if term_m else ""
    lead_m = re.search(r"lead\s*time[^.\d\n]{0,25}(\d{1,3})\s*days?", clean, re.I)
    lead = float(lead_m.group(1)) if lead_m else None
    cap_vals: list[float] = []
    for span in re.findall(r"(?:capacity|monthly|free)[^.\n]{0,220}", clean, re.I):
        for num in re.findall(r"\b(\d[\d,]{2,})\b", span):
            val = float(num.replace(",", ""))
            if not 1990 <= val <= 2099:
                cap_vals.append(val)
    cap = min(cap_vals) if cap_vals else None
    freight = "Prose terms referenced (verify allocation)" if re.search(r"freight|dut(?:y|ies)|logistics", clean, re.I) else ""
    tiers: list[dict[str, Any]] = []
    exceptions: list[str] = [
        "Quoted in email prose without returning the structured RFQ workbook; verify all fields before award.",
        "Missing quote validity date.",
    ]
    if len(by_pct) < 3:
        exceptions.append(f"Only {len(by_pct)} allocation scenario(s) quoted; missing tier(s) from RFQ.")
    for pct, (price, cur) in sorted(by_pct.items()):
        qty = round(volume * pct / 100) if volume > 0 else 0
        tiers.append({
            "material_id": material,
            "year": year,
            "indicative_qty": qty,
            "unit_price": price,
            "currency": cur,
            "delivery_term": term,
            "freight_duty_basis": freight,
            "lead_time_days": lead,
            "firm_monthly_capacity": cap,
            "valid_until": "",
            "source_cells": "email prose",
        })
        if cap is not None and qty > 0:
            monthly_req = round(float(qty) / 12.0, 1)
            if cap < monthly_req:
                exceptions.append(
                    f"Scenario {pct}% ({qty:,.0f}/yr ≈ {monthly_req:,.0f}/mo): firm monthly capacity {cap:,.0f} is short by {monthly_req - cap:,.0f}/mo."
                )
    return tiers, exceptions


def incoming_files(
    db: TaktDB, case: dict[str, Any], msg: dict[str, Any],
) -> tuple[list[tuple[str, bytes]], list[dict[str, Any]]]:
    """Require the original addressee and a linked outbound in this case, not a subject or Ref alone."""
    if not msg.get("attachments"):
        return [], []
    sender = (msg.get("from_email") or "").lower().strip()
    cid = case["case_id"]
    tokens = [*(msg.get("in_reply_to") or "").split(), *reversed((msg.get("references") or "").split())]
    outbound = {r["message_id"]: r for r in db.conn.execute(
        """SELECT id,message_id,subject FROM email_threads WHERE case_id=? AND direction='outbound'
           AND lower(to_email)=? AND coalesce(message_id,'')<>''""", (cid, sender),
    )}
    parent = next((outbound[t] for t in tokens if t in outbound), None)
    sender_name = recipient_identity(db, sender)[0]
    candidate_xlsx = db.conn.execute(
        """SELECT d.content,t.id,t.subject,t.body FROM case_documents d JOIN email_threads t ON d.thread_id=t.id
           WHERE d.kind='sent' AND d.case_id=? AND lower(t.to_email)=? AND lower(d.filename) LIKE '%.xlsx'
           ORDER BY t.id DESC LIMIT 1""",
        (cid, sender),
    ).fetchone()
    if not sender_name or (not parent and (bool(tokens) or not (outbound and candidate_xlsx))):
        return [], [{"state": "rejected", "note": "No verified sender and outbound reference for the attachment."}]
    source = None
    rfq = bool(parent and (parent["subject"] or "").startswith("Volume RFQ |") and cid.startswith("sourcing_award:"))
    revisions: set[str] = set()
    if rfq and parent is not None:
        source = db.conn.execute(
            """SELECT content,thread_id AS id FROM case_documents WHERE case_id=? AND thread_id=?
               AND kind='sent' AND lower(filename) LIKE '%.xlsx'""", (cid, parent["id"]),
        ).fetchone()
    elif parent and cid.startswith("ecn_compliance:") and db.conn.execute(
        "SELECT 1 FROM suppliers WHERE supplier_id=? AND lower(contact_email)=?", (case["supplier_id"], sender),
    ).fetchone():
        for token in tokens:
            prior = outbound.get(token)
            if not prior or not (prior["subject"] or "").startswith("Revision scope |"):
                continue
            source = db.conn.execute(
                """SELECT d.content,t.id,t.body FROM case_documents d JOIN email_threads t ON d.thread_id=t.id
                   WHERE d.kind='sent' AND d.case_id=? AND t.id=? AND lower(d.filename) LIKE '%.xlsx'""",
                (cid, prior["id"]),
            ).fetchone()
            if source:
                scope = re.search(r"Rev\. ([\w.-]+) to Rev\. ([\w.-]+),", source["body"])
                revisions = {rev.upper() for rev in scope.groups()} if scope else set()
                break
    files: list[tuple[str, bytes]] = []
    reports: list[dict[str, Any]] = []
    for idx, (raw, data) in enumerate(msg["attachments"], 1):
        suffix = Path(raw).suffix.lower()
        stem = re.sub(r"[^A-Za-z0-9_-]", "-", Path(raw).stem)[:85] or "document"
        name = f"{idx}-{stem}{suffix}"
        result: dict[str, Any] = {
            "filename": name,
            "sha256": hashlib.sha256(data).hexdigest(),
            "request_id": parent["id"] if parent else None,
            "state": "received",
            "note": "Received for review; not a verified release or approval.",
        }
        try:
            if suffix == ".xlsx":
                rows = _rows(data)
                if source:
                    result["request_id"] = source["id"]
                    if rfq:
                        state, note, tiers, exceptions = _rfq(source["content"], rows)
                        result["state"] = state
                        result["note"] = note
                        if tiers:
                            result["tiers"] = tiers
                        if exceptions:
                            result["exceptions"] = exceptions
                    else:
                        result["state"], result["note"] = reconcile_revision(source["content"], rows, revisions)
                elif candidate_xlsx:
                    result["state"] = "manual_match"
                    result["candidate_request_id"] = candidate_xlsx["id"]
                    if parent:
                        result["note"] = (
                            f"Workbook arrived on #{parent['id']} without linking to request #{candidate_xlsx['id']}. "
                            "Routed to manual matching queue; verify scope before reconciling."
                        )
                    else:
                        result["note"] = (
                            f"Unlinked return from verified sender without reply headers (candidate request #{candidate_xlsx['id']}). "
                            "Routed to manual matching queue."
                        )
            elif suffix == ".pdf" and data.startswith(b"%PDF-"):
                pdf = PdfReader(io.BytesIO(data))
                if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 200:
                    raise ValueError("Unreadable PDF")
                if not parent and candidate_xlsx:
                    result["state"] = "manual_match"
                    result["candidate_request_id"] = candidate_xlsx["id"]
                    result["note"] = (
                        f"Unlinked document from verified sender without reply headers (candidate request #{candidate_xlsx['id']}). "
                        "Routed to manual matching queue."
                    )
            else:
                raise ValueError("Unsupported file")
            files.append((name, data))
        except Exception:
            # Malformed third-party files must not break ingestion of the message or its siblings.
            result.update(state="rejected", note="Unreadable or unsupported document. Request a clean PDF/XLSX.")
        reports.append(result)
    return files, reports
