"""Evidence requests in existing supplier threads. These are not claim notices."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from datetime import date, datetime, timedelta, timezone

from backend.app.detect.confirmations import verified_text
from backend.app.store.db import TaktDB


NO_CONTACT = re.compile(
    r"\b(?:do not|don't|please stop|stop|no more|no further|please refrain from) "
    r"(?:contact|email|chase|chas|follow[ -]?up|following up|send|remind|message|correspondence)"
    r"|\b(?:unsubscribe|leave us alone)\b", re.I,
)
NO_RESEND = re.compile(r"\b(?:no need to resend|do not resend|don't resend|please avoid resending)\b", re.I)


def verified_commitment(raw: dict, body: str) -> str | None:
    """Only display a formal commitment when its supporting words are in this reply."""
    quote = str(raw.get("commitment_quote") or "").strip()
    original = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message)", body, maxsplit=1)[0]
    if (raw.get("commitment_made") is True and raw.get("firm_commitment") is True
            and 15 <= len(quote) <= 600 and quote in original):
        return quote
    return None


def confirmed_shutdown(raw: dict, body: str) -> bool:
    """The missing notice itself can be delivered by email, unlike a stock posting."""
    quote = str(raw.get("formal_shutdown_quote") or "").strip()
    original = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message)", body, maxsplit=1)[0]
    if not quote or quote not in original or raw.get("formal_shutdown_notice") is not True:
        return False
    if re.search(r"\b(?:tentative|provisional|pending|not confirmed|subject to|proposed|estimate[ds]?)\b", original, re.I):
        return False
    try:
        start = date.fromisoformat(str(raw.get("shutdown_start")))
        restart = date.fromisoformat(str(raw.get("restart_date")))
    except ValueError:
        return False
    return start < restart and start.isoformat() in quote and restart.isoformat() in quote


def formalization_question(db: TaktDB, case: sqlite3.Row) -> tuple[str, str] | None:
    """Ask for the missing deliverable once, without moving the agreed deadline."""
    cid = case["case_id"]
    if case["status"] != "reply_received" or not cid.startswith(("line_stop:", "delivery_slip:", "overdue_notice:")):
        return None
    row = db.conn.execute(
        """SELECT e.*,s.contact_name FROM email_threads e JOIN suppliers s
           ON s.supplier_id=? AND lower(e.from_email)=lower(s.contact_email)
           WHERE e.case_id=? AND e.direction='inbound' AND lower(e.from_email)=lower(?)
           ORDER BY e.id DESC LIMIT 1""", (case["supplier_id"], cid, case["draft_to"]),
    ).fetchone()
    if not row or not row["contact_name"]:
        return None
    try:
        data = json.loads(row["parsed_update_json"] or "{}")
    except ValueError:
        return None
    if (not isinstance(data, dict) or not data.get("commitment_made") or data.get("commitment_quote")
            or data.get("sender_out_of_office") or data.get("sentiment") in ("resolved", "pushback")):
        return None
    subject = "Re: Written confirmation of the agreed action"
    if db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND lower(to_email)=lower(?)
           AND (subject=? OR id>?)""", (cid, case["draft_to"], subject, row["id"]),
    ).fetchone():
        return None
    if db.conn.execute(
        """SELECT 1 FROM audit_log WHERE case_id=? AND action='confirmation_requested'
           AND lower(json_extract(details_json,'$.to'))=lower(?)""", (cid, case["draft_to"]),
    ).fetchone():
        return None
    if cid.startswith("overdue_notice:"):
        ask = "the final plant shutdown and restart dates (YYYY-MM-DD), dispatch cutoff and affected orders"
    elif re.search(r"\b(?:carrier|customs|container|pickup)\b", data.get("summary_en") or "", re.I):
        ask = "the carrier's written release status, remaining handover steps, contact and earliest pickup slot"
    else:
        ask = "the approved recovery plan, including the affected order lines, firm quantities and plant delivery dates"
    return subject, (
        f"Dear {row['contact_name']},\n\nThank you for the update. Could you provide {ask} "
        "in an authorized written reply now? If approval is pending, please name the decision owner "
        "and confirm when you will issue the final document. The existing deadline stands.\n\n"
        f"Best regards,\nProcurement Operations\n\n[Ref: {cid}]"
    )


def _order_context(db: TaktDB, sid: str, text: str) -> str:
    """Cite only supplier-scoped order records and catalogued acknowledgment references."""
    refs = []
    for po in dict.fromkeys(re.findall(r"\b\d{8,12}\b", text)):
        rows = db.conn.execute(
            "SELECT * FROM purchase_orders WHERE supplier_id=? AND po_number=? ORDER BY po_line",
            (sid, po),
        ).fetchall()
        if not rows:
            continue
        docs = db.conn.execute(
            """SELECT path FROM synced_files WHERE supplier_id=? AND file_role='order_confirmation'
               AND path GLOB ?""", (sid, f"*/order_confirmations/*_{po}.pdf"),
        ).fetchall()
        ref = Path(docs[0]["path"]).stem.split("_")[0] if len(docs) == 1 else ""
        text_pdf = verified_text(db, sid, docs[0]["path"], "order_confirmation") if ref else ""
        citation = f" (confirmation {ref})" if re.fullmatch(r"OA\d+", ref) and ref in text_pdf and po in text_pdf else ""
        refs.append(f"PO {po}{citation}")
    return ", ".join(refs)


def _reference_correction(db: TaktDB, case: sqlite3.Row, text: str) -> str | None:
    """Resolve a specific conflicting pair from our own email against receipt and PO evidence."""
    numbers = set(re.findall(r"\b\d{8,12}\b", text))
    if len(numbers) != 2 or not re.search(r"\b(?:clarif\w*|discrepancy|mismatch)\b", text, re.I):
        return None
    prior = db.conn.execute(
        """SELECT body FROM email_threads WHERE case_id=? AND direction='outbound'
           AND lower(to_email)=lower(?) ORDER BY id DESC""", (case["case_id"], case["draft_to"]),
    )
    for message in prior:
        for line in (message["body"] or "").splitlines():
            match = re.search(
                r"PO (\d+),? Line (\d+).*?PO (\d+),? Line (\d+).*?Promised (\d{4}-\d\d-\d\d).*?"
                r"Delivered (\d{4}-\d\d-\d\d)", line, re.I,
            )
            if not match or {match[1], match[3]} != numbers:
                continue
            rows = db.conn.execute(
                """SELECT p.po_number,p.po_line,g.gr_number FROM purchase_orders p
                   JOIN goods_receipts g ON g.supplier_id=p.supplier_id AND g.po_number=p.po_number
                    AND g.po_line=p.po_line AND g.material_id=p.material_id AND g.gr_date=p.actual_delivery_date
                    AND g.qty_received=p.quantity
                   WHERE p.supplier_id=? AND ((p.po_number=? AND p.po_line=?) OR (p.po_number=? AND p.po_line=?))
                   AND p.promised_date=? AND p.actual_delivery_date=? AND lower(p.status)='delivered'""",
                (case["supplier_id"], *match.groups()),
            ).fetchall()
            if len(rows) == 1:
                right = rows[0]["po_number"]
                wrong = next(n for n in numbers if n != right)
                ref = _order_context(db, case["supplier_id"], right)
                return (
                    f"Correction to the single reference you flagged: please use {ref}, "
                    f"line {rows[0]['po_line']}, not {wrong}. Our order and receipt {rows[0]['gr_number']} match the "
                    f"promised date {match[5]} and actual delivery {match[6]}. "
                    "Please use that reference in your review. No other lines are repeated or amended, "
                    "and your agreed review date stands."
                )
    return None


def _commercial_exception(db: TaktDB, case: sqlite3.Row, reply: sqlite3.Row) -> tuple[str, str] | None:
    """A specific new proposal after an undated review, not another status request."""
    cid, sid = case["case_id"], case["supplier_id"]
    if case["status"] != "reply_received" or not db.autopilot_settings()[1]:
        return None
    try:
        received = datetime.fromisoformat(reply["timestamp"]).astimezone()
    except (ValueError, TypeError):
        return None
    if datetime.now(timezone.utc) < received + timedelta(minutes=10) or db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound'
           AND lower(from_email)=lower(?) AND json_extract(parsed_update_json,'$.response_due_date')>=?
           AND coalesce(json_extract(parsed_update_json,'$.sender_out_of_office'),0)=0""",
        (cid, reply["from_email"], date.today().isoformat()),
    ).fetchone():
        return None
    if cid.startswith("ld_claim:"):
        # Require a real receipt and a fully matching opposite line specifically
        # raised by this supplier. Never infer that the reversal actually posted.
        pairs = db.conn.execute(
            """SELECT p.po_number,p.po_line,r.po_line AS reversal,g.gr_number,g.gr_date
               FROM purchase_orders p JOIN purchase_orders r USING(supplier_id,po_number,material_id,unit_price,currency)
               JOIN goods_receipts g ON g.supplier_id=p.supplier_id AND g.po_number=p.po_number
                 AND g.po_line=p.po_line AND g.material_id=p.material_id AND g.qty_received=p.quantity
                 AND g.gr_date=p.actual_delivery_date
               WHERE p.supplier_id=? AND p.status='delivered' AND r.status='cancelled'
                 AND p.quantity>0 AND r.quantity=-p.quantity AND cast(r.po_line AS INTEGER)=cast(p.po_line AS INTEGER)+50
                 AND p.actual_delivery_date>p.promised_date ORDER BY p.po_number""", (sid,),
        ).fetchall()
        matches = [r for r in pairs if re.search(
            rf"\b{re.escape(r['po_number'])}\b[^.\n]{{0,150}}\b{re.escape(str(r['reversal']))}\b",
            reply["body"] or "",
        )]
        if len(matches) != 1:
            return None
        pair = matches[0]
        return "Posting evidence for the disputed reversal", (
            f"For PO {pair['po_number']} line {pair['po_line']}, our receipt {pair['gr_number']} dated "
            f"{pair['gr_date']} matches the delivery. We also see an equal opposite entry on line {pair['reversal']}. "
            "Can you identify the credit or cancellation document applied against that delivery, or confirm "
            "that the entry did not reverse the invoice? We propose keeping this line separate so the other "
            "agreed lines can proceed to formal review. No settlement or offset is authorized."
        )
    if cid.startswith("price_drift:"):
        order = db.conn.execute(
            """SELECT DISTINCT po_number FROM purchase_orders WHERE supplier_id=? AND po_number=?
               AND material_id=? AND status='open' AND quantity>0""", (sid, case["po_number"], case["material_id"]),
        ).fetchone()
        if order:
            return "Interim protection for open orders", (
                f"While the historical invoice review continues, can you propose a written price hold "
                f"for the unbilled balance of PO {order['po_number']} ({case['material_id']}) at the last "
                "mutually approved rate, with no change to delivery dates? If that is not available, "
                "please propose a capped alternative for buyer review. This is not acceptance of a price "
                "increase or a waiver of any historic claim."
            )
    return None


def commercial_question(db: TaktDB, case: sqlite3.Row) -> tuple[str, str] | None:
    """Build a narrow question, never free-form approval, settlement or a re-sent table."""
    cid = case["case_id"]
    if not cid.startswith(("ld_claim:", "price_drift:")):
        return None
    supplier = db.conn.execute(
        """SELECT * FROM suppliers WHERE supplier_id=? AND lower(contact_email)=lower(?)
           AND lower(coalesce(status,'active')) NOT IN ('blocked','inactive','suspended')""",
        (case["supplier_id"], case["draft_to"]),
    ).fetchone()
    if not supplier:
        return None
    replies = db.conn.execute(
        """SELECT * FROM email_threads WHERE case_id=? AND direction='inbound'
           AND lower(from_email)=lower(?) ORDER BY id DESC""", (cid, case["draft_to"]),
    ).fetchall()
    if not replies:
        return None
    no_resend = False
    for reply in replies:
        text = reply["body"] or ""
        try:
            parsed = json.loads(reply["parsed_update_json"] or "{}")
        except ValueError:
            return None
        if not isinstance(parsed, dict) or NO_CONTACT.search(text):
            return None
        limited = bool(NO_RESEND.search(text) or parsed.get("do_not_resend"))
        # Older parsers used one flag for both requests. Only a literal no-resend
        # can disambiguate it; an explicit contact restriction always wins.
        if parsed.get("do_not_follow_up") and ("do_not_resend" in parsed or not limited):
            return None
        no_resend |= limited
    latest = replies[0]
    data = json.loads(latest["parsed_update_json"] or "{}")
    if data.get("sender_out_of_office"):
        return None
    # One substantive answer per inbound turn, even if new drafting context changes.
    if db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND id>?
           AND lower(to_email)=lower(?)""",
        (cid, latest["id"], case["draft_to"]),
    ).fetchone():
        return None
    text = latest["body"] or ""
    correction = _reference_correction(db, case, text)
    settlement = db.conn.execute(
        "SELECT 1 FROM case_documents WHERE thread_id=? AND kind='settlement'", (latest["id"],)
    ).fetchone()
    orders = _order_context(db, case["supplier_id"], text)
    context = f"References for your review: {orders}.\n\n" if orders else ""
    proposal = (_commercial_exception(db, case, latest)
                if not no_resend and data.get("commitment_made") and not data.get("response_due_date")
                and not data.get("resolves_case") and data.get("sentiment") != "resolved" else None)
    if correction:
        subject = "Correction to the disputed order reference only"
        question = correction
    elif settlement and not no_resend:
        subject = "Settlement routing and finance reference"
        question = (
            "Thank you for reconciling the delivery calculation. Our settlement statement is prepared "
            "for finance review. Please confirm the authorized accounts receivable mailbox and the "
            "reference your team requires on the document. We will verify routing before release. "
            "We have not applied an offset or treated this as payment approval."
        )
    elif proposal:
        subject, question = proposal
    elif data.get("resolves_case") or data.get("sentiment") == "resolved":
        return None
    elif no_resend:
        subject = "Written position requested — no documents repeated"
        question = (
            "We have noted your request and will not resend the schedule. Your agreed review date stands. "
            "Please give us a written interim position now: is any part accepted, disputed, or still pending? "
            "If pending, please identify the decision owner and what is needed for approval. "
            "If your review is complete, please provide your authorized decision and settlement reference."
        )
    elif re.search(r"\b(?:under review|currently reviewing|asked billing|checking with|"
                   r"asked (?:our |the )?.{0,45}team.{0,12}(?:check|review)|will (?:ask|respond|reply)|"
                   r"approval is pending|will need to review)\b", text, re.I):
        return None
    elif cid.startswith("ld_claim:") and re.search(r"\b(?:renewal|amendment|waiver)\b", text, re.I):
        subject = "Separate review of historic claims and renewal"
        question = (
            "We appreciate the review. Please provide the authorized management and finance contact "
            "and proposed written settlement process for the historic delivery issue. Can you issue "
            "renewal wording that preserves existing pricing and capacity without releasing accrued "
            "rights while that review proceeds? Please identify the points still requiring approval. "
            "This request does not accept an amendment, waive any claim or authorize an offset."
        )
    elif cid.startswith("ld_claim:") and data.get("sentiment") == "pushback":
        subject = "Reconciliation of disputed delivery lines"
        reversals = [
            f"{r['po_number']} line {int(r['po_line']) - 50}"
            for r in db.conn.execute(
                """SELECT po_number,po_line FROM purchase_orders
                   WHERE supplier_id=? AND lower(status)='cancelled' AND quantity<0
                   AND cast(po_line AS INTEGER)>50 ORDER BY po_number,po_line""",
                (case["supplier_id"],),
            ) if str(r["po_line"]).isdigit()
        ]
        if reversals:
            context += (
                "Our ERP shows cancellation entries corresponding to " + ", ".join(reversals)
                + ". Please confirm how these are reflected in your statement.\n\n"
            )
        question = context + (
            "Please set aside our earlier total while we reconcile the exceptions. "
            "We will check cancellations and use the supplier-confirmed delivery dates for comparison. "
            "Please return your approved statement showing the included order lines, dates, calculation "
            "and any exclusions, with the settlement reference if approved. If approval is still pending, "
            "which lines are undisputed and who can authorize settlement? This is not an offset notice."
        )
    elif cid.startswith("price_drift:") and re.search(r"\binvoic(?:e|es|ing)\b", text, re.I) and orders:
        subject = "Billing evidence and notice dates requested"
        question = context + (
            "You are right that an order price alone is not evidence of an invoiced overcharge. "
            "Please set aside our earlier blanket demand. We do not have the invoice reference. "
            "Could Billing locate the invoice using the order and acknowledgment above and confirm "
            "the invoice number, billed unit price, and any replacement acknowledgment? "
            "Please also provide the dated transmission records for the price revisions so we can "
            "distinguish written notice from the effective dates and close unsupported differences."
        )
    elif cid.startswith("price_drift:") and data.get("sentiment") == "pushback":
        subject = "Pricing review — written basis and undisputed items"
        question = context + (
            "We understand approval is pending. Rather than repeat our credit request, please identify "
            "the signed amendment or other written authority for the price above the contract baseline, "
            "including the effective date. If none is available, can you confirm the undisputed price "
            "for new orders and send the approved reconciliation or the decision owner and next step? "
            "Please distinguish invoiced differences from open orders."
        )
    elif cid.startswith("price_drift:") and (data.get("commitment_made") or orders):
        subject = "Finance reconciliation — written confirmation"
        question = context + (
            "We understand Finance is checking the reconciliation. Please provide the authorized written "
            "result if available, separating open order prices from invoiced amounts. Which items are "
            "agreed, which still need written approval, and what credit reference applies to any approved "
            "adjustment? If the review is pending, please confirm the owner and issue date in writing. "
            "The existing review deadline stands."
        )
    else:
        return None
    subject = "Re: " + subject
    if db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound'
           AND lower(to_email)=lower(?) AND subject=?""",
        (cid, case["draft_to"], subject),
    ).fetchone():
        return None
    name = supplier["contact_name"]
    greeting = f"Dear {name}," if name else "Hello,"
    return subject, f"{greeting}\n\n{question}\n\nBest regards,\nProcurement Operations\n\n[Ref: {cid}]"
