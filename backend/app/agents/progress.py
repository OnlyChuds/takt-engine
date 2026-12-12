"""Project the next missing evidence from the thread without editing historical mail."""

from __future__ import annotations

import json
import sqlite3

from backend.app.store.db import TaktDB


def closure_record(db: TaktDB, cid: str) -> str | None:
    row = db.conn.execute(
        """SELECT action,details_json FROM audit_log WHERE case_id=? AND action IN
           ('case_status_changed','resolved_by_erp_sync','erp_disposition_verified','reply_ingested',
            'reopened_for_review') ORDER BY id DESC LIMIT 1""", (cid,),
    ).fetchone()
    if not row:
        return None
    data = json.loads(row["details_json"] or "{}")
    if row["action"] == "case_status_changed" and data.get("new_status") == "resolved":
        return str(data.get("note") or "").strip() or None
    if row["action"] in ("resolved_by_erp_sync", "erp_disposition_verified"):
        return data.get("reason") or None
    if row["action"] == "reply_ingested" and data.get("resolves_case") is True:
        return data.get("summary_en") or None
    return None


def next_action(db: TaktDB, case: sqlite3.Row | dict) -> str | None:
    cid = case["case_id"]
    if case["status"] in ("resolved", "dismissed"):
        return None
    latest = db.conn.execute(
        """SELECT t.id,t.direction,t.subject,t.parsed_update_json,coalesce(c.name,s.contact_name) AS recipient
           FROM email_threads t LEFT JOIN contacts c ON lower(c.email)=lower(t.to_email)
           LEFT JOIN suppliers s ON lower(s.contact_email)=lower(t.to_email)
           WHERE t.case_id=? ORDER BY t.id DESC LIMIT 1""", (cid,),
    ).fetchone()
    if not latest:
        return None
    subject = latest["subject"] or ""
    sent = latest["direction"] == "outbound"
    recipient = latest["recipient"] or "the recipient"
    if cid.startswith("ld_claim:") and db.conn.execute(
        "SELECT 1 FROM case_documents WHERE case_id=? AND kind='settlement'", (cid,),
    ).fetchone():
        return ("Finance review only. Verify the authorized buyer, receivables mailbox and accounting reference. "
                "Require both approvals before release; record a credit or payment before counting recovery.")
    if cid.startswith("scan_mismatch:") and db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound'
           AND (lower(body) LIKE '%receiving owns%' OR lower(body) LIKE '%plant needs to investigate%')""", (cid,),
    ).fetchone():
        return ("Receiving and plant inventory must reconcile the signed count with the goods receipt. "
                "Verify the approved movement reference before treating stock as corrected.")
    if not sent:
        return None
    ref = f"#{latest['id']}"
    if subject.startswith("Alternate capacity check |"):
        return f"Await {recipient}’s alternate capacity, earliest arrival and cost ({ref}). Compare against supplier recovery before switching."
    if subject.startswith("Planning input needed |"):
        return f"Await {recipient}’s planning route ({ref}). Reconcile demand and open orders before proposing incremental quantities or FOB dates."
    if subject.startswith("Internal evidence review |"):
        return (f"Escalated to {recipient} ({ref}). Verify the requested internal record and reconcile "
                "it with the original outstanding request before closure.")
    if subject.startswith("Contingency review |"):
        return f"Await {recipient}’s fallback quantities, usable date and decision owner ({ref}). Track the supplier review separately."
    if subject.startswith("Delegation needed |"):
        return f"Await the delegated buyer from {recipient} ({ref}). Obtain purchase history, written quality disposition and joint release approval."
    if cid.startswith("incoterm_clash:"):
        return (f"Order terms review {ref}: verify the buyer’s line checks, the controlled master-data change record "
                "and Finance’s invoice reconciliation. Order value is not freight loss.")
    if cid.startswith("aql_stock:"):
        return (f"Verify segregation, isolated quantity and stock posting with {recipient} ({ref}). "
                "Keep the lot excluded until Quality documents testing and signs the disposition.")
    if cid.startswith("unordered_gr:"):
        return (f"Order details requested from {recipient} ({ref}). Obtain the Finance posting decision and "
                "verify the material classification and movement record before closure.")
    if cid.startswith("amendment_trap:") and subject.startswith("Decision brief |"):
        return (f"Brief sent to {recipient} ({ref}). Obtain Legal and procurement leadership review, "
                "then verify signed terms on capacity, prior claims and delay remedies.")
    if cid.startswith(("ld_claim:", "price_drift:")):
        if db.conn.execute(
            """SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound'
               AND (json_extract(parsed_update_json,'$.do_not_resend')=1 OR lower(body) LIKE '%do not resend%'
                    OR lower(body) LIKE '%no need to resend%')""", (cid,),
        ).fetchone():
            return f"Do not resend the schedule. Await the agreed written position following {ref}."
        need = ("a written line-by-line position and authorized settlement reference"
                if cid.startswith("ld_claim:") else "invoices, dated price authority and an approved reconciliation")
        return f"Await {need} from {recipient} ({ref}). Verify the credit or payment separately."
    return None


def refresh_next_actions(db: TaktDB) -> int:
    """Refresh existing sent cases on deployment and after detector recalculation."""
    changes = []
    for row in db.conn.execute("SELECT * FROM cases WHERE status IN ('agent_sent','reply_received')"):
        action = next_action(db, row)
        if action and action != row["recommended_action"]:
            changes.append((action, row["case_id"]))
    if changes:
        with db.conn:
            db.conn.executemany("UPDATE cases SET recommended_action=? WHERE case_id=?", changes)
    return len(changes)
