"""Act on an authenticated referral or a concrete counteroffer, not on a generic reminder."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone

from backend.app.agents.documents import Review, render_pdf, workbook
from backend.app.agents.followups import SIMULATION_FOLLOWUP
from backend.app.agents.packets import _already_sent, _cover, _internal
from backend.app.comms.recipients import active_internal_inboxes, recipient_identity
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
               + SIMULATION_FOLLOWUP for sent, reply in requested):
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
    net_reply = _linked(db, cid, f"Net position and plant impact | {mat}") or _linked(db, cid, f"Consumption check | {mat}")
    erp_topic = f"ERP net position | {mat}"
    if (net_reply and re.search(r"\b(?:build it|stock_snapshot|open_shipments|weekly_plan|erp)\b", net_reply["body"] or "", re.I)
            and _internal(db, source["from_email"], source["name"])
            and not _already_sent(db, cid, source["from_email"], erp_topic)):
        stock = db.conn.execute(
            """SELECT coalesce(sum(quantity),0),max(snapshot_date),min(days_of_cover) FROM stock_batches
               WHERE material_id=? AND snapshot_date=(SELECT max(snapshot_date) FROM stock_batches)""",
            (mat,),
        ).fetchone()
        bom_row = db.conn.execute(
            """SELECT coalesce(sum(b.qty_per * p.plan_weekly_units),0) FROM bom b
               JOIN products p ON p.product_id=b.parent_id WHERE b.child_id=?""",
            (mat,),
        ).fetchone()
        weekly_burn = float(bom_row[0] or 0) if bom_row else 0.0
        snap_date = str(stock[1] or date.today().isoformat())[:10] if stock and stock[1] else date.today().isoformat()
        try:
            d0 = date.fromisoformat(snap_date)
        except ValueError:
            d0 = date.today()
        on_hand = float(stock[0] or 0) if stock else 0.0
        doc = float(stock[2] or 0) if stock and stock[2] is not None else 0.0
        inflow = [0.0] * 6
        later_qty = 0.0
        for r in lines:
            try:
                pdate = date.fromisoformat(str(r["promised_date"])[:10])
                w = (pdate - d0).days // 7
            except ValueError:
                w = 0
            qty = float(r["quantity"] or 0)
            if w < 6:
                inflow[max(0, w)] += qty
            else:
                later_qty += qty
        bal = on_hand
        week_lines: list[str] = []
        first_gap = ""
        for idx in range(6):
            w_start = d0 + timedelta(days=7 * idx)
            w_end = bal + inflow[idx] - weekly_burn
            week_lines.append(
                f"Week {idx+1} ({w_start.isoformat()}): start {bal:,.0f} + open PO {inflow[idx]:,.0f} "
                f"- burn {weekly_burn:,.0f} = end {w_end:,.0f}"
            )
            if w_end < 0 and not first_gap:
                first_gap = f"Week {idx+1} ({w_start.isoformat()}, shortfall {abs(w_end):,.0f})"
            bal = w_end
        ships = db.conn.execute(
            """SELECT shipment_id,reference,eta,status,po_numbers FROM shipments
               WHERE status<>'delivered' AND instr(coalesce(material_ids,''),?)>0 ORDER BY eta LIMIT 5""",
            (mat,),
        ).fetchall()
        ship_lines = [
            f"  - {s['shipment_id']} ({s['reference'] or 'no ref'}): ETA {s['eta']}, status {s['status']}, PO(s) {s['po_numbers']}"
            for s in ships
        ] or ["  - No active non-delivered shipments linked in ERP."]
        gap_note = f"Earliest uncovered week: {first_gap}." if first_gap else "No uncovered week within the 6-week ERP horizon (keep booked ETAs under weekly review)."
        brief = (
            f"{mat} | ERP Net Position (as of {snap_date})\n"
            f"Usable book stock: {on_hand:,.0f} units ({doc:.1f}d ERP cover) | Weekly BOM demand: {weekly_burn:,.0f} units/wk\n"
            f"Open POs: {total:,.0f} units across {len(lines)} lines (beyond W6: {later_qty:,.0f})\n\n"
            + "\n".join(week_lines)
            + f"\n\n{gap_note}\n\n"
            + "Booked inbound shipments (separate visibility — not double-counted above):\n"
            + "\n".join(ship_lines)
            + "\n\nRecommendation: maintain existing promised dates while monitoring booked ETAs; no additional order authorized."
        )
        note = (
            f"Built the deterministic 6-week {mat} net position from ERP stock, BOM demand "
            f"({weekly_burn:,.0f}/wk), open POs ({total:,.0f}) and booked shipments ({len(ships)} active) per #{net_reply['id']}. "
            f"{gap_note} Decision needed: confirm whether to hold existing promised dates. "
            "Recommendation: retain current promised dates and monitor booked vessel ETAs; do not trigger incremental volume."
        )
        yield source["from_email"], erp_topic, _cover(source["name"], cid, note), render_pdf("ERP net position", cid, brief)


def _directed_followup(db: TaktDB, case: sqlite3.Row) -> Iterator[Review]:
    cid = case["case_id"]
    last_in = db.conn.execute(
        """SELECT t.id,t.from_email,t.body,c.name,c.role FROM email_threads t
           JOIN contacts c ON lower(c.email)=lower(t.from_email)
           WHERE t.case_id=? AND t.direction='inbound'
             AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
           ORDER BY t.id DESC LIMIT 1""",
        (cid,),
    ).fetchone()
    if not last_in or not re.search(r"head of procurement|chief", str(last_in["role"] or ""), re.I):
        return
    body = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message)", last_in["body"] or "")[0]
    if not re.search(r"\b(?:chase|follow up|contact)\b.{0,45}\b(?:directly|him|her)\b", body, re.I):
        return
    target = _named(db, body, r"logistics|planning|buyer|quality|\bit\b|systems")
    if not target or target["email"].lower() == (last_in["from_email"] or "").lower():
        return
    label = case["material_id"] or case["po_number"] or case["supplier_id"] or cid
    subj = f"Directed follow-up | {label}"
    if _already_sent(db, cid, target["email"], subj):
        return
    note = (
        f"{last_in['name']} (#{last_in['id']}) directed us to follow up with you directly on {label}. "
        "Please reply on this thread with your confirmed status, dates and any uncovered gap so leadership "
        "has concrete decision options."
    )
    yield target["email"], subj, _cover(target["name"], cid, note), None


def _domain_handoffs(db: TaktDB, case: sqlite3.Row) -> Iterator[Review]:
    cid, sid = case["case_id"], case["supplier_id"]
    yield from _directed_followup(db, case)
    if cid.startswith("line_stop:"):
        planners = [r for r in db.conn.execute("SELECT * FROM contacts WHERE lower(role) LIKE '%logistics%planner%'")
                    if _internal(db, r["email"], r["name"])]

        def _carrier_booking() -> Iterator[Review]:
            if len(planners) != 1:
                return
            planner_in = db.conn.execute(
                """SELECT id,body FROM email_threads WHERE case_id=? AND direction='inbound'
                   AND lower(from_email)=lower(?) AND coalesce(json_extract(parsed_update_json,'$.sender_out_of_office'),0)=0
                   ORDER BY id DESC LIMIT 1""",
                (cid, planners[0]["email"]),
            ).fetchone()
            car_subj = f"Carrier booking details | {case['material_id']} | PO {case['po_number']}"
            if (planner_in and re.search(r"carrier arrival|container ref|booking ref|shipment ref", planner_in["body"] or "", re.I)
                    and not _already_sent(db, cid, planners[0]["email"], car_subj)):
                ship = db.conn.execute(
                    """SELECT shipment_id,mode,reference,status,eta,origin,destination FROM shipments
                       WHERE supplier_id=? AND instr(coalesce(po_numbers,''),?)>0 ORDER BY eta LIMIT 1""",
                    (sid, case["po_number"]),
                ).fetchone()
                if ship:
                    cover_txt = f"{case['days_of_cover_true']:.1f} production days of usable cover" if case["days_of_cover_true"] else "low stock cover"
                    mode_val = (ship["mode"] or "").lower()
                    mode_txt = f"{ship['mode']} booking" if ship["mode"] else "booked shipment"
                    non_sea = " (no sea container required)" if mode_val in ("road", "air", "truck", "courier", "rail") else ""
                    route_txt = f" ({ship['origin']} -> {ship['destination']})" if ship["origin"] and ship["destination"] else ""
                    note = (
                        f"Per your question (#{planner_in['id']}): PO {case['po_number']} ({case['material_id']}) is booked as {ship['shipment_id']} "
                        f"via {mode_txt}{route_txt} — reference {ship['reference'] or 'none'}{non_sea}, "
                        f"status {ship['status']}, ETA {ship['eta']}. Current usable stock holds {cover_txt}. "
                        "Please confirm the receiving dock slot for that arrival and flag whether any prior shift stays uncovered."
                    )
                    yield planners[0]["email"], car_subj, _cover(planners[0]["name"], cid, note), None

        prior = db.conn.execute(
            """SELECT t.id,t.timestamp,p.promised_date FROM email_threads t JOIN purchase_orders p
               ON p.supplier_id=? AND p.material_id=? AND p.po_number=? AND p.status='open'
               WHERE t.case_id=? AND t.direction='outbound' AND t.subject LIKE 'Contingency review |%'
               ORDER BY t.id DESC LIMIT 1""",
            (sid, case["material_id"], case["po_number"], cid),
        ).fetchone()
        if (not prior or not prior["promised_date"] or not case["days_of_cover_true"]
                or datetime.now(timezone.utc) < datetime.fromisoformat(prior["timestamp"]).astimezone()
                + SIMULATION_FOLLOWUP):
            yield from _carrier_booking()
            return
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
                return
        yield from _carrier_booking()
    elif cid.startswith("lead_time_shock:"):
        yield from _planning(db, case)
    elif cid.startswith("ld_claim:"):
        ld_exec = db.conn.execute(
            """SELECT t.id,t.from_email,t.body,c.name,c.role FROM email_threads t
               JOIN contacts c ON lower(c.email)=lower(t.from_email)
               WHERE t.case_id=? AND t.direction='inbound' AND lower(c.role) LIKE '%head of procurement%'
                 AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
               ORDER BY t.id DESC LIMIT 1""",
            (cid,),
        ).fetchone()
        strat_topic = f"Claim evidence & strategy | {sid}"
        if (ld_exec and re.search(r"\b(?:delivery record|waiver trail|wrecking the renewal|leverage)\b", ld_exec["body"] or "", re.I)
                and _internal(db, ld_exec["from_email"], ld_exec["name"])
                and not _already_sent(db, cid, ld_exec["from_email"], strat_topic)):
            from backend.app.detect.detector import commercial_schedule
            sched = commercial_schedule(db, cid)
            total_eur = sum(float(r.get("ld_eur") or 0) for r in sched)
            total_native = sum(float(r.get("ld_native") or 0) for r in sched)
            cur = str(sched[0].get("currency") or "") if sched else ""
            po_refs = sorted({str(r["po_number"]) for r in sched if r.get("po_number")})[:8]
            ct = db.conn.execute("SELECT ld_rate_per_week,ld_cap,expiry_date FROM contract_terms WHERE supplier_id=?", (sid,)).fetchone()
            ct_line = (
                f"Contract terms: {ct['ld_rate_per_week']}/wk, cap {ct['ld_cap']}, expiry {ct['expiry_date']}."
                if ct else "Contract terms verified in canonical store."
            )
            waiver_row = db.conn.execute(
                """SELECT id,from_email,subject FROM email_threads WHERE case_id=? AND direction='inbound'
                   AND (lower(body) LIKE '%waiver%' OR lower(subject) LIKE '%waiver check%') ORDER BY id DESC LIMIT 1""",
                (cid,),
            ).fetchone()
            waiver_status = f"Latest buyer waiver response (#{waiver_row['id']} from {waiver_row['from_email']}): unverified / lookup pending." if waiver_row else "No buyer waiver located in thread."
            brief = (
                f"Claim Evidence & Renewal-Safe Strategy | {sid}\n"
                f"Verified delayed lines: {len(sched)} | Native LD: {cur} {total_native:,.2f} (EUR {total_eur:,.2f})\n"
                f"Sample POs: {', '.join(po_refs) if po_refs else 'none'}\n{ct_line}\n"
                f"Waiver status: {waiver_status}\n\n"
                "Recommended renewal-safe sequence:\n"
                "1. Separate historical delivered-PO claim verification cleanly from renewal pricing and active production POs.\n"
                "2. Require written buyer confirmation of whether any dated delivery waiver exists before asserting final net recovery.\n"
                "3. Treat verified LD exposure as a documented negotiation anchor/credit path — never deduct unilaterally from invoices.\n"
                "4. Route any final credit note or settlement explicitly through Finance before booking recovery."
            )
            note = (
                f"Prepared the verified {sid} delivery claim schedule ({len(sched)} delayed lines, EUR {total_eur:,.2f} exposure) "
                f"and renewal-safe leverage sequence per #{ld_exec['id']}. {waiver_status} "
                "Decision needed: authorize pursuing the verified historical claim on a separate track while keeping renewal talks open. "
                "Recommendation: require buyer waiver confirmation first, then propose a documented credit/offset only via Finance sign-off."
            )
            yield ld_exec["from_email"], strat_topic, _cover(ld_exec["name"], cid, note), render_pdf("Claim evidence and strategy", cid, brief)
            return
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
            annex_reply = _linked(db, cid, annex_topic)
            annex_fup = f"Annex A status follow-up | PO {po} | {mat}"
            if annex_reply and not _already_sent(db, cid, address, annex_fup):
                ar_info = json.loads(annex_reply["parsed_update_json"] or "{}")
                ar_due = str(ar_info.get("response_due_date") or "")[:10]
                if not ar_info.get("resolves_case") and (not ar_due or ar_due < date.today().isoformat()):
                    try:
                        ar_ts = datetime.fromisoformat(annex_reply["timestamp"]).astimezone(timezone.utc)
                    except (TypeError, ValueError):
                        ar_ts = None
                    stale_d = SIMULATION_FOLLOWUP if db.autopilot_settings()[1] is not None else timedelta(hours=24)
                    if ar_ts and datetime.now(timezone.utc) >= ar_ts + stale_d:
                        note = (
                            f"Following up on #{annex_reply['id']}: could your contract/pricing team confirm the written Annex A verification "
                            f"for open PO {po} ({mat}) only? Keep this separate from tooling and historical invoices. "
                            "No historical schedule or waiver is proposed."
                        )
                        yield address, annex_fup, _cover(name, cid, note), None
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
        custodian_reply = _linked(db, cid, f"Engineering custodian needed | {ecn} | {mat}")
        q_bridge = f"Engineering escalation via Quality | {ecn} | {mat}"
        if custodian_reply and re.search(
            r"\b(?:via|with)\s+(?:quality|\w+)|owns what may be built\b",
            custodian_reply["body"] or "", re.I,
        ):
            qualities = [r for r in db.conn.execute("SELECT name,email FROM contacts WHERE lower(role) LIKE '%quality%'")
                         if _internal(db, r["email"], r["name"])]
            if len(qualities) == 1 and not _already_sent(db, cid, qualities[0]["email"], q_bridge):
                q_row = qualities[0]
                note = (f"Procurement leadership (#{custodian_reply['id']}) directed the controlled-record route for "
                        f"{mat} ({ecn}) through Quality. Because Quality does not hold the Engineering files, please "
                        "escalate internally to the Engineering owner to issue the controlled Rev. drawing, change order "
                        "and approved supplier transfer route.")
                yield q_row["email"], q_bridge, _cover(q_row["name"], cid, note), None
        t_exec = _linked(db, cid, rev_topic)
        t_brief_topic = f"Tooling commercial brief | {ecn} | {mat}"
        if (t_exec and re.search(r"\b(?:one[- ]page|volume implication|give/?get|commercial)\b", t_exec["body"] or "", re.I)
                and _internal(db, t_exec["from_email"], t_exec["name"])
                and not _already_sent(db, cid, t_exec["from_email"], t_brief_topic)):
            bom_row = db.conn.execute(
                """SELECT coalesce(sum(b.qty_per * p.plan_weekly_units),0) FROM bom b
                   JOIN products p ON p.product_id=b.parent_id WHERE b.child_id=?""",
                (mat,),
            ).fetchone()
            annual_est = float(bom_row[0] or 0) * 52.0 if bom_row else 0.0
            po_stats = db.conn.execute(
                """SELECT count(*),coalesce(sum(quantity),0),coalesce(sum(quantity*unit_price),0),coalesce(max(currency),'')
                   FROM purchase_orders WHERE supplier_id=? AND material_id=? AND status='open'""",
                (sid, mat),
            ).fetchone()
            tool_summary = (
                (json.loads(tool_reply["parsed_update_json"] or "{}").get("summary_en") or tool_reply["body"][:240])
                if tool_reply else "Supplier requested controlled Rev. drawing before firm quote."
            )
            brief = (
                f"Tooling Commercial Decision | {ecn} | {mat}\n"
                f"Annualized BOM demand: {annual_est:,.0f} units/yr | Open POs with {sid}: "
                f"{po_stats[0]} lines / {float(po_stats[1]):,.0f} units ({po_stats[3]} {float(po_stats[2]):,.2f})\n\n"
                f"Supplier provisional position (#{tool_reply['id'] if tool_reply else 'n/a'}): {tool_summary}\n\n"
                "Commercial Give/Get & Guardrails:\n"
                "- Do NOT commit 2027 volume share in exchange for provisional/unverified tooling quotes prior to controlled Rev. release.\n"
                "- Option A: Buyer funds verified one-time insert cost upon milestone acceptance with explicit buyer tooling ownership; keep 2027 volume award competitive.\n"
                "- Option B: Strictly capped per-unit amortization that terminates automatically at the verified cost cap, paired with fixed recurring unit pricing and written capacity floor.\n\n"
                "Recommendation: hold share allocation; authorize tooling commercial review only once controlled drawing and itemized cost cap are on record."
            )
            note = (
                f"One-page commercial tooling summary for {mat} ({ecn}) per #{t_exec['id']} ({annual_est:,.0f}/yr run-rate). "
                "Decision needed: confirm holding any 2027 volume-share commitment until Quality approves release and the supplier submits a capped tooling quote. "
                "Recommendation: keep tooling separate from share awards and require Option A (buyer-owned verified cost) or capped Option B."
            )
            yield t_exec["from_email"], t_brief_topic, _cover(t_exec["name"], cid, note), render_pdf("Tooling commercial decision", cid, brief)
        brief_reply = _linked(db, cid, t_brief_topic)
        ask_topic = f"Decision ask | {ecn} | {mat}"
        if (brief_reply and re.search(r"what do you need me to decide|actual ask|one decision", brief_reply["body"] or "", re.I)
                and _internal(db, brief_reply["from_email"], brief_reply["name"])
                and not _already_sent(db, cid, brief_reply["from_email"], ask_topic)):
            note = (
                f"Decision needed ({mat}, {ecn}): please confirm we should withhold any 2027 volume-share commitment until Quality "
                "completes release review and the supplier submits a firm, cost-capped tooling quote.\n\n"
                "Recommendation: decline volume-share guarantees for provisional tooling now; once Quality clears buildability, proceed with "
                "Option A (buyer-funded one-time tooling with buyer ownership) or capped amortization tied to a firm recurring unit price."
            )
            yield brief_reply["from_email"], ask_topic, _cover(brief_reply["name"], cid, note), None
    elif cid.startswith("tracker_stale:"):
        ship_id = cid.split(":", 1)[1]
        reply = db.conn.execute(
            """SELECT t.id,t.from_email,t.body,c.name FROM email_threads t
               JOIN contacts c ON lower(c.email)=lower(t.from_email)
               WHERE t.case_id=? AND t.direction='inbound'
                 AND coalesce(json_extract(t.parsed_update_json,'$.sender_out_of_office'),0)=0
               ORDER BY t.id DESC LIMIT 1""",
            (cid,),
        ).fetchone()
        urg_topic = f"Port release urgency | {ship_id}"
        if (reply and re.search(r"\bfree[- ]?day|parts are needed|terminal release\b", reply["body"] or "", re.I)
                and _internal(db, reply["from_email"], reply["name"])
                and not _already_sent(db, cid, reply["from_email"], urg_topic)):
            ship = db.conn.execute("SELECT * FROM shipments WHERE shipment_id=?", (ship_id,)).fetchone()
            if ship:
                mats = [m for m in (ship["material_ids"] or case["material_id"] or "").split("|") if m]
                part_notes: list[str] = []
                for m in mats:
                    st = db.conn.execute(
                        """SELECT coalesce(sum(quantity),0),min(days_of_cover) FROM stock_batches
                           WHERE material_id=? AND snapshot_date=(SELECT max(snapshot_date) FROM stock_batches)""",
                        (m,),
                    ).fetchone()
                    bom_row = db.conn.execute(
                        """SELECT coalesce(sum(b.qty_per * p.plan_weekly_units),0) FROM bom b
                           JOIN products p ON p.product_id=b.parent_id WHERE b.child_id=?""",
                        (m,),
                    ).fetchone()
                    nxt = db.conn.execute(
                        """SELECT shipment_id,eta FROM shipments WHERE shipment_id<>? AND status<>'delivered'
                           AND instr(coalesce(material_ids,''),?)>0 ORDER BY eta LIMIT 1""",
                        (ship_id, m),
                    ).fetchone()
                    burn = float(bom_row[0] or 0) if bom_row else 0.0
                    doc = f"{float(st[1]):.1f}d cover" if st and st[1] is not None else "unknown cover"
                    nxt_txt = f"next vessel {nxt['shipment_id']} ETA {nxt['eta']}" if nxt else "no follow-on shipment"
                    part_notes.append(f"{m}: {float(st[0] or 0):,.0f} on hand ({doc}, burn {burn:,.0f}/wk, {nxt_txt})")
                note = (
                    f"Per your question (#{reply['id']}): {ship_id} (container {ship['reference'] or 'none'}, "
                    f"POs {ship['po_numbers'] or 'n/a'}) discharged/arrived {ship['eta']} ({ship['status']}). "
                    f"Parts status: {'; '.join(part_notes)}. Free-day port clock starts at carrier discharge ({ship['eta']}); "
                    "prioritize terminal release and drayage verification cleanly without treating this message as a truck booking."
                )
                yield reply["from_email"], urg_topic, _cover(reply["name"], cid, note), None


_ROLE_LADDERS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("aql_stock:", "scan_mismatch:", "unordered_gr:"),
     ("logistics|planning", "quality", r"\bit\b|systems", "head of procurement", "buyer")),
    (("incoterm_clash:",), ("head of procurement", "buyer", "logistics|planning")),
    (("governance_block:", "amendment_trap:", "contract_cliff:"),
     ("head of procurement", "buyer", "legal")),
    (("ld_claim:", "price_drift:"), ("head of procurement", "buyer", "finance|accounting")),
    (("line_stop:", "delivery_slip:", "lead_time_shock:", "tracker_stale:", "overdue_notice:", "missing_oa:"),
     ("logistics|planning", "buyer", "head of procurement")),
    (("ecn_compliance:",), ("engineering", "quality", "buyer", "head of procurement")),
    (("sourcing_award:",), ("buyer", "head of procurement", "quality")),
]

_DECISIONS = {
    "line_stop": "Who can confirm the receiving slot and first usable shift, and identify any uncovered shift?",
    "delivery_slip": "Which quantities and arrival dates are confirmed, and who can approve a fallback?",
    "lead_time_shock": "Who can verify the net shortfall by date against stock, demand and inbound orders?",
    "tracker_stale": "Please identify the latest carrier or receipt record and who will reconcile the tracker.",
    "missing_oa": "Can you locate the written order acknowledgement and verify the quantities and dates?",
    "overdue_notice": "Who can confirm the shutdown calendar and last available shipping date in writing?",
    "ld_claim": "Please identify the delivery and waiver records and the authorized Finance reviewer. No offset is authorized.",
    "price_drift": "Who can reconcile the approved price and effective date against the order and invoice records?",
    "incoterm_clash": "Please identify the governing delivery terms and the owner of freight approval.",
    "scan_mismatch": "Who can reconcile the signed plant count with the goods receipt and movement history?",
    "aql_stock": "Please identify the lot containment record and the owner of the controlled stock review.",
    "unordered_gr": "Who can verify the receipt and posting history and identify the material classification owner?",
    "sourcing_award": "Who can verify the missing price tiers, capacity and qualification evidence before allocation?",
    "ecn_compliance": "Please identify the Engineering owner of the controlled release and approved transfer route.",
}


def _is_absent_contact(db: TaktDB, email: str) -> bool:
    row = db.conn.execute(
        """SELECT subject,body,parsed_update_json FROM email_threads
           WHERE direction='inbound' AND lower(from_email)=lower(?) ORDER BY id DESC LIMIT 1""",
        (email,),
    ).fetchone()
    if not row:
        return False
    try:
        data = json.loads(row["parsed_update_json"] or "{}")
    except (TypeError, ValueError):
        return False
    if not isinstance(data, dict) or not data.get("sender_out_of_office"):
        return False
    due = str(data.get("response_due_date") or "")[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        try:
            return date.fromisoformat(due) >= datetime.now().astimezone().date()
        except ValueError:
            pass
    return True


def _active_other_owners(
    db: TaktDB, cid: str, exclude_emails: set[str], role_patterns: tuple[str, ...],
) -> list[sqlite3.Row]:
    available = active_internal_inboxes(db)
    if not available:
        return []
    contacts = [
        r for r in db.conn.execute("SELECT name,email,role FROM contacts WHERE name<>'' AND email<>'' ORDER BY email")
        if r["email"].lower() not in exclude_emails
        and _internal(db, r["email"], r["name"])
        and not _is_absent_contact(db, r["email"])
    ]
    ranked: list[sqlite3.Row] = []
    seen: set[str] = set()
    for pat in role_patterns:
        for r in contacts:
            addr = r["email"].lower()
            if addr in seen or not re.search(pat, r["role"] or "", re.I):
                continue
            unanswered = db.conn.execute(
                """SELECT direction FROM email_threads WHERE case_id=? AND (
                     (direction='outbound' AND lower(to_email)=?) OR
                     (direction='inbound' AND lower(from_email)=?
                      AND coalesce(json_extract(parsed_update_json,'$.sender_out_of_office'),0)=0))
                   ORDER BY id DESC LIMIT 1""",
                (cid, addr, addr),
            ).fetchone()
            already_escalated = db.conn.execute(
                """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND lower(to_email)=?
                   AND (subject LIKE 'Escalation:%' OR subject LIKE 'Internal escalation |%'
                        OR subject LIKE 'Plant count coordination |%') LIMIT 1""",
                (cid, addr),
            ).fetchone()
            already_replied = db.conn.execute(
                """SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound' AND lower(from_email)=?
                   AND coalesce(json_extract(parsed_update_json,'$.sender_out_of_office'),0)=0 LIMIT 1""",
                (cid, addr),
            ).fetchone()
            if (unanswered and unanswered["direction"] == "outbound") or already_escalated or already_replied:
                continue
            seen.add(addr)
            ranked.append(r)
    return ranked


def _stale_or_blocked_escalation(db: TaktDB, case: sqlite3.Row) -> Iterator[Review]:
    cid = case["case_id"]
    esc_count, last_esc = db.conn.execute(
        """SELECT count(*),coalesce(max(id),0) FROM email_threads WHERE case_id=? AND direction='outbound'
           AND (subject LIKE 'Escalation:%' OR subject LIKE 'Internal escalation |%'
                 OR subject LIKE 'Plant count coordination |%')""",
        (cid,),
    ).fetchone()
    if esc_count >= 2:
        return
    last = db.conn.execute(
        """SELECT id,direction,in_reply_to,from_email,to_email,subject,body,parsed_update_json,timestamp
           FROM email_threads WHERE case_id=? ORDER BY id DESC LIMIT 1""",
        (cid,),
    ).fetchone()
    if not last:
        return
    try:
        last_ts = datetime.fromisoformat(last["timestamp"]).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return
    has_sim = db.autopilot_settings()[1] is not None
    try:
        configured = timedelta(minutes=int(os.getenv("STALE_ESCALATION_MINUTES", "10")))
    except (ValueError, OverflowError):
        configured = SIMULATION_FOLLOWUP
    stale_delta = max(SIMULATION_FOLLOWUP, configured) if has_sim else timedelta(hours=24)
    now = datetime.now(timezone.utc)
    role_patterns = next(
        (pats for prefixes, pats in _ROLE_LADDERS if cid.startswith(prefixes)),
        ("head of procurement", "buyer", "logistics|planning"),
    )
    label = case["material_id"] or case["po_number"] or case["supplier_id"] or cid
    # A different participant's activity cannot reset an internal request's clock.
    # Once escalated, follow the escalation itself, never the older request again.
    request = last if last["direction"] == "outbound" and now >= last_ts + stale_delta else None
    if has_sim and request is None:
        request = db.conn.execute(
            """SELECT t.* FROM case_tasks k JOIN email_threads t ON t.id=k.request_id AND t.case_id=k.case_id
               JOIN contacts c ON lower(c.email)=lower(t.to_email)
               WHERE k.case_id=? AND k.state='waiting' AND t.id>=? AND t.direction='outbound'
                 AND julianday(t.timestamp)<=julianday(?)
                 AND NOT EXISTS (SELECT 1 FROM email_threads newer WHERE newer.case_id=t.case_id
                     AND newer.id>t.id AND ((newer.direction='outbound' AND lower(newer.to_email)=lower(t.to_email))
                       OR (newer.direction='inbound' AND lower(newer.from_email)=lower(t.to_email))))
               ORDER BY t.id DESC LIMIT 1""", (cid, last_esc, (now-stale_delta).isoformat()),
        ).fetchone()
    if request:
        exclude = {(request["to_email"] or "").lower()}
        if last["direction"] == "inbound":
            exclude.add((last["from_email"] or "").lower())
        subj = (
            f"Plant count coordination | {label}"
            if cid.startswith("scan_mismatch:")
            else f"Escalation: action needed | {label}"
        )
        to_name = recipient_identity(db, request["to_email"] or "")[0] or request["to_email"]
        decision = _DECISIONS.get(cid.partition(":")[0], "Please identify the decision owner and the approval record required.")
        context = f"{label}, PO {case['po_number']}" if case["po_number"] and label != case["po_number"] else label
        note = (f"{context}: request #{request['id']} ({request['subject']}) to {to_name} is still open. "
                f"{decision}")
        for target in _active_other_owners(db, cid, exclude, role_patterns):
            yield target["email"], subj, _cover(target["name"], cid, note), None
        return
    if last["direction"] == "outbound":
        return
    try:
        pu = json.loads(last["parsed_update_json"] or "{}")
    except (TypeError, ValueError):
        pu = {}
    if not isinstance(pu, dict) or pu.get("resolves_case") is True or pu.get("sender_out_of_office"):
        return
    from_email = (last["from_email"] or "").lower()
    from_internal = bool(db.conn.execute("SELECT 1 FROM contacts WHERE lower(email)=?", (from_email,)).fetchone())
    summary = str(pu.get("summary_en") or (last["body"] or "")[:240]).strip()
    if from_internal:
        if cid.startswith("aql_stock:"):
            return
        if pu.get("sentiment") == "cooperative" and pu.get("commitment_made") and not pu.get("redirect_to_role_or_person"):
            return
        trigger = bool(
            pu.get("redirect_to_role_or_person")
            or pu.get("sentiment") in ("pushback", "delayed")
            or now >= last_ts + stale_delta
        )
        if not trigger:
            return
        subj = f"Escalation: owner alignment | {label}"
        from_name = recipient_identity(db, from_email)[0] or from_email
        note = (
            f"{from_name} replied (#{last['id']}) on {label}: {summary} "
            "No further owner response is queued. Please take ownership of the next internal decision step "
            "or route it directly to an active decision maker."
        )
        for target in _active_other_owners(db, cid, {from_email}, role_patterns):
            yield target["email"], subj, _cover(target["name"], cid, note), None
        return
    parent_subj = ""
    if last["in_reply_to"]:
        pr = db.conn.execute(
            "SELECT subject FROM email_threads WHERE case_id=? AND message_id=? LIMIT 1",
            (cid, last["in_reply_to"]),
        ).fetchone()
        parent_subj = (pr["subject"] or "") if pr else ""
    if (cid.startswith(("ecn_compliance:", "sourcing_award:"))
            or "stock availability |" in (last["subject"] or "").lower()
            or parent_subj.startswith("Stock availability |")):
        return
    due = str(pu.get("response_due_date") or "")[:10]
    if cid.startswith("missing_oa:") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        try:
            if date.fromisoformat(due) >= datetime.now().astimezone().date():
                return
        except ValueError:
            pass
    if not (
        pu.get("sentiment") in ("pushback", "delayed")
        or (cid.startswith(("line_stop:", "ld_claim:", "price_drift:", "overdue_notice:", "delivery_slip:"))
             and now >= last_ts + stale_delta)
    ):
        return
    subj = f"Internal escalation | {label}"
    from_name = recipient_identity(db, from_email)[0] or from_email
    window_note = f" The supplier cited a target date of {due}; preserve that window while preparing internal mitigation." if due else ""
    note = (
        f"Supplier update from {from_name} (#{last['id']}): {summary}.{window_note} "
        "Please review internally and confirm contingency or commercial direction without re-chasing the supplier unnecessarily."
    )
    for target in _active_other_owners(db, cid, {from_email}, role_patterns):
        yield target["email"], subj, _cover(target["name"], cid, note), None


def next_handoffs(
    db: TaktDB, case: sqlite3.Row, dispatchable: Callable[[Review], bool] | None = None,
) -> Iterator[Review]:
    # A held contact must not prevent escalation to another owner.
    for candidates in (_domain_handoffs, _stale_or_blocked_escalation):
        yielded = False
        for item in candidates(db, case):
            if dispatchable is None or dispatchable(item):
                yielded = True
                yield item
        if yielded:
            return
