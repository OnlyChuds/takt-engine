"""Address-bound document requests and supplier-safe extracts for changes and awards."""
from __future__ import annotations

import io
import json
import re
import sqlite3
import zipfile
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from backend.app.agents.documents import Review, render_pdf, workbook
from backend.app.agents.followups import SIMULATION_FOLLOWUP
from backend.app.agents.returns import extract_prose_rfq
from backend.app.comms.recipients import active_internal_inboxes, recipient_identity
from backend.app.detect.confirmations import _pdf_text, checked_source, verified_text
from backend.app.store.db import TaktDB

PACKET_CASES = ("ecn_compliance:", "sourcing_award:")


def _source(db: TaktDB, case: sqlite3.Row, role: str) -> tuple[dict[str, Any], bytes] | None:
    evidence = json.loads(case["evidence_json"] or "[]")
    paths = {item.get("source_file") for item in evidence if isinstance(item, dict)}
    rows = [r for r in db.conn.execute(
        """SELECT s.path,s.sha256,s.bytes,d.extracted_json FROM synced_files s
           JOIN extracted_documents d ON d.source_file=s.path AND d.doc_type=s.file_role
           WHERE s.file_role=? AND coalesce(s.supplier_id,'')='' AND coalesce(d.supplier_id,'')=''""",
        (role,),
    ) if r["path"] in paths]
    if len(rows) != 1:
        return None
    row = rows[0]
    data = checked_source(row["path"], row)
    record = json.loads(row["extracted_json"])
    return (record, data) if data and isinstance(record, dict) else None


def _already_sent(db: TaktDB, cid: str, address: str, subject: str) -> bool:
    return bool(db.conn.execute(
        """SELECT 1 FROM email_threads WHERE direction='outbound' AND case_id=?
           AND lower(to_email)=lower(?) AND subject=?""", (cid, address, subject),
    ).fetchone())


def _internal(db: TaktDB, address: str, name: str) -> bool:
    allowed = active_internal_inboxes(db)
    return bool(address and name and (allowed is None or address.lower() in allowed)
                and recipient_identity(db, address) == (name, True)
                and not db.conn.execute("SELECT 1 FROM suppliers WHERE lower(contact_email)=lower(?)",
                                        (address,)).fetchone())


def _cover(name: str, cid: str, text: str) -> str:
    return f"Dear {name},\n\n{text}\n\nRegards,\nProcurement Operations\n\n[Ref: {cid}]"


def transfer_lead(db: TaktDB, case: sqlite3.Row) -> str:
    """A dated acknowledgement helps Engineering find its record; it is not a release."""
    mat = case["material_id"]
    ecn = case["case_id"].split(":")[1]
    source = _source(db, case, "ecn")
    if not source:
        return ""
    record, pdf = source
    revisions = [x["new_rev"] for x in record.get("changes", []) if x.get("ecn_id") == ecn
                 and x.get("material_id") == mat and x.get("new_rev")]
    if len(revisions) != 1 or f"{ecn} {mat}" not in " ".join(_pdf_text(pdf).split()):
        return ""
    revision = revisions[0]
    dates: dict[str, set[str]] = {}
    for doc in db.conn.execute(
        """SELECT DISTINCT s.path,s.supplier_id,p.po_number FROM synced_files s
           JOIN extracted_documents d ON d.source_file=s.path AND d.supplier_id=s.supplier_id
           JOIN purchase_orders p ON p.po_number=d.po_number AND p.supplier_id=d.supplier_id
           WHERE s.file_role='order_confirmation' AND p.material_id=? AND p.status='open'
             AND s.supplier_id<>?""", (mat, case["supplier_id"]),
    ):
        text = verified_text(db, doc["supplier_id"], doc["path"], "order_confirmation")
        match = re.search(rf"\b{re.escape(mat)}\b.{{0,120}}?\bdrawing rev\.?\s*{re.escape(revision)}\b"
                          r".{0,65}?\bEngineering on (\d{4}-\d{2}-\d{2})\b", text, re.I)
        if match and doc["po_number"] in text and date.fromisoformat(match[1]) <= date.today():
            dates.setdefault(match[1], set()).add(doc["po_number"])
    if len(dates) != 1:
        return ""
    day, orders = next(iter(dates.items()))
    return (f"Internal lookup: {len(orders)} other order acknowledgement(s) cite Engineering's "
            f"{day} transfer of {mat} Rev. {revision} (example PO {min(orders)}). "
            "Verify the controlled original against this change; do not forward another supplier's file.")


def _escalate_release(db: TaktDB, case: sqlite3.Row, ecn: str, required: str) -> Iterator[Review]:
    cid, mat = case["case_id"], case["material_id"]
    missing = db.conn.execute(
        """SELECT t.id,t.body,c.name FROM email_threads t JOIN contacts c ON lower(c.email)=lower(t.from_email)
           JOIN email_threads o ON o.case_id=t.case_id AND o.message_id=t.in_reply_to
             AND lower(o.to_email)=lower(t.from_email) AND o.subject LIKE 'Controlled release needed |%'
           WHERE t.case_id=? AND t.direction='inbound' AND lower(c.role) LIKE '%quality%'
           ORDER BY t.id DESC LIMIT 1""", (cid,),
    ).fetchone()
    if not missing or not re.search(r"do not (?:hold|have)|need to be identified by Engineering",
                                    missing["body"], re.I):
        return
    # The pricing brief includes the release request when both decisions concern the same material.
    if db.conn.execute(
        """SELECT 1 FROM cases WHERE case_id=? AND status NOT IN ('resolved','dismissed')""",
        (f"sourcing_award:{mat}",),
    ).fetchone():
        return
    heads = [r for r in db.conn.execute("SELECT * FROM contacts WHERE lower(role) LIKE '%head of procurement%'")
             if _internal(db, r["email"], r["name"])]
    if len(heads) == 1:
        name, address = heads[0]["name"], heads[0]["email"]
        subject = f"Engineering owner needed | {ecn} | {mat}"
        if not _already_sent(db, cid, address, subject):
            note = (f"Quality could not locate the release route for {ecn} ({mat}). "
                    f"Could you nominate the Engineering owner for the controlled {required} and ask for "
                    "the release reference and permitted supplier transfer route? We cannot use the notice as a release. "
                    + transfer_lead(db, case))
            yield address, subject, _cover(name, cid, note.strip()), None
            return
        head_reply = db.conn.execute(
            """SELECT t.id,t.body FROM email_threads t JOIN email_threads o
               ON o.case_id=t.case_id AND o.message_id=t.in_reply_to AND lower(o.to_email)=lower(t.from_email)
               WHERE t.case_id=? AND t.direction='inbound' AND o.subject=?
                 AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
               ORDER BY t.id DESC LIMIT 1""",
            (cid, subject),
        ).fetchone()
        custodian_subject = f"Engineering custodian needed | {ecn} | {mat}"
        if head_reply and not _already_sent(db, cid, address, custodian_subject):
            quality_first = (missing["name"].split()[0] if "name" in missing.keys() and missing["name"] else "Quality")
            if re.search(rf"\b(?:quality|{re.escape(quality_first)})\b", head_reply["body"] or "", re.I):
                lead = transfer_lead(db, case)
                note = (f"Quality already confirmed in #{missing['id']} that they do not hold the {ecn} ({mat}) "
                        "files and that Engineering must supply the controlled records. Rather than repeating the "
                        f"request to Quality, could you identify the named Engineering custodian for the {required} "
                        "and authorized transfer route? " + lead)
                yield address, custodian_subject, _cover(name, cid, note.strip()), None


def _engineering(db: TaktDB, case: sqlite3.Row) -> Iterator[Review]:
    cid, mat, sid = case["case_id"], case["material_id"], case["supplier_id"]
    _, ecn, supplier = cid.split(":")
    if supplier != sid or not re.fullmatch(r"ECN-[\w-]+", ecn) or not re.fullmatch(r"[\w.-]+", mat):
        return
    vendor = db.conn.execute(
        """SELECT s.contact_email,s.contact_name,s.name FROM suppliers s
           JOIN supplier_components sc USING(supplier_id)
           WHERE s.supplier_id=? AND sc.component_id=? AND s.status='active'""", (sid, mat),
    ).fetchone()
    if not vendor or not vendor["contact_email"] or not vendor["contact_name"]:
        return
    address = vendor["contact_email"]
    if recipient_identity(db, address) != (vendor["contact_name"], False):
        return
    source = _source(db, case, "ecn")
    if not source:
        return
    record, data = source
    changes = [c for c in record["changes"] if c["ecn_id"] == ecn and c["material_id"] == mat]
    if len(changes) != 1 or record.get("requires_supplier_written_confirmation") is not True:
        return
    change = changes[0]
    old, new = change["old_rev"], change["new_rev"]
    if not all(re.fullmatch(r"[A-Za-z0-9.-]{1,12}", rev) for rev in (old, new)) or old == new:
        return
    effective = date.fromisoformat(record["effective_date"]).isoformat()
    # Check the actual row, including run-out rights. Never forward the combined
    # notice, paste model text, or represent an extract as a released drawing.
    text = " ".join(_pdf_text(data).split())
    row = " ".join(f"{ecn} {mat} {change['description']} {old} {new} {change['disposition']}".split())
    release = re.search(r"\breleased (\d{4}-\d{2}-\d{2})\b", text)
    if (not data.startswith(b"%PDF-") or text.count(row) != 1 or f"effective {effective}" not in text
            or not release or date.fromisoformat(release[1]) > min(date.today(), date.fromisoformat(effective))
            or not re.fullmatch(
                r"Parts in stock and on purchase orders placed before the effective date may be used up "
                rf"in all products\. New purchase orders to rev\. {re.escape(new)} only\.",
                " ".join(change["disposition"].split()), re.I)):
        return
    request = db.conn.execute(
        """SELECT * FROM email_threads WHERE case_id=? AND direction='inbound'
           AND lower(from_email)=lower(?) ORDER BY id DESC LIMIT 1""", (cid, address),
    ).fetchone()
    prior = db.conn.execute(
        """SELECT t.id,t.body FROM email_threads t WHERE case_id=? AND direction='outbound'
           AND lower(to_email)=lower(?) ORDER BY id DESC LIMIT 1""", (cid, address),
    ).fetchone()
    info = json.loads(request["parsed_update_json"] or "{}") if request else {}
    subject = f"Revision scope | {ecn} | {mat}"
    sent_scope = _already_sent(db, cid, address, subject)
    if prior and not sent_scope and (not request or request["id"] < prior["id"]):
        return
    need = " ".join([request["body"] or "", info.get("summary_en") or ""]) if request else ""
    if request and not sent_scope and (info.get("sender_out_of_office") or info.get("resolves_case")
                    or not re.search(r"artwork|drawing|attachment|change order|revision file|załącz|rysunk|图纸", need, re.I)):
        return
    printing = bool(re.search(r"artwork|druk|print release", need, re.I) or db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound'
           AND lower(from_email)=lower(?) AND lower(body) LIKE '%artwork%'""", (cid, address),
    ).fetchone())
    required = ("artwork and written print release" if printing else "drawing and formal change order")
    if sent_scope:
        yield from _escalate_release(db, case, ecn, f"Rev. {new} {required}")
        topic = f"Tooling alternatives | {ecn} | {mat}"
        if (request and prior and request["id"] > prior["id"] and not _already_sent(db, cid, address, topic)
                and not info.get("response_due_date") and not info.get("sender_out_of_office")
                and not info.get("resolves_case") and re.search(r"tool(?:ing| insert)", request["body"], re.I)
                and re.search(r"(?:USD|CNY|EUR)\s*[\d,]+", request["body"])
                and datetime.now(timezone.utc) >= datetime.fromisoformat(request["timestamp"]).astimezone()
                + timedelta(minutes=10)):
            ask = (f"For {mat} Rev. {new}, can you offer a supplier-funded insert, or a capped amortization "
                   "that ends once the documented tooling cost is recovered? Please separate the one-time "
                   "cost, tool ownership and recurring price, and identify any steps that could run in parallel "
                   "after release to shorten the lead time. Mark figures subject to drawing review as provisional. "
                   "No tooling start, charge, price change or volume commitment is authorized.")
            yield address, topic, _cover(vendor["contact_name"], cid, ask), None
    scope = (f"{ecn} covers {mat}, Rev. {old} to Rev. {new}, effective {effective}. "
             f"Existing stock and POs placed before {effective} may use Rev. {old}. "
             f"Only new orders from that date require Rev. {new}.")
    if (address.lower() == (case["draft_to"] or "").lower() and not sent_scope
            and not info.get("response_due_date") and not info.get("commitment_made")):
        correction = ""
        if prior:
            correction = ("I apologize for incorrectly saying the files were included. "
                          if re.search(r"attached|enclosed|załącz|transmitting", prior["body"] or "", re.I)
                          and not db.conn.execute("SELECT 1 FROM case_documents WHERE thread_id=?", (prior["id"],)).fetchone()
                          else "A clarification to our earlier request: ")
        note = (f"{correction}{scope}\n\nThe PDF is a scope summary only. We still need the controlled "
                f"Rev. {new} {required}. This summary does not authorize changes to production, "
                "orders or additional charges.")
        if re.search(r"\btool(?:ing| insert)\b", need, re.I):
            note += (" Please provide an itemized tooling quotation separating one-time costs from unit prices "
                     "and confirm the lead time from formal release. This is a request for review only.")
        summary = (f"Supplier: {vendor['name']}\nReference: {ecn}\nMaterial: {mat}\nEffective: {effective}\n\n"
                   f"Revision {old} to {new}\n{change['disposition']}\n\n"
                   f"Outstanding: controlled Rev. {new} {required}. Written confirmation is required "
                   "after release.\n\nProcurement summary only. This is not a technical file, change order, "
                   "production release or approval of tooling charges.")
        yield address, subject, _cover(vendor["contact_name"], cid, note), render_pdf("Revision scope", ecn, summary)
    if not request:
        return
    owners = [c for c in db.conn.execute("SELECT name,email FROM contacts WHERE lower(role) LIKE '%quality%'")
              if c["name"] and f"Quality release: {c['name']}" in text and _internal(db, c["email"], c["name"])]
    if len(owners) != 1:
        return
    owner = owners[0]
    subject = f"Controlled release needed | {ecn} | {mat}"
    if _already_sent(db, cid, owner["email"], subject):
        return
    question = (f"{vendor['name']} needs the controlled Rev. {new} {required} for {mat}. {scope}\n\n"
                "Can you identify the Engineering release owner and provide the approved supplier-facing "
                "file reference, release record and authorized transfer route? If pending, what is the "
                "expected release date? The notice alone does not authorize production.")
    # The named release owner may see the original internal notice once, even
    # when it covers multiple cases. Suppliers never receive the combined PDF.
    sent = db.conn.execute(
        """SELECT 1 FROM case_documents d JOIN email_threads t ON t.id=d.thread_id
           WHERE lower(t.to_email)=lower(?) AND d.kind='sent' AND d.content=?""", (owner["email"], data),
    ).fetchone()
    yield owner["email"], subject, _cover(owner["name"], cid, question), (
        None if sent else (f"{ecn}-internal-notice.pdf", data)
    )


def revision_schedule(db: TaktDB, case: sqlite3.Row, address: str) -> tuple[str, bytes] | None:
    """Only the supplier's own open lines, without internal prices, other vendors or suggested changes."""
    if not case["case_id"].startswith("ecn_compliance:") or not db.conn.execute(
        "SELECT 1 FROM suppliers WHERE supplier_id=? AND lower(contact_email)=lower(?) AND status='active'",
        (case["supplier_id"], address),
    ).fetchone():
        return None
    orders = db.conn.execute(
        """SELECT po_number,po_line,material_id,order_date,quantity FROM purchase_orders
           WHERE supplier_id=? AND material_id=? AND status='open' ORDER BY po_number,po_line""",
        (case["supplier_id"], case["material_id"]),
    ).fetchall()
    if not orders:
        return None
    table = [["PO", "Line", "Material", "Order date", "Quantity", "Supplier: revision", "Supplier: units made"]]
    for order in orders:
        if (not all(order) or order["quantity"] <= 0
                or date.fromisoformat(order["order_date"]).isoformat() != order["order_date"]):
            raise ValueError("Incomplete engineering order scope.")
        table.append([str(v) for v in order] + ["", ""])
    return workbook(case["case_id"], [table], "Please confirm the revision and units already made per open PO line. "
                    "Quantities are ordered units, not remaining balances. This does not amend any order.")


def _award(db: TaktDB, case: sqlite3.Row) -> Iterator[Review]:
    cid, mat = case["case_id"], case["material_id"]
    if cid != f"sourcing_award:{mat}":
        return
    source = _source(db, case, "sourcing_memo")
    if not source:
        return
    memo, data = source
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.getinfo("word/document.xml").file_size > 4_000_000:
            return
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    text = " ".join(t.text or "" for t in root.iter() if t.tag.endswith("}t"))
    parts = [item for item in memo["parts"] if item["material_id"] == mat]
    if len(parts) != 1 or mat not in text:
        return
    volume = int(parts[0]["annual_volume"])
    if volume <= 0 or not re.search(rf"{re.escape(mat)}.{{0,60}}\b{volume:,}\b", text):
        return
    splits = parts[0]["current_splits"]
    if len(splits) != 2 or sum(float(x["share_pct"]) for x in splits) != 100:
        return
    baseline = ", ".join(f"{x['supplier_name']} {x['share_pct']:g}%" for x in splits)
    if baseline not in text.replace(" %", "%"):
        return
    registered = db.conn.execute(
        """SELECT s.* FROM suppliers s JOIN supplier_components sc USING(supplier_id)
           WHERE sc.component_id=? AND s.status='active' ORDER BY s.supplier_id""", (mat,),
    ).fetchall()
    if len(registered) != 2 or {v["name"] for v in registered} != {x["supplier_name"] for x in splits}:
        return
    heads = [r for r in db.conn.execute(
        "SELECT name,email FROM contacts WHERE lower(role) LIKE '%head of procurement%'"
    ) if r["name"] in text and _internal(db, r["email"], r["name"])]
    subject = f"Sourcing decision brief | {mat}"
    # Start from the actual sourcing mandate, not an inbound mail prerequisite.
    # No price, competing name, allocation decision or supplier document crosses this boundary.
    floor = float(memo.get("min_share_pct") or 0)
    year = str(memo.get("award_year") or (date.fromisoformat(memo["date"]).year + 1))
    if (not 0 < floor < 50 or year not in text or not re.search(r"\bquot(?:e|ation)s?\b", text, re.I)
            or not re.search(rf"\b{floor:g}\s*%", text)):
        return
    changes = db.conn.execute(
        """SELECT * FROM cases WHERE case_id LIKE 'ecn_compliance:%' AND material_id=?
           AND status NOT IN ('resolved','dismissed')""", (mat,),
    ).fetchall()
    if changes:
        if len(heads) == 1:
            name, address = heads[0]
            topic = f"Revision pricing gate | {mat} | {year}"
            if not _already_sent(db, cid, address, topic):
                reason = next((r["verbatim_quote"] for r in json.loads(case["evidence_json"])
                               if "not verified for" in str(r.get("verbatim_quote"))), "")
                leads = " ".join(transfer_lead(db, e) for e in changes)
                note = (f"Keep {mat} out of the priced award until Engineering verifies the released revision. "
                        f"{reason} Can you name the Engineering owner to supply the controlled drawing, change "
                        "order and authorized transfer route, and assign a buyer to collect offers after release? "
                        "Please reserve the allocation decision until then.")
                brief = (f"Internal sourcing review | {year} | {mat}\nAnnual planning quantity: {volume:,}\n"
                         f"Baseline: {baseline}\n\n{reason}\n\n{leads}\n\n"
                         "Option A: maintain existing orders under their documented revision rules. "
                         "Option B: reprice the required revision after controlled transfer. "
                         "Do not extrapolate the historical unit price to a higher share.\n\n"
                         "Recommendation: separate one-time tooling from recurring unit cost, confirm capacity "
                         "and qualification, then request matching tiers. No saving or award recorded.")
                yield address, topic, _cover(name, cid, note), render_pdf("Revision pricing review", cid, brief)
                return
            head_reply = db.conn.execute(
                """SELECT t.id,t.body FROM email_threads t JOIN email_threads o
                   ON o.case_id=t.case_id AND o.message_id=t.in_reply_to AND lower(o.to_email)=lower(t.from_email)
                   WHERE t.case_id=? AND t.direction='inbound' AND o.subject=?
                     AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
                   ORDER BY t.id DESC LIMIT 1""",
                (cid, topic),
            ).fetchone()
            custodian_topic = f"Engineering custodian needed | {mat} | {year}"
            if head_reply and not _already_sent(db, cid, address, custodian_topic):
                q_row = next((
                    r for e in changes for r in [db.conn.execute(
                        """SELECT t.id,c.name FROM email_threads t JOIN contacts c ON lower(c.email)=lower(t.from_email)
                           WHERE t.case_id=? AND t.direction='inbound' AND lower(c.role) LIKE '%quality%'
                             AND (lower(t.body) LIKE '%do not hold%' OR lower(t.body) LIKE '%do not have%'
                                  OR lower(t.body) LIKE '%need to be identified by engineering%')
                           ORDER BY t.id DESC LIMIT 1""",
                        (e["case_id"],),
                    ).fetchone()] if r
                ), None)
                q_first = (q_row["name"].split()[0] if q_row and q_row["name"] else "Quality")
                if q_row and re.search(rf"\b(?:quality|{re.escape(q_first)})\b", head_reply["body"] or "", re.I):
                    note = (f"Quality already confirmed in #{q_row['id']} that they do not hold the Engineering "
                            f"files for {mat} and that Engineering must supply the controlled drawing and release route. "
                            "Rather than re-asking Quality, could you identify the named Engineering custodian and "
                            "approved supplier transfer route so procurement can collect comparable offers once released?")
                    yield address, custodian_topic, _cover(name, cid, note), None
        return
    if all(v["qualification_status"] == "qualified" for v in registered):
        for v in registered:
            address, name = v["contact_email"], v["contact_name"]
            topic = f"Volume RFQ | {year} | {mat}"
            if (not address or not name or recipient_identity(db, address) != (name, False)
                    or _already_sent(db, cid, address, topic)):
                continue
            table = [["Material", "Year", "Indicative quantity", "Unit price", "Currency", "Delivery term",
                      "Freight / duty basis", "Lead time (days)", "Firm monthly capacity", "Valid until"]]
            for pct in (floor, 50.0, 100-floor):
                table.append([mat, year, str(round(volume*pct/100)), "", "", "", "", "", "", ""])
            note = (f"Could you return the workbook with written {year} price tiers for {mat}, including "
                    "your delivery terms, freight and duty basis, lead time, and available monthly capacity "
                    "after existing commitments? Please identify any shortfalls or approval conditions. "
                    "Quantities are planning scenarios only. This is not an order or volume commitment.")
            yield address, topic, _cover(name, cid, note), workbook(cid, [table])
        comp_subject = f"RFQ comparison | {year} | {mat}"
        if len(heads) == 1 and not _already_sent(db, cid, heads[0]["email"], comp_subject):
            rfq_rows = db.conn.execute(
                "SELECT id,to_email,message_id FROM email_threads WHERE case_id=? AND direction='outbound' AND subject=?",
                (cid, f"Volume RFQ | {year} | {mat}"),
            ).fetchall()
            rfq_by_req = {r["id"]: r["to_email"].lower() for r in rfq_rows}
            rfq_by_msg = {r["message_id"]: r["to_email"].lower() for r in rfq_rows if r["message_id"]}
            sup_names = {v["contact_email"].lower(): v["name"] for v in registered if v["contact_email"]}
            collected: dict[str, tuple[int, dict[str, Any]]] = {}
            for ir in db.conn.execute(
                "SELECT id,from_email,in_reply_to,body,parsed_update_json FROM email_threads WHERE case_id=? AND direction='inbound' ORDER BY id ASC",
                (cid,),
            ):
                sender_l = (ir["from_email"] or "").lower()
                if sender_l not in sup_names:
                    continue
                pu = json.loads(ir["parsed_update_json"] or "{}")
                matched_doc = next(
                    (
                        doc for doc in (pu.get("documents", []) if isinstance(pu, dict) else [])
                        if doc.get("tiers") and rfq_by_req.get(doc.get("request_id")) == sender_l
                    ),
                    None,
                )
                if matched_doc:
                    collected[sup_names[sender_l]] = (ir["id"], matched_doc)
                    continue
                if rfq_by_msg.get(ir["in_reply_to"] or "") == sender_l:
                    prose_tiers, prose_exc = extract_prose_rfq(ir["body"] or "", mat, year, volume)
                    if prose_tiers:
                        collected[sup_names[sender_l]] = (ir["id"], {
                            "filename": "email prose (no workbook)",
                            "state": "exception",
                            "tiers": prose_tiers,
                            "exceptions": prose_exc,
                        })
            missing_names = [s for s in sup_names.values() if s not in collected]
            if len(collected) < 2:
                has_sim = db.autopilot_settings()[1] is not None
                rfq_delta = SIMULATION_FOLLOWUP if has_sim else timedelta(hours=24)
                now = datetime.now(timezone.utc)
                fup_subject = f"RFQ follow-up | {year} | {mat}"
                for v in registered:
                    if v["name"] not in missing_names:
                        continue
                    addr, vname = v["contact_email"], v["contact_name"]
                    if not addr or not vname or _already_sent(db, cid, addr, fup_subject):
                        continue
                    sent_row = db.conn.execute(
                        "SELECT timestamp FROM email_threads WHERE case_id=? AND direction='outbound' AND lower(to_email)=lower(?) AND subject=? ORDER BY id DESC LIMIT 1",
                        (cid, addr, f"Volume RFQ | {year} | {mat}"),
                    ).fetchone()
                    if not sent_row:
                        continue
                    try:
                        sent_ts = datetime.fromisoformat(sent_row["timestamp"]).astimezone(timezone.utc)
                    except (TypeError, ValueError):
                        continue
                    # Acknowledging an RFQ is contact, even without usable tiers.
                    reply = db.conn.execute(
                        """SELECT timestamp,parsed_update_json FROM email_threads WHERE case_id=?
                           AND direction='inbound' AND lower(from_email)=lower(?)
                           AND julianday(timestamp)>=julianday(?) ORDER BY id DESC LIMIT 1""",
                        (cid, addr, sent_row["timestamp"]),
                    ).fetchone()
                    due_at = sent_ts + rfq_delta
                    if reply:
                        info = json.loads(reply["parsed_update_json"] or "{}")
                        if (info.get("sender_out_of_office") or info.get("do_not_follow_up")
                                or info.get("do_not_resend") or (info.get("response_due_date") or "") >= date.today().isoformat()):
                            continue
                        grace = SIMULATION_FOLLOWUP if has_sim else timedelta(hours=24)
                        due_at = datetime.fromisoformat(reply["timestamp"]).astimezone(timezone.utc) + grace
                    if now >= due_at:
                        note = (f"Following up on our {year} Volume RFQ for {mat} (sent {sent_row['timestamp'][:16]}). "
                                "Could you please return the completed RFQ workbook with unit pricing by volume tier, "
                                "delivery terms, lead time and firm monthly capacity so we can finalize our comparison?")
                        yield addr, fup_subject, _cover(vname, cid, note), None
            if len(collected) >= 2:
                sections: list[str] = []
                all_exceptions: list[str] = []
                for sname, (rid, doc) in collected.items():
                    lines = [f"{sname} (Reply #{rid}, {doc['filename']}, state={doc['state']}):"]
                    for t in doc["tiers"]:
                        lines.append(
                            f"  - Qty {t['indicative_qty']:,} [{t['source_cells']}]: {t['currency']} {t['unit_price']} "
                            f"| {t['delivery_term']} | {t['freight_duty_basis']} | lead {t['lead_time_days']}d "
                            f"| cap {t['firm_monthly_capacity']}/mo | valid {t['valid_until']}"
                        )
                    for ex in doc.get("exceptions") or []:
                        lines.append(f"  ! Exception: {ex}")
                        all_exceptions.append(f"{sname}: {ex}")
                    sections.append("\n".join(lines))
                brief = (
                    f"INTERNAL RFQ COMPARISON | {year} | {mat}\n"
                    f"Planning volume: {volume:,}/yr | Baseline: {baseline}\n\n"
                    + "\n\n".join(sections)
                    + "\n\nDecision gate: compare landed freight/duty, validate monthly capacity vs. call-offs, "
                    "and resolve all exceptions before any award. No commitment authorized."
                )
                exc_note = (
                    f" Exceptions flagged ({len(all_exceptions)}): " + "; ".join(all_exceptions[:2]) + "."
                    if all_exceptions else ""
                )
                note = (
                    f"Returned {year} RFQ quotes for {mat} from {', '.join(collected)} are summarized in the attached "
                    f"comparison.{exc_note} Decision needed: confirm whether to resolve open exceptions and advance to a final "
                    "allocation decision. Recommendation: hold any split award until landed freight/duty and monthly capacity gaps are resolved."
                )
                yield heads[0]["email"], comp_subject, _cover(heads[0]["name"], cid, note), render_pdf("RFQ comparison", cid, brief)
    if len(heads) != 1:
        return
    name, address = heads[0]
    q_ref_reply = db.conn.execute(
        """SELECT t.id,t.body FROM email_threads t JOIN email_threads o
           ON o.case_id=t.case_id AND o.message_id=t.in_reply_to AND lower(o.to_email)=lower(t.from_email)
           WHERE t.case_id=? AND t.direction='inbound' AND lower(t.from_email)=lower(?)
             AND (o.subject LIKE 'Qualification and pricing correction |%' OR o.subject LIKE 'Sourcing decision brief |%')
             AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
           ORDER BY t.id DESC LIMIT 1""",
        (cid, address),
    ).fetchone()
    q_status_subj = f"Qualification status check | {mat}"
    if q_ref_reply and re.search(r"\b(?:ppap|qualification|quality)\b", q_ref_reply["body"] or "", re.I):
        qualities = [r for r in db.conn.execute("SELECT name,email FROM contacts WHERE lower(role) LIKE '%quality%'")
                     if _internal(db, r["email"], r["name"])]
        if len(qualities) == 1 and not _already_sent(db, cid, qualities[0]["email"], q_status_subj):
            q_row = qualities[0]
            note = (f"Procurement leadership (#{q_ref_reply['id']}) noted that {mat} qualification and PPAP review sit with Quality. "
                    "Please confirm the current PPAP / conditional-release status, expiration or extension conditions, and any "
                    "sign-off prerequisites before any allocation change can be reviewed.")
            yield q_row["email"], q_status_subj, _cover(q_row["name"], cid, note), None
            return
    sent = _already_sent(db, cid, address, subject)
    if sent:
        subject = f"Qualification and pricing correction | {mat}"
        if (case["impact_eur"] or _already_sent(db, cid, address, subject) or not db.conn.execute(
            """SELECT 1 FROM case_documents d JOIN email_threads t ON t.id=d.thread_id
               WHERE d.case_id=? AND d.kind='sent' AND lower(t.to_email)=lower(?)
                 AND t.subject LIKE 'Sourcing decision brief |%' AND d.filename LIKE '%Volume-options.pdf'""",
            (cid, address),
        ).fetchone()):
            return
    if not db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND lower(from_email)=lower(?) AND direction='inbound'
           AND (lower(body) LIKE '%one page%' OR lower(body) LIKE '%one-page%')""", (cid, address),
    ).fetchone():
        return
    vendor = db.conn.execute(
        """SELECT s.name,s.qualification_status FROM suppliers s JOIN supplier_components sc USING(supplier_id)
           WHERE s.supplier_id=? AND sc.component_id=? AND s.status='active'""", (case["supplier_id"], mat),
    ).fetchone()
    if not vendor or vendor["name"] not in {x["supplier_name"] for x in splits}:
        return
    sources = {item["source_file"] for item in json.loads(case["evidence_json"]) if item.get("source_file")}
    tiers = []
    for path in sorted(sources):
        if Path(path).suffix.lower() != ".pdf":
            continue
        quote = verified_text(db, case["supplier_id"], path, "notice")
        for line in re.findall(rf"\b{re.escape(mat)}\b(?:(?!{re.escape(mat)}).){{0,160}}?"
                               r"(\d{1,3})\s*%\s*(?:\(today\)\s*)?([\d,]+\.\d+)\s+([A-Z]{3})\b", quote):
            share, price, currency = line
            if 0 < int(share) <= 100:
                tiers.append(f"{share}% ({volume*int(share)/100:,.0f} units): {currency} {price} per unit")
    if len(tiers) < 2 or len({t.split("%")[0] for t in tiers}) != len(tiers):
        return
    quality = db.conn.execute(
        """SELECT t.id,t.body FROM email_threads t JOIN contacts c ON lower(t.from_email)=lower(c.email)
           WHERE t.case_id=? AND t.direction='inbound' AND lower(c.role) LIKE '%quality%' ORDER BY t.id DESC LIMIT 1""",
        (cid,),
    ).fetchone()
    conditional = vendor["qualification_status"] != "qualified"
    if conditional and not quality:
        return
    gate = (f"Qualification is {vendor['qualification_status']}. Hold any increase pending a signed release. "
            f"See Quality reply #{quality['id']}. " if conditional and quality else "")
    if quality and "PPAP" in quality["body"] and "extension" in quality["body"]:
        gate += "Require documented PPAP review and the jointly signed extension before any change. "
    brief = (f"INTERNAL / PROPOSAL ONLY\n{mat} | {volume:,} units per year\n\n"
             f"Planning baseline: {baseline}. This is not an award.\n\n"
             f"Quoted options: {vendor['name']}\n" + "\n".join(tiers) + "\n\n"
             f"Recommendation: retain the baseline for comparison. {gate}"
             "Get matching price tiers and signed capacity from both sources. Compare freight, duty, "
             "delivery terms and delay costs before choosing a split.\n\n"
             "No verified saving. A unit price at today's share is not a quotation at the reduced share. "
             "The other supplier must reprice the proposed volumes.\n\n"
             "Decision requested: review the options through the controlled award process. "
             "No volume commitment or release by email.")
    correction = ("Please supersede the earlier savings estimate: it assumed an unverified price at the "
                  "other supplier's revised share. " if sent else "")
    note = (f"{correction}Here is the requested one-page comparison for {mat}. {gate}"
            "I recommend keeping the split open until both sources confirm prices at the proposed volumes "
            "and deliverable capacity. Please route the proposal through the controlled review process.")
    yield address, subject, _cover(name, cid, note), render_pdf("Revised volume options" if sent else "Volume options", cid, brief)


def pending_packet(db: TaktDB, case: sqlite3.Row, allowed: Callable[[str], bool]) -> Review | None:
    """Re-derive the exact recipient, cover and file from current evidence at dispatch."""
    candidates = _engineering if case["case_id"].startswith("ecn_compliance:") else _award
    try:
        return next((item for item in candidates(db, case) if allowed(item[0])), None)
    except (KeyError, TypeError, ValueError, AttributeError, ElementTree.ParseError, zipfile.BadZipFile):
        return None
