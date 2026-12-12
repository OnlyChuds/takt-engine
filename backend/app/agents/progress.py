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
        flagged = db.conn.execute(
            """SELECT state,note FROM case_tasks WHERE case_id=? AND state IN ('manual_match','exception')
               ORDER BY request_id DESC LIMIT 1""", (cid,),
        ).fetchone()
        if flagged:
            return f"Reply #{latest['id']} requires review ({flagged['state']}): {flagged['note']}"
        if not (case["recommended_action"] or "").strip():
            try:
                pu = json.loads(latest["parsed_update_json"] or "{}")
            except (TypeError, ValueError):
                pu = {}
            summary = pu.get("summary_en") if isinstance(pu, dict) else ""
            if summary:
                return f"Review reply #{latest['id']}: {str(summary).strip()[:160]}"
            return f"Review reply #{latest['id']} from {recipient} and confirm the next required action."
        return None
    ref = f"#{latest['id']}"
    if subject.startswith("Directed follow-up |"):
        return f"Followed up directly with {recipient} ({ref}) per leadership instruction."
    if subject.startswith("Port release urgency |"):
        return f"Sent container discharge, free-day and stock burn urgency brief to {recipient} ({ref})."
    if subject.startswith("ERP net position |"):
        return f"Delivered deterministic ERP stock, demand and open-PO net position brief to {recipient} ({ref})."
    if subject.startswith("Tooling commercial brief |"):
        return f"Sent one-page tooling give/get and 2027 volume brief to {recipient} ({ref})."
    if subject.startswith("Claim evidence & strategy |"):
        return f"Sent verified LD delivery schedule, waiver status and renewal-safe strategy brief to {recipient} ({ref})."
    if subject.startswith("Decision ask |"):
        return f"Sent plain-text decision and recommendation to {recipient} ({ref}) for mobile sign-off."
    if subject.startswith("Carrier booking details |"):
        return f"Provided carrier mode and booking reference to {recipient} ({ref}) to prepare the dock slot."
    if subject.startswith("Annex A status follow-up |"):
        return f"Following up cleanly on open-PO Annex A verification with {recipient} ({ref}) without repeating schedules."
    if subject.startswith(("Escalation: action needed |", "Escalation: owner alignment |")):
        return f"Escalated to {recipient} ({ref}) to assign an active owner or unblock the stalled verification."
    if subject.startswith("Internal escalation |"):
        return f"Internal escalation sent to {recipient} ({ref}) to prepare mitigation or commercial direction."
    if subject.startswith("Plant count coordination |"):
        return f"Coordinating plant count and stock movement verification with {recipient} ({ref})."
    if subject.startswith("RFQ follow-up |"):
        return f"Followed up with {recipient} ({ref}) for completed RFQ pricing tiers and firm monthly capacity."
    if subject.startswith("Qualification status check |"):
        return f"Requested current PPAP and conditional-release prerequisites from Quality ({recipient}, {ref})."
    if subject.startswith("Engineering escalation via Quality |"):
        return f"Asked Quality ({recipient}, {ref}) to escalate internally to Engineering for the controlled transfer route."
    if subject.startswith("Annex A confirmation required |"):
        return f"Await written confirmation against the Annex A baseline or signed amendment from {recipient} ({ref})."
    if subject.startswith("Net position and plant impact |"):
        return f"Await {recipient}’s unified date-by-date net position and uncovered shift count ({ref})."
    if subject.startswith("RFQ comparison |"):
        return f"Review the RFQ comparison and feasibility exceptions with {recipient} ({ref}) before choosing any split."
    if subject.startswith("Shipment reference |"):
        return f"Await {recipient}’s dock-slot and shift-coverage confirmation against the booked shipment ({ref})."
    if subject.startswith("Engineering custodian needed |"):
        return f"Await the named Engineering custodian and transfer route from {recipient} ({ref}); do not re-ask Quality."
    if subject.startswith("Tooling review |"):
        return f"Verify recurring price, capacity ceiling, tooling ownership and cost cap with {recipient} ({ref}) before accepting share terms."
    if subject.startswith("Alternate stock decision |"):
        return f"Decide alternate stock quantities, freight approval and arrival window with {recipient} ({ref})."
    if subject.startswith("Commercial counteroffer |"):
        return f"Review supplier price counteroffer with {recipient} ({ref}); keep separate from tooling and prior invoices."
    if subject.startswith("Volume RFQ |"):
        return ("Reconcile each returned quotation with its own volume tiers. Compare freight, duty, capacity "
                "and approval conditions before making any allocation proposal.")
    if subject.startswith("Tooling alternatives |"):
        return ("Verify tooling cost, ownership and lead time separately from the unit price. Track the "
                "revision workbook and Engineering release independently. No production change authorized.")
    if subject.startswith(("Revision pricing gate |", "Engineering owner needed |")):
        return f"Obtain the controlled release owner and transfer reference from {recipient} ({ref}). Do not use an old-revision quote."
    if subject.startswith(("Consumption check |", "Order coverage check |")):
        return "Combine the buyer's open balances with Logistics' dated demand and stock. Prepare a one-page procurement recommendation."
    if subject.startswith("Planning recommendation |"):
        return f"Review the planning recommendation with {recipient} ({ref}); request only a verified incremental shortfall."
    if subject.startswith("Buyer waiver check |"):
        return f"Await the dated buyer exception record from {recipient} ({ref}). Preserve the supplier's review deadline."
    if subject.startswith("Counterproposal |"):
        return f"Compare {recipient}’s written counteroffer against the signed rate and unbilled quantities. No credit inferred."
    if subject.startswith("Receiving window |"):
        return f"Verify the actual uncovered shift and inbound slot with {recipient} ({ref}) before expediting."
    if subject.startswith("Stock availability |"):
        return f"Compare {recipient}’s uncommitted stock and arrival date against existing allocation. Do not count open orders twice."
    if subject.startswith("Qualification and pricing correction |"):
        return "Disregard the earlier savings estimate. Obtain comparable price tiers, capacity and the signed quality release."
    if subject.startswith("Controlled release needed |"):
        return (f"Await the controlled file and supplier release route from {recipient} ({ref}). "
                "Verify the revision and written approval before transmitting technical files.")
    if subject.startswith("Revision scope |"):
        return (f"Scope summary sent to {recipient} ({ref}). Obtain the controlled revision file and release "
                "before requesting production confirmation. Preserve prior-order run-out rights.")
    if subject.startswith("Sourcing decision brief |"):
        return (f"Options sent to {recipient} ({ref}). Verify qualification, landed costs and capacity "
                "through the controlled award process. No commitment made.")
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
