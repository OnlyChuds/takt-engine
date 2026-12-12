"""Unified multilingual outbound/inbound email-loop action agent."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import smtplib
import sqlite3
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.app.agents.documents import (
    Review, decision_brief, extract_tables, freight_correction, freight_lines, internal_escalation,
    named_review, order_workbook,
    penalty_basis, prepare_settlement, render_pdf,
    save_document, schedule_attachment, source_proofs,
)
from backend.app.agents.followups import SIMULATION_FOLLOWUP, next_followup_at
from backend.app.agents.handoffs import next_handoffs
from backend.app.agents.packets import PACKET_CASES, pending_packet, revision_schedule
from backend.app.agents.progress import next_action as evidence_action
from backend.app.agents.returns import incoming_files
from backend.app.agents.tasks import refresh_tasks
from backend.app.agents.reviews import parallel_review
from backend.app.agents.resolution import (
    NO_CONTACT, NO_RESEND, commercial_question, confirmed_shutdown, formalization_question,
    verified_commitment,
)
from backend.app.comms.mail_client import MailClient, load_env
from backend.app.comms.recipients import align_greeting as _align_greeting
from backend.app.comms.recipients import active_internal_inboxes, internal_review_body, recipient_identity
from backend.app.detect.detector import REVIEW_REQUIRED, commercial_schedule, run_detectors
from backend.app.extract.gemini_client import GeminiClient
from backend.app.response_dates import response_date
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


_CLAIM_TYPES = ("ld_claim:", "price_drift:")
_STOP_CONTACT = re.compile(f"{NO_CONTACT.pattern}|{NO_RESEND.pattern}", re.I)
_ATTACHMENT_PROMISE = re.compile(
    r"\b(?:attached|enclosed|herewith|we (?:are )?(?:enclos(?:e|ing)|attach(?:ing)?|transmit(?:ting)?))\b"
    r"|\b(?:find|see|includes?|sending|providing)\b.{0,45}\b(?:attachment|files?|drawing|artwork|package)\b"
    r"|\b(?:w załączeniu|załączam|załączamy|przesyłamy.{0,40}(?:plik|pakiet)|im anhang|anbei|beigefügt)\b"
    r"|随函|随信|附上|附件中|见附件|첨부했|첨부드",
    re.I,
)


def _build_itemized_po_schedule(
    db: TaktDB,
    case: sqlite3.Row,
    contract: sqlite3.Row | None,
) -> dict[str, Any]:
    """Query exact itemized PO lines from SQLite for the given case so drafts never hallucinate POs."""
    cid = str(case["case_id"] or "")
    sid = case["supplier_id"]
    mat_id = case["material_id"]

    if not sid:
        return {"schedule_type": "none", "total_lines": 0, "items": []}

    if cid.startswith(_CLAIM_TYPES):
        rows = commercial_schedule(db, cid)
        if not rows or contract is None or any(r["supplier_id"] != sid for r in rows):
            raise ValueError("No verified supplier schedule. Refresh and review this claim.")
        currencies = {r["currency"] for r in rows}
        if len(currencies) != 1 or not rows[0]["currency"]:
            raise ValueError("A claim requires one verified currency.")
        ld = cid.startswith("ld_claim:")
        items = []
        total = Decimal(0)
        for r in sorted(rows, key=lambda x: (x["po_number"], x["po_line"])):
            item = {k: r[k] for k in ("po_number", "po_line", "material_id", "currency", "unit_price")}
            item["qty"] = r["quantity"]
            if ld:
                item.update({k: r[k] for k in ("promised_date", "actual_delivery_date", "delay_days", "weeks")})
                amount = Decimal(str(r["ld_native"]))
            else:
                base = r.get("window_prior_price", r["base_price"])
                item.update(order_date=r["order_date"], contract_price=base, billed_price=r["unit_price"], status=r["status"])
                if "notice_window" in r:
                    item["notice_window"] = r["notice_window"]
                amount = (Decimal(str(r["unit_price"])) - Decimal(str(base))) * Decimal(str(r["quantity"]))
            amount = amount.quantize(Decimal("0.01"))
            total += amount
            item["ld_amount" if ld else "variance_native"] = float(amount)
            items.append(item)
        schedule = {
            "schedule_type": "liquidated_damages" if ld else "price_variance",
            "total_lines": len(items),
            "total_native" if ld else "total_variance_native": float(total),
            "currency": rows[0]["currency"],
            "items": items,
        }
        if not ld:
            schedule["schedule_scope"] = "notice_window_breach" if "notice_window" in rows[0] else "full_annex_a"
            if "all_lines_variance_native" in rows[0]:
                schedule["all_lines_variance_native"] = rows[0]["all_lines_variance_native"]
        return schedule

    if cid.startswith("incoterm_clash:"):
        items = freight_lines(db, case)
        return {"schedule_type": "incoterm_clash", "total_lines": len(items),
                "items": [{key: item[key] for key in (
                    "po_number", "po_line", "material_id", "quantity", "unit_price", "currency",
                    "order_date", "requested_date", "promised_date", "status",
                )} for item in items]}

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
        items = [dict(r) for r in rows]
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
    if cid.startswith("missing_oa:"):
        rows = [r for r in rows if r["po_number"] == case["po_number"] and r["status"].lower() == "open"]
    elif mat_id:
        rows = [r for r in rows if r["material_id"] == mat_id]
    return {
        "schedule_type": "open_pos",
        "total_lines": len(rows),
        "items": [dict(r) for r in rows],
    }


def _claim_table(schedule: dict[str, Any]) -> str:
    """One shared numeric appendix for all languages; never translated by the model."""
    ld = schedule["schedule_type"] == "liquidated_damages"
    columns = ("promised_date", "actual_delivery_date", "weeks", "unit_price") if ld else (
        "order_date", "contract_price", "billed_price",
    )
    lines = [
        f"ERP schedule ({schedule['currency']})",
        "PO | Line | Material | Qty | " + (
            "Promised | Delivered | Weeks | Unit price | Damages" if ld
            else "Ordered | Baseline | PO price | Difference"
        ),
    ]
    for item in schedule["items"]:
        fields = [item[k] for k in ("po_number", "po_line", "material_id", "qty", *columns)]
        amount = item["ld_amount" if ld else "variance_native"]
        lines.append(" | ".join(map(str, fields)) + f" | {amount:.2f}")
    total = schedule["total_native" if ld else "total_variance_native"]
    lines.append(f"Total: {len(schedule['items'])} lines | {schedule['currency']} {total:.2f}")
    return "\n".join(lines)


def _claim_reply_context(db: TaktDB, case: sqlite3.Row) -> sqlite3.Row | None:
    """Latest unanswered supplier pushback on a claim whose schedule was already delivered.

    The schedule is never repeated; the model answers the supplier's actual objection instead.
    """
    cid = case["case_id"]
    if not cid.startswith(_CLAIM_TYPES) or not case["draft_to"]:
        return None
    if not db.conn.execute(
        """SELECT 1 FROM suppliers WHERE supplier_id=? AND lower(contact_email)=lower(?)
           AND lower(coalesce(status,'active')) NOT IN ('blocked','inactive','suspended')""",
        (case["supplier_id"], case["draft_to"]),
    ).fetchone():
        return None
    if _declined_resend(db, cid, case["draft_to"]):
        return None
    latest = db.conn.execute(
        """SELECT * FROM email_threads WHERE case_id=? AND direction='inbound'
           AND lower(from_email)=lower(?) ORDER BY id DESC LIMIT 1""", (cid, case["draft_to"]),
    ).fetchone()
    if not latest:
        return None
    data = _safe_json_loads(latest["parsed_update_json"], {})
    if (not isinstance(data, dict) or data.get("sender_out_of_office") or data.get("resolves_case")
            or data.get("sentiment") != "pushback"):
        return None
    if db.conn.execute(
        "SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND id>? AND lower(to_email)=lower(?)",
        (cid, latest["id"], case["draft_to"]),
    ).fetchone():
        return None
    if not db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND lower(to_email)=lower(?)
           AND (json_extract(parsed_update_json,'$.schedule_sha256') IS NOT NULL
                OR instr(body,'ERP schedule (')>0) LIMIT 1""", (cid, case["draft_to"]),
    ).fetchone():
        return None
    return latest


def _validate_claim_reply(db: TaktDB, case: sqlite3.Row, to: str, subject: str, body: str) -> None:
    """A free-form reply may only cite figures from the verified schedule or the supplier's own message."""
    latest = _claim_reply_context(db, case)
    if latest is None or to.lower() != (case["draft_to"] or "").lower():
        raise ValueError("No open supplier objection to answer.")
    if re.search(r"(?m)^[^\n|]*\|[^\n]*\|", body) or _ATTACHMENT_PROMISE.search(f"{subject}\n{body}"):
        raise ValueError("A claim reply must not repeat tables or promise attachments.")
    contract = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id=?", (case["supplier_id"],)).fetchone()
    history = " ".join(r[0] or "" for r in db.conn.execute(
        "SELECT body FROM email_threads WHERE case_id=?", (case["case_id"],)))
    allowed = " ".join((_claim_table(_build_itemized_po_schedule(db, case, contract)), history,
                        *(str(case[k] or "") for k in ("case_id", "po_number", "material_id", "summary", "title"))))
    allowed_nums = {n.replace(",", "") for n in re.findall(r"\d[\d,.]*\d|\d", allowed)}
    # Identifiers such as SUP-0029 or PC-0029-2023 are labels, not quoted figures.
    text = re.sub(r"\[Ref:[^\]]*\]|\b[A-Za-z]+(?:[-_][A-Za-z0-9]+)+\b", "", f"{subject}\n{body}")
    for num in re.findall(r"\d[\d,.]*\d|\d", text):
        if num.replace(",", "") not in allowed_nums:
            raise ValueError(f"Figure {num} is not grounded in the verified schedule or the supplier's message.")


def _validate_claim(db: TaktDB, case: sqlite3.Row, to: str, subject: str, body: str) -> None:
    """Validate the actual SMTP payload, including saved drafts and buyer edits."""
    sid = case["supplier_id"]
    recipient = db.conn.execute(
        """SELECT 1 FROM suppliers WHERE supplier_id=? AND lower(contact_email)=lower(?)
           AND lower(coalesce(status, 'active')) NOT IN ('inactive', 'blocked', 'suspended')
           UNION ALL SELECT 1 FROM contacts WHERE lower(email)=lower(?)""", (sid, to, to)
    ).fetchone()
    if not recipient:
        raise ValueError("Recipient does not match the claim supplier or internal directory.")
    contract = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id=?", (sid,)).fetchone()
    table = _claim_table(_build_itemized_po_schedule(db, case, contract))
    suffix = f"\n\n{table}\n\n[Ref: {case['case_id']}]"
    if not body.endswith(suffix) or re.search(r"\d", subject + body.removesuffix(suffix)):
        raise ValueError("Claim figures must appear only in the current ERP schedule. Regenerate the draft.")


def _declined_resend(db: TaktDB, cid: str, to: str) -> bool:
    replies = db.conn.execute(
        """SELECT body, parsed_update_json FROM email_threads WHERE case_id=? AND direction='inbound'
           AND lower(from_email)=lower(?)""", (cid, to)
    )
    for row in replies:
        data = _safe_json_loads(row["parsed_update_json"], {})
        if (not isinstance(data, dict) or data.get("do_not_follow_up") or data.get("do_not_resend")
                or _STOP_CONTACT.search(row["body"] or "")):
            return True
    return False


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

    # 2. Explicit [Ref: <case_id>] or opaque [Ref: TKT-...] tag in subject or body
    ref_match = _REF_TAG_RE.search(combined_text)
    if ref_match:
        candidate_id = ref_match.group(1).strip()
        if candidate_id.upper().startswith("TKT-"):
            row = db.conn.execute(
                """
                SELECT c.*
                FROM email_threads t
                JOIN cases c ON c.case_id = t.case_id
                WHERE t.direction = 'outbound'
                  AND INSTR(UPPER(t.body), UPPER(?)) > 0
                ORDER BY t.id DESC
                LIMIT 1
                """,
                (f"[Ref: {candidate_id}]",),
            ).fetchone()
            if row is not None:
                return row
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
        recipient_name, internal = recipient_identity(db, effective_to)
        if _declined_resend(db, case_id, effective_to):
            raise ValueError("The recipient asked not to resend. Await their response.")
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
                "author": "Procurement Operations" if r["direction"] == "outbound" else r["from_email"],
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

    fallback_signature = "Takt Procurement Operations" if internal else "Procurement Operations"
    signature_rule = (
        f"Sign off strictly as '{fallback_signature}'. Never sign with an individual employee's name, "
        "job title or 'On behalf of <person>'. Never impersonate the recipient, case owner or any executive."
    )

    if recipient_name:
        signature_rule += (
            f" GREETING RULE: Start with 'Dear {recipient_name},'. This is the only recipient ({effective_to}). "
            "Ignore greetings in previous messages. Use a single greeting for both languages."
        )
    if internal:
        signature_rule += (
            " The recipient is an INTERNAL colleague. Ask for an internal review, action or decision. "
            "Refer to the supplier in the third person; never demand supplier concessions from this person."
        )

    prompt = f"""You are Takt's procurement & supply-chain action agent drafting an operational/commercial email.

{language_instruction}

Strict rules:
1. Ground every fact in the case evidence, contract terms, and RAG excerpts below. Cite exact PO numbers, part IDs, quantities, dates, and contract sections/clauses when present. Never invent numbers or clauses.
2. Keep the message crisp, specific, and actionable with clear next steps. Respect agreed deadlines.
Only specify a response deadline if supported by the thread, instructions or evidence. Write it as
"by YYYY-MM-DD" with an optional time and zone. Do not invent deadlines or extend a missed deadline.
3. End the body with the subtle tracking tag: [Ref: {case_id}]
4. SIGNATURE RULE: {signature_rule}
5. The mailer generates verified Excel schedules and PDF briefs. Never promise attachments in generated prose.
All outbound history was sent by Procurement Operations, never by its addressee. Do not identify anyone as the author of prior outreach.
Ask only for missing evidence within the recipient's role. Do not request an inventory posting, payment, waiver or contract signature by email.
6. CLAUSE SCOPE VERIFICATION: Before invoking any contract clause (e.g., rush-order, LD, price-change), verify from the clause wording that it covers the specific material/category in this case and does not exclude it.
7. MARKET INTELLIGENCE & SHOULD-COST: If `market_intelligence` contains relevant commodity cost benchmarks, export-control delays, or carrier congestion, cite them quantitatively as should-cost or logistics counter-arguments (e.g., comparing raw-material index moves against supplier price-hike claims).
8. SUPPLIER ATTRIBUTION GUARDRAIL: Check every evidence item's source supplier before drafting. Never blame or request an 8D/root-cause from the recipient supplier for a quality defect or receiving error belonging to a different supplier; if the recipient is an unaffected primary/alternate supplier, request only expedite or replacement capacity.
9. Cite only verified order numbers and dates. Never write a table, line count, schedule or subtotal in prose.
{"Use [ORDER_WORKBOOK] only for an itemized delivery terms review by the verified buyer." if case_id.startswith("incoterm_clash:") else "Never insert workbook placeholders or claim to transmit a file. Ask for the controlled document reference if missing."}
10. Respond to the latest request. Identify the missing evidence for a decision and who can provide it. Never claim a document has been approved or sent without proof.{thread_rule}{extra_rule}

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

    is_claim = case_id.startswith(_CLAIM_TYPES)
    async with _maybe_lock(db_lock):
        claim_reply = _claim_reply_context(db, case) is not None and (effective_to.lower() == (case["draft_to"] or "").lower())
    if claim_reply:
        is_claim = False
        prompt += """
Override rules: the supplier already received the full verified schedule. Do NOT repeat or attach it.
Write a concise, professional reply to the supplier's latest message (see Conversation History) that
answers their specific objections or unrecognised items one by one. Use only figures found in the
Itemized Verified PO Schedule or in the supplier's own message. Never claim a settlement, offset or
waiver, never promise an attachment, never invent deadlines, and ask for written confirmation of
anything still disputed. Do not impersonate any Acme employee."""
    if is_claim:
        prompt += """
Override rules about quoting numbers and including tables: write ONLY a short cover note.
The system attaches the complete verified Excel schedule and adds a tracking tag after both translations.
Do not include any digits, figures, amounts, dates, identifiers, clauses or tables in subject
or body. Never claim a settlement. Request review and written confirmation of discrepancies."""
    parsed, model_used = await gemini.generate_json(prompt, reasoning=True, temperature=0.1)

    subject = str(parsed.get("subject") or case["draft_subject"] or case["title"]).strip()
    body = str(parsed.get("body") or case["draft_body"] or "").strip()
    language_note = str(
        parsed.get("language_note") or (f"English + {target_lang_label}" if target_lang_label else "English")
    ).strip()

    async with _maybe_lock(db_lock):
        body = _sanitize_case_draft_body(db, case, effective_to, body)

        ref_tag = f"[Ref: {case_id}]"
        if internal and recipient_name and supplier and supplier["contact_name"]:
            # A supplier-facing request needs an internal action, not just a new name.
            first = body.split("\n", 1)[0].casefold()
            if any(part.casefold() in first.split(",")[0].split() for part in supplier["contact_name"].split()):
                body = internal_review_body(recipient_name, case_id, case["summary"], case["recommended_action"])
                subject = f"Internal review: {case['title']}"
                language_note = "English"
        if is_claim:
            cover = _REF_TAG_RE.sub("", body).strip()
            if not cover or re.search(r"\d", subject + cover):
                subject = "Review of delivery penalties" if case_id.startswith("ld_claim:") else "Review of price differences"
                cover = ("Dear colleague,\n\nPlease review the schedule below and confirm any discrepancies "
                         "in writing.\n\nTakt Procurement Agent")
                language_note = "English"
            body = f"{cover}\n\n{_claim_table(itemized_po_schedule)}\n\n{ref_tag}"
        if ref_tag.lower() not in body.lower():
            body = f"{body}\n\n{ref_tag}".strip()
        body = _align_greeting(body, recipient_name)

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


def _recipient_display_name(db: TaktDB, email_addr: str) -> str | None:
    return recipient_identity(db, email_addr)[0]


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
        await generate_case_draft(db, gemini, case_id, draft_to=draft_to, db_lock=db_lock)

    async with _maybe_lock(db_lock):
        case = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        assert case is not None

        to_addr = (draft_to or case["draft_to"] or "").strip()
        subject = (draft_subject or case["draft_subject"] or case["title"]).strip()
        body = (draft_body or case["draft_body"] or "").strip()
        body = _sanitize_case_draft_body(db, case, to_addr, body)
        body = _align_greeting(body, _recipient_display_name(db, to_addr))

        attachment: tuple[str, bytes] | None = None
        proofs: list[tuple[str, bytes]] = []
        outbound_metadata: dict[str, str] = {}
        sent_body = body
        review = None
        if send_email:
            if actor == "Takt Autopilot" and (db.autopilot_settings()[1] or case_id.startswith(PACKET_CASES)):
                review = _pending_review(db, case)
                if review and (to_addr, subject, body) != review[:3]:
                    raise ValueError("The operational handoff changed. Refresh the evidence request.")
                if case_id.startswith(PACKET_CASES) and not review:
                    raise ValueError("No verified document packet is ready for this recipient.")
            question = None
            if actor == "Takt Autopilot" and db.autopilot_settings()[1] and case_id.startswith(_CLAIM_TYPES):
                question = commercial_question(db, case)
            # An exception is only for the exact regenerated, address-bound question.
            # Never allow a model draft, edited text or old schedule through this path.
            inquiry = to_addr == case["draft_to"] and question == (subject, body)
            if not inquiry and _declined_resend(db, case_id, to_addr):
                raise ValueError("The recipient asked not to resend. Await their response.")
            if review:
                # Rebuild exactly this recipient's packet, never forward the case's files.
                proofs = [review[3]] if review[3] else []
                if recipient_identity(db, to_addr)[1]:
                    outbound_metadata["internal_review"] = subject
                elif case_id.startswith("ecn_compliance:") and subject.startswith("Revision scope |"):
                    outbound_metadata["revision_scope"] = subject
                    attachment = revision_schedule(db, case, to_addr)
                    if attachment:
                        sent_body = sent_body.replace(
                            "\n\nRegards,", "\n\nPlease mark the revision and quantity already made on each "
                            "open line in the workbook for reconciliation.\n\nRegards,",
                        )
                else:
                    outbound_metadata["commercial_inquiry"] = subject
            elif (not inquiry and case_id.startswith(_CLAIM_TYPES) and to_addr == case["draft_to"]
                  and "ERP schedule (" not in body and _claim_reply_context(db, case) is not None):
                _validate_claim_reply(db, case, to_addr, subject, body)
                outbound_metadata["claim_reply"] = subject
            elif not inquiry and case_id.startswith(_CLAIM_TYPES):
                _validate_claim(db, case, to_addr, subject, body)
                contract = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id=?", (case["supplier_id"],)).fetchone()
                table = _claim_table(_build_itemized_po_schedule(db, case, contract))
                basis = (penalty_basis(contract) if case_id.startswith("ld_claim:") else
                         "Order prices are not invoice evidence. Confirm notice dates, invoice references and open orders separately.")
                table_sha = hashlib.sha256(table.encode()).hexdigest()
                already_sent_schedule = db.conn.execute(
                    """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound'
                       AND lower(to_email)=lower(?) AND json_extract(parsed_update_json,'$.schedule_sha256')=? LIMIT 1""",
                    (case_id, to_addr, table_sha),
                ).fetchone()
                if not already_sent_schedule:
                    sent_body, attachment = schedule_attachment(case_id, body, table, basis)
                    outbound_metadata["schedule_sha256"] = table_sha
                else:
                    if actor == "Takt Autopilot":
                        raise ValueError("The current ERP schedule was already sent to this recipient.")
                    sent_body = (
                        body.replace(table, "Please refer to the previously sent ERP schedule workbook.")
                        .replace("schedule below", "previously sent schedule")
                    )
            elif to_addr == case["draft_to"] and decision_brief(db, case) == (subject, body):
                title = "Renewal decision brief" if case_id.startswith("amendment_trap:") else "Freight decision brief"
                greeting, summary, _ = body.split("\n\n", 2)
                attachment = render_pdf(title, case_id, body.split("\n\nRegards,")[0].split("\n\n", 1)[1])
                sent_body = (f"{greeting}\n\n{summary}\n\nAttached: {attachment[0]}"
                             f"\n\nRegards,\nTakt Procurement Operations\n\n[Ref: {case_id}]")
            elif not inquiry and "[ORDER_WORKBOOK]" in body:
                if not case_id.startswith("incoterm_clash:") or review:
                    raise ValueError("An order workbook requires a delivery terms case.")
                lines = freight_lines(db, case)
                name, internal = recipient_identity(db, to_addr)
                allowed = active_internal_inboxes(db)
                if (not internal or not name or (allowed is not None and to_addr.lower() not in allowed)
                        or any(line["buyer"] != name for line in lines)):
                    raise ValueError("Order workbook recipient must be the verified buyer.")
                attachment = order_workbook(case, lines)
                sent_body = body.replace("[ORDER_WORKBOOK]", f"Attached: {attachment[0]}")
            elif not inquiry:
                sent_body, attachment = extract_tables(case_id, body)
            if not case_id.startswith(_CLAIM_TYPES) and (
                re.search(r"(?im)^.*\|.*(?:\bPO\b|purchase order|\b\d{8,12}\b).*\|", body)
                or re.search(r"(?im)^\s*(?:PO|purchase order|\d{8,12})\s*\|", body)
            ):
                raise ValueError("Inline order tables cannot be verified. Use a complete ERP workbook.")
            if not _declined_resend(db, case_id, to_addr):
                proofs = proofs if review else source_proofs(
                    db, case, to_addr, body, brief=bool(attachment and attachment[0].endswith(".pdf")),
                    schedule="schedule_sha256" in outbound_metadata,
                )
                if not review and proofs:
                    sent_files = {
                        r[0] for r in db.conn.execute(
                            """SELECT d.filename FROM case_documents d JOIN email_threads t ON t.id=d.thread_id
                               WHERE d.case_id=? AND d.kind='sent' AND lower(t.to_email)=lower(?)""",
                            (case_id, to_addr),
                        )
                    }
                    proofs = [p for p in proofs if p[0] not in sent_files]
                if proofs:
                    listed = [*proofs, attachment] if review and attachment else proofs
                    citation = "Attached: " + ", ".join(name for name, _ in listed)
                    ref = f"[Ref: {case_id}]"
                    sent_body = f"{sent_body.removesuffix(ref).rstrip()}\n\n{citation}\n\n{ref}"
            # Only the renderer may assert that a file was transmitted. A real
            # but unrelated attachment cannot substantiate an invented release.
            if not review and not inquiry and _ATTACHMENT_PROMISE.search(f"{subject}\n{body}"):
                raise ValueError("Attachment claims must come from the verified document renderer.")
            if "[ORDER_WORKBOOK]" in sent_body or (
                _ATTACHMENT_PROMISE.search(sent_body) and not (attachment or proofs)
            ):
                raise ValueError("Missing verified attachment. Refresh the evidence before sending.")
        if send_email and actor == "Takt Autopilot" and not _allowed_to_automate(db, case):
            raise ValueError("Automatic sending is paused or this case is not due for contact.")
        if send_email and actor == "Takt Autopilot" and to_addr != case["draft_to"] and not review:
            raise ValueError("The automatic recipient changed. Refresh the draft.")
        if send_email and case["status"] in ("resolved", "dismissed"):
            raise ValueError("Reopen this case before sending.")

        now = utc_now_iso()
        if not review:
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
        attachments = ([attachment] if attachment else []) + proofs
        mail_options: dict[str, Any] = {"attachments": tuple(attachments)} if attachments else {}
        sent_info = await asyncio.to_thread(
            mail.send_email,
            to=to_addr,
            subject=subject,
            body=sent_body,
            in_reply_to=in_reply_to,
            references=references,
            **mail_options,
        )
        sent_at = utc_now_iso()
        async with _maybe_lock(db_lock):
            with db.conn:
                inserted = db.conn.execute(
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
                        sent_body,
                        json.dumps(outbound_metadata),
                        sent_at,
                    ),
                )
                if inserted.lastrowid:
                    for document in attachments:
                        save_document(db, case_id, inserted.lastrowid, "sent", document)
                db.conn.execute(
                    """UPDATE cases SET status='agent_sent', updated_at=?,
                       recommended_action=coalesce(?,recommended_action) WHERE case_id=?""",
                    (sent_at, evidence_action(db, case), case_id),
                )
                refresh_tasks(db, case)

            db.log_audit(
                case_id=case_id,
                actor=actor,
                action="approved_and_sent",
                details={
                    "to": to_addr,
                    "subject": subject,
                    "message_id": sent_info.get("message_id", ""),
                    "attachments": [filename for filename, _ in attachments],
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


_RECIPIENT_CLAUSE = """
          AND (
              EXISTS (
                  SELECT 1 FROM suppliers s
                  WHERE LOWER(s.contact_email) = LOWER(c.draft_to)
                    AND s.supplier_id = c.supplier_id
                    AND COALESCE(s.contact_email, '') != ''
                    AND LOWER(COALESCE(s.status, 'active')) NOT IN ('inactive', 'blocked', 'suspended')
              )
              OR EXISTS (
                  SELECT 1 FROM contacts ct
                  WHERE LOWER(ct.email) = LOWER(c.draft_to)
                    AND COALESCE(ct.email, '') != ''
              )
          )
"""


def _parse_ts(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso_day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _absent(db: TaktDB, address: str) -> bool:
    """A later personal reply or the end of an absence clears the mailbox hold."""
    row = db.conn.execute(
        """SELECT parsed_update_json,subject,body FROM email_threads
           WHERE direction='inbound' AND lower(from_email)=lower(?) ORDER BY id DESC LIMIT 1""",
        (address,),
    ).fetchone()
    if not row:
        return False
    data = _safe_json_loads(row["parsed_update_json"], {})
    if not isinstance(data, dict):
        return True
    until = _iso_day(data.get("response_due_date"))
    return (_is_ooo_reply(row["subject"] or "", row["body"] or "", data)
            and (until is None or until >= datetime.now().astimezone().date()))


def _contact_on_hold(db: TaktDB, cid: str) -> bool:
    return _contact_hold_reason(db, cid) is not None


def _contact_hold_reason(db: TaktDB, cid: str) -> str | None:
    """Only this participant's commitments constrain their conversation."""
    today = datetime.now().astimezone().date()
    replies = db.conn.execute(
        """SELECT t.id,t.parsed_update_json,t.body,t.timestamp,t.from_email FROM email_threads t
           JOIN cases c ON c.case_id=t.case_id AND lower(c.draft_to)=lower(t.from_email)
           WHERE t.case_id=? AND t.direction='inbound' ORDER BY t.id DESC""", (cid,)
    ).fetchall()
    dated = False
    name = (recipient_identity(db, replies[0]["from_email"])[0] or replies[0]["from_email"]) if replies else ""
    for index, row in enumerate(replies):
        data = _safe_json_loads(row["parsed_update_json"], {})
        source = f"{name} (reply #{row['id']})"
        if not isinstance(data, dict):
            return f"{source}: review the unparsed reply before contacting again."
        if data.get("do_not_follow_up") or data.get("do_not_resend") or _STOP_CONTACT.search(row["body"] or ""):
            return f"{source}: requested no further contact or resends."
        if data.get("sender_out_of_office"):
            if index == 0 and _absent(db, row["from_email"]):
                return f"{source}: out of office."
            continue
        due = _iso_day(data.get("response_due_date"))
        if due and not dated:
            dated = True
            if due >= today:
                return f"{source}: response expected by {due.isoformat()}."
        if not data.get("commitment_made") or due:
            continue
        # Legacy messages used one field for both reply deadlines and deliveries.
        delivery = _iso_day(data.get("new_promised_date"))
        ts = _parse_ts(row["timestamp"])
        if delivery and delivery >= today:
            return f"{source}: delivery promised by {delivery.isoformat()}."
        if index == 0 and not delivery and ts is not None:
            grace = SIMULATION_FOLLOWUP if db.autopilot_settings()[1] is not None else timedelta(hours=24)
            if datetime.now(timezone.utc) < ts.astimezone(timezone.utc) + grace:
                return f"{source}: update promised without a date; allowing time to reply."
    return None


def _reply_window(db: TaktDB, cid: str, recipient: str | None = None) -> tuple[str, datetime | None]:
    """A reopened case with an existing thread must respect the same outbound clock."""
    latest = db.conn.execute(
        """SELECT direction,timestamp,body FROM email_threads WHERE case_id=?
           AND (? IS NULL OR lower(CASE direction WHEN 'inbound' THEN from_email ELSE to_email END)=lower(?))
           ORDER BY julianday(timestamp) DESC, id DESC LIMIT 1""", (cid, recipient, recipient)
    ).fetchone()
    if not latest or latest["direction"] != "outbound":
        return "no_outbound", None
    sent = _parse_ts(latest["timestamp"])
    if sent is None:
        return "unknown_send_time", None
    due = next_followup_at(sent, latest["body"])
    _, end = db.autopilot_settings()
    if end is not None:
        # Only accelerate unanswered progress checks, never a supplier commitment.
        due = min(due, sent + SIMULATION_FOLLOWUP)
        if due >= end:
            return "outside_window", None
    if datetime.now(timezone.utc) < due:
        return "waiting_for_reply", due
    return "due", None


def _waiting_for_reply(db: TaktDB, cid: str) -> bool:
    return _reply_window(db, cid)[0] in ("waiting_for_reply", "unknown_send_time")


def _outstanding_request(db: TaktDB, cid: str, to: str) -> bool:
    """An unrelated participant's reply does not answer this recipient's question."""
    last = db.conn.execute(
        """SELECT direction FROM email_threads WHERE case_id=? AND (
             (direction='outbound' AND lower(to_email)=lower(?)) OR
             (direction='inbound' AND lower(from_email)=lower(?)
              AND coalesce(json_extract(parsed_update_json,'$.sender_out_of_office'),0)=0))
           ORDER BY id DESC LIMIT 1""", (cid, to, to),
    ).fetchone()
    return bool(last and last["direction"] == "outbound")


def _unrouted_handoff(db: TaktDB, case: sqlite3.Row) -> bool:
    """Don't chase someone who has assigned the decision to another internal owner."""
    last = db.conn.execute(
        """SELECT e.from_email,e.body,e.parsed_update_json FROM email_threads e
           JOIN contacts c ON lower(c.email)=lower(e.from_email)
           WHERE e.case_id=? AND e.direction='inbound' ORDER BY e.id DESC LIMIT 1""",
        (case["case_id"],),
    ).fetchone()
    if not last or last["from_email"].lower() != case["draft_to"].lower():
        return False
    data = _safe_json_loads(last["parsed_update_json"], {})
    return bool(data.get("redirect_to_role_or_person") and not data.get("sender_out_of_office")
                and not re.search(r"\b(?:one|1)[ -]page\b", last["body"] or "", re.I))


def _no_reply_review(db: TaktDB, case: sqlite3.Row) -> Review | None:
    """An unanswered request may need a different decision owner, never a forwarded thread."""
    cid, sid = case["case_id"], case["supplier_id"]
    if _reply_window(db, cid, case["draft_to"])[0] != "due":
        return None
    last = db.conn.execute(
        """SELECT t.id,t.to_email,t.body,t.parsed_update_json,s.name AS supplier,
                  lower(t.to_email)=lower(s.contact_email) AS to_supplier
           FROM email_threads t LEFT JOIN suppliers s ON s.supplier_id=?
           WHERE t.case_id=? AND t.direction='outbound' AND lower(t.to_email)=lower(?)
           ORDER BY t.id DESC LIMIT 1""", (sid, cid, case["draft_to"]),
    ).fetchone()
    if (not last or not last["to_email"] or not _outstanding_request(db, cid, last["to_email"])
            or _safe_json_loads(last["parsed_update_json"], {}).get("internal_review")):
        return None
    available = active_internal_inboxes(db)
    contacts = [c for c in db.conn.execute("SELECT name,email,role FROM contacts WHERE email<>'' AND name<>''")
                if (available is None or c["email"].lower() in available)
                and c["email"].lower() != last["to_email"].lower()]
    if cid.startswith("unordered_gr:") and case["material_id"]:
        # A buyer cannot decide material classification. Only ask Quality where
        # an internal reply explicitly identified that part of the review.
        referral = db.conn.execute(
            """SELECT 1 FROM email_threads t JOIN contacts c ON lower(c.email)=lower(t.from_email)
               WHERE t.case_id=? AND t.direction='inbound' AND lower(t.body) LIKE '%quality%'
               AND lower(t.body) LIKE '%classification%'""", (cid,),
        ).fetchone()
        if not referral:
            return None
        owners = [c for c in contacts if re.search(r"\bquality\b.*\b(manager|head)\b", c["role"] or "", re.I)]
        topic = f"Material classification | {case['material_id']}"
        ask = (f"The unordered receipts for {case['material_id']} need a classification review. "
               "Which quality record or controlled review establishes the correct classification, "
               "and who owns it? Procurement and Finance handle the order and posting separately.")
    elif cid.startswith(("aql_stock:", "scan_mismatch:")):
        owners = [c for c in contacts if re.search(r"receiving|plant manager|inventory manager", c["role"] or "", re.I)]
        topic = f"Plant evidence | GR {cid.split(':', 1)[1]}"
        ask = ("Please identify the physical count, segregation status and stock movement record "
               "for this receipt. Any discrepancy needs the controlled inventory process.")
    elif last["to_supplier"] and last["supplier"] and case["po_number"]:
        cited = set(re.findall(r"\bPO\s+(\d{8,12})\b", last["body"] or "", re.I))
        orders = cited or {case["po_number"]}
        buyers = {r[0] for po in orders for r in db.conn.execute(
            "SELECT DISTINCT buyer FROM purchase_orders WHERE supplier_id=? AND po_number=?", (sid, po),
        )}
        if not buyers or not all(db.conn.execute(
            "SELECT 1 FROM purchase_orders WHERE supplier_id=? AND po_number=?", (sid, po),
        ).fetchone() for po in orders):
            return None
        owners = [c for c in contacts if c["name"] in buyers and "buyer" in (c["role"] or "").lower()]
        if not owners and case["owner_email"]:
            owners = [c for c in contacts if c["email"].lower() == case["owner_email"].lower()
                      and re.search(r"buyer|procurement|category", c["role"] or "", re.I)]
        topic = f"{last['supplier']} | PO {', '.join(sorted(orders))}"
        if cid.startswith("price_drift:"):
            ask = ("Please identify the approved price records and invoice references. "
                   "We need to distinguish an order-price difference from a billed overcharge.")
        elif cid.startswith("ld_claim:"):
            ask = ("Please check the buyer file for any agreed delivery exception or waiver on this order, "
                   "and identify the reviewer for the delivery claim. No offset is authorized.")
        elif cid.startswith(("missing_oa:", "line_stop:", "delivery_slip:", "lead_time_shock:")):
            ask = ("Can you identify a current acknowledgement or approved fallback for this order, "
                   "with quantity and plant arrival date? Please flag any missing approval.")
        else:
            return None
    else:
        return None
    if len(owners) != 1:
        return None
    owner = owners[0]
    subject = f"Internal evidence review | {topic}"
    if _outstanding_request(db, cid, owner["email"]) or db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound'
           AND lower(to_email)=lower(?) AND subject=?""", (cid, owner["email"], subject),
    ).fetchone():
        return None
    body = (f"Dear {owner['name']},\n\n{topic}: the existing request is still awaiting a response. "
            f"{ask} This is a request for evidence, not authorization for a system change."
            f"\n\nRegards,\nTakt Procurement Operations\n\n[Ref: {cid}]")
    return owner["email"], subject, body, None


def _pending_review(db: TaktDB, case: sqlite3.Row) -> Review | None:
    def permitted(address: str) -> bool:
        return (not _absent(db, address) and not _declined_resend(db, case["case_id"], address)
                and not db.conn.execute(
                    """SELECT 1 FROM email_threads WHERE direction='inbound' AND lower(from_email)=lower(?)
                       AND json_extract(parsed_update_json,'$.do_not_follow_up')=1""", (address,),
                ).fetchone())

    _BYPASS_OUTSTANDING = (
        "Directed follow-up |",
        "Port release urgency |",
        "ERP net position |",
        "Tooling commercial brief |",
        "Claim evidence & strategy |",
        "Annex A status follow-up |",
        "Carrier booking details |",
        "Decision ask |",
    )

    def _dispatchable(handoff: Review) -> bool:
        return (
            permitted(handoff[0])
            and (handoff[1].startswith(_BYPASS_OUTSTANDING) or not _outstanding_request(db, case["case_id"], handoff[0]))
            and not db.conn.execute(
                """SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound'
                   AND lower(from_email)=lower(?) AND json_extract(parsed_update_json,'$.response_due_date')>=?
                   AND coalesce(json_extract(parsed_update_json,'$.sender_out_of_office'),0)=0""",
                (case["case_id"], handoff[0], date.today().isoformat()),
            ).fetchone()
        )

    if case["case_id"].startswith(PACKET_CASES):
        packet = pending_packet(db, case, permitted)
        if packet:
            return packet
    handoff = next(next_handoffs(db, case, _dispatchable), None)
    if handoff or case["case_id"].startswith(PACKET_CASES):
        return handoff
    review = named_review(db, case) or freight_correction(db, case) or internal_escalation(db, case)
    if not review:
        review = _no_reply_review(db, case) or parallel_review(db, case)
    return review if review and permitted(review[0]) else None


def autopilot_decision(
    db: TaktDB,
    case: sqlite3.Row,
    *,
    ignore_pause: bool = False,
) -> tuple[str, datetime | None]:
    """Read-only queue decision shared by the dashboard and live dispatch."""
    if case["status"] not in ("open", "awaiting_approval", "reply_received", "agent_sent"):
        return "inactive", None
    enabled, end = db.autopilot_settings()
    if not ignore_pause:
        if end and datetime.now(timezone.utc) >= end:
            return "simulation_ended", None
        if not enabled:
            return "paused", None
    policy = db.conn.execute("SELECT * FROM policies WHERE policy_key=?", (case["autonomy_policy_key"],)).fetchone()
    if not policy or not policy["enabled"] or policy["autonomy_mode"] != "auto_act":
        return "policy", None
    threshold = policy["threshold_eur"] or 0
    if threshold > 0 and (case["impact_eur"] or 0) > threshold:
        return "threshold", None
    cid = case["case_id"]
    if not db.conn.execute(
        f"SELECT 1 FROM cases c WHERE c.case_id=? {_RECIPIENT_CLAUSE}", (cid,)
    ).fetchone():
        return "unverified_recipient", None
    if cid.startswith(PACKET_CASES):
        return ("eligible" if _pending_review(db, case) else "awaiting_evidence"), None
    if end and _pending_review(db, case):
        return "eligible", None
    available = active_internal_inboxes(db)
    if (available is not None and case["draft_to"].lower() not in available
            and recipient_identity(db, case["draft_to"])[1]):
        return "unavailable_mailbox", None
    if cid.startswith("scan_mismatch:") and db.conn.execute(
        """SELECT 1 FROM contacts WHERE lower(email)=lower(?) AND
           lower(role) NOT LIKE '%receiving%' AND lower(role) NOT LIKE '%plant manager%'
           AND lower(role) NOT LIKE '%inventory%' AND lower(role) NOT LIKE '%material owner%'""",
        (case["draft_to"],),
    ).fetchone() and db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound'
           AND (lower(body) LIKE '%receiving owns%' OR lower(body) LIKE '%plant needs to investigate%')""",
        (cid,),
    ).fetchone():
        return "plant_review", None
    if end and db.conn.execute(
        """SELECT 1 FROM email_threads t JOIN contacts c ON lower(c.email)=lower(t.from_email)
           WHERE t.id=(SELECT max(id) FROM email_threads WHERE case_id=?) AND t.direction='inbound'
             AND lower(t.from_email)<>lower(?) AND EXISTS (
               SELECT 1 FROM email_threads prior WHERE prior.case_id=t.case_id AND prior.direction='outbound'
               AND lower(prior.to_email)=lower(t.from_email)
               AND json_extract(prior.parsed_update_json,'$.internal_review') IS NOT NULL)""",
        (cid, case["draft_to"]),
    ).fetchone():
        return "owner_needed", None
    if end and _unrouted_handoff(db, case):
        return "owner_needed", None
    state, due = _reply_window(db, cid)
    if end and state == "waiting_for_reply" and not _resolution_question(db, case):
        return state, due
    if _contact_on_hold(db, cid):
        if not end or not _resolution_question(db, case):
            return "contact_hold", None
    # A handoff to another owner is not an answer to the requesting stakeholder.
    if end and not _declined_resend(db, cid, case["draft_to"]) and decision_brief(db, case):
        return "eligible", None
    # A ten-minute check is not permission to regenerate the same ask. Specific
    # evidence responses and handoffs above have their own recipient-bound checks.
    if (end and state in ("due", "no_outbound") and _outstanding_request(db, cid, case["draft_to"])
            and not _resolution_question(db, case)):
        return "awaiting_evidence", None
    if end and _claim_reply_context(db, case) is not None and not _resolution_question(db, case):
        return "eligible", None
    if (
        end
        and cid.startswith(_CLAIM_TYPES)
        and not _resolution_question(db, case)
        and db.conn.execute(
            """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound'
               AND lower(to_email)=lower(?)
               AND (json_extract(parsed_update_json,'$.schedule_sha256') IS NOT NULL
                    OR instr(body, 'ERP schedule (') > 0) LIMIT 1""",
            (cid, case["draft_to"]),
        ).fetchone()
    ):
        return "awaiting_evidence", None
    if state == "due" or (state == "no_outbound" and case["status"] != "agent_sent"):
        return "eligible", None
    return state, due


def _allowed_to_automate(db: TaktDB, case: sqlite3.Row, *, ignore_pause: bool = False) -> bool:
    return autopilot_decision(db, case, ignore_pause=ignore_pause)[0] == "eligible"


def automation_summary(db: TaktDB, case: sqlite3.Row) -> dict[str, Any]:
    """Use the same eligibility decision for the workbench, queue and actual sends."""
    state, due = autopilot_decision(db, case)
    result: dict[str, Any] = {"autopilot_state": state, "followup_due_at": due.isoformat() if due else None}
    if state in {"inactive", "paused", "simulation_ended", "policy", "threshold"}:
        return result
    cid = case["case_id"]
    last = db.conn.execute(
        "SELECT id,direction,to_email,from_email,parsed_update_json FROM email_threads WHERE case_id=? ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    local = db.conn.execute("SELECT * FROM case_reviews WHERE case_id=?", (cid,)).fetchone()
    if local and local["thread_id"] == (last["id"] if last else 0) and db.autopilot_settings()[1]:
        result.update(checked_at=local["checked_at"], next_check_at=local["next_check_at"], finding=local["finding"])
    if state == "eligible":
        review = _pending_review(db, case) if db.autopilot_settings()[1] or cid.startswith(PACKET_CASES) else None
        target = review[0] if review else case["draft_to"]
        name = recipient_identity(db, target)[0] or "verified recipient"
        result["agent_reason"] = f"Ready for {name}" + (f": {review[1]}" if review else "")
    elif state == "contact_hold":
        result["agent_reason"] = _contact_hold_reason(db, cid)
    elif state == "awaiting_evidence" and cid.startswith(PACKET_CASES):
        result["agent_reason"] = ("Controlled technical file and release record required before supplier confirmation."
                                  if cid.startswith("ecn_compliance:") else
                                  "Verify procurement routing, quoted volumes and qualification before award.")
    elif state == "plant_review":
        result["agent_reason"] = "Receiving or plant inventory must verify the count. No authorized plant inbox available."
    elif last and last["direction"] == "outbound":
        name = recipient_identity(db, last["to_email"])[0] or "recipient"
        if _declined_resend(db, cid, last["to_email"]):
            result["agent_reason"] = f"{name} restricted further contact or resends. Review without repeating documents."
        elif state == "owner_needed":
            result["agent_reason"] = f"Awaiting {name} on #{last['id']}. A separate decision owner is still needed."
        else:
            result["agent_reason"] = f"Awaiting {name} on #{last['id']}. No duplicate request due."
    elif last:
        name = recipient_identity(db, last["from_email"])[0] or "counterparty"
        info = _safe_json_loads(last["parsed_update_json"], {})
        if state == "owner_needed":
            result["agent_reason"] = f"{name} referred the decision to {info.get('redirect_to_role_or_person') or 'another owner'}. Verify routing."
        elif _declined_resend(db, cid, last["from_email"]):
            result["agent_reason"] = f"{name} restricted further contact or resends."
        elif info.get("response_due_date"):
            result["agent_reason"] = f"{name}: response expected {info['response_due_date']}. Internal checks continue."
        elif info.get("commitment_made"):
            result["agent_reason"] = f"{name}: update pending without a new date. Checking alternative evidence."
        else:
            result["agent_reason"] = f"Review {name}’s reply #{last['id']} before further contact."
    return result


def _resolution_question(db: TaktDB, case: sqlite3.Row) -> tuple[str, str] | None:
    if case["case_id"].startswith("ld_claim:") and not _declined_resend(db, case["case_id"], case["draft_to"]):
        request = db.conn.execute(
            """SELECT t.body,s.contact_name FROM email_threads t JOIN suppliers s ON s.supplier_id=?
               AND lower(t.from_email)=lower(s.contact_email) WHERE t.case_id=? AND t.direction='inbound'
               AND lower(t.from_email)=lower(?) ORDER BY t.id DESC LIMIT 1""",
            (case["supplier_id"], case["case_id"], case["draft_to"]),
        ).fetchone()
        if (case["status"] == "reply_received" and request and request["contact_name"]
                and re.search(r"\b(?:send|provide|share)\b.{0,52}\b(?:PO numbers|claimed basis|order lines)\b",
                              request["body"] or "", re.I)):
            contract = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id=?", (case["supplier_id"],)).fetchone()
            if not contract:
                return None
            try:
                table = _claim_table(_build_itemized_po_schedule(db, case, contract))
            except ValueError:
                return None
            title = "Re: Delivery schedule and calculation basis for management review"
            if db.conn.execute(
                """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND subject=?
                   AND (instr(body,?)>0 OR json_extract(parsed_update_json,'$.schedule_sha256')=?)""",
                (case["case_id"], title, table, hashlib.sha256(table.encode()).hexdigest()),
            ).fetchone():
                return None
            return title, (
                f"Dear {request['contact_name']},\n\nPlease use the Excel schedule for management and Finance. "
                "The calculation uses delayed quantity times unit price and the contractual rate per commenced "
                "week, subject to the contractual cap. Please identify the authorized reviewer and reference. "
                "This is not an offset, settlement or waiver.\n\nBest regards,\nProcurement Operations"
                f"\n\n{table}\n\n[Ref: {case['case_id']}]"
            )
    if case["case_id"].startswith(_CLAIM_TYPES):
        return commercial_question(db, case)
    if _declined_resend(db, case["case_id"], case["draft_to"]):
        return None
    return decision_brief(db, case) or formalization_question(db, case)


def prepare_finance_documents(db: TaktDB) -> int:
    """Materialize matched settlement requests without sending to unverified finance contacts."""
    prepared = 0
    for case in db.conn.execute(
        """SELECT c.* FROM cases c WHERE c.case_id LIKE 'ld_claim:%' AND c.status='reply_received'
           AND EXISTS (SELECT 1 FROM email_threads e WHERE e.case_id=c.case_id AND e.direction='inbound'
                       AND lower(e.body) LIKE '%formal settlement document%')"""
    ).fetchall():
        contract = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id=?", (case["supplier_id"],)).fetchone()
        if not contract:
            continue
        try:
            table = _claim_table(_build_itemized_po_schedule(db, case, contract))
        except ValueError:
            continue
        if prepare_settlement(db, case, contract, table):
            prepared += 1
    return prepared


def _collect_followup_plan(db: TaktDB, recipient_clause: str) -> list[tuple[sqlite3.Row, int]]:
    """Count reminders for the audit trail without limiting sends or changing recipients."""
    rows = db.conn.execute(
        f"""
        SELECT c.* FROM cases c
        WHERE c.status = 'agent_sent'
          {recipient_clause}
        """
    ).fetchall()
    plan: list[tuple[sqlite3.Row, int]] = []
    for row in rows:
        cid = row["case_id"]
        if not _allowed_to_automate(db, row):
            continue
        done = int(
            db.conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE case_id = ? AND action IN ('auto_followup', 'auto_escalated_no_reply')",
                (cid,),
            ).fetchone()[0]
        )
        plan.append((row, done + 1))
    return plan


async def run_autonomous_chases(
    db: TaktDB,
    mail: MailClient,
    gemini: GeminiClient,
    dry_run: bool = False,
    limit: int | None = None,
    db_lock: asyncio.Lock | None = None,
) -> dict[str, Any]:
    """Autonomously generate and (unless dry_run) send policy-eligible chases and reply follow-ups."""
    async with _maybe_lock(db_lock):
        eligible_rows = db.conn.execute(
            f"""
            SELECT c.*
            FROM cases c
            JOIN policies p ON p.policy_key = c.autonomy_policy_key
            WHERE p.enabled=1 AND c.status IN ('open', 'awaiting_approval', 'reply_received')
              {_RECIPIENT_CLAUSE}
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
        ).fetchall()
        eligible_rows = [r for r in eligible_rows if _allowed_to_automate(db, r, ignore_pause=dry_run)]

        followup_plan = _collect_followup_plan(db, recipient_clause=_RECIPIENT_CLAUSE)
        existing_ids = {r["case_id"] for r in eligible_rows}
        for row, _stage in followup_plan:
            if row["case_id"] not in existing_ids:
                eligible_rows.append(row)
        followup_stage = {row["case_id"]: stage for row, stage in followup_plan}
        selected = eligible_rows[:limit] if (limit is not None and limit > 0) else eligible_rows

    processed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    rate_limited = False
    try:
        send_delay = max(0.0, float(os.getenv("AUTOPILOT_SEND_DELAY_SECONDS", "2.5")))
    except ValueError:
        send_delay = 2.5

    for idx, row in enumerate(selected):
        if not dry_run and db.autopilot_paused():
            break
        cid = row["case_id"]
        target_to = str(row["draft_to"] or "").strip()
        async with _maybe_lock(db_lock):
            _, end = db.autopilot_settings()
            review = _pending_review(db, row) if end or cid.startswith(PACKET_CASES) else None
            if not review and recipient_identity(db, target_to)[1] and _absent(db, target_to):
                esc = _resolve_redirect_target(db, target_to, is_ooo=True, redirect_hint=None)
                if not esc or _absent(db, esc[1]):
                    continue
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
            stage = followup_stage.get(cid)
            followup_instruction: str | None = None
            if stage:
                followup_instruction = (
                    "FOLLOW-UP: acknowledge prior replies. Ask only for the outstanding update. "
                    "Do not repeat a schedule or imply a missed deadline without evidence."
                )
            async with _maybe_lock(db_lock):
                _, end = db.autopilot_settings()
                if end:
                    if datetime.now(timezone.utc) >= end:
                        break
                    followup_instruction = (
                        "Ask one precise, role-appropriate question about the current facts or a decision. "
                        "The simulation clock is internal. Do not impose a ten-minute deadline. "
                        "An email cannot change ERP, release a lot or book freight. Request the official "
                        "record or approval path instead. Never attribute prior outbound statements to the recipient. "
                        "This is an early check-in, not an overdue notice. Preserve formal deadlines, "
                        "do not claim any missed deadline, and do not invent a new deadline. "
                        "Never offer a waiver or accept concessions. For internal reviews ask for "
                        "documented sign-off and flag any proposed waiver for Legal. "
                        "Do not assume an internally addressed email reached the supplier."
                    )
                question = _resolution_question(db, row) if end and target_to == row["draft_to"] else None
                if review:
                    target_to, subject, body, _ = review
                    question = subject, body
                    stage = None
            if question:
                draft = {"draft_subject": question[0], "draft_body": question[1], "language_note": "English"}
            else:
                draft = await generate_case_draft(
                    db, gemini, cid, instruction=followup_instruction, draft_to=target_to, db_lock=db_lock
                )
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

            async with _maybe_lock(db_lock):
                current = db.conn.execute("SELECT * FROM cases WHERE case_id=?", (cid,)).fetchone()
                if not current or current["status"] != row["status"] or not _allowed_to_automate(db, current):
                    continue
                if review:
                    # XLSX archives carry creation timestamps. Compare the recipient and
                    # cover; the send path rebuilds and validates the attachment itself.
                    refreshed = _pending_review(db, current)
                    if not refreshed or review[:3] != refreshed[:3]:
                        continue
                if question and not review and (target_to != current["draft_to"] or question != _resolution_question(db, current)):
                    continue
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
            if stage:
                async with _maybe_lock(db_lock):
                    db.log_audit(
                        case_id=cid,
                        actor="Takt Autopilot",
                        action="auto_followup",
                        details={"stage": stage, "to": target_to},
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
        conf_date = _iso_day(conf_date_raw)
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
                "po_line": str(item.get("po_line") or "").strip() or None,
                "material_id": mat_id,
                "confirmed_date": conf_date.isoformat() if conf_date else None,
                "date_kind": str(item.get("date_kind") or "").strip().lower(),
                "delivery_quote": str(item.get("delivery_quote") or "").strip(),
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
    available = active_internal_inboxes(db)
    directory = [
        dict(r)
        for r in db.conn.execute(
            "SELECT name, role, email, department, site FROM contacts WHERE COALESCE(email, '') != '' AND LOWER(email) != LOWER(?)",
            (sender_email,),
        ).fetchall()
    ]
    contacts = [c for c in directory if available is None or c["email"].strip().lower() in available]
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

    # Resolve names before roles, including unavailable people: never substitute
    # another buyer merely because they share a job title or work at the same site.
    named = [c for c in directory if c["name"] and
             re.search(rf"\b{re.escape(c['name'].lower())}\b", hint)]
    if not named:
        named = [c for c in directory if c["name"] and
                 re.search(rf"\b{re.escape(c['name'].split()[0].lower())}\b", hint)]
    if named:
        if len(named) == 1 and named[0] in contacts:
            return named[0]["name"], named[0]["email"]
        return None
    hint_tokens = {
        t
        for t in re.findall(r"[a-z0-9]{3,}", hint)
        if t not in {"the", "and", "for", "team", "from", "with", "must", "please", "contact", "staff", "department"}
    }
    if {"receiving", "migo", "warehouse", "inventory", "plant"} & hint_tokens:
        owners = [c for c in contacts if re.search(r"receiving|inventory|plant manager|material owner", c["role"], re.I)]
        if len(owners) == 1:
            return owners[0]["name"], owners[0]["email"]
        return None
    if {"qm", "aql", "quality"} & hint_tokens:
        hint_tokens.update({"quality", "compliance"})

    best_score = 0
    best_contact: dict[str, Any] | None = None
    for c in contacts:
        hay = str(c.get("role") or "").lower()
        score = len(hint_tokens & set(re.findall(r"[a-z0-9]+", hay)))
        if score > best_score:
            best_score = score
            best_contact = c
        elif score == best_score:
            best_contact = None

    if best_contact and best_score >= 1:
        return str(best_contact["name"]), str(best_contact["email"])
    return None


def _verified_updates(db: TaktDB, case: dict[str, Any], parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """A response deadline, port ETA or ambiguous PO is never a plant delivery promise."""
    if not str(case.get("case_id") or "").startswith(("missing_oa:", "delivery_slip:", "line_stop:")):
        return []
    if not db.conn.execute(
        "SELECT 1 FROM suppliers WHERE supplier_id=? AND lower(contact_email)=lower(?)",
        (case["supplier_id"], parsed.get("from_email")),
    ).fetchone():
        return []
    verified = []
    body = parsed.get("body") or ""
    for upd in _normalize_po_updates(parsed.get("po_updates")):
        day = upd["confirmed_date"]
        if not day or upd["delivery_status"] not in ("confirmed", "in_transit", "delayed", "delivered"):
            continue
        if upd["date_kind"] and upd["date_kind"] != "delivery":
            continue
        quote = upd["delivery_quote"]
        if quote and quote not in body:
            continue
        evidence = quote or next((s for s in re.split(r"[;\n]", body)
                                  if day in s and (upd["po_number"] in s or (upd["material_id"] and upd["material_id"] in s))), "")
        if re.search(r"customs|port arrival|arrival (?:in|at)|carrier contact|reconcil|review|proposal|report|clearance|release status|meeting|response|reply|update by|cannot confirm|not confirmed", evidence, re.I):
            continue
        if not re.search(r"deliver|confirm|ETA|납기|交货|交付|Dostaw|Liefer", evidence, re.I):
            continue
        if upd["po_number"] not in evidence and not (
            upd["po_number"] == case.get("po_number") and upd["material_id"] and upd["material_id"] in evidence
        ):
            continue
        d = date.fromisoformat(day)
        if day not in evidence and not (quote and re.search(
            rf"\b(?:0?{d.day}\s+{d:%b}(?:[a-z]+)?|{d:%b}(?:[a-z]+)?\s+0?{d.day}),?\s+{d.year}\b", quote, re.I
        )):
            continue
        matches = db.conn.execute(
            """SELECT * FROM purchase_orders WHERE supplier_id=? AND po_number=?
               AND (? IS NULL OR material_id=?) AND (? IS NULL OR po_line=?)""",
            (case["supplier_id"], upd["po_number"], upd["material_id"], upd["material_id"],
             upd["po_line"], upd["po_line"]),
        ).fetchall()
        if len(matches) != 1 or matches[0]["status"] != "open":
            continue
        line = matches[0]
        if upd["qty"] is not None and upd["qty"] != line["quantity"]:
            continue
        if upd["po_line"] and not re.search(rf"(?:line|item|L)\s*#?0*{line['po_line']}\b", evidence, re.I):
            continue
        if not upd["po_line"] and upd["material_id"] and upd["material_id"] not in evidence:
            if db.conn.execute("SELECT COUNT(*) FROM purchase_orders WHERE po_number=?", (upd["po_number"],)).fetchone()[0] > 1:
                continue
        verified.append({**upd, "po_line": line["po_line"], "prior_date": line["promised_date"]})
    return verified


def _project_po_updates(
    db: TaktDB,
    case: sqlite3.Row | dict[str, Any],
    parsed: dict[str, Any],
) -> None:
    """Apply only exact supplier, PO, line and date matches, including on replay."""
    summary_snip = str(parsed.get("summary_en") or "")[:140]
    for upd in _verified_updates(db, dict(case), parsed):
        delivered = upd["delivery_status"] == "delivered"
        new_date = upd["prior_date"] if delivered else upd["confirmed_date"]
        if not delivered and new_date == upd["prior_date"]:
            continue
        label = "Supplier reported delivered" if delivered else "Reply confirmed"
        note_suffix = f" | {label}: {summary_snip}"
        db.conn.execute(
            """
            UPDATE purchase_orders
            SET promised_date = ?,
                note = CASE
                    WHEN INSTR(COALESCE(note, ''), ?) > 0 THEN COALESCE(note, '')
                    ELSE TRIM(COALESCE(note, '') || ?)
                END
            WHERE po_number = ? AND po_line = ? AND supplier_id = ? AND status = 'open'
            """,
            (new_date, note_suffix, note_suffix, upd["po_number"], upd["po_line"], case["supplier_id"]),
        )


def replay_po_updates_from_threads(db: TaktDB) -> int:
    """Re-apply confirmed PO updates from persisted inbound email_threads after ERP table reloads."""
    rows = db.conn.execute(
        """
        SELECT t.case_id, t.parsed_update_json, t.body, t.from_email, c.supplier_id, c.po_number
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
            if not parsed.get("po_updates"):
                continue
            _project_po_updates(db, r, {**parsed, "body": r["body"], "from_email": r["from_email"]})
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
    messages: list[dict[str, Any]],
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
        if is_internal_sender and internal_meta:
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
  "firm_commitment": true only for a definite written undertaking by this sender, not an estimate or an offer to investigate,
  "commitment_quote": "exact verbatim sentence containing the promised deliverable and deadline from this reply, not quoted history" or null,
  "formal_shutdown_notice": true only if this is the requested final, authorized shutdown notice for the relevant plant and period, not a promise to send it,
  "formal_shutdown_quote": "verbatim notice including the shutdown and restart dates" or null,
  "shutdown_start": "YYYY-MM-DD" or null,
  "restart_date": "YYYY-MM-DD" or null,
   "response_due_date": "YYYY-MM-DD only for this sender's promised reply/update, or their return from absence. Never use a desired signature, renewal, pricing expiry, delivery date or a deadline requested of someone else. Resolve relative dates using the email date" or null,
   "response_due_quote": "exact verbatim clause from this new reply identifying what this sender promises to communicate and when, or their dated return from absence" or null,
  "do_not_follow_up": true if asked not to chase or contact again, otherwise false,
  "do_not_resend": true if asked not to repeat a schedule or documents, otherwise false,
  "new_promised_date": "YYYY-MM-DD for confirmed delivery to the receiving plant only" or null,
  "confirmed_qty": number or null,
  "po_updates": [
    {{"po_number": "string", "po_line": "explicit line number" or null, "material_id": "string" or null, "confirmed_date": "YYYY-MM-DD" or null, "qty": number or null, "delivery_status": "confirmed|in_transit|delivered|delayed", "date_kind": "delivery", "delivery_quote": "verbatim clause identifying this PO or material and delivery date"}}
  ],
  "shutdown_dates": "string describing shutdown/holiday dates" or null,
  "dispute_response": "string summarizing response to commercial/quality/internal escalation" or null,
  "sender_out_of_office": true or false,
  "redirect_to_role_or_person": "name or role of colleague/department sender directs us to contact" or null,
  "next_recommended_action": "concrete next step for buyer/system",
  "resolves_case": true or false
}}
Only include explicit PO delivery confirmations in po_updates. Exclude port ETAs, customs releases, dispatch dates, reviews, meeting dates, finance and response deadlines. Do not infer lines or materials.
Do NOT include annual/half-year LTA capacity caps or framework volume reservations in po_updates.
Set "resolves_case": true only for concrete operational evidence closing the entire case; never for a promise to investigate, a partial schedule, negotiation or draft.
"""
        parsed_raw, _ = await gemini.generate_json(prompt, reasoning=False, temperature=0.0)
        po_updates = _normalize_po_updates(parsed_raw.get("po_updates"))
        is_ooo = _is_ooo_reply(msg.get("subject", ""), msg.get("body", ""), parsed_raw)
        redirect_hint = str(parsed_raw.get("redirect_to_role_or_person") or "").strip() or None
        parsed: dict[str, Any] = {
            "summary_en": str(parsed_raw.get("summary_en") or msg.get("subject") or "Reply received").strip(),
            "sentiment": str(parsed_raw.get("sentiment") or "cooperative").strip(),
            "commitment_made": parsed_raw.get("commitment_made") is True,
            "response_due_date": response_date(parsed_raw.get("response_due_date"), parsed_raw.get("response_due_quote"),
                                               msg.get("body") or "", absent=is_ooo, sent_at=msg.get("date")),
            "do_not_follow_up": parsed_raw.get("do_not_follow_up") is True or bool(NO_CONTACT.search(msg.get("body") or "")),
            "do_not_resend": parsed_raw.get("do_not_resend") is True or bool(NO_RESEND.search(msg.get("body") or "")),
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
            "resolves_case": (parsed_raw.get("resolves_case") is True and not is_ooo
                              and not case_id.startswith(REVIEW_REQUIRED)
                              and parsed_raw.get("sentiment") != "pushback"),
        }

        is_protected_commercial = case_id.startswith(_PROTECTED_COMMERCIAL_PREFIXES)
        can_auto_resolve = is_internal_sender or not is_protected_commercial
        if parsed["resolves_case"] and not can_auto_resolve:
            parsed["resolves_case"] = False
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

            projection = {**parsed, "body": msg.get("body"), "from_email": from_addr}
            source = db.conn.execute(
                "SELECT 1 FROM suppliers WHERE supplier_id=? AND lower(contact_email)=?",
                (active_case["supplier_id"], from_addr),
            ).fetchone()
            if source and not is_ooo:
                parsed["commitment_quote"] = verified_commitment(parsed_raw, msg.get("body") or "")
            if parsed["resolves_case"]:
                if case_id.startswith("overdue_notice:"):
                    parsed["resolves_case"] = bool(source and confirmed_shutdown(parsed_raw, msg.get("body") or ""))
                    if parsed["resolves_case"]:
                        parsed["formal_shutdown_quote"] = parsed_raw["formal_shutdown_quote"]
                elif case_id.startswith("missing_oa:"):
                    expected = {r[0] for r in db.conn.execute(
                        "SELECT po_line FROM purchase_orders WHERE po_number=? AND supplier_id=? AND status='open'",
                        (active_case["po_number"], active_case["supplier_id"]),
                    )}
                    confirmed = {u["po_line"] for u in _verified_updates(db, active_case, projection)
                                 if u["po_number"] == active_case["po_number"] and u["delivery_status"] != "delayed"}
                    parsed["resolves_case"] = bool(expected and expected <= confirmed)
                else:
                    # Only a matching internal receipt can clear a stale tracker by email.
                    # Other operational decisions require buyer evidence or an ERP update.
                    original = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message)",
                                        msg.get("body") or "", maxsplit=1)[0]
                    parsed["resolves_case"] = bool(
                        case_id.startswith("tracker_stale:") and internal_meta
                        and re.search(r"logistics|receiving|plant manager|inventory", internal_meta["role"] or "", re.I)
                        and db.conn.execute(
                            """SELECT 1 FROM email_threads WHERE direction='outbound' AND case_id=?
                               AND lower(to_email)=? AND message_id<>'' AND message_id=?""",
                            (case_id, from_addr, msg.get("in_reply_to")),
                        ).fetchone()
                        and re.search(r"\b(received in full|received.*complete|delivered in full)\b", original, re.I)
                        and not re.search(r"\b(not|never|partial|unconfirmed|expected|if|pending|will)\b|\?", original, re.I)
                    )

            received, reports = incoming_files(db, active_case, msg)
            if reports:
                parsed["documents"] = reports
                parsed["resolves_case"] = False
                # Return forms are review evidence, not schedule changes (including on replay).
                parsed["po_updates"] = []
                projection["po_updates"] = []
                parsed["next_recommended_action"] = " ".join(f"{r['note']}" for r in reports)
            new_status = "resolved" if parsed["resolves_case"] else "reply_received"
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
                inserted = db.conn.execute(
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
                if inserted.lastrowid:
                    for file in received:
                        save_document(db, case_id, inserted.lastrowid, "received", file)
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
                if not reports:
                    _project_po_updates(db, active_case, projection)
                refresh_tasks(db, active_case)

            requested_brief = re.search(r"\b(?:one|1)[ -]page\b", msg.get("body") or "", re.I)
            if is_internal_sender and not requested_brief and (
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
            prepare_finance_documents(db)

    return {
        "fetched": len(messages),
        "processed": len(processed_list),
        "skipped": skipped,
        "items": processed_list,
    }
