"""Act on an authenticated referral or a concrete counteroffer, not on a generic reminder."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from backend.app.agents.documents import Review, render_pdf, workbook
from backend.app.agents.packets import _already_sent, _cover, _internal
from backend.app.comms.recipients import recipient_identity
from backend.app.detect.confirmations import verified_text
from backend.app.store.db import TaktDB


def opaque_ref_tag(cid: str, address: str) -> str:
    """Neutral thread token so alternate-supplier inquiries never disclose incumbent IDs."""
    digest = hashlib.sha256(f"{cid}:{address.lower()}".encode()).hexdigest()[:10].upper()
    return f"[Ref: TKT-{digest}]"


def _has_stock_substance(body: str) -> bool:
    """Require quoted quantities, prices, dates or an explicit zero-stock answer before escalating."""
    if re.search(
        r"\b\d[\d,]*(?:\.\d+)?\s*(?:pcs?|pieces?|units?|ea|k\b)|(?:USD|EUR|CNY|RMB|GBP|CHF)\s*\d|\b20\d{2}-\d{2}-\d{2}\b",
        body, re.I,
    ):
        return True
    return bool(re.search(
        r"\b(?:no (?:available|free|uncommitted|finished) stock|zero (?:stock|units)|cannot supply|out of stock|none available)\b",
        body, re.I,
    ))


def _named(db: TaktDB, body: str, role: str) -> sqlite3.Row | None:
    choices = [
        r for r in db.conn.execute("SELECT name,email,role FROM contacts WHERE name<>'' AND email<>''")
        if re.search(role, r["role"] or "", re.I) and _internal(db, r["email"], r["name"])
        and re.search(rf"\b{re.escape(r['name'].split()[0])}\b", body, re.I)
    ]
    return choices[0] if len(choices) == 1 else None


def _linked(db: TaktDB, cid: str, prefix: str) -> sqlite3.Row | None:
    return db.conn.execute(
        """SELECT t.body,t.id,t.from_email,t.timestamp,t.parsed_update_json,o.subject,c.role,c.name
           FROM email_threads t JOIN email_threads o ON o.message_id=t.in_reply_to AND o.case_id=t.case_id
             AND lower(o.to_email)=lower(t.from_email) AND o.direction='outbound'
           LEFT JOIN contacts c ON lower(c.email)=lower(t.from_email)
           WHERE t.case_id=? AND t.direction='inbound' AND o.subject LIKE ?
             AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
           ORDER BY t.id DESC LIMIT 1""", (cid, prefix + "%"),
    ).fetchone()


def _planning(db: TaktDB, case: sqlite3.Row) -> Iterator[Review]:
    cid, mat = case["case_id"], case["material_id"]
    source = _linked(db, cid, "Planning input needed |")
    if not source or "head of procurement" not in str(source["role"]).lower():
        return
    body = source["body"].split("\n>")[0]
    lines = db.conn.execute(
        """SELECT po_number,po_line,material_id,quantity,order_date,promised_date FROM purchase_orders
           WHERE supplier_id=? AND material_id=? AND status='open' ORDER BY promised_date,po_number,po_line""",
        (case["supplier_id"], mat),
    ).fetchall()
    if not lines or any(not all(line) or line["quantity"] <= 0 for line in lines):
        return
    total = sum(line["quantity"] for line in lines)
    inputs = [
        (r"planning|shipment timing", "logistics|planning", "Consumption check",
         "Please reconcile the production calendar and stock with inbound timing. Which date, if any, "
         "has an uncovered requirement, and how many units are missing?"),
        (r"open order", "buyer", "Order coverage check",
         "Please verify the outstanding balance and supplier acknowledgement for each open line, "
         "flagging any quantity already received or duplicated."),
    ]
    requested = []
    for trigger, role, title, ask in inputs:
        person = _named(db, body, role)
        if not person or not re.search(trigger, body, re.I):
            continue
        topic = f"{title} | {mat}"
        sent = db.conn.execute(
            """SELECT id,timestamp FROM email_threads WHERE case_id=? AND subject=?
               AND lower(to_email)=lower(?) AND direction='outbound' ORDER BY id DESC LIMIT 1""",
            (cid, topic, person["email"]),
        ).fetchone()
        if sent:
            requested.append((sent, _linked(db, cid, topic)))
            continue
        note = (f"{source['name']} referred the {mat} check to you. ERP lists {total:,.0f} ordered units "
                f"across {len(lines)} open lines. {ask} Please return the supporting references. "
                "No new order or schedule change is authorized.")
        table = [["PO", "Line", "Material", "Ordered quantity", "Order date", "ERP promise"],
                 *[[str(v) for v in r] for r in lines]]
        yield person["email"], topic, _cover(person["name"], cid, note), workbook(cid, [table])
    topic = f"Planning recommendation | {mat}"
    if len(requested) != len(inputs) or not re.search(r"\bone[ -]page\b", body, re.I) or not _internal(
        db, source["from_email"], source["name"]
    ):
        return
    if not _already_sent(db, cid, source["from_email"], topic):
        if any(not reply and datetime.now(timezone.utc) < datetime.fromisoformat(sent["timestamp"]).astimezone()
               + timedelta(minutes=10) for sent, reply in requested):
            return
        stock = db.conn.execute(
            """SELECT sum(quantity),max(snapshot_date) FROM stock_batches WHERE material_id=?
               AND snapshot_date=(SELECT max(snapshot_date) FROM stock_batches)""", (mat,),
        ).fetchone()
        if stock[0] is None:
            return
        findings = []
        for sent, reply in requested:
            if reply:
                summary = json.loads(reply["parsed_update_json"] or "{}").get("summary_en") or "Review reply"
                findings.append(f"{reply['name']} (#{reply['id']}): {summary[:310]}")
            else:
                findings.append(f"Input pending on request #{sent['id']}.")
        brief = (f"{mat} | Planning decision\nBook stock on {stock[1]}: {stock[0]:,.0f}. "
                 f"{total:,.0f} ordered across {len(lines)} open lines. Earliest ERP promise: {lines[0]['promised_date']}. "
                 "Open quantities may overlap receipts. Do not count them as free stock.\n\n" + "\n\n".join(findings)
                 + "\n\nOption A: protect existing confirmed dates and verify net demand first. "
                 "Option B: seek an allocation only for a verified shortfall with a required FOB date.\n\n"
                 "Recommendation: retain existing dates. Do not request incremental volume until planning and "
                 "buyer evidence establish the shortfall. No additional orders authorized.")
        yield source["from_email"], topic, _cover(source["name"], cid, (
            f"Here is the requested {mat} recommendation. I recommend retaining existing dates and "
            "verifying the net shortfall before approaching the supplier for any additional volume."
        )), render_pdf("Planning recommendation", cid, brief)
    exec_reply = _linked(db, cid, topic)
    if exec_reply:
        planner = _named(db, exec_reply["body"] or "", "logistics|planning")
        net_topic = f"Net position and plant impact | {mat}"
        if (planner and re.search(r"\b(?:shipment reality|plant impact|net position|one place)\b", exec_reply["body"] or "", re.I)
                and not _already_sent(db, cid, planner["email"], net_topic)):
            note = (f"{exec_reply['name']} requested the {mat} plant impact and net position in one place (#{exec_reply['id']}). "
                    "Could you combine current usable stock, booked inbound shipment ETAs and weekly build demand into one "
                    "date-by-date net position showing the earliest uncovered date and unit shortfall if any? "
                    "No additional order or schedule change is authorized.")
            yield planner["email"], net_topic, _cover(planner["name"], cid, note), None


def next_handoffs(db: TaktDB, case: sqlite3.Row) -> Iterator[Review]:
    cid, sid = case["case_id"], case["supplier_id"]
    if cid.startswith("line_stop:"):
        prior = db.conn.execute(
            """SELECT t.id,t.timestamp,p.promised_date FROM email_threads t JOIN purchase_orders p
               ON p.supplier_id=? AND p.material_id=? AND p.po_number=? AND p.status='open'
               WHERE t.case_id=? AND t.direction='outbound' AND t.subject LIKE 'Contingency review |%'
               ORDER BY t.id DESC LIMIT 1""",
            (sid, case["material_id"], case["po_number"], cid),
        ).fetchone()
        if (not prior or not prior["promised_date"] or not case["days_of_cover_true"]
                or datetime.now(timezone.utc) < datetime.fromisoformat(prior["timestamp"]).astimezone()
                + timedelta(minutes=10)):
            return
        planners = [r for r in db.conn.execute("SELECT * FROM contacts WHERE lower(role) LIKE '%logistics%planner%'")
                    if _internal(db, r["email"], r["name"])]
        subject = f"Receiving window | {case['material_id']} | PO {case['po_number']}"
        last_id = db.conn.execute("SELECT max(id) FROM email_threads WHERE case_id=?", (cid,)).fetchone()[0]
        if len(planners) == 1 and not _already_sent(db, cid, planners[0]["email"], subject) and prior["id"] == last_id:
            planner = planners[0]
            note = (f"{case['material_id']} has {case['days_of_cover_true']:.2f} production days of usable cover. "
                    f"PO {case['po_number']} is promised for {prior['promised_date']}. Can you verify the inbound "
                    "slot and first usable shift against the plant calendar, including any weekend operation? "
                    "Please identify the earliest uncovered shift if there is one. No booking change requested.")
            yield planner["email"], subject, _cover(planner["name"], cid, note), None
            return
        reply = _linked(db, cid, subject)
        ref_topic = f"Shipment reference | {case['material_id']} | PO {case['po_number']}"
        if (len(planners) == 1 and reply and reply["from_email"].lower() == planners[0]["email"].lower()
                and re.search(r"shipment|carrier|reference|awb|container|truck|booking", reply["body"], re.I)
                and not _already_sent(db, cid, planners[0]["email"], ref_topic)):
            ship = db.conn.execute(
                """SELECT shipment_id,reference,status,eta FROM shipments
                   WHERE supplier_id=? AND instr(coalesce(po_numbers,''),?)>0 ORDER BY eta LIMIT 1""",
                (sid, case["po_number"]),
            ).fetchone()
            stock = db.conn.execute(
                """SELECT sum(quantity) FROM stock_batches WHERE material_id=?
                   AND snapshot_date=(SELECT max(snapshot_date) FROM stock_batches)""",
                (case["material_id"],),
            ).fetchone()
            if ship:
                book = f" Current book stock is {stock[0]:,.0f} units." if stock and stock[0] is not None else ""
                note = (f"Shipment {ship['shipment_id']} (reference {ship['reference'] or 'none'}, "
                        f"status {ship['status']}, ETA {ship['eta']}) is booked against PO {case['po_number']}.{book} "
                        "This is a booked shipment reference only, not a plant receipt or usable-shift confirmation. "
                        "Please confirm the receiving slot and whether any prior shift remains uncovered.")
                yield planners[0]["email"], ref_topic, _cover(planners[0]["name"], cid, note), None
    elif cid.startswith("lead_time_shock:"):
        yield from _planning(db, case)
    elif cid.startswith("ld_claim:"):
        source = _linked(db, cid, "Internal evidence review |")
        if not source or "head of procurement" not in str(source["role"]).lower():
            return
        person = _named(db, source["body"], "buyer")
        ref = re.search(r"\bPO (\d+)\b", source["subject"])
        if (not ref or not person or person["email"].lower() != case["draft_to"].lower()
                or not re.search(r"waiver|exception", source["body"], re.I)):
            return
        order = db.conn.execute(
            """SELECT s.name FROM purchase_orders p JOIN suppliers s USING(supplier_id)
               WHERE p.supplier_id=? AND p.po_number=? AND p.status='delivered' LIMIT 1""", (sid, ref[1]),
        ).fetchone()
        topic = f"Buyer waiver check | PO {ref[1]}"
        if order and not _already_sent(db, cid, person["email"], topic):
            note = (f"{source['name']} referred PO {ref[1]} ({order['name']}) to you. "
                    "Could you check the buyer correspondence for a documented exception or waiver, "
                    "provide the dated reference or confirm none was located, and identify the claim reviewer? "
                    "We are keeping this distinct from renewal terms. No offset is authorized.")
            yield person["email"], topic, _cover(person["name"], cid, note), None
    elif cid.startswith("delivery_slip:"):
        source = _linked(db, cid, "Alternate capacity check |")
        if (not source or "buyer" not in str(source["role"]).lower()
                or not re.search(r"ask (?:them|the supplier) directly", source["body"], re.I)):
            return
        rows = db.conn.execute(
            """SELECT DISTINCT s.supplier_id,s.name,s.contact_name,s.contact_email,p.material_id
               FROM purchase_orders p JOIN supplier_components sc ON sc.component_id=p.material_id
               JOIN suppliers s ON s.supplier_id=sc.supplier_id AND s.supplier_id<>p.supplier_id
               WHERE p.supplier_id=? AND p.status='open' AND p.buyer=? AND s.status='active'
                 AND s.qualification_status='qualified' AND julianday(p.promised_date)-julianday(p.requested_date)>=7
               ORDER BY p.material_id""", (sid, source["name"]),
        ).fetchall()
        choices = [r for r in rows if re.search(rf"\b{re.escape(r['name'].split()[0])}\b", source["body"], re.I)]
        if len({r["supplier_id"] for r in choices}) != 1:
            return
        vendor = choices[0]
        address, name = vendor["contact_email"], vendor["contact_name"]
        materials = ", ".join(r["material_id"] for r in choices)
        topic = f"Stock availability | {materials}"
        if (name and address and recipient_identity(db, address) == (name, False)
                and not _already_sent(db, cid, address, topic)):
            note = (f"Could you confirm immediately available finished stock or uncommitted allocation for "
                    f"{materials}? For each part, please give firm quantity, earliest plant arrival, "
                    "incremental freight and any approval conditions. Exclude quantities already allocated to "
                    "our open orders. This is an availability enquiry only; please do not book or ship.")
            # A separate conversation must not disclose the incumbent's case ID.
            yield address, topic, _cover(name, cid, note).split("\n\n[Ref:")[0] + f"\n\n{opaque_ref_tag(cid, address)}", None
            return
        alt_reply = _linked(db, cid, topic)
        dec_topic = f"Alternate stock decision | {materials}"
        alt_body = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message)", alt_reply["body"] or "")[0] if alt_reply else ""
        if (alt_reply and _has_stock_substance(alt_body) and _internal(db, source["from_email"], source["name"])
                and not _already_sent(db, cid, source["from_email"], dec_topic)):
            summary = json.loads(alt_reply["parsed_update_json"] or "{}").get("summary_en") or alt_reply["body"][:260]
            note = (f"{vendor['name']} replied to the availability enquiry (#{alt_reply['id']}): {summary} "
                    f"Please decide target quantities, freight approval and required arrival dates for {materials} "
                    "against the delayed orders, or confirm no alternate order is needed.")
            yield source["from_email"], dec_topic, _cover(source["name"], cid, note), None
    elif cid.startswith("price_drift:"):
        reply = _linked(db, cid, "Re: Interim protection for open orders")
        if not reply or not re.search(r"propose to hold|price hold", reply["body"], re.I):
            return
        po, mat = case["po_number"], case["material_id"]
        rows = db.conn.execute(
            """SELECT DISTINCT p.unit_price,p.currency,s.contact_name,s.contact_email,c.annex_prices_json,c.source_file
               FROM purchase_orders p JOIN suppliers s USING(supplier_id) JOIN contract_terms c USING(supplier_id)
               WHERE p.supplier_id=? AND p.po_number=? AND p.material_id=? AND p.status='open' AND s.status='active'""",
            (sid, po, mat),
        ).fetchall()
        if len(rows) != 1:
            return
        price, currency, name, address, annex, path = rows[0]
        topic = f"Counterproposal | PO {po} | {mat}"
        if (not address or not name or reply["from_email"].lower() != address.lower()
                or recipient_identity(db, address) != (name, False)
                or not price or po not in reply["body"] or f"{currency} {price:.2f}" not in reply["body"]):
            return
        if not _already_sent(db, cid, address, topic):
            match = [item for item in json.loads(annex or "[]") if item.get("material_id") == mat
                     and item.get("currency") == currency and item.get("unit_price")]
            if len(match) != 1 or not path:
                return
            base = float(match[0]["unit_price"])
            contract = verified_text(db, sid, path, "contract")
            if base >= price or f"{base:.2f}" not in contract or mat not in contract:
                return
            note = (f"The proposed {currency} {price:.2f} for PO {po} repeats the current order price. "
                    f"Can you instead offer the Annex A baseline of {currency} {base:.2f} per unit for the "
                    f"unbilled {mat} balance without changing dates? Otherwise please identify the written "
                    "authority for the difference and offer a specific rebate. Historical invoices remain "
                    "under separate review. No amendment or waiver is agreed.")
            yield address, topic, _cover(name, cid, note), None
        counter = _linked(db, cid, topic)
        esc_topic = f"Commercial counteroffer | PO {po} | {mat}"
        if counter and counter["from_email"].lower() == address.lower():
            heads = [r for r in db.conn.execute("SELECT name,email FROM contacts WHERE lower(role) LIKE '%head of procurement%'")
                     if _internal(db, r["email"], r["name"])]
            if len(heads) == 1 and not _already_sent(db, cid, heads[0]["email"], esc_topic):
                summary = json.loads(counter["parsed_update_json"] or "{}").get("summary_en") or counter["body"][:260]
                note = (f"{name} replied on PO {po} ({mat}) in #{counter['id']}: {summary} "
                        "Keep this open-order price challenge separate from tooling or historical invoices, "
                        "and confirm the next commercial direction.")
                yield heads[0]["email"], esc_topic, _cover(heads[0]["name"], cid, note), None
            exec_reply = _linked(db, cid, esc_topic)
            annex_topic = f"Annex A confirmation required | PO {po} | {mat}"
            if (exec_reply and re.search(r"\b(?:keep it open|annex\s*a|no concession)\b", exec_reply["body"] or "", re.I)
                    and not _already_sent(db, cid, address, annex_topic)):
                match = [item for item in json.loads(annex or "[]") if item.get("material_id") == mat
                         and item.get("currency") == currency and item.get("unit_price")]
                baseline = f"Annex A baseline ({currency} {float(match[0]['unit_price']):.2f})" if len(match) == 1 else "contracted Annex A baseline"
                note = (f"Following management review (#{exec_reply['id']}), we are keeping the price variance on PO {po} ({mat}) open "
                        f"without concession. Please check your signed {baseline} against the current {currency} {price:.2f} order rate "
                        "and either confirm that baseline in writing or provide the signed amendment authorizing the increase. "
                        "Keep this open-order verification separate from tooling and historical invoices. No amendment or waiver is agreed.")
                yield address, annex_topic, _cover(name, cid, note), None
    elif cid.startswith("ecn_compliance:"):
        _, ecn, _ = cid.split(":")
        mat = case["material_id"]
        tool_reply = _linked(db, cid, f"Tooling alternatives | {ecn} | {mat}")
        rev_topic = f"Tooling review | {ecn} | {mat}"
        heads = [r for r in db.conn.execute("SELECT name,email FROM contacts WHERE lower(role) LIKE '%head of procurement%'")
                 if _internal(db, r["email"], r["name"])]
        if tool_reply and len(heads) == 1 and not _already_sent(db, cid, heads[0]["email"], rev_topic):
            summary = json.loads(tool_reply["parsed_update_json"] or "{}").get("summary_en") or tool_reply["body"][:260]
            note = (f"Supplier tooling response (#{tool_reply['id']}) for {mat} ({ecn}): {summary} "
                    "Obtain recurring Rev. price, capacity ceiling, tooling ownership and a cost cap before "
                    "accepting any volume-share condition. Keep separate from historical price claims.")
            yield heads[0]["email"], rev_topic, _cover(heads[0]["name"], cid, note), None
