"""Local case checks that can proceed while a counterparty is unavailable."""
from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from openpyxl import load_workbook

from backend.app.agents.documents import Review
from backend.app.agents.packets import transfer_lead
from backend.app.agents.tasks import pending_tasks, refresh_tasks
from backend.app.comms.recipients import active_internal_inboxes
from backend.app.detect.confirmations import checked_source
from backend.app.detect.detector import commercial_schedules
from backend.app.store.db import TaktDB

logger = logging.getLogger(__name__)


def parallel_review(db: TaktDB, case: sqlite3.Row) -> Review | None:
    """Use a qualified alternate or a specific planning request to open a separate internal task."""
    cid, sid = case["case_id"], case["supplier_id"]
    if not cid.startswith(("delivery_slip:", "lead_time_shock:")):
        return None
    source = db.conn.execute(
        """SELECT t.body,t.timestamp,s.name FROM email_threads t JOIN suppliers s
           ON s.supplier_id=? AND lower(s.contact_email)=lower(t.from_email)
           WHERE t.case_id=? AND t.direction='inbound' AND s.status='active'
           AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
           ORDER BY t.id DESC LIMIT 1""", (sid, cid),
    ).fetchone()
    if not source or not source["name"]:
        return None
    try:
        received = datetime.fromisoformat(source["timestamp"]).astimezone()
    except (ValueError, TypeError):
        return None
    if datetime.now(timezone.utc) < received + timedelta(minutes=10):
        return None
    allowed = active_internal_inboxes(db)
    if cid.startswith("delivery_slip:"):
        rows = db.conn.execute(
            """SELECT DISTINCT p.material_id,p.buyer,s.name,sc.lead_time_days FROM purchase_orders p
               JOIN supplier_components sc ON sc.component_id=p.material_id AND sc.supplier_id<>p.supplier_id
               JOIN suppliers s ON s.supplier_id=sc.supplier_id AND s.status='active' AND s.qualification_status='qualified'
               WHERE p.supplier_id=? AND p.status='open' AND julianday(p.promised_date)-julianday(p.requested_date)>=7
               AND sc.lead_time_days>0 ORDER BY sc.lead_time_days,p.material_id""", (sid,),
        ).fetchall()
        if not rows or len({r["buyer"] for r in rows}) != 1:
            return None
        owners = db.conn.execute("SELECT * FROM contacts WHERE name=? AND lower(role) LIKE '%buyer%'",
                                 (rows[0]["buyer"],)).fetchall()
        alt = rows[0]
        materials = ", ".join(sorted({r["material_id"] for r in rows if r["name"] == alt["name"]}))
        subject = f"Alternate capacity check | {materials}"
        ask = (f"While {source['name']} reviews the delayed orders, the sourcing register lists "
               f"{alt['name']} as a qualified alternate for {materials}. The standard lead time for "
               f"{alt['material_id']} is {alt['lead_time_days']} days. Can you verify existing allocation "
               "or finished stock that could arrive sooner, with quantity, earliest arrival and incremental cost? "
               "If neither is available, please identify the production priority to protect.")
    else:
        if not re.search(r"\bquantities\b.{0,60}\bFOB\b", source["body"] or "", re.I):
            return None
        mat = case["material_id"]
        orders = db.conn.execute(
            """SELECT count(*),sum(quantity) FROM purchase_orders WHERE supplier_id=? AND material_id=?
               AND status='open' AND quantity>0""", (sid, mat),
        ).fetchone()
        if not orders[0]:
            return None
        owners = db.conn.execute("SELECT * FROM contacts WHERE lower(role) LIKE '%head of procurement%'").fetchall()
        subject = f"Planning input needed | {mat} | allocation scenario"
        ask = (f"{source['name']} needs proposed quantities and required FOB dates before checking capacity. "
               f"ERP already shows {orders[1]:,.0f} units of {mat} across {orders[0]} open lines. "
               "Which planning owner can verify the incremental requirement and FOB window against "
               "those orders, or confirm that no extra volume is needed?")
    if len(owners) != 1 or not owners[0]["name"] or not owners[0]["email"]:
        return None
    owner = owners[0]
    if allowed is not None and owner["email"].lower() not in allowed:
        return None
    if db.conn.execute(
        """SELECT 1 FROM email_threads t WHERE t.direction='outbound' AND lower(t.to_email)=lower(?)
           AND (t.subject=? OR (t.case_id=? AND NOT EXISTS (
             SELECT 1 FROM email_threads a WHERE a.case_id=t.case_id AND a.id>t.id
             AND a.direction='inbound' AND lower(a.from_email)=lower(t.to_email))))""",
        (owner["email"], subject, cid),
    ).fetchone():
        return None
    body = (f"Dear {owner['name']},\n\n{ask} This is a planning check only. No purchase or allocation "
            f"change is authorized.\n\nRegards,\nTakt Procurement Operations\n\n[Ref: {cid}]")
    return owner["email"], subject, body, None


def _alternatives(db: TaktDB, sid: str, material: str) -> str:
    sources = db.conn.execute(
        """SELECT s.name,s.qualification_status,s.status,sc.lead_time_days,sc.moq
           FROM supplier_components sc JOIN suppliers s USING(supplier_id)
           WHERE sc.component_id=? AND sc.supplier_id<>? ORDER BY sc.lead_time_days,s.name""",
        (material, sid),
    ).fetchall()
    qualified = [r for r in sources if r["qualification_status"] == "qualified" and r["status"] == "active"]
    if not qualified:
        return "No qualified alternate in the component master." + (
            " Excluded: " + ", ".join(str(r["name"]) for r in sources) + "." if sources else ""
        )
    return "Check spare capacity with " + "; ".join(
        f"{r['name']} (standard lead {r['lead_time_days'] or 'unknown'} days, MOQ {r['moq'] or 'unknown'})"
        for r in qualified
    ) + ". Availability unconfirmed."


def _capacity_check(db: TaktDB, mat: str) -> str:
    """Compare an offer with net capacity in the same verified workbook. Internal use only."""
    for doc in db.conn.execute(
        """SELECT s.name,sc.description,f.* FROM supplier_components sc JOIN suppliers s USING(supplier_id)
           JOIN synced_files f USING(supplier_id) WHERE sc.component_id=? AND lower(f.path) LIKE '%capacity%.xlsx'""",
        (mat,),
    ):
        data = checked_source(doc["path"], doc)
        if not data:
            continue
        try:
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
            quoted: dict[str, float] = {}
            free: dict[str, float] = {}
            try:
                for sheet in book.worksheets:
                    col = None
                    for values in sheet.iter_rows(max_row=80, max_col=20, values_only=True):
                        if str(values[0]).strip().lower() == "month":
                            for i, label in enumerate(values):
                                header = str(label).lower()
                                if (mat.lower() in header or (doc["description"] or mat).lower() in header) and "k units" in header:
                                    col = i, quoted
                                elif header.startswith("free for ") and "(k)" in header:
                                    col = i, free
                        elif col and re.fullmatch(r"\d{4}-\d{2}", str(values[0])) and isinstance(values[col[0]], (float, int)):
                            col[1][str(values[0])] = values[col[0]] * 1000
            finally:
                book.close()
            for month in sorted(quoted.keys() & free.keys()):
                if quoted[month] > free[month] >= 0:
                    return (f"Internal check: {doc['name']} {month} shows {free[month]:,.0f} free against "
                            f"{quoted[month]:,.0f} offered for {mat}. Verify written allocation before award. ")
        except Exception:
            logger.warning("Unable to reconcile the capacity workbook for %s", mat)
    return ""


def _finding(db: TaktDB, case: sqlite3.Row, schedules: dict[str, list[dict[str, Any]]]) -> str:
    cid, sid, mat = case["case_id"], case["supplier_id"], case["material_id"]
    if cid.startswith(("ecn_compliance:", "sourcing_award:")):
        sent = db.conn.execute(
            """SELECT t.id,d.filename FROM email_threads t JOIN case_documents d ON t.id=d.thread_id
               WHERE t.case_id=? AND d.kind='sent' ORDER BY t.id DESC""", (cid,),
        ).fetchall()
        record = ("Sent: " + ", ".join(f"#{r['id']} {r['filename']}" for r in sent) + ". "
                  if sent else "No archived files sent. ")
        notes = " ".join(t["note"] for t in pending_tasks(db, cid)
                         if t["state"] in ("promised", "matched", "exception", "manual_match"))
        if cid.startswith("ecn_compliance:"):
            return " ".join(filter(None, [record.strip(), notes, transfer_lead(db, case),
                             "A summary cannot substitute for controlled technical files and written release."]))
        return (record + _capacity_check(db, mat) + notes
                + " Require matched quotations, qualification and written capacity before assigning volume.")
    if cid.startswith(("price_drift:", "ld_claim:")):
        rows = schedules.get(cid, [])
        def amount(row: dict[str, Any]) -> float:
            return float(row.get("window_eur", row.get("diff_eur", row.get("ld_eur", 0))))
        total = round(sum(amount(r) for r in rows), 2)
        if not rows or total != round(case["impact_eur"] or 0, 2):
            return "Current schedule and case estimate do not reconcile. Review the source lines before negotiating."
        if cid.startswith("price_drift:"):
            delivered = [r for r in rows if r["status"] == "delivered"]
            pending = [r for r in rows if r["status"] == "open"]
            invoiced_check = round(sum(amount(r) for r in delivered), 2)
            open_value = (total - invoiced_check if len(delivered)+len(pending) == len(rows)
                          else sum(amount(r) for r in pending))
            return (f"Of {len(rows)} price differences, {len(delivered)} delivered lines account for "
                    f"€{invoiced_check:,.2f} to verify against invoices. "
                    + (f"Negotiate €{open_value:,.2f} on {len(pending)} open lines before invoicing. " if pending else "")
                    + "No credit inferred.")
        exceptions = [e["locator"] for e in json.loads(case["evidence_json"] or "[]")
                      if e.get("label") == "Excluded pending reversal review"]
        return (f"{len(rows)} delayed lines reconcile to €{total:,.2f} estimated damages. "
                + ("Check reversal postings before settlement: " + ", ".join(exceptions) + "."
                   if exceptions else "Preserve the claim until written agreement and a posted credit or payment."))
    if cid.startswith(("line_stop:", "lead_time_shock:")):
        orders = db.conn.execute(
            """SELECT po_number,po_line,quantity,promised_date FROM purchase_orders
               WHERE supplier_id=? AND material_id=? AND status='open' AND quantity>0
               ORDER BY nullif(promised_date,'') IS NULL,promised_date,po_number,po_line""", (sid, mat),
        ).fetchall()
        finding = "No open replenishment found. "
        if orders:
            first = orders[0]
            finding = (f"First open PO {first['po_number']}/{first['po_line']}: {first['quantity']:,.0f} units, "
                       f"ERP promise {first['promised_date'] or 'missing'}. ")
        if cid.startswith("lead_time_shock:"):
            finding = (f"{sum(r['quantity'] for r in orders):,.0f} units on {len(orders)} open lines. "
                       "Check planned consumption against those orders before proposing additional volume. ")
        return finding + _alternatives(db, sid, mat)
    if cid.startswith("delivery_slip:"):
        late = db.conn.execute(
            """SELECT material_id, count(*) AS lines, max(julianday(promised_date)-julianday(requested_date)) AS slip
               FROM purchase_orders WHERE supplier_id=? AND status='open'
               AND julianday(promised_date)-julianday(requested_date)>=7 GROUP BY material_id ORDER BY slip DESC""",
            (sid,),
        ).fetchall()
        if late:
            return " ".join(_capacity_check(db, r["material_id"]) +
                            f"{r['material_id']}: {r['lines']} late line{'s' if r['lines'] != 1 else ''}, up to {r['slip']:.0f} days. "
                            + _alternatives(db, sid, r["material_id"]) for r in late)
    if cid.startswith(("contract_cliff:", "amendment_trap:")):
        claim = db.conn.execute("SELECT impact_eur FROM cases WHERE case_id=? AND status NOT IN ('resolved','dismissed')",
                                (f"ld_claim:{sid}",)).fetchone()
        if claim:
            return (f"€{claim[0]:,.2f} in open delay claims is already included in the claims estimate. "
                    "Seek a rights-preserving bridge or a priced concession; require Legal review before signature.")
    if cid.startswith(("scan_mismatch:", "aql_stock:")):
        receipt = db.conn.execute(
            """SELECT g.gr_number,g.qty_received,p.quantity,
               (SELECT sum(b.quantity) FROM stock_batches b WHERE b.material_id=g.material_id
                AND b.batch=g.gr_number AND b.snapshot_date=(SELECT max(snapshot_date) FROM stock_batches)) AS stock
               FROM goods_receipts g JOIN purchase_orders p USING(supplier_id,po_number,po_line,material_id)
               WHERE g.gr_number=? AND g.supplier_id=? AND g.material_id=?""", (cid.split(":")[1], sid, mat),
        ).fetchone()
        if receipt and all(receipt[k] is not None for k in ("quantity", "qty_received", "stock")):
            return (f"GR {receipt['gr_number']}: ordered {receipt['quantity']:,.0f}, received in ERP "
                    f"{receipt['qty_received']:,.0f}, batch balance {receipt['stock']:,.0f}. "
                    "Physical count and quality release require separate evidence.")
    if cid.startswith("tracker_stale:"):
        shipment = db.conn.execute("SELECT reference,status,eta FROM shipments WHERE shipment_id=? AND supplier_id=?",
                                    (cid.split(":")[1], sid)).fetchone()
        if shipment:
            return (f"{shipment['reference']}: shipment status {shipment['status']}, ETA {shipment['eta']}. "
                    "Verify carrier release and a plant receipt before closing.")
    if cid.startswith(("governance_block:", "overdue_notice:")):
        status = "awaiting_approval" if cid.startswith("governance_block:") else "open"
        count, orders = db.conn.execute(
            "SELECT count(*),count(DISTINCT po_number) FROM purchase_orders WHERE supplier_id=? AND status=?",
            (sid, status),
        ).fetchone()
        return (f"ERP still shows {count} lines across {orders} orders with status {status.replace('_',' ')}. "
                + ("Check joint approval and the posting trail." if status == "awaiting_approval"
                   else "Compare dispatch dates with the signed shutdown notice when issued."))
    if cid.startswith("unordered_gr:"):
        count, units = db.conn.execute(
            """SELECT count(*),coalesce(sum(qty_received),0) FROM goods_receipts
               WHERE supplier_id=? AND material_id=? AND coalesce(trim(po_number),'')=''""", (sid, mat),
        ).fetchone()
        return f"{count} receipts without a PO reference, {units:,.0f} units. Check classification and posting authority."
    if cid.startswith("incoterm_clash:"):
        return (f"Order exposure €{case['impact_eur']:,.2f}. Obtain freight and duty invoices to measure "
                "the extra cost separately from purchase value.")
    return "Check the latest reply against the order file and the outstanding decision."


def review_due_cases(db: TaktDB) -> int:
    enabled, end = db.autopilot_settings()
    if not enabled or not end:
        return 0
    now = datetime.now(timezone.utc)
    rows = db.conn.execute(
        """SELECT c.*,coalesce((SELECT max(id) FROM email_threads t WHERE t.case_id=c.case_id),0) AS latest
           FROM cases c JOIN policies p ON p.policy_key=c.autonomy_policy_key
           LEFT JOIN case_reviews r ON r.case_id=c.case_id
           WHERE c.status IN ('open','agent_sent','reply_received','awaiting_approval')
           AND p.enabled=1 AND p.autonomy_mode='auto_act'
           AND (r.case_id IS NULL OR r.thread_id<>latest OR julianday(r.next_check_at)<=julianday(?)
                OR (EXISTS (SELECT 1 FROM email_threads t WHERE t.case_id=c.case_id AND t.direction='outbound')
                    AND NOT EXISTS (SELECT 1 FROM case_tasks k WHERE k.case_id=c.case_id)))""",
        (now.isoformat(),),
    ).fetchall()
    if not rows:
        return 0
    schedules = commercial_schedules(db) if any(r["case_id"].startswith(("price_drift:", "ld_claim:")) for r in rows) else {}
    with db.conn:
        for row in rows:
            refresh_tasks(db, row)
    updated = []
    for row in rows:
        try:
            finding = _finding(db, row, schedules)
        except (KeyError, TypeError, ValueError):
            logger.exception("Could not verify local evidence for %s", row["case_id"])
            finding = "Incomplete source records. Verify the case evidence before acting."
        updated.append((row["case_id"], row["latest"], now.isoformat(),
                        min(now + timedelta(minutes=9), end).isoformat(), finding))
    with db.conn:
        db.conn.executemany(
            """INSERT OR REPLACE INTO case_reviews(case_id,thread_id,checked_at,next_check_at,finding)
               VALUES(?,?,?,?,?)""", updated,
        )
    return len(updated)
