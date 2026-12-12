"""Unified multilingual outbound/inbound email-loop action agent."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import re
import smtplib
import sqlite3
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from backend.app.comms.mail_client import MailClient, load_env
from backend.app.detect.detector import _cancelled_reversal_counts, _filter_reversed_po_lines, run_detectors
from backend.app.extract.gemini_client import GeminiClient
from backend.app.store.db import TaktDB, utc_now_iso
from backend.app.store.events import event_bus

logger = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def _maybe_lock(lock: asyncio.Lock | None) -> AsyncIterator[None]:
    if lock is None:
        yield
    else:
        async with lock:
            yield

LANGUAGE_NAMES: dict[str, str] = {
    "zh": "Simplified Chinese",
    "pl": "Polish",
    "ko": "Korean",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "ja": "Japanese",
    "nl": "Dutch",
    "pt": "Portuguese",
}

_REF_TAG_RE = re.compile(r"\[Ref:\s*([^\]]+?)\s*\]", flags=re.IGNORECASE)
_TOKEN_RE = re.compile(r"\b([A-Z0-9-]{6,16})\b", flags=re.IGNORECASE)
_SEPARATOR_LINE_RE = re.compile(r"^\s*[-_=*]{3,}\s*$")
_SIGN_OFF_RE = re.compile(
    r"^\s*(best regards|kind regards|warm regards|regards|sincerely|yours sincerely|"
    r"best wishes|cordially|best|warmly|cheers|thanks|thank you|"
    r"mit freundlichen gr[üu]ßen|viele gr[üu]ße|vielen dank|z poważaniem|pozdrawiam|pozdrowienia|"
    r"此致|此致敬礼|顺祝商祺|敬祝商祺|敬上|감사합니다|드림)[,!.:]?\s*$",
    flags=re.IGNORECASE,
)


def _expand_person_aliases(names: list[str]) -> list[str]:
    """Return lowercase full names and honorific-stripped variants for impersonation checks."""
    aliases: set[str] = set()
    for raw in names:
        clean = re.sub(r"\s+", " ", str(raw or "").strip())
        if len(clean) < 3:
            continue
        aliases.add(clean.lower())
        no_title = re.sub(r"^(dr\.?|prof\.?|mr\.?|ms\.?|mrs\.?)\s+", "", clean, flags=re.IGNORECASE).strip()
        if len(no_title) >= 3:
            aliases.add(no_title.lower())
    return sorted(aliases, key=len, reverse=True)


def _has_forbidden_signature_text(text: str, aliases: list[str]) -> bool:
    low = text.lower()
    return "on behalf of" in low or any(alias in low for alias in aliases)


def _sanitize_impersonated_signature(
    body: str,
    forbidden_names: list[str],
    fallback_signature: str,
) -> str:
    """Prevent drafts from signing off with any internal employee's or recipient's personal name."""
    if not body:
        return body
    aliases = _expand_person_aliases(forbidden_names) if forbidden_names else []
    if not aliases and "on behalf of" not in body.lower():
        return body

    lines = body.rstrip().splitlines()
    if not lines:
        return body

    # Detach trailing [Ref: ...] line(s) so we inspect every sign-off block cleanly.
    trailing_refs: list[str] = []
    while lines and (not lines[-1].strip() or _REF_TAG_RE.fullmatch(lines[-1].strip())):
        line = lines.pop()
        if line.strip():
            trailing_refs.append(line.strip())
    trailing_refs.reverse()

    if not lines:
        return body

    out_lines: list[str] = []
    changed = False
    last_salutation_out_idx: int | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if _SIGN_OFF_RE.match(line):
            out_lines.append(line)
            last_salutation_out_idx = len(out_lines) - 1

            sig_start = i + 1
            if sig_start < len(lines) and not lines[sig_start].strip() and sig_start + 1 < len(lines):
                cand = lines[sig_start + 1].strip()
                if (
                    cand
                    and not _SEPARATOR_LINE_RE.match(cand)
                    and not _SIGN_OFF_RE.match(cand)
                    and not _REF_TAG_RE.fullmatch(cand)
                    and len(cand) <= 80
                ):
                    sig_start += 1

            sig_end = sig_start
            while sig_end < min(len(lines), sig_start + 4):
                cand = lines[sig_end].strip()
                if (
                    not cand
                    or _SEPARATOR_LINE_RE.match(cand)
                    or _SIGN_OFF_RE.match(cand)
                    or _REF_TAG_RE.fullmatch(cand)
                ):
                    break
                sig_end += 1

            if sig_end > sig_start:
                block_text = "\n".join(lines[sig_start:sig_end])
                if _has_forbidden_signature_text(block_text, aliases):
                    out_lines.append(fallback_signature)
                    changed = True
                    i = sig_end
                    continue
            i += 1
            continue

        out_lines.append(line)
        i += 1

    # Fallback check: if there is no salutation near the bottom (last 6 lines),
    # inspect the final contiguous paragraph/sign-off block for un-saluted personal names.
    has_trailing_salutation = (
        last_salutation_out_idx is not None and last_salutation_out_idx >= len(out_lines) - 6
    )
    if not has_trailing_salutation and out_lines:
        tail_start = len(out_lines)
        while tail_start > max(0, len(out_lines) - 4):
            prev = out_lines[tail_start - 1].strip()
            if not prev or _SEPARATOR_LINE_RE.match(prev):
                break
            tail_start -= 1
        sig_block = out_lines[tail_start:]
        if sig_block and _has_forbidden_signature_text("\n".join(sig_block), aliases):
            kept = [ln for ln in sig_block if not _has_forbidden_signature_text(ln, aliases)]
            out_lines = out_lines[:tail_start] + kept + [fallback_signature]
            changed = True

    if not changed:
        return body

    rebuilt = "\n".join(out_lines).rstrip()
    if trailing_refs:
        rebuilt = f"{rebuilt}\n\n" + "\n".join(trailing_refs)
    return rebuilt


def _sanitize_case_draft_body(
    db: TaktDB,
    case: sqlite3.Row | dict[str, Any],
    effective_to: str,
    body: str,
) -> str:
    """Apply recipient-aware anti-impersonation sanitization to an outbound email body."""
    if not body:
        return body
    internal_rows = db.conn.execute(
        "SELECT name, email FROM contacts WHERE COALESCE(email, '') != '' OR COALESCE(name, '') != ''"
    ).fetchall()
    to_low = (effective_to or "").strip().lower()
    is_internal = bool(
        to_low and any(str(r["email"] or "").strip().lower() == to_low for r in internal_rows)
    )
    fallback_sig = "Takt Procurement Operations" if is_internal else "Procurement Operations"
    forbidden = [str(r["name"] or "").strip() for r in internal_rows if r["name"]]
    owner_name = str(
        (case["owner_name"] if isinstance(case, sqlite3.Row) else case.get("owner_name")) or ""
    ).strip()
    if owner_name:
        forbidden.append(owner_name)
    return _sanitize_impersonated_signature(body, forbidden, fallback_sig)


def _safe_json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def _parse_date_safe(val: Any) -> date | None:
    if not val:
        return None
    s = str(val).strip()
    if not s or s.startswith("9999"):
        return None
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _subtract_months_safe(ref: date, months: int) -> date:
    total_months = ref.year * 12 + (ref.month - 1) - months
    year, month_idx = divmod(total_months, 12)
    month = month_idx + 1
    days_in_month = [
        31,
        29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
        31, 30, 31, 30, 31, 31, 30, 31, 30, 31,
    ][month - 1]
    return date(year, month, min(ref.day, days_in_month))


def _extract_notice_date_for_schedule(doc: sqlite3.Row, ej: dict[str, Any]) -> date | None:
    sf = str(doc["source_file"] or "")
    fname = sf.rsplit("/", 1)[-1]
    iso_m = re.search(r"(\d{4}-\d{2}-\d{2})", fname)
    if iso_m:
        d = _parse_date_safe(iso_m.group(1))
        if d:
            return d
    compact_m = re.search(r"(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])", fname)
    if compact_m:
        try:
            return date(int(compact_m.group(1)), int(compact_m.group(2)), int(compact_m.group(3)))
        except ValueError:
            pass
    return _parse_date_safe(ej.get("notice_date") or ej.get("issued_date") or ej.get("effective_date") or doc["effective_date"])


def _build_itemized_po_schedule(
    db: TaktDB,
    case: sqlite3.Row,
    contract: sqlite3.Row | None,
) -> dict[str, Any]:
    """Query exact itemized PO lines from SQLite for the given case so drafts never hallucinate POs."""
    snap_row = db.conn.execute("SELECT MAX(snapshot_date) AS max_d FROM stock_batches").fetchone()
    as_of = _parse_date_safe(snap_row["max_d"] if snap_row else None) or date.today()
    cid = str(case["case_id"] or "")
    sid = case["supplier_id"]
    mat_id = case["material_id"]

    if not sid:
        return {"schedule_type": "none", "total_lines": 0, "items": []}

    if cid.startswith("ld_claim:") and contract is not None:
        rate = float(contract["ld_rate_per_week"] or 0.0)
        if rate > 0.25:
            rate /= 100.0
        cap = float(contract["ld_cap"] or 1.0)
        if cap > 1.0:
            cap /= 100.0
        window_m = int(contract["ld_claim_window_months"] or 12)
        cutoff = _subtract_months_safe(as_of, window_m)
        rows = db.conn.execute(
            """
            SELECT po_number, po_line, material_id, quantity, unit_price, currency,
                   promised_date, actual_delivery_date
            FROM purchase_orders
            WHERE supplier_id = ? AND LOWER(COALESCE(status, '')) = 'delivered'
              AND actual_delivery_date IS NOT NULL AND promised_date IS NOT NULL
            """,
            (sid,),
        ).fetchall()
        rows = _filter_reversed_po_lines(db, sid, rows)
        items: list[dict[str, Any]] = []
        total_native = 0.0
        currency = "EUR"
        for r in rows:
            prom_d = _parse_date_safe(r["promised_date"])
            act_d = _parse_date_safe(r["actual_delivery_date"])
            if not prom_d or not act_d or act_d <= prom_d or act_d < cutoff:
                continue
            delay_days = (act_d - prom_d).days
            weeks = math.ceil(delay_days / 7.0)
            qty = float(r["quantity"] or 0.0)
            up = float(r["unit_price"] or 0.0)
            line_val = round(qty * up, 2)
            ld_pct = min(weeks * rate, cap) if rate > 0 else 0.0
            ld_amt = round(line_val * ld_pct, 2)
            if ld_amt <= 0:
                continue
            cur = str(r["currency"] or "EUR")
            currency = cur
            total_native += ld_amt
            items.append(
                {
                    "po_number": r["po_number"],
                    "po_line": r["po_line"],
                    "material_id": r["material_id"],
                    "qty": qty,
                    "unit_price": up,
                    "currency": cur,
                    "promised_date": prom_d.isoformat(),
                    "actual_delivery_date": act_d.isoformat(),
                    "delay_days": delay_days,
                    "weeks": weeks,
                    "line_value": line_val,
                    "ld_amount": ld_amt,
                }
            )
        items.sort(key=lambda x: x["ld_amount"], reverse=True)
        return {
            "schedule_type": "liquidated_damages",
            "total_lines": len(items),
            "total_native": round(total_native, 2),
            "currency": currency,
            "items": items[:60],
        }

    if cid.startswith(("price_drift:", "price_notice:")) and contract is not None:
        annex_raw = _safe_json_loads(contract["annex_prices_json"], [])
        annex_map: dict[str, tuple[float, str]] = {}
        if isinstance(annex_raw, list):
            for entry in annex_raw:
                if isinstance(entry, dict):
                    m_id = entry.get("material_id") or entry.get("component_id")
                    up = entry.get("unit_price")
                    if m_id and up is not None:
                        try:
                            annex_map[str(m_id).strip()] = (float(up), str(entry.get("currency") or "EUR"))
                        except (TypeError, ValueError):
                            pass
        elif isinstance(annex_raw, dict):
            for k, v in annex_raw.items():
                if isinstance(v, dict) and v.get("unit_price") is not None:
                    annex_map[str(k).strip()] = (float(v["unit_price"]), str(v.get("currency") or "EUR"))
        for sc in db.conn.execute(
            "SELECT component_id, unit_price, currency FROM supplier_components WHERE supplier_id = ?",
            (sid,),
        ).fetchall():
            mid = str(sc["component_id"] or "").strip()
            if mid and mid not in annex_map and sc["unit_price"]:
                annex_map[mid] = (float(sc["unit_price"]), str(sc["currency"] or "EUR"))

        eff_d = _parse_date_safe(contract["effective_date"])
        rows = db.conn.execute(
            """
            SELECT po_number, po_line, material_id, quantity, unit_price, currency, order_date, status
            FROM purchase_orders
            WHERE supplier_id = ? AND LOWER(COALESCE(status, '')) != 'cancelled'
            """,
            (sid,),
        ).fetchall()
        rows = _filter_reversed_po_lines(db, sid, rows)
        items = []
        total_var = 0.0
        currency = "EUR"
        for r in rows:
            od = _parse_date_safe(r["order_date"])
            if eff_d and od and od < eff_d:
                continue
            mid = str(r["material_id"] or "").strip()
            if mid not in annex_map:
                continue
            base_p, base_cur = annex_map[mid]
            po_p = float(r["unit_price"] or 0.0)
            qty = float(r["quantity"] or 0.0)
            if po_p <= base_p + 1e-4 or qty <= 0:
                continue
            var_nat = round((po_p - base_p) * qty, 2)
            cur = str(r["currency"] or base_cur or "EUR")
            currency = cur
            total_var += var_nat
            items.append(
                {
                    "po_number": r["po_number"],
                    "po_line": r["po_line"],
                    "material_id": mid,
                    "order_date": od.isoformat() if od else r["order_date"],
                    "_order_date_obj": od,
                    "qty": qty,
                    "contract_price": base_p,
                    "billed_price": po_p,
                    "currency": cur,
                    "variance_native": var_nat,
                    "status": r["status"],
                }
            )

        fixed_year = bool(contract["price_fixed_calendar_year"])
        req_written = bool(contract["price_requires_written_agreement"])
        notice_days = int(contract["price_notice_days"] or 0)
        unauthorized = fixed_year or req_written

        if not unauthorized and notice_days > 0:
            active_windows: list[tuple[date, date, dict[str, float]]] = []
            doc_rows = db.conn.execute(
                "SELECT source_file, doc_type, effective_date, extracted_json FROM extracted_documents WHERE supplier_id = ?",
                (sid,),
            ).fetchall()
            for d in doc_rows:
                ej = _safe_json_loads(d["extracted_json"], {})
                if not isinstance(ej, dict):
                    ej = {}
                doc_t = str(d["doc_type"] or "").lower()
                n_kind = str(ej.get("notice_kind") or "").lower()
                if doc_t == "price_list" or n_kind == "price_list" or (doc_t == "notice" and "price" in str(d["source_file"] or "").lower()):
                    n_d = _extract_notice_date_for_schedule(d, ej)
                    e_d = _parse_date_safe(ej.get("effective_date") or d["effective_date"]) or n_d
                    if not n_d or not e_d or e_d > as_of or (e_d - n_d).days >= notice_days:
                        continue
                    win_end = n_d + timedelta(days=notice_days)
                    old_map: dict[str, float] = {}
                    for ch in (ej.get("price_changes") or []):
                        if not isinstance(ch, dict):
                            continue
                        part = str(ch.get("part_code") or "").strip()
                        try:
                            old_p = float(ch.get("old_price"))
                        except (TypeError, ValueError):
                            old_p = 0.0
                        if part and old_p > 0:
                            old_map[part] = old_p
                    active_windows.append((n_d, win_end, old_map))

            if active_windows:
                win_items: list[dict[str, Any]] = []
                win_total = 0.0
                for it in items:
                    od_obj = it.get("_order_date_obj")
                    if not isinstance(od_obj, date):
                        continue
                    for n_d, win_end, old_map in active_windows:
                        if n_d <= od_obj < win_end:
                            prior_p = old_map.get(it["material_id"], float(it["contract_price"]))
                            if it["billed_price"] > prior_p + 1e-4:
                                w_nat = round((it["billed_price"] - prior_p) * it["qty"], 2)
                                win_total += w_nat
                                win_items.append(
                                    {
                                        "po_number": it["po_number"],
                                        "po_line": it["po_line"],
                                        "material_id": it["material_id"],
                                        "order_date": it["order_date"],
                                        "qty": it["qty"],
                                        "contract_price": prior_p,
                                        "billed_price": it["billed_price"],
                                        "currency": it["currency"],
                                        "variance_native": w_nat,
                                        "notice_window": f"{n_d.isoformat()}..{win_end.isoformat()}",
                                        "status": it["status"],
                                    }
                                )
                            break
                if win_items:
                    win_items.sort(key=lambda x: x["variance_native"], reverse=True)
                    return {
                        "schedule_type": "price_variance",
                        "schedule_scope": "notice_window_breach",
                        "total_lines": len(win_items),
                        "total_variance_native": round(win_total, 2),
                        "all_lines_variance_native": round(total_var, 2),
                        "currency": currency,
                        "items": win_items[:60],
                    }

        for it in items:
            it.pop("_order_date_obj", None)
        items.sort(key=lambda x: x["variance_native"], reverse=True)
        return {
            "schedule_type": "price_variance",
            "schedule_scope": "full_annex_a",
            "total_lines": len(items),
            "total_variance_native": round(total_var, 2),
            "currency": currency,
            "items": items[:60],
        }

    if cid.startswith("governance_block:"):
        rows = db.conn.execute(
            """
            SELECT po_number, po_line, material_id, quantity, unit_price, currency,
                   order_date, requested_date, promised_date, status
            FROM purchase_orders
            WHERE supplier_id = ? AND LOWER(COALESCE(status, '')) = 'awaiting_approval'
            ORDER BY order_date DESC
            """,
            (sid,),
        ).fetchall()
        items = [dict(r) for r in rows[:40]]
        return {"schedule_type": "blocked_pos", "total_lines": len(rows), "items": items}

    rows = db.conn.execute(
        """
        SELECT po_number, po_line, material_id, quantity, unit_price, currency,
               order_date, requested_date, promised_date, status
        FROM purchase_orders
        WHERE supplier_id = ? AND LOWER(COALESCE(status, '')) IN ('open', 'awaiting_approval')
        ORDER BY requested_date ASC
        """,
        (sid,),
    ).fetchall()
    if mat_id:
        mat_rows = [r for r in rows if r["material_id"] == mat_id]
        if mat_rows:
            rows = mat_rows
    return {
        "schedule_type": "open_pos",
        "total_lines": len(rows),
        "items": [dict(r) for r in rows[:40]],
    }


def _language_label(lang_code: str | None) -> str | None:
    code = (lang_code or "").strip().lower()
    if not code or code == "en" or code.startswith(("en-", "en_")):
        return None
    short = code.split("-", 1)[0].split("_", 1)[0]
    return LANGUAGE_NAMES.get(short, code.upper())


def _extract_header_tokens(header_val: str | None) -> list[str]:
    if not header_val:
        return []
    return [tok.strip() for tok in header_val.split() if tok.strip()]


def _load_ignored_message_ids(db: TaktDB, data_dir: str | Path) -> set[str]:
    ignored: set[str] = set()
    disc_path = Path(data_dir) / "discovery_replies.json"
    if disc_path.exists():
        try:
            payload = json.loads(disc_path.read_text(encoding="utf-8"))
            items = payload if isinstance(payload, list) else payload.get("items", [])
            for item in items:
                if isinstance(item, dict):
                    mid = (item.get("message_id") or "").strip()
                    if mid:
                        ignored.add(mid)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to parse discovery_replies.json at %s: %s", disc_path, exc)

    rows = db.conn.execute(
        "SELECT message_id FROM email_threads WHERE COALESCE(message_id, '') != ''"
    ).fetchall()
    for r in rows:
        mid = (r["message_id"] or "").strip()
        if mid:
            ignored.add(mid)
    return ignored


_SUBJECT_INTENT_PREFIXES: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("liquidated damages", "ld claim", "penalty", "penalties", "§ 7"), ("ld_claim:",)),
    (("price variance", "price drift", "price adjustment", "price increase", "price hike", "credit note", "annex a", "overcharge"), ("price_drift:", "price_notice:")),
    (("shutdown", "holiday", "maintenance", "przestoj", "cny"), ("overdue_notice:", "line_stop:")),
    (("incoterm", "exw", "ddp", "freight", "customs"), ("incoterm_clash:",)),
    (("order confirmation", "missing oa", "acknowledgement", "acknowledgment"), ("missing_oa:",)),
    (("schedule recovery", "schedule slip", "delivery slip", "delayed po"), ("delivery_slip:",)),
    (("supply continuity", "expedite", "line-stop", "line stop", "stock cover", "carton"), ("line_stop:",)),
    (("amendment", "redline", "waiver", "renewal", "lta", "expiry"), ("amendment_trap:", "contract_cliff:")),
    (("aql", "porosity", "inspection", "8d", "quality"), ("aql_stock:",)),
    (("scan mismatch", "migo", "phantom", "delivery note"), ("scan_mismatch:",)),
]
_ROUTING_STOPWORDS = {
    "re", "fw", "fwd", "urgent", "notice", "request", "formal", "action",
    "required", "with", "from", "that", "this", "your", "have", "will", "please",
    "open", "line", "case", "order", "acme", "takt",
}


def _score_case_for_message(
    case: sqlite3.Row,
    subject: str,
    body: str,
    po_numbers: list[str],
) -> int:
    subj_low = (subject or "").lower()
    body_low = (body or "").lower()
    cid = str(case["case_id"] or "")
    score = 0

    for keywords, prefixes in _SUBJECT_INTENT_PREFIXES:
        if any(kw in subj_low for kw in keywords):
            if cid.startswith(prefixes):
                score += 50
            elif any(kw in f"{case['title'] or ''} {case['draft_subject'] or ''}".lower() for kw in keywords):
                score += 20

    case_po = str(case["po_number"] or "").strip()
    if case_po and case_po in po_numbers:
        score += 40
    elif po_numbers:
        hay_po = f"{case['summary'] or ''} {case['draft_body'] or ''}"
        if any(po in hay_po for po in po_numbers):
            score += 20

    mat_id = str(case["material_id"] or "").strip()
    if mat_id and (mat_id.lower() in subj_low or mat_id.lower() in body_low):
        score += 15

    subj_tokens = {
        t for t in re.findall(r"[a-z0-9]{4,}", subj_low)
        if t not in _ROUTING_STOPWORDS
    }
    case_tokens = set(
        re.findall(r"[a-z0-9]{4,}", f"{case['title'] or ''} {case['draft_subject'] or ''}".lower())
    )
    score += 3 * len(subj_tokens & case_tokens)

    st = str(case["status"] or "")
    if st == "agent_sent":
        score += 6
    elif st == "reply_received":
        score += 3
    elif st == "open":
        score += 1
    return score


def _match_case_for_message(db: TaktDB, msg: dict[str, Any]) -> sqlite3.Row | None:
    """Match an inbound email to a case_id using header -> [Ref:] -> scored PO/supplier match."""
    from_email = (msg.get("from_email") or "").strip().lower()
    subject = msg.get("subject") or ""
    body = msg.get("body") or ""
    combined_text = f"{subject}\n{body}"

    # 1. Exact In-Reply-To or References token matching outbound email_threads.message_id
    thread_tokens = _extract_header_tokens(msg.get("in_reply_to")) + _extract_header_tokens(
        msg.get("references")
    )
    seen_tokens: set[str] = set()
    for token in thread_tokens:
        if token in seen_tokens:
            continue
        seen_tokens.add(token)
        row = db.conn.execute(
            """
            SELECT c.*
            FROM email_threads t
            JOIN cases c ON c.case_id = t.case_id
            WHERE t.direction = 'outbound' AND t.message_id = ?
            ORDER BY t.id DESC
            LIMIT 1
            """,
            (token,),
        ).fetchone()
        if row is not None:
            return row

    # 2. Explicit [Ref: <case_id>] tag in subject or body (allows internal stakeholder replies on case threads)
    ref_match = _REF_TAG_RE.search(combined_text)
    if ref_match:
        candidate_id = ref_match.group(1).strip()
        row = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (candidate_id,)).fetchone()
        if row is not None:
            return row

    # Skip unsolicited internal contact emails unless they explicitly matched a thread header or [Ref:]
    internal_emails = {
        str(r["email"]).strip().lower()
        for r in db.conn.execute("SELECT email FROM contacts WHERE COALESCE(email, '') != ''").fetchall()
    }
    supplier_emails = {
        str(r["contact_email"]).strip().lower()
        for r in db.conn.execute("SELECT contact_email FROM suppliers WHERE COALESCE(contact_email, '') != ''").fetchall()
    }
    if from_email in internal_emails and from_email not in supplier_emails:
        return None

    known_pos = {
        str(r["po_number"]).strip()
        for r in db.conn.execute("SELECT DISTINCT po_number FROM purchase_orders WHERE COALESCE(po_number, '') != ''").fetchall()
    }
    po_numbers = [tok for tok in dict.fromkeys(_TOKEN_RE.findall(combined_text)) if tok in known_pos]

    sup_row = (
        db.conn.execute(
            "SELECT supplier_id FROM suppliers WHERE LOWER(contact_email) = LOWER(?) LIMIT 1",
            (from_email,),
        ).fetchone()
        if from_email
        else None
    )

    candidates: list[sqlite3.Row] = []
    if sup_row is not None:
        candidates = db.conn.execute(
            "SELECT * FROM cases WHERE supplier_id = ? ORDER BY updated_at DESC",
            (sup_row["supplier_id"],),
        ).fetchall()
    elif po_numbers:
        seen_ids: set[str] = set()
        for po in po_numbers:
            rows = db.conn.execute(
                """
                SELECT * FROM cases
                WHERE (po_number = ? OR summary LIKE ? OR draft_body LIKE ?)
                  AND status IN ('agent_sent', 'reply_received', 'open')
                """,
                (po, f"%{po}%", f"%{po}%"),
            ).fetchall()
            for r in rows:
                if r["case_id"] not in seen_ids:
                    seen_ids.add(r["case_id"])
                    candidates.append(r)

    if candidates:
        return max(
            candidates,
            key=lambda r: (_score_case_for_message(r, subject, body, po_numbers), str(r["updated_at"] or "")),
        )

    return None


async def generate_case_draft(
    db: TaktDB,
    gemini: GeminiClient,
    case_id: str,
    instruction: str | None = None,
    draft_to: str | None = None,
    db_lock: asyncio.Lock | None = None,
) -> dict[str, Any]:
    """Generate a grounded, thread-aware, optionally bilingual email draft and persist it."""
    async with _maybe_lock(db_lock):
        case = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        if case is None:
            raise ValueError(f"Case not found: {case_id}")

        supplier = None
        contract = None
        if case["supplier_id"]:
            supplier = db.conn.execute(
                "SELECT * FROM suppliers WHERE supplier_id = ?", (case["supplier_id"],)
            ).fetchone()
            contract = db.conn.execute(
                "SELECT * FROM contract_terms WHERE supplier_id = ?", (case["supplier_id"],)
            ).fetchone()

        policy = db.conn.execute(
            "SELECT * FROM policies WHERE policy_key = ?", (case["autonomy_policy_key"],)
        ).fetchone()

        search_terms = " ".join(
            str(x)
            for x in (
                case["title"],
                case["po_number"],
                case["material_id"],
                case["summary"],
                instruction or "",
            )
            if x
        )

    query_embedding: list[float] | None = None
    if search_terms.strip():
        try:
            emb = await gemini.embed_text(search_terms)
            if emb:
                query_embedding = emb
        except Exception:  # noqa: BLE001
            query_embedding = None

    async with _maybe_lock(db_lock):
        rag_chunks = db.hybrid_search(
            query=search_terms,
            query_embedding=query_embedding,
            supplier_id=case["supplier_id"],
            top_k=5,
        )
        if not rag_chunks and case["supplier_id"]:
            rag_chunks = db.hybrid_search(
                query=search_terms,
                query_embedding=query_embedding,
                top_k=5,
            )

        # Pull up to 3 relevant market_news chunks for should-cost & logistics counter-arguments
        news_rows = db.conn.execute(
            "SELECT source_file, locator, content FROM doc_chunks WHERE doc_type = 'market_news'"
        ).fetchall()
        market_intel: list[dict[str, str]] = []
        if news_rows:
            sup_country = (supplier["country"] or "").strip().lower() if supplier else ""
            sup_cat = (supplier["category"] or "").strip().lower() if supplier else ""
            mat_desc = ""
            if case["material_id"]:
                crow = db.conn.execute(
                    "SELECT description FROM components WHERE component_id = ?",
                    (case["material_id"],),
                ).fetchone()
                if crow:
                    mat_desc = str(crow["description"] or "").lower()
            intel_terms = set(re.findall(r"[a-z0-9]{4,}", f"{search_terms} {sup_cat} {mat_desc}".lower()))
            if "aluminium" in intel_terms:
                intel_terms.add("aluminum")
            if "aluminum" in intel_terms:
                intel_terms.add("aluminium")
            scored_news: list[tuple[int, dict[str, str]]] = []
            for nr in news_rows:
                content_low = str(nr["content"] or "").lower()
                hits = sum(1 for t in intel_terms if t in content_low)
                if sup_country and f"regions: {sup_country}" in content_low:
                    hits += 2
                if hits > 0:
                    scored_news.append(
                        (
                            hits,
                            {
                                "source_file": nr["source_file"],
                                "locator": nr["locator"],
                                "content": nr["content"],
                            },
                        )
                    )
            scored_news.sort(key=lambda x: x[0], reverse=True)
            market_intel = [item for _, item in scored_news[:3]]

        effective_to = (draft_to or case["draft_to"] or "").strip()
        supplier_email = (supplier["contact_email"] or "").strip() if supplier else ""
        target_lang_label = None
        if supplier and effective_to and supplier_email and effective_to.lower() == supplier_email.lower():
            target_lang_label = _language_label(supplier["preferred_language"])

        prior_threads_rows = db.conn.execute(
            """
            SELECT direction, from_email, to_email, subject, timestamp, body, parsed_update_json
            FROM email_threads
            WHERE case_id = ?
            ORDER BY id ASC
            """,
            (case_id,),
        ).fetchall()
        conversation_history = [
            {
                "direction": r["direction"],
                "from_email": r["from_email"],
                "to_email": r["to_email"],
                "subject": r["subject"],
                "timestamp": r["timestamp"],
                "body": (r["body"] or "")[:2000],
                "parsed_update": _safe_json_loads(r["parsed_update_json"], {}),
            }
            for r in prior_threads_rows
        ]
        same_recipient_in_thread = any(
            effective_to
            and (
                str(r["from_email"] or "").strip().lower() == effective_to.lower()
                or str(r["to_email"] or "").strip().lower() == effective_to.lower()
            )
            for r in prior_threads_rows
        )

        internal_contacts = [
            {
                "name": r["name"],
                "role": r["role"],
                "email": r["email"],
                "site": r["site"],
            }
            for r in db.conn.execute(
                "SELECT name, role, email, site FROM contacts WHERE COALESCE(email, '') != '' ORDER BY name"
            ).fetchall()
        ]

        evidence_items = _safe_json_loads(case["evidence_json"], [])
        options_items = _safe_json_loads(case["options_json"], [])
        itemized_po_schedule = _build_itemized_po_schedule(db, case, contract)
    contract_context = (
        {
            "contract_no": contract["contract_no"],
            "effective_date": contract["effective_date"],
            "expiry_date": contract["expiry_date"],
            "renewal_deadline": contract["renewal_deadline"],
            "incoterm": contract["incoterm"],
            "payment_terms": contract["payment_terms"],
            "price_change_rule": contract["price_change_rule"],
            "price_notice_days": contract["price_notice_days"],
            "price_fixed_calendar_year": contract["price_fixed_calendar_year"],
            "price_requires_written_agreement": contract["price_requires_written_agreement"],
            "ld_rate_per_week": contract["ld_rate_per_week"],
            "ld_cap": contract["ld_cap"],
            "ack_days": contract["ack_days"],
            "conditional_release_date": contract["conditional_release_date"],
            "rush_order_clause": contract["rush_order_clause"],
            "shutdown_notice_deadline": contract["shutdown_notice_deadline"],
            "verbatim_clauses": _safe_json_loads(contract["verbatim_clauses_json"], []),
        }
        if contract
        else None
    )

    if target_lang_label:
        language_instruction = (
            f"The recipient is an external supplier whose preferred language is {target_lang_label}. "
            f"Write a crisp BILINGUAL email body: clean, professional English first, followed by a clear separator "
            f"and an accurate, polite {target_lang_label} translation preserving every PO number, quantity, date, "
            f"and contract citation."
        )
    else:
        language_instruction = (
            "Write a clean, concise, professional email in English tailored to the recipient role."
        )

    thread_rule = ""
    if conversation_history:
        if same_recipient_in_thread:
            thread_rule = (
                "\n11. This is a FOLLOW-UP REPLY in an active thread with the same recipient. "
                "Directly address every claim, question, or commitment in their latest inbound message, "
                "quote verbatim contract clauses/evidence when refuting pushback, and use a 'Re: ' subject aligned with the thread."
            )
        else:
            thread_rule = (
                "\n11. This is an ESCALATION / REDIRECTION to a new recipient on an existing thread. "
                "Briefly summarize what happened in prior messages (e.g., OOO/pushback/commitments) "
                "and state the exact decision, sign-off, or action required from this new recipient."
            )
    extra_rule_idx = 12 if thread_rule else 11
    extra_rule = f"\n{extra_rule_idx}. Additional user instruction: {instruction}" if instruction else ""

    is_internal_recipient = bool(
        effective_to
        and any(
            str(c.get("email") or "").strip().lower() == effective_to.lower()
            for c in internal_contacts
        )
    )
    fallback_signature = "Takt Procurement Operations" if is_internal_recipient else "Procurement Operations"
    if is_internal_recipient:
        signature_rule = (
            f"4. IDENTITY & SIGNATURE GUARDRAIL: You are emailing an INTERNAL colleague ({effective_to}). "
            f"Sign off strictly as '{fallback_signature}'. NEVER sign off with any individual employee's name, "
            f"job title, or 'On behalf of <person>' — NEVER impersonate the recipient, the case owner, or any executive."
        )
    else:
        signature_rule = (
            f"4. IDENTITY & SIGNATURE GUARDRAIL: Sign off strictly as '{fallback_signature}' "
            f"(NEVER impersonate a specific individual employee's personal name or title in the signature unless explicitly instructed)."
        )

    prompt = f"""You are Takt's procurement & supply-chain action agent drafting an operational/commercial email.

{language_instruction}

Strict rules:
1. Ground every fact in the case evidence, contract terms, and RAG excerpts below. Cite exact PO numbers, part IDs, quantities, dates, and contract sections/clauses when present. Never invent numbers or clauses.
2. Keep the message crisp, specific, and actionable with clear requested next steps and response deadline.
3. End the body with the subtle tracking tag: [Ref: {case_id}]
{signature_rule}
5. NO-ATTACHMENT GUARDRAIL: Outbound emails are plain text with NO file attachments. Never write "attached", "please find attached", or "enclosed" — instead quote verbatim clauses/figures inline and cite the exact source filename or section.
6. CLAUSE SCOPE VERIFICATION: Before invoking any contract clause (e.g., rush-order, LD, price-change), verify from the clause wording that it covers the specific material/category in this case and does not exclude it.
7. MARKET INTELLIGENCE & SHOULD-COST: If `market_intelligence` contains relevant commodity cost benchmarks, export-control delays, or carrier congestion, cite them quantitatively as should-cost or logistics counter-arguments (e.g., comparing raw-material index moves against supplier price-hike claims).
8. SUPPLIER ATTRIBUTION GUARDRAIL: Check every evidence item's source supplier before drafting. Never blame or request an 8D/root-cause from the recipient supplier for a quality defect or receiving error belonging to a different supplier; if the recipient is an unaffected primary/alternate supplier, request only expedite or replacement capacity.
9. ZERO-HALLUCINATION PO SCHEDULE RULE: Cite ONLY PO numbers, line numbers, dates, and amounts present in `Itemized Verified PO Schedule` or `Grounded Evidence`. Never invent or extrapolate PO numbers. Whenever disputing prices/LDs or responding to a counterparty asking for line-level documentation, include an exact itemized inline table from `Itemized Verified PO Schedule` (every line if <= 30 lines, or top 25 lines plus the exact total line count and total sum).
10. DEAL-CLOSING PACKAGE RULE: If the counterparty's latest message asked for a specific deliverable to approve or close (e.g., an itemized PO list, a 1-page decision summary with blocked POs + supply impact + policy basis, or a counter-proposal), deliver that complete artifact inline and ask for explicit written confirmation/sign-off.{thread_rule}{extra_rule}

Case Details:
{json.dumps({
    "case_id": case["case_id"],
    "case_type": case["case_type"],
    "severity": case["severity"],
    "title": case["title"],
    "summary": case["summary"],
    "supplier_id": case["supplier_id"],
    "material_id": case["material_id"],
    "po_number": case["po_number"],
    "impact_eur": case["impact_eur"],
    "impact_label": case["impact_label"],
    "recommended_action": case["recommended_action"],
    "owner_name": case["owner_name"],
    "draft_to": effective_to,
    "existing_draft_subject": case["draft_subject"],
}, ensure_ascii=False, indent=2)}

Conversation History:
{json.dumps(conversation_history, ensure_ascii=False, indent=2)}

Supplier Profile:
{json.dumps(dict(supplier) if supplier else None, ensure_ascii=False, indent=2)}

Internal Contacts Directory:
{json.dumps(internal_contacts, ensure_ascii=False, indent=2)}

Autonomy Policy:
{json.dumps(dict(policy) if policy else None, ensure_ascii=False, indent=2)}

Contract Terms:
{json.dumps(contract_context, ensure_ascii=False, indent=2)}

Grounded Evidence:
{json.dumps(evidence_items, ensure_ascii=False, indent=2)}

Itemized Verified PO Schedule (Exact ERP Ground Truth):
{json.dumps(itemized_po_schedule, ensure_ascii=False, indent=2)}

Decision Options:
{json.dumps(options_items, ensure_ascii=False, indent=2)}

Relevant Document Chunks (Hybrid RAG):
{json.dumps(rag_chunks, ensure_ascii=False, indent=2)}

Market Intelligence (Live Commodity & Logistics Feeds):
{json.dumps(market_intel, ensure_ascii=False, indent=2)}

Return strictly valid JSON with keys:
{{
  "subject": "concise email subject line",
  "body": "full email body ending with [Ref: {case_id}]",
  "language_note": "short note describing language(s) used, e.g. 'English + Simplified Chinese' or 'English'"
}}
"""

    parsed, model_used = await gemini.generate_json(prompt, reasoning=True, temperature=0.1)

    subject = str(parsed.get("subject") or case["draft_subject"] or case["title"]).strip()
    body = str(parsed.get("body") or case["draft_body"] or "").strip()
    language_note = str(
        parsed.get("language_note") or (f"English + {target_lang_label}" if target_lang_label else "English")
    ).strip()

    async with _maybe_lock(db_lock):
        body = _sanitize_case_draft_body(db, case, effective_to, body)

        ref_tag = f"[Ref: {case_id}]"
        if ref_tag.lower() not in body.lower():
            body = f"{body}\n\n{ref_tag}".strip()

        now = utc_now_iso()
        with db.conn:
            db.conn.execute(
                "UPDATE cases SET draft_to = ?, draft_subject = ?, draft_body = ?, updated_at = ? WHERE case_id = ?",
                (effective_to, subject, body, now, case_id),
            )

        db.log_audit(
            case_id=case_id,
            actor="Takt Agent",
            action="draft_generated",
            details={
                "language_note": language_note,
                "model_used": model_used,
                "instruction": instruction,
            },
        )
        updated = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()

    event_bus.publish("case_draft_generated", {"case_id": case_id})
    result = dict(updated) if updated else {"case_id": case_id}
    result["language_note"] = language_note
    result["model_used"] = model_used
    return result


async def approve_and_send_case(
    db: TaktDB,
    mail: MailClient,
    gemini: GeminiClient,
    case_id: str,
    actor: str | None = None,
    draft_to: str | None = None,
    draft_subject: str | None = None,
    draft_body: str | None = None,
    use_llm_draft: bool = False,
    send_email: bool = True,
    db_lock: asyncio.Lock | None = None,
) -> dict[str, Any]:
    """Approve a case and optionally send the email via SMTP while tracking thread headers."""
    async with _maybe_lock(db_lock):
        case = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        if case is None:
            raise ValueError(f"Case not found: {case_id}")
        if not actor:
            lead_row = db.conn.execute(
                "SELECT name FROM contacts WHERE LOWER(role) LIKE '%head of procurement%' LIMIT 1"
            ).fetchone()
            actor = (lead_row["name"] if lead_row else None) or case["owner_name"] or "Procurement Approver"
        needs_draft = use_llm_draft or not (draft_body or case["draft_body"])

    if needs_draft:
        await generate_case_draft(db, gemini, case_id, db_lock=db_lock)

    async with _maybe_lock(db_lock):
        case = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        assert case is not None

        to_addr = (draft_to or case["draft_to"] or "").strip()
        subject = (draft_subject or case["draft_subject"] or case["title"]).strip()
        body = (draft_body or case["draft_body"] or "").strip()
        body = _sanitize_case_draft_body(db, case, to_addr, body)

        now = utc_now_iso()
        with db.conn:
            db.conn.execute(
                "UPDATE cases SET draft_to = ?, draft_subject = ?, draft_body = ?, updated_at = ? WHERE case_id = ?",
                (to_addr, subject, body, now, case_id),
            )

        thread_rows = db.conn.execute(
            """
            SELECT message_id
            FROM email_threads
            WHERE case_id = ?
              AND COALESCE(message_id, '') != ''
              AND (LOWER(from_email) = LOWER(?) OR LOWER(to_email) = LOWER(?))
            ORDER BY id ASC
            """,
            (case_id, to_addr, to_addr),
        ).fetchall()
        in_reply_to = thread_rows[-1]["message_id"] if thread_rows else None
        references = " ".join(r["message_id"] for r in thread_rows) if thread_rows else None

    if send_email:
        if not to_addr:
            raise ValueError(f"Recipient email (draft_to) is required to send case {case_id}")
        sent_info = await asyncio.to_thread(
            mail.send_email,
            to=to_addr,
            subject=subject,
            body=body,
            in_reply_to=in_reply_to,
            references=references,
        )
        sent_at = utc_now_iso()
        async with _maybe_lock(db_lock):
            with db.conn:
                db.conn.execute(
                    """
                    INSERT INTO email_threads
                    (case_id, direction, message_id, in_reply_to, from_email, to_email, subject, body, parsed_update_json, timestamp)
                    VALUES (?, 'outbound', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        sent_info.get("message_id", ""),
                        in_reply_to or "",
                        mail.address,
                        to_addr,
                        subject,
                        body,
                        "{}",
                        sent_at,
                    ),
                )
                db.conn.execute(
                    "UPDATE cases SET status = 'agent_sent', updated_at = ? WHERE case_id = ?",
                    (sent_at, case_id),
                )

            db.log_audit(
                case_id=case_id,
                actor=actor,
                action="approved_and_sent",
                details={
                    "to": to_addr,
                    "subject": subject,
                    "message_id": sent_info.get("message_id", ""),
                },
            )
        event_bus.publish("email_sent", {"case_id": case_id, "to": to_addr, "actor": actor})
        return {"case_id": case_id, "status": "agent_sent", "sent": sent_info}

    async with _maybe_lock(db_lock):
        with db.conn:
            db.conn.execute(
                "UPDATE cases SET status = 'approved', updated_at = ? WHERE case_id = ?",
                (now, case_id),
            )
        db.log_audit(
            case_id=case_id,
            actor=actor,
            action="approved_without_send",
            details={"to": to_addr, "subject": subject},
        )
    event_bus.publish(
        "case_status_changed",
        {"case_id": case_id, "status": "approved", "actor": actor},
    )
    return {"case_id": case_id, "status": "approved", "sent": None}


def _is_smtp_rate_limit_error(exc: Exception) -> bool:
    """Detect transient 4xx SMTP throttle/rate-limit errors."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        for _addr, (code, _msg) in exc.recipients.items():
            if code in (421, 450, 451, 452):
                return True
    if isinstance(exc, smtplib.SMTPResponseException) and exc.smtp_code in (421, 450, 451, 452):
        return True
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("450", "421", "try again later", "rate limit", "too many")
    )


async def run_autonomous_chases(
    db: TaktDB,
    mail: MailClient,
    gemini: GeminiClient,
    dry_run: bool = False,
    limit: int | None = None,
    db_lock: asyncio.Lock | None = None,
) -> dict[str, Any]:
    """Autonomously generate and (unless dry_run) send policy-eligible chases and reply follow-ups."""
    try:
        max_turns = int(os.getenv("MAX_AUTOPILOT_TURNS_PER_CASE", "3"))
    except ValueError:
        max_turns = 3

    full_auto = os.getenv("AUTOPILOT_FULL_AUTO", "0").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )

    turn_clause = ""
    params: tuple[Any, ...] = ()
    if max_turns > 0:
        turn_clause = """
          AND (
              SELECT COUNT(*)
              FROM email_threads et
              WHERE et.case_id = c.case_id
                AND et.direction = 'outbound'
          ) < ?
        """
        params = (max_turns,)

    policy_clause = (
        "COALESCE(p.enabled, 1) = 1"
        if full_auto
        else (
            "COALESCE(p.enabled, 0) = 1 AND p.autonomy_mode = 'auto_act' "
            "AND (COALESCE(p.threshold_eur, 0) <= 0 OR COALESCE(c.impact_eur, 0) <= p.threshold_eur)"
        )
    )

    async with _maybe_lock(db_lock):
        eligible_rows = db.conn.execute(
            f"""
            SELECT c.*
            FROM cases c
            LEFT JOIN policies p ON p.policy_key = c.autonomy_policy_key
            WHERE {policy_clause}
              AND c.status IN ('open', 'awaiting_approval', 'reply_received')
              {turn_clause}
              AND (
                  EXISTS (
                      SELECT 1 FROM suppliers s
                      WHERE LOWER(s.contact_email) = LOWER(c.draft_to)
                        AND COALESCE(s.contact_email, '') != ''
                        AND LOWER(COALESCE(s.status, 'active')) NOT IN ('inactive', 'blocked', 'suspended')
                  )
                  OR EXISTS (
                      SELECT 1 FROM contacts ct
                      WHERE LOWER(ct.email) = LOWER(c.draft_to)
                        AND COALESCE(ct.email, '') != ''
                  )
              )
            ORDER BY
              CASE WHEN c.status = 'reply_received' THEN 0 ELSE 1 END ASC,
              CASE LOWER(c.severity)
                WHEN 'critical' THEN 0
                WHEN 'high' THEN 1
                WHEN 'medium' THEN 2
                ELSE 3
              END ASC,
              COALESCE(c.impact_eur, 0) DESC
            """,
            params,
        ).fetchall()

        selected = eligible_rows[:limit] if (limit is not None and limit > 0) else eligible_rows
        internal_emails = {
            str(r["email"]).strip().lower()
            for r in db.conn.execute("SELECT email FROM contacts WHERE COALESCE(email, '') != ''").fetchall()
        }
        known_ooo_emails: set[str] = set()
        for er in db.conn.execute(
            "SELECT from_email, subject, body, parsed_update_json FROM email_threads WHERE direction = 'inbound'"
        ).fetchall():
            fe = str(er["from_email"] or "").strip().lower()
            if fe in internal_emails and _is_ooo_reply(
                er["subject"] or "",
                er["body"] or "",
                _safe_json_loads(er["parsed_update_json"], {}),
            ):
                known_ooo_emails.add(fe)

    processed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    rate_limited = False
    try:
        send_delay = max(0.0, float(os.getenv("AUTOPILOT_SEND_DELAY_SECONDS", "2.5")))
    except ValueError:
        send_delay = 2.5

    for idx, row in enumerate(selected):
        cid = row["case_id"]
        target_to = str(row["draft_to"] or "").strip()
        if target_to.lower() in known_ooo_emails:
            async with _maybe_lock(db_lock):
                esc = _resolve_redirect_target(db, target_to, is_ooo=True, redirect_hint=None)
                if esc:
                    esc_name, esc_email = esc
                    now_ts = utc_now_iso()
                    with db.conn:
                        db.conn.execute(
                            "UPDATE cases SET draft_to = ?, owner_name = ?, owner_email = ?, updated_at = ? WHERE case_id = ?",
                            (esc_email, esc_name, esc_email, now_ts, cid),
                        )
                    db.log_audit(
                        case_id=cid,
                        actor="action_agent",
                        action="auto_escalated_ooo",
                        details={"from": target_to, "to": esc_email, "to_name": esc_name, "reason": "Pre-send OOO guard"},
                    )
                    target_to = esc_email

        try:
            draft = await generate_case_draft(db, gemini, cid, draft_to=target_to, db_lock=db_lock)
            if dry_run:
                processed.append(
                    {
                        "case_id": cid,
                        "to": target_to,
                        "subject": draft["draft_subject"],
                        "language_note": draft.get("language_note", ""),
                        "status": row["status"],
                        "dry_run": True,
                    }
                )
                continue

            if idx > 0 and send_delay > 0:
                await asyncio.sleep(send_delay)

            res = await approve_and_send_case(
                db=db,
                mail=mail,
                gemini=gemini,
                case_id=cid,
                actor="Takt Autopilot",
                draft_to=target_to,
                draft_subject=draft["draft_subject"],
                draft_body=draft["draft_body"],
                use_llm_draft=False,
                send_email=True,
                db_lock=db_lock,
            )
            processed.append(
                {
                    "case_id": cid,
                    "to": target_to,
                    "subject": draft["draft_subject"],
                    "language_note": draft.get("language_note", ""),
                    "status": res["status"],
                    "sent": res["sent"],
                    "dry_run": False,
                }
            )
        except Exception as exc:
            if _is_smtp_rate_limit_error(exc):
                rate_limited = True
                logger.warning("Autopilot hit SMTP rate limit on case %s; pausing cycle: %s", cid, exc)
                errors.append({"case_id": cid, "error": str(exc)})
                break
            logger.exception("Autopilot failed for case %s", cid)
            errors.append({"case_id": cid, "error": str(exc)})

    return {
        "eligible": len(eligible_rows),
        "processed": processed,
        "errors": errors,
        "rate_limited": rate_limited,
        "dry_run": dry_run,
    }


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _normalize_po_updates(raw_updates: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_updates, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw_updates:
        if not isinstance(item, dict):
            continue
        po_no = str(item.get("po_number") or "").strip()
        if not po_no:
            continue
        mat_id = str(item.get("material_id") or "").strip() or None
        conf_date_raw = str(item.get("confirmed_date") or "").strip()
        conf_date = conf_date_raw if _ISO_DATE_RE.match(conf_date_raw) else None
        qty_raw = item.get("qty")
        qty: float | None = None
        if qty_raw is not None and not isinstance(qty_raw, bool):
            try:
                qty = float(qty_raw)
            except (TypeError, ValueError):
                qty = None
        deliv_status = str(item.get("delivery_status") or "").strip().lower() or None
        cleaned.append(
            {
                "po_number": po_no,
                "material_id": mat_id,
                "confirmed_date": conf_date,
                "qty": qty,
                "delivery_status": deliv_status,
            }
        )
    return cleaned


def _is_ooo_reply(subject: str, body: str, parsed_raw: dict[str, Any] | None = None) -> bool:
    """Detect out-of-office / auto-reply responses from parsed metadata or email text."""
    if parsed_raw and bool(parsed_raw.get("sender_out_of_office")):
        return True
    text = f"{subject or ''}\n{body or ''}"
    return bool(
        re.search(
            r"\b(out of (?:the )?office|automatic reply|auto[- ]?reply|away from (?:the )?office|no access to email|abwesend|urlaub)\b",
            text,
            re.IGNORECASE,
        )
    )


def _resolve_redirect_target(
    db: TaktDB,
    sender_email: str,
    is_ooo: bool,
    redirect_hint: str | None,
) -> tuple[str, str] | None:
    """Resolve an escalation/redirection internal contact from contacts table."""
    contacts = [
        dict(r)
        for r in db.conn.execute(
            "SELECT name, role, email, department, site FROM contacts WHERE COALESCE(email, '') != '' AND LOWER(email) != LOWER(?)",
            (sender_email,),
        ).fetchall()
    ]
    if not contacts:
        return None

    if is_ooo:
        for kw in ("head of procurement", "chief procurement officer", "vp supply chain", "procurement"):
            for c in contacts:
                if kw in str(c.get("role") or "").lower():
                    return str(c["name"]), str(c["email"])
        return None

    hint = (redirect_hint or "").strip().lower()
    if not hint:
        return None

    hint_tokens = {
        t
        for t in re.findall(r"[a-z0-9]{3,}", hint)
        if t not in {"the", "and", "for", "team", "from", "with", "must", "please", "contact", "staff", "department"}
    }
    if {"receiving", "migo", "warehouse", "dock"} & hint_tokens:
        hint_tokens.update({"plant", "manager"})
    if {"qm", "aql", "quality"} & hint_tokens:
        hint_tokens.update({"quality", "compliance"})

    best_score = 0
    best_contact: dict[str, Any] | None = None
    for c in contacts:
        hay = " ".join(
            str(c.get(k) or "") for k in ("name", "role", "department", "site")
        ).lower()
        score = sum(1 for tok in hint_tokens if tok in hay)
        if score > best_score:
            best_score = score
            best_contact = c

    if best_contact and best_score >= 1:
        return str(best_contact["name"]), str(best_contact["email"])
    return None


def _project_po_updates(
    db: TaktDB,
    case: sqlite3.Row | dict[str, Any],
    parsed: dict[str, Any],
) -> None:
    """Project one or many PO/material date confirmations from a parsed reply into purchase_orders."""
    summary_snip = str(parsed.get("summary_en") or "")[:140]
    case_sup = case["supplier_id"] if isinstance(case, sqlite3.Row) else case.get("supplier_id")
    sup_id = str(case_sup or "").strip()
    sup_filter = " AND supplier_id = ?" if sup_id else ""
    sup_params: tuple[Any, ...] = (sup_id,) if sup_id else ()

    po_updates = parsed.get("po_updates") or []
    if po_updates:
        for upd in po_updates:
            po_no = upd["po_number"]
            mat_id = upd.get("material_id")
            conf_date = upd.get("confirmed_date")
            deliv_status = upd.get("delivery_status")
            if conf_date and deliv_status == "delivered":
                note_suffix = f" | Supplier reported delivered {conf_date}: {summary_snip}"
            elif conf_date:
                note_suffix = f" | Reply confirmed: {summary_snip}"
            else:
                continue

            if mat_id:
                any_mat_match = db.conn.execute(
                    f"SELECT COUNT(*) FROM purchase_orders WHERE po_number = ? AND material_id = ?{sup_filter}",
                    (po_no, mat_id, *sup_params),
                ).fetchone()[0]
                if any_mat_match:
                    if deliv_status == "delivered":
                        db.conn.execute(
                            f"""
                            UPDATE purchase_orders
                            SET note = CASE
                                WHEN INSTR(COALESCE(note, ''), ?) > 0 THEN COALESCE(note, '')
                                ELSE TRIM(COALESCE(note, '') || ?)
                            END
                            WHERE po_number = ? AND material_id = ?{sup_filter}
                              AND LOWER(COALESCE(status, '')) IN ('open', 'awaiting_approval')
                            """,
                            (note_suffix, note_suffix, po_no, mat_id, *sup_params),
                        )
                    else:
                        db.conn.execute(
                            f"""
                            UPDATE purchase_orders
                            SET promised_date = ?,
                                note = CASE
                                    WHEN INSTR(COALESCE(note, ''), ?) > 0 THEN COALESCE(note, '')
                                    ELSE TRIM(COALESCE(note, '') || ?)
                                END
                            WHERE po_number = ? AND material_id = ?{sup_filter}
                              AND LOWER(COALESCE(status, '')) IN ('open', 'awaiting_approval')
                            """,
                            (conf_date, note_suffix, note_suffix, po_no, mat_id, *sup_params),
                        )
                    continue

            if deliv_status == "delivered":
                db.conn.execute(
                    f"""
                    UPDATE purchase_orders
                    SET note = CASE
                        WHEN INSTR(COALESCE(note, ''), ?) > 0 THEN COALESCE(note, '')
                        ELSE TRIM(COALESCE(note, '') || ?)
                    END
                    WHERE po_number = ?{sup_filter}
                      AND LOWER(COALESCE(status, '')) IN ('open', 'awaiting_approval')
                    """,
                    (note_suffix, note_suffix, po_no, *sup_params),
                )
            else:
                db.conn.execute(
                    f"""
                    UPDATE purchase_orders
                    SET promised_date = ?,
                        note = CASE
                            WHEN INSTR(COALESCE(note, ''), ?) > 0 THEN COALESCE(note, '')
                            ELSE TRIM(COALESCE(note, '') || ?)
                        END
                    WHERE po_number = ?{sup_filter}
                      AND LOWER(COALESCE(status, '')) IN ('open', 'awaiting_approval')
                    """,
                    (conf_date, note_suffix, note_suffix, po_no, *sup_params),
                )
        return

    fallback_date = str(parsed.get("new_promised_date") or "").strip()
    case_po = case["po_number"] if isinstance(case, sqlite3.Row) else case.get("po_number")
    if case_po and _ISO_DATE_RE.match(fallback_date):
        note_suffix = f" | Reply confirmed: {summary_snip}"
        db.conn.execute(
            f"""
            UPDATE purchase_orders
            SET promised_date = ?,
                note = CASE
                    WHEN INSTR(COALESCE(note, ''), ?) > 0 THEN COALESCE(note, '')
                    ELSE TRIM(COALESCE(note, '') || ?)
                END
            WHERE po_number = ?{sup_filter} AND LOWER(COALESCE(status, '')) IN ('open', 'awaiting_approval')
            """,
            (fallback_date, note_suffix, note_suffix, case_po, *sup_params),
        )


def replay_po_updates_from_threads(db: TaktDB) -> int:
    """Re-apply confirmed PO updates from persisted inbound email_threads after ERP table reloads."""
    rows = db.conn.execute(
        """
        SELECT t.case_id, t.parsed_update_json, c.po_number, c.supplier_id
        FROM email_threads t
        LEFT JOIN cases c ON c.case_id = t.case_id
        WHERE t.direction = 'inbound' AND COALESCE(t.parsed_update_json, '') != ''
        ORDER BY t.id ASC
        """
    ).fetchall()
    before = db.conn.total_changes
    with db.conn:
        for r in rows:
            parsed = _safe_json_loads(r["parsed_update_json"], {})
            if not isinstance(parsed, dict):
                continue
            if not (parsed.get("po_updates") or parsed.get("new_promised_date")):
                continue
            _project_po_updates(
                db,
                {"po_number": r["po_number"], "supplier_id": r["supplier_id"]},
                parsed,
            )
    return db.conn.total_changes - before


# Message-IDs already fetched but unmatched to any case: don't re-download every poll.
_UNMATCHED_MESSAGE_IDS: set[str] = set()


async def _fetch_new_messages(
    db: TaktDB,
    mail: MailClient,
    data_dir: str | Path,
) -> list[dict[str, str]]:
    load_env()
    inbound_filter = (os.getenv("MAIL_INBOUND_FILTER") or "").strip() or None
    ignored_ids = _load_ignored_message_ids(db, data_dir)
    return await asyncio.to_thread(
        mail.fetch_messages,
        from_filter=inbound_filter,
        limit=100,
        skip_message_ids=set(ignored_ids) | _UNMATCHED_MESSAGE_IDS,
    )


_PROTECTED_COMMERCIAL_PREFIXES = (
    "price_drift:",
    "ld_claim:",
    "amendment_trap:",
    "contract_cliff:",
    "governance_block:",
)


async def poll_and_process_replies(
    db: TaktDB,
    mail: MailClient,
    gemini: GeminiClient,
    data_dir: str | Path = "acme-data",
    db_lock: asyncio.Lock | None = None,
) -> dict[str, Any]:
    """Poll IMAP (slow network I/O runs WITHOUT db_lock), then ingest new replies with db_lock only on DB steps."""
    async with _maybe_lock(db_lock):
        ignored_ids = _load_ignored_message_ids(db, data_dir)
    load_env()
    inbound_filter = (os.getenv("MAIL_INBOUND_FILTER") or "").strip() or None
    messages = await asyncio.to_thread(
        mail.fetch_messages,
        from_filter=inbound_filter,
        limit=100,
        skip_message_ids=set(ignored_ids) | _UNMATCHED_MESSAGE_IDS,
    )
    return await _ingest_replies(db, mail, gemini, data_dir, messages, db_lock=db_lock)


async def _ingest_replies(
    db: TaktDB,
    mail: MailClient,
    gemini: GeminiClient,
    data_dir: str | Path,
    messages: list[dict[str, str]],
    db_lock: asyncio.Lock | None = None,
) -> dict[str, Any]:
    """Parse fetched replies, update cases + live DB state."""
    async with _maybe_lock(db_lock):
        ignored_ids = _load_ignored_message_ids(db, data_dir)
        internal_by_email = {
            str(r["email"]).strip().lower(): {"name": r["name"], "role": r["role"]}
            for r in db.conn.execute("SELECT email, name, role FROM contacts WHERE COALESCE(email, '') != ''").fetchall()
        }
        supplier_emails = {
            str(r["contact_email"]).strip().lower()
            for r in db.conn.execute("SELECT contact_email FROM suppliers WHERE COALESCE(contact_email, '') != ''").fetchall()
        }
    processed_list: list[dict[str, Any]] = []
    skipped = 0

    for msg in messages:
        msg_id = (msg.get("message_id") or "").strip()
        async with _maybe_lock(db_lock):
            if msg_id and (
                msg_id in ignored_ids
                or db.conn.execute("SELECT 1 FROM email_threads WHERE message_id = ? LIMIT 1", (msg_id,)).fetchone()
            ):
                ignored_ids.add(msg_id)
                skipped += 1
                continue

            case = _match_case_for_message(db, msg)
            if case is None:
                skipped += 1
                if msg_id:
                    _UNMATCHED_MESSAGE_IDS.add(msg_id)
                logger.info(
                    "Skipped unmatched/ignored inbound email uid=%s from=%s subject=%r",
                    msg.get("uid"),
                    msg.get("from_email"),
                    msg.get("subject"),
                )
                continue
            case_snap = dict(case)

        case_id = str(case_snap["case_id"])
        from_addr = (msg.get("from_email") or "").strip().lower()
        internal_meta = internal_by_email.get(from_addr)
        is_internal_sender = bool(internal_meta and from_addr not in supplier_emails)
        if is_internal_sender:
            sender_role = f"internal_stakeholder ({internal_meta['name']}, {internal_meta['role']})"
            role_instruction = (
                f"NOTE: The sender is an INTERNAL colleague ({internal_meta['name']}, {internal_meta['role']}), "
                f"NOT the external supplier. Refer to them by their name/role in summary_en and dispute_response, never as 'the supplier'."
            )
            evidence_label = f"Internal Stakeholder Reply ({internal_meta['role']})"
        else:
            sender_role = "external_supplier"
            role_instruction = "The sender is an external supplier."
            evidence_label = "Supplier Email Reply"

        prompt = f"""You are Takt's inbound procurement communication parser.
Analyze this incoming reply (which may be in English, Simplified Chinese, Polish, Korean, German, or bilingual) and extract structured operational updates.
{role_instruction}

Matched Case:
{json.dumps({
    "case_id": case_id,
    "case_type": case_snap["case_type"],
    "title": case_snap["title"],
    "summary": case_snap["summary"],
    "po_number": case_snap["po_number"],
    "material_id": case_snap["material_id"],
    "status": case_snap["status"],
    "recommended_action": case_snap["recommended_action"],
}, ensure_ascii=False, indent=2)}

Inbound Email:
Sender Role: {sender_role}
From: {msg.get("from_raw") or msg.get("from_email")}
Date: {msg.get("date")}
Subject: {msg.get("subject")}
Body:
{msg.get("body")}

Return strictly valid JSON matching this schema:
{{
  "summary_en": "concise 1-2 sentence English summary of the reply including dates/quantities/commitments",
  "sentiment": "cooperative|delayed|pushback|resolved",
  "commitment_made": true or false,
  "new_promised_date": "YYYY-MM-DD" or null,
  "confirmed_qty": number or null,
  "po_updates": [
    {{"po_number": "string", "material_id": "string or null", "confirmed_date": "YYYY-MM-DD or null", "qty": number or null, "delivery_status": "confirmed|in_transit|delivered|delayed|null"}}
  ],
  "shutdown_dates": "string describing shutdown/holiday dates" or null,
  "dispute_response": "string summarizing response to commercial/quality/internal escalation" or null,
  "sender_out_of_office": true or false,
  "redirect_to_role_or_person": "name or role of colleague/department sender directs us to contact" or null,
  "next_recommended_action": "concrete next step for buyer/system",
  "resolves_case": true or false
}}
Set "resolves_case": true if the counterparty gives a concrete operational resolution or approval closing the immediate action (e.g., confirmed dispatch/AWB/pickup/delivery schedule covering the open POs, written approval of a conditional release/exception or MIGO posting, or written agreement to issue a credit note / honor contract pricing); false if pushing back, requesting more documentation, or only deferring to a future internal review.
Do NOT include annual/half-year LTA capacity caps or framework volume reservations (e.g., 600,000 H1 boards) in po_updates; po_updates must strictly contain specific purchase order delivery dates or statuses.
"""
        parsed_raw, _ = await gemini.generate_json(prompt, reasoning=False, temperature=0.0)
        po_updates = _normalize_po_updates(parsed_raw.get("po_updates"))
        is_ooo = _is_ooo_reply(msg.get("subject", ""), msg.get("body", ""), parsed_raw)
        redirect_hint = str(parsed_raw.get("redirect_to_role_or_person") or "").strip() or None
        parsed: dict[str, Any] = {
            "summary_en": str(parsed_raw.get("summary_en") or msg.get("subject") or "Reply received").strip(),
            "sentiment": str(parsed_raw.get("sentiment") or "cooperative").strip(),
            "commitment_made": bool(parsed_raw.get("commitment_made", False)),
            "new_promised_date": parsed_raw.get("new_promised_date"),
            "confirmed_qty": parsed_raw.get("confirmed_qty"),
            "po_updates": po_updates,
            "shutdown_dates": parsed_raw.get("shutdown_dates"),
            "dispute_response": parsed_raw.get("dispute_response"),
            "sender_out_of_office": is_ooo,
            "redirect_to_role_or_person": redirect_hint,
            "next_recommended_action": str(
                parsed_raw.get("next_recommended_action") or case_snap["recommended_action"] or ""
            ).strip(),
            "resolves_case": bool(parsed_raw.get("resolves_case", False)),
        }

        is_protected_commercial = case_id.startswith(_PROTECTED_COMMERCIAL_PREFIXES)
        can_auto_resolve = is_internal_sender or not is_protected_commercial
        new_status = "resolved" if (parsed["resolves_case"] and can_auto_resolve) else "reply_received"
        now = utc_now_iso()

        async with _maybe_lock(db_lock):
            if msg_id and (
                msg_id in ignored_ids
                or db.conn.execute("SELECT 1 FROM email_threads WHERE message_id = ? LIMIT 1", (msg_id,)).fetchone()
            ):
                ignored_ids.add(msg_id)
                skipped += 1
                continue

            fresh_case = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
            active_case = dict(fresh_case) if fresh_case is not None else case_snap

            existing_evidence = _safe_json_loads(active_case["evidence_json"], [])
            if not isinstance(existing_evidence, list):
                existing_evidence = []

            new_evidence = {
                "source_file": f"email:{msg_id or msg.get('uid', 'unknown')}",
                "locator": f"Reply from {msg.get('from_email', '')} ({msg.get('date', '')})",
                "label": evidence_label,
                "erp_value": active_case["status"],
                "doc_value": parsed["summary_en"],
                "verbatim_quote": (msg.get("body") or "")[:600],
                "confidence": 0.98,
            }
            updated_evidence = [new_evidence, *existing_evidence]
            next_action = parsed["next_recommended_action"] or active_case["recommended_action"]

            with db.conn:
                db.conn.execute(
                    """
                    INSERT INTO email_threads
                    (case_id, direction, message_id, in_reply_to, from_email, to_email, subject, body, parsed_update_json, timestamp)
                    VALUES (?, 'inbound', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        msg_id,
                        msg.get("in_reply_to", ""),
                        msg.get("from_email", ""),
                        mail.address,
                        msg.get("subject", ""),
                        msg.get("body", ""),
                        json.dumps(parsed, ensure_ascii=False),
                        now,
                    ),
                )
                if msg_id:
                    ignored_ids.add(msg_id)
                db.conn.execute(
                    """
                    UPDATE cases
                    SET status = ?,
                        recommended_action = ?,
                        evidence_json = ?,
                        updated_at = ?
                    WHERE case_id = ?
                    """,
                    (
                        new_status,
                        next_action,
                        json.dumps(updated_evidence, ensure_ascii=False),
                        now,
                        case_id,
                    ),
                )
                _project_po_updates(db, active_case, parsed)

            if is_internal_sender and (
                is_ooo or (parsed["sentiment"] == "pushback" and redirect_hint)
            ):
                target = _resolve_redirect_target(db, from_addr, is_ooo, redirect_hint)
                if target:
                    target_name, target_email = target
                    other_cids: list[str] = []
                    with db.conn:
                        if is_ooo:
                            other_cids = [
                                r["case_id"]
                                for r in db.conn.execute(
                                    """
                                    SELECT case_id FROM cases
                                    WHERE LOWER(COALESCE(draft_to, '')) = LOWER(?)
                                      AND case_id != ?
                                      AND status IN ('open', 'awaiting_approval', 'reply_received', 'agent_sent', 'awaiting_reply')
                                    """,
                                    (from_addr, case_id),
                                ).fetchall()
                            ]
                            db.conn.execute(
                                """
                                UPDATE cases
                                SET draft_to = ?, owner_name = ?, owner_email = ?, updated_at = ?
                                WHERE LOWER(COALESCE(draft_to, '')) = LOWER(?)
                                  AND status IN ('open', 'awaiting_approval', 'reply_received', 'agent_sent', 'awaiting_reply')
                                """,
                                (target_email, target_name, target_email, now, from_addr),
                            )
                        db.conn.execute(
                            """
                            UPDATE cases
                            SET draft_to = ?, owner_name = ?, owner_email = ?, updated_at = ?
                            WHERE case_id = ?
                            """,
                            (target_email, target_name, target_email, now, case_id),
                        )
                    db.log_audit(
                        case_id=case_id,
                        actor="action_agent",
                        action="auto_escalated_ooo" if is_ooo else "auto_redirected_recipient",
                        details={
                            "from": from_addr,
                            "to": target_email,
                            "to_name": target_name,
                            "reason": "OOO auto-reply" if is_ooo else f"Redirected to {redirect_hint}",
                        },
                    )
                    for ocid in other_cids:
                        db.log_audit(
                            case_id=ocid,
                            actor="action_agent",
                            action="auto_escalated_ooo",
                            details={"from": from_addr, "to": target_email, "to_name": target_name, "reason": "Bulk OOO escalation"},
                        )

            db.log_audit(
                case_id=case_id,
                actor=msg.get("from_email") or "supplier",
                action="reply_ingested",
                details=parsed,
            )

        event_bus.publish(
            "email_reply_received",
            {
                "case_id": case_id,
                "from": msg.get("from_email", ""),
                "summary": parsed["summary_en"],
            },
        )
        processed_list.append(
            {
                "case_id": case_id,
                "message_id": msg_id,
                "from": msg.get("from_email", ""),
                "status": new_status,
                "parsed": parsed,
            }
        )

    if processed_list:
        async with _maybe_lock(db_lock):
            run_detectors(db)

    return {
        "fetched": len(messages),
        "processed": len(processed_list),
        "skipped": skipped,
        "items": processed_list,
    }
