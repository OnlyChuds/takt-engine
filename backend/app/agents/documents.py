"""Generate case-specific review documents from verified data, never from file paths in email."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
from datetime import date
from decimal import Decimal
from html import escape
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from backend.app.comms.recipients import active_internal_inboxes
from backend.app.detect.confirmations import inspection_pdf, verified_pdf, verified_text
from backend.app.detect.detector import DEFAULT_FX_TO_EUR, incoterm_clashes
from backend.app.store.db import TaktDB, utc_now_iso

Review = tuple[str, str, str, tuple[str, bytes] | None]


def internal_escalation(db: TaktDB, case: sqlite3.Row) -> Review | None:
    """Give a reachable decision owner a new task, not the supplier's outstanding question."""
    cid, sid = case["case_id"], case["supplier_id"]
    if not cid.startswith(("governance_block:", "ld_claim:", "line_stop:")):
        return None
    available = active_internal_inboxes(db)
    if not available:
        return None
    reply = db.conn.execute(
        """SELECT e.*,s.name AS supplier,c.name AS staff,c.role,
                  lower(s.contact_email)=lower(e.from_email) AS from_vendor
           FROM email_threads e JOIN suppliers s ON s.supplier_id=?
           LEFT JOIN contacts c ON lower(c.email)=lower(e.from_email)
           WHERE e.case_id=? AND e.direction='inbound' ORDER BY e.id DESC LIMIT 1""", (sid, cid),
    ).fetchone()
    if not reply or not reply["supplier"]:
        return None
    data = json.loads(reply["parsed_update_json"] or "{}")
    if not isinstance(data, dict) or data.get("sender_out_of_office"):
        return None
    proof = None
    if cid.startswith("line_stop:"):
        if not reply["from_vendor"] or not data.get("response_due_date") or case["severity"] != "critical":
            return None
        orders = db.conn.execute(
            """SELECT p.po_number,p.promised_date,c.name,c.email FROM purchase_orders p
               LEFT JOIN contacts c ON c.name=p.buyer AND lower(c.role) LIKE '%buyer%'
               WHERE p.supplier_id=? AND p.material_id=? AND lower(p.status)='open'""",
            (sid, case["material_id"]),
        ).fetchall()
        if (len(orders) != 1 or not orders[0]["email"] or not orders[0]["promised_date"]
                or orders[0]["po_number"] != case["po_number"] or case["days_of_cover_true"] is None):
            return None
        target = orders[0]
        snapshot = db.conn.execute("SELECT max(snapshot_date) FROM stock_batches WHERE material_id=?",
                                   (case["material_id"],)).fetchone()[0]
        try:
            days = (date.fromisoformat(target["promised_date"]) - date.fromisoformat(snapshot)).days
        except (TypeError, ValueError):
            return None
        if days <= case["days_of_cover_true"]:
            return None
        subject = f"Contingency review | {case['material_id']} | PO {case['po_number']}"
        note = (
            f"The {snapshot} stock snapshot shows {case['days_of_cover_true']:.2f} days of usable cover for "
            f"{case['material_id']}. PO {case['po_number']} with {reply['supplier']} is promised for "
            f"{target['promised_date']}. The supplier review is pending. "
            "Can you check the production calendar and identify the approved fallback if the delivery "
            "leaves a gap, including available quantity, earliest usable date and decision owner? "
            "This is a planning request only, not authority to place an order or change specifications."
        )
    else:
        leads = db.conn.execute(
            "SELECT name,email FROM contacts WHERE lower(role) LIKE '%head of procurement%' AND email<>''"
        ).fetchall()
        if len(leads) != 1:
            return None
        target = leads[0]
        buyer = db.conn.execute(
            "SELECT name,email FROM contacts WHERE lower(name)=lower(?) AND lower(role) LIKE '%buyer%'",
            (str(data.get("redirect_to_role_or_person") or ""),),
        ).fetchall()
        if (len(buyer) != 1 or not buyer[0]["email"] or buyer[0]["email"].lower() in available
                or buyer[0]["name"].lower() not in (reply["body"] or "").split("\n>")[0].lower()):
            return None
        if cid.startswith("ld_claim:"):
            if not reply["from_vendor"] or not db.conn.execute(
                """SELECT 1 FROM case_documents WHERE case_id=? AND thread_id=? AND kind='settlement'""",
                (cid, reply["id"]),
            ).fetchone():
                return None
            subject = f"Finance routing needed | {reply['supplier']} | delivery reconciliation"
            note = (
                f"{reply['supplier']} named {buyer[0]['name']} for a reconciled delivery claim. "
                "The statement is held internally. Which authorized buyer can route this to Finance, "
                "and what approval record is required before release? We are verifying receivables "
                "routing separately. No payment, offset or document release is requested by email."
            )
        else:
            if not reply["staff"] or "buyer" not in (reply["role"] or "").lower():
                return None
            request = db.conn.execute(
                """SELECT body FROM email_threads WHERE case_id=? AND direction='inbound'
                   AND lower(from_email)=lower(?) AND id<? ORDER BY id DESC LIMIT 1""",
                (cid, target["email"], reply["id"]),
            ).fetchone()
            if not request or not re.search(rf"\b{re.escape(reply['staff'].split()[0])}\b", request["body"], re.I):
                return None
            lines = [dict(r) for r in db.conn.execute(
                """SELECT * FROM purchase_orders WHERE supplier_id=? AND status='awaiting_approval'
                   ORDER BY po_number,po_line""", (sid,),
            )]
            if not lines or any(r["buyer"] != buyer[0]["name"] for r in lines):
                return None
            try:
                proof = order_workbook(case, lines)
            except ValueError:
                return None
            subject = f"Delegation needed | {reply['supplier']} | held order verification"
            note = (
                f"{reply['staff']} referred the order check to {buyer[0]['name']}, the buyer on all "
                f"{len(lines)} held ERP lines for {reply['supplier']}. The attached workbook reconciles "
                "the order values but does not establish source or cancellation history. "
                "Who can verify the buying records and provide the approval trail as the designated delegate? "
                "The quality review and formal joint approval remain separate. No release is requested."
            )
    if not target["name"] or target["email"].lower() not in available or db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound'
           AND lower(to_email)=lower(?) AND (subject=? OR id>?)""",
        (cid, target["email"], subject, reply["id"]),
    ).fetchone():
        return None
    body = f"Dear {target['name']},\n\n{note}\n\nRegards,\nTakt Procurement Operations\n\n[Ref: {cid}]"
    return target["email"], subject, body, proof


def freight_lines(db: TaktDB, case: sqlite3.Row) -> list[dict]:
    groups = incoterm_clashes(db).get(case["supplier_id"], [])
    return sorted((line for group in groups for line in group["po_lines"]),
                  key=lambda row: (row["po_number"], row["po_line"]))


def order_workbook(case: sqlite3.Row, lines: list[dict]) -> tuple[str, bytes]:
    """Only emit a complete line-level reconciliation of the recorded order value."""
    headers = ["PO", "Line", "Material", "Qty", "Unit price", "Currency", "Ordered", "Requested",
               "Promised", "Status", "FX to EUR", "Order value EUR"]
    table = [headers]
    total = Decimal(0)
    seen = set()
    for item in lines:
        key = (item["po_number"], item["po_line"])
        currency = item["currency"]
        if (not all(key) or key in seen or not item["material_id"] or item["supplier_id"] != case["supplier_id"]
                or currency not in DEFAULT_FX_TO_EUR or (item["quantity"] or 0) <= 0
                or item["unit_price"] is None or item["unit_price"] < 0):
            raise ValueError("Unverified order line, currency or supplier.")
        seen.add(key)
        dates = [item[k] or "" for k in ("order_date", "requested_date", "promised_date")]
        if not dates[0] or any(d and date.fromisoformat(d).isoformat() != d for d in dates):
            raise ValueError("Invalid ERP schedule date.")
        rate = DEFAULT_FX_TO_EUR[currency]
        value = Decimal(str(item["quantity"])) * Decimal(str(item["unit_price"])) * Decimal(str(rate))
        amount = value.quantize(Decimal("0.01"))
        total += amount
        table.append([str(v) for v in (*key, item["material_id"], item["quantity"], item["unit_price"],
                                      currency, *dates, item["status"], rate, amount)])
    if not lines or case["impact_eur"] is None or total != Decimal(str(case["impact_eur"])):
        raise ValueError("Schedule does not reconcile to the recorded order value.")
    return workbook(case["case_id"], [table], "Order value = quantity × PO unit price × FX to EUR. "
                    "Dates are from the purchase orders. Blank dates are unconfirmed. Freight and duties excluded.",
                    f"Total: {len(lines)} lines | EUR {total:.2f}")


def freight_correction(db: TaktDB, case: sqlite3.Row) -> tuple[str, str, str, tuple[str, bytes]] | None:
    """Correct an incomplete legacy table only for the same verified buyer and orders."""
    cid = case["case_id"]
    if not cid.startswith("incoterm_clash:"):
        return None
    prior = db.conn.execute(
        """SELECT t.id,t.body,c.name,c.email FROM email_threads t JOIN contacts c
           ON lower(c.email)=lower(t.to_email) WHERE t.case_id=? AND t.direction='outbound'
           AND lower(c.role) LIKE '%buyer%' AND t.body LIKE '%|%|%'
           AND NOT EXISTS (SELECT 1 FROM email_threads newer WHERE newer.case_id=t.case_id
             AND newer.id>t.id AND (lower(newer.to_email)=lower(c.email) OR lower(newer.from_email)=lower(c.email)))
           ORDER BY t.id DESC LIMIT 1""", (cid,),
    ).fetchone()
    if not prior or not prior["name"]:
        return None
    available = active_internal_inboxes(db)
    if available is not None and prior["email"].lower() not in available:
        return None
    lines = freight_lines(db, case)
    if not lines or any(r["buyer"] != prior["name"] or r["status"] != "open" for r in lines):
        return None
    sent = set(re.findall(r"(?m)^\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|", prior["body"]))
    actual = {(r["po_number"], str(r["po_line"])) for r in lines}
    orders = {po for po, _ in actual}
    if not sent < actual or {po for po, _ in sent} != orders:
        return None
    if f"{case['impact_eur']:,.2f}" not in prior["body"]:
        return None
    try:
        attachment = order_workbook(case, lines)
    except ValueError:
        return None
    omitted = ", ".join(f"{po}/{line}" for po, line in sorted(actual - sent))
    return prior["email"], "Correction | Complete order lines for delivery terms review", (
        f"Dear {prior['name']},\n\nPlease replace our earlier inline breakdown with the attached Excel file. "
        f"We showed {len(sent)} of {len(actual)} lines across {len(orders)} orders, omitting {omitted}. "
        "The workbook also supersedes the earlier dates. "
        f"EUR {case['impact_eur']:,.2f} is the full order value, not a freight charge. "
        "No posting or approval is requested by this correction."
        f"\n\nRegards,\nTakt Procurement Operations\n\n[Ref: {cid}]"
    ), attachment


def named_review(db: TaktDB, case: sqlite3.Row) -> tuple[str, str, str, tuple[str, bytes]] | None:
    """One evidence request to an explicitly named operational owner, separate from the decision thread."""
    cid = case["case_id"]
    quality = cid.startswith("aql_stock:")
    if not quality and not cid.startswith("incoterm_clash:"):
        return None
    row = db.conn.execute(
        """SELECT e.id,e.body,e.from_email,c.role FROM email_threads e
           LEFT JOIN contacts c ON lower(c.email)=lower(e.from_email)
           WHERE e.case_id=? AND e.direction='inbound' ORDER BY e.id DESC LIMIT 1""", (cid,),
    ).fetchone()
    if (not row or not row["role"] or row["from_email"].lower() != case["draft_to"].lower()
            or ("quality" if quality else "procurement") not in row["role"].lower()):
        return None
    available = active_internal_inboxes(db)
    owners = []
    for contact in db.conn.execute("SELECT * FROM contacts WHERE name<>'' AND email<>''"):
        if available is not None and contact["email"].lower() not in available:
            continue
        if ("logistics" if quality else "systems") not in (contact["role"] or "").lower():
            continue
        name = re.escape(contact["name"].split()[0])
        assignment = (rf"\bwith (?:the plant and )?{name}\b" if quality else
                      rf"\b{name} (?:owns |handles )?(?:the )?SAP master\b")
        if re.search(assignment, (row["body"] or "").split("\n>")[0], re.I):
            owners.append(contact)
    if len(owners) != 1:
        return None
    owner = owners[0]
    if db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND
           (lower(to_email)=lower(?) OR lower(from_email)=lower(?))""",
        (cid, owner["email"], owner["email"]),
    ).fetchone():
        return None
    if quality:
        proof = inspection_pdf(db, case)
        if not proof:
            return None
        subject = f"Containment record requested | GR {cid.split(':', 1)[1]}"
        note = (
            f"Quality referred the physical stock check to Logistics and the plant. The attached inspection "
            f"report records a failed lot for {case['material_id']}, PO {case['po_number']}, "
            f"GR {cid.split(':', 1)[1]}. Please identify the plant owner and the record showing the "
            "quantity and location physically isolated, plus the stock movement reference if posted. "
            "If either is outstanding, please flag which one. This is not a release or posting instruction."
        )
    else:
        # First deliver the requested brief. Forward only its verified sample OA, never the internal briefing.
        sample = db.conn.execute(
            """SELECT s.path,d.content FROM case_documents d JOIN email_threads e ON e.id=d.thread_id
               JOIN synced_files s ON s.path GLOB '*/' || d.filename AND s.supplier_id=?
               WHERE d.case_id=? AND d.kind='sent' AND e.id>? AND lower(e.to_email)=lower(?)
                 AND e.subject LIKE 'Decision brief | Freight responsibility | %'
                 AND s.file_role='order_confirmation' AND d.filename GLOB ?""",
            (case["supplier_id"], cid, row["id"], row["from_email"], f"*_{case['po_number']}.pdf"),
        ).fetchall()
        if len(sample) != 1:
            return None
        path = sample[0]["path"]
        data = verified_pdf(db, case["supplier_id"], path, ("order_confirmation",))
        if not data or data != sample[0]["content"]:
            return None
        proof = Path(path).name, data
        subject = f"Purchasing default review | PO {case['po_number']}"
        note = (
            f"Procurement identified you as the SAP master-data contact. For PO {case['po_number']}, "
            "the attached acknowledgement rejects DDP and states EXW. Can you identify which record "
            "or default supplied the order term, the change owner and the ticket or approval path "
            "for correcting it? Please flag if this was an order override. No system change is authorized by email."
        )
    body = f"Dear {owner['name']},\n\n{note}\n\nRegards,\nTakt Procurement Operations\n\n[Ref: {cid}]"
    return owner["email"], subject, body, proof


def source_proofs(db: TaktDB, case: sqlite3.Row, to: str, body: str, *, brief: bool, schedule: bool) -> list[tuple[str, bytes]]:
    """Select cited source documents from the matched case, never from arbitrary model paths."""
    sid = case["supplier_id"]
    cid = case["case_id"]
    supplier = db.conn.execute(
        """SELECT 1 FROM suppliers WHERE supplier_id=? AND lower(contact_email)=lower(?)
           AND lower(coalesce(status,'active')) NOT IN ('inactive','blocked','suspended')""",
        (sid, to),
    ).fetchone()
    internal = db.conn.execute(
        """SELECT 1 FROM contacts c WHERE lower(c.email)=lower(?) AND lower(c.email)=lower(?)
           AND (lower(c.email)=lower(?) OR EXISTS (
             SELECT 1 FROM email_threads WHERE case_id=? AND direction='inbound'
             AND lower(from_email)=lower(c.email)))""", (to, case["draft_to"], case["owner_email"], cid),
    ).fetchone()
    if not sid or not (supplier or internal):
        return []
    paths: set[str] = set()
    if brief and internal and cid.startswith("amendment_trap:"):
        paths.update(r[0] for r in db.conn.execute(
            """SELECT d.source_file FROM extracted_documents d JOIN contract_terms c ON c.supplier_id=d.supplier_id
               WHERE d.supplier_id=? AND d.doc_type='contract_amendment_draft'
               AND json_extract(d.extracted_json,'$.contract_no')=c.contract_no
               ORDER BY d.updated_at DESC LIMIT 1""", (sid,),
        ))
    if schedule and cid.startswith(_COMMERCIAL):
        paths.update(r[0] for r in db.conn.execute("SELECT source_file FROM contract_terms WHERE supplier_id=?", (sid,)))
    if supplier and cid.startswith(_COMMERCIAL) and not schedule:
        # A cited acknowledgement must belong to an order raised in this supplier's reply.
        reply = db.conn.execute(
            """SELECT body FROM email_threads WHERE case_id=? AND direction='inbound'
               AND lower(from_email)=lower(?) ORDER BY id DESC LIMIT 1""", (cid, to),
        ).fetchone()
        for po, oa in re.findall(r"\bPO (\d{8,12}) \(confirmation (OA\d+)\)", body):
            if not reply or not re.search(rf"\b{po}\b", reply["body"] or ""):
                continue
            docs = db.conn.execute(
                """SELECT path FROM synced_files WHERE supplier_id=? AND file_role='order_confirmation'
                   AND path GLOB ?""", (sid, f"*/order_confirmations/{oa}_{po}.pdf"),
            ).fetchall()
            if len(docs) == 1 and po in verified_text(db, sid, docs[0][0], "order_confirmation"):
                paths.add(docs[0][0])
    for item in json.loads(case["evidence_json"] or "[]"):
        if isinstance(item, dict) and item.get("source_file"):
            path = item["source_file"]
            if Path(path).name in body:
                paths.add(path)
    result: list[tuple[str, bytes]] = []
    roles: tuple[str, ...] = ("contract", "order_confirmation")
    if internal and brief and cid.startswith("amendment_trap:"):
        roles += ("contract_amendment_draft",)
    for source in sorted(paths):
        data = verified_pdf(db, sid, source, roles)
        if not data:
            continue
        filename = re.sub(r"[^a-zA-Z0-9_.-]", "-", Path(source).stem) + ".pdf"
        if db.conn.execute(
            """SELECT 1 FROM case_documents d JOIN email_threads e ON d.thread_id=e.id
               WHERE d.case_id=? AND lower(e.to_email)=lower(?) AND d.filename=? AND d.content=?""",
            (cid, to, filename, data),
        ).fetchone():
            continue
        result.append((filename, data))
        if len(result) == 2:
            break
    return result


_COMMERCIAL = ("price_drift:", "ld_claim:")


def workbook(cid: str, tables: list[list[list[str]]], basis: str = "", total: str = "") -> tuple[str, bytes]:
    """Keep IDs as text, dates and monetary values sortable, and untrusted strings inert."""
    book = Workbook()
    book.remove(book.worksheets[0])
    for index, rows in enumerate(tables, 1):
        sheet = book.create_sheet("Schedule" if index == 1 else f"Schedule {index}")
        width = len(rows[0])
        for i, row in enumerate(rows, 1):
            if len(row) != width:
                raise ValueError("Inconsistent schedule columns.")
            for j, raw in enumerate(row, 1):
                cell = sheet.cell(i, j)
                label = rows[0][j-1].lower()
                if i > 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                    cell.value = date.fromisoformat(raw)
                    cell.number_format = "yyyy-mm-dd"
                elif (i > 1 and re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", raw)
                      and re.search(r"qty|quantity|price|baseline|amount|weeks|damages|difference|value|variance", label)):
                    cell.value = float(raw.replace(",", ""))
                    cell.number_format = "#,##0.00" if not re.search("qty|quantity|weeks", label) else "#,##0.##"
                else:
                    cell.value = raw
                    cell.data_type = "s"
                cell.font = Font(name="Calibri", bold=i == 1, color="FFFFFF" if i == 1 else "16364C")
                cell.fill = PatternFill("solid", fgColor="173952" if i == 1 else ("E8F5F3" if i%2 == 0 else "FFFFFF"))
                cell.alignment = Alignment(vertical="center", wrap_text=True)
            sheet.row_dimensions[i].height = 25 if i == 1 else 21
        for j in range(width):
            sheet.column_dimensions[get_column_letter(j+1)].width = min(52, max(14, max(len(row[j]) for row in rows)+5))
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        sheet.print_title_rows = "1:1"
        sheet.sheet_view.showGridLines = False
        sheet.page_setup.orientation = "landscape"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.fitToHeight = 0
        sheet.page_setup.fitToWidth = 1
        if total:
            amount = sheet.cell(len(rows)+1, width, float(total.split()[-1]))
            amount.number_format = "#,##0.00"
            sheet.merge_cells(start_row=len(rows)+1, start_column=1, end_row=len(rows)+1, end_column=width-1)
            sheet.cell(len(rows)+1, 1, total.rsplit(" ", 1)[0])
            for cell in sheet[len(rows)+1]:
                cell.fill = PatternFill("solid", fgColor="006E66")
                cell.font = Font(color="FFFFFF", bold=True)
            sheet.row_dimensions[len(rows)+1].height = 24
    if basis:
        note = book.create_sheet("Calculation basis")
        note.column_dimensions["A"].width = 96
        for n, line in enumerate([cid, basis, "For reconciliation only. No offset or credit has been approved."], 1):
            cell = note.cell(n, 1, line)
            cell.data_type = "s"
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            cell.font = Font(color="173952", bold=n == 1)
            note.row_dimensions[n].height = 56
    output = io.BytesIO()
    book.save(output)
    return re.sub(r"[^a-zA-Z0-9_-]", "-", cid) + "-schedule.xlsx", output.getvalue()


def schedule_attachment(cid: str, body: str, table: str, basis: str) -> tuple[str, tuple[str, bytes]]:
    """Render the validated appendix into a workbook, not the SMTP text."""
    _, *rows, total = table.splitlines()
    attachment = workbook(cid, [[line.split(" | ") for line in rows]], basis, total)
    label, amount = total.removeprefix("Total: ").rsplit(" ", 1)
    summary = f"Attached: {attachment[0]} ({label.replace(' | ', ', ')} {float(amount):,.2f})."
    cover = body.replace(table, summary).replace("schedule below", "attached schedule")
    return cover, attachment


def extract_tables(cid: str, body: str) -> tuple[str, tuple[str, bytes] | None]:
    """Move complete pipe-delimited tables in ordinary operational mail into sheets."""
    tables: list[list[list[str]]] = []

    def replace(match: re.Match[str]) -> str:
        rows = [[v.strip() for v in line.strip().strip("|").split("|")] for line in match[0].splitlines()]
        rows = [row for row in rows if not all(re.fullmatch(r":?-{2,}:?", v) for v in row)]
        if len(rows) < 2 or len(rows[0]) < 2 or any(len(row) != len(rows[0]) for row in rows):
            return match[0]
        tables.append(rows)
        return f"See the attached Excel schedule (sheet {len(tables)}).\n"

    cover = re.sub(r"(?m)(?:^[^>\n|]*\|[^\n]*(?:\n|$)){2,}", replace, body)
    return cover, workbook(cid, tables) if tables else None


def render_pdf(title: str, cid: str, text: str, table: str = "") -> tuple[str, bytes]:
    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, title=title, author="Takt Procurement Operations",
                            leftMargin=32, rightMargin=32, topMargin=44, bottomMargin=44)
    body = ParagraphStyle("text", fontName="Helvetica", fontSize=10.5, leading=14, spaceAfter=10,
                          textColor=colors.HexColor("#1d3546"))
    heading = ParagraphStyle("heading", parent=body, fontName="Helvetica-Bold", fontSize=19, leading=23)
    story = [Paragraph(escape(title), heading)]
    for para in text.split("\n\n"):
        story.append(Paragraph(escape(para).replace("\n", "<br/>"), body))
    if table:
        label, header, *rows, total = table.splitlines()
        story.extend([Spacer(1, 4), Paragraph(escape(label), body)])
        cells = [line.split(" | ") for line in [header, *rows]]
        grid = Table(cells, repeatRows=1, hAlign="LEFT")
        grid.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, -1), "Helvetica", 8),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#183a50")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#eaf4f4")]),
            ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.extend([grid, Spacer(1, 10), Paragraph(escape(total), body)])

    def page(canvas, document):
        canvas.setFillColor(colors.HexColor("#116861"))
        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawString(38, A4[1] - 29, "TAKT    /    PROCUREMENT OPERATIONS")
        canvas.drawRightString(A4[0] - 38, A4[1] - 29, cid)
        canvas.drawString(38, 22, "For review only  /  Not an authorization, waiver, credit or payment")
        canvas.drawRightString(A4[0] - 38, 22, str(document.page))

    doc.build(story, onFirstPage=page, onLaterPages=page)
    filename = re.sub(r"[^a-zA-Z0-9_]+", "-", f"{cid}-{title}").strip("-") + ".pdf"
    return filename, output.getvalue()


def save_document(db: TaktDB, cid: str, thread_id: int, kind: str, pdf: tuple[str, bytes]) -> None:
    db.conn.execute(
        """INSERT OR IGNORE INTO case_documents(case_id,thread_id,kind,filename,content,created_at)
           VALUES(?,?,?,?,?,?)""", (cid, thread_id, kind, *pdf, utc_now_iso()),
    )


def penalty_basis(contract: sqlite3.Row) -> str:
    rate = float(contract["ld_rate_per_week"] or 0)
    cap = float(contract["ld_cap"] or 1)
    return (
        f"{contract['contract_no']} | Delay calculation: delayed quantity x unit price x "
        f"{rate if rate > .25 else rate*100:g}% per commenced week, "
        f"capped at {cap if cap > 1 else cap*100:g}%. Dates are delivery dates, not reply deadlines."
    )


def prepare_settlement(db: TaktDB, case: sqlite3.Row, contract: sqlite3.Row, table: str) -> bool:
    """Only prepare a finance packet for a supplier-confirmed, unchanged schedule."""
    cid = case["case_id"]
    reply = db.conn.execute(
        """SELECT e.*,s.name AS supplier_name FROM email_threads e JOIN suppliers s
           ON lower(s.contact_email)=lower(e.from_email) AND s.supplier_id=?
           WHERE e.case_id=? AND e.direction='inbound' ORDER BY e.id DESC LIMIT 1""",
        (case["supplier_id"], cid),
    ).fetchone()
    if not reply or not cid.startswith("ld_claim:"):
        return False
    text = reply["body"] or ""
    if not re.search(r"formal settlement document", text, re.I):
        return False
    source = db.conn.execute(
        """SELECT id,body,parsed_update_json FROM email_threads WHERE case_id=? AND direction='outbound'
           AND lower(to_email)=lower(?) AND message_id=? AND id<?""",
        (cid, reply["from_email"], reply["in_reply_to"], reply["id"]),
    ).fetchone()
    total = table.splitlines()[-1].split(" | ")[-1]
    if (not source or not (source["body"].endswith(f"{table}\n\n[Ref: {cid}]")
                           or json.loads(source["parsed_update_json"] or "{}").get("schedule_sha256")
                           == hashlib.sha256(table.encode()).hexdigest())
            or not re.search(rf"\breconciled amount (?:under [^.\n]+? )?is {re.escape(total)}(?!\d)",
                             text.replace(",", ""), re.I)):
        return False
    if db.conn.execute("SELECT 1 FROM case_documents WHERE thread_id=? AND kind='settlement'", (reply["id"],)).fetchone():
        return True
    packet = render_pdf("Settlement statement - finance review", cid, (
        f"Supplier: {reply['supplier_name']}  |  Contract: {contract['contract_no']}\n"
        f"Reconciled amount: {total}. Payment, credit and invoice offset are NOT authorized.\n\n"
        f"Evidence: schedule #{source['id']}; supplier confirmation #{reply['id']} dated {reply['timestamp'][:10]}. "
        "Quantities and dates below reproduce the reconciled schedule.\n\n"
        f"{penalty_basis(contract)}\n\n"
        "Before release: verify the buyer and supplier receivables routing. Obtain the finance reference, "
        "settlement method and both approvals. Record a posted credit or payment before recognizing recovery.\n\n"
        "Finance reference: __________________    Settlement date: ______________\n"
        "Buyer approval: ___________________    Supplier approval: ______________"
    ), table)
    with db.conn:
        save_document(db, cid, reply["id"], "settlement", packet)
    db.log_audit(cid, "Takt Autopilot", "settlement_prepared",
                 {"source_thread": reply["id"], "amount": total, "status": "pending_finance"})
    return True


def _incoterm_brief(db: TaktDB, case: sqlite3.Row, request: sqlite3.Row,
                    contract: sqlite3.Row) -> tuple[str, str] | None:
    """Explain an EXW charge-back only when the contract and actual OAs support it."""
    sid, cid = case["supplier_id"], case["case_id"]
    source = contract["source_file"]
    terms = verified_text(db, sid, source, "contract")
    clause = re.search(r"(\d+\.\d+) Delivery\. [^.]*\bEXW\b[^.]*\. Freight, insurance, export and import "
                       r"duties are for Buyer['’]s account\.", terms, re.I)
    if not clause or not str(contract["incoterm"]).upper().startswith("EXW"):
        return None
    orders: dict[str, str] = {}
    buyers: set[str] = set()
    for row in db.conn.execute(
        """SELECT DISTINCT p.po_number,p.buyer,d.source_file,d.extracted_json
           FROM purchase_orders p JOIN extracted_documents d
           ON d.supplier_id=p.supplier_id AND d.po_number=p.po_number AND d.doc_type='order_confirmation'
           WHERE p.supplier_id=? AND lower(p.status)='open' AND upper(p.incoterm) LIKE 'DDP%'
           ORDER BY p.po_number""", (sid,),
    ):
        po = row["po_number"]
        if not str(json.loads(row["extracted_json"]).get("incoterm")).upper().startswith("EXW"):
            continue
        text = verified_text(db, sid, row["source_file"], "order_confirmation")
        if (po in orders or po not in text or contract["contract_no"] not in text
                or "DDP is not agreed" not in text or "prepaid by Seller and added to the invoice" not in text):
            return None
        orders[po] = row["source_file"]
        if row["buyer"]:
            buyers.add(row["buyer"])
    if (not buyers or case["po_number"] not in orders or len(orders) > 12
            or set(orders) != set(re.findall(r"\b\d{8,12}\b", case["summary"]))):
        return None
    systems = [r[0] for r in db.conn.execute("SELECT name FROM contacts WHERE lower(role) LIKE '%systems%'")
               if r[0] and re.search(rf"\b{re.escape(r[0].split()[0])}\b", request["body"], re.I)]
    it_owner = systems[0] if len(systems) == 1 else "SAP master-data owner"
    sample = orders[case["po_number"]]
    return f"Decision brief | Freight responsibility | {contract['contract_no']}", (
        f"Dear {request['name']},\n\nThe buyer bears freight, insurance and duties under {contract['contract_no']} "
        f"section {clause[1]}. The seller prepays these costs and adds them to its invoice. "
        "I recommend reconciling the invoices and correcting the purchasing terms through change control.\n\n"
        f"Exposure: EUR {case['impact_eur']:,.2f} is the order value, not a freight loss. "
        "The incremental cost is unquantified until Finance matches the invoices and transport bills. "
        "Check for duplicate freight charges and unsupported duties before payment.\n\n"
        f"Why this needs a decision: SAP shows DDP on {len(orders)} orders ({', '.join(orders)}). "
        f"The acknowledgements reject DDP and the agreement specifies {contract['incoterm']}. "
        "Either align the orders with the agreement or negotiate a written landed-price amendment.\n\n"
        f"Owners and fix: {', '.join(sorted(buyers))} to check each order and initiate any required amendments. "
        f"{it_owner} to trace the default and document the controlled SAP change, test and approval route. "
        "Finance to record actual charges and exceptions by order. Close only against approved records.\n\n"
        "Decision requested: endorse the contract-alignment route for formal review. "
        "This email does not authorize a system change.\n\n"
        f"Evidence: {Path(source).name}, section {clause[1]}; example acknowledgement {Path(sample).name}."
        f"\n\nRegards,\nTakt Procurement Operations\n\n[Ref: {cid}]"
    )


def decision_brief(db: TaktDB, case: sqlite3.Row) -> tuple[str, str] | None:
    """A requested internal decision page is work to deliver, not a supplier reminder."""
    cid, sid = case["case_id"], case["supplier_id"]
    if not cid.startswith(("amendment_trap:", "incoterm_clash:")) or case["status"] != "reply_received":
        return None
    request = db.conn.execute(
        """SELECT t.id,t.body,c.name FROM email_threads t JOIN contacts c ON lower(c.email)=lower(t.from_email)
           WHERE t.case_id=? AND t.direction='inbound' AND lower(c.email)=lower(?)
           ORDER BY t.id DESC LIMIT 1""", (cid, case["draft_to"]),
    ).fetchone()
    if not request or not re.search(r"\b(?:one|1)[ -]page\b", request["body"] or "", re.I):
        return None
    contract = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id=?", (sid,)).fetchone()
    if not contract or db.conn.execute(
        """SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND id>?
           AND lower(to_email)=lower(?)""", (cid, request["id"], case["draft_to"]),
    ).fetchone():
        return None
    if cid.startswith("incoterm_clash:"):
        return _incoterm_brief(db, case, request, contract)
    proposal = db.conn.execute(
        """SELECT extracted_json FROM extracted_documents WHERE supplier_id=?
           AND doc_type='contract_amendment_draft' ORDER BY updated_at DESC LIMIT 1""", (sid,),
    ).fetchone()
    if not proposal or not contract["renewal_deadline"]:
        return None
    draft = json.loads(proposal["extracted_json"])
    if (draft.get("contract_no") != contract["contract_no"] or draft.get("waives_prior_claims") is not True
            or not all(draft.get(k) and contract[k] for k in ("ld_rate_per_week", "ld_cap"))):
        return None
    capacity = next((c.get("quote") for c in draft.get("verbatim_clauses") or []
                     if isinstance(c, dict) and "capacity" in str(c.get("title")).lower()), None)
    subject = f"Decision brief | Renewal and historic claims | {contract['contract_no']}"
    if db.conn.execute("SELECT 1 FROM email_threads WHERE case_id=? AND direction='outbound' AND subject=?",
                       (cid, subject)).fetchone():
        return None
    terms = (f"Current penalty: {contract['ld_rate_per_week']:.2%} per week, cap {contract['ld_cap']:.2%}. "
             f"Proposed: {draft['ld_rate_per_week']:.2%}, cap {draft['ld_cap']:.2%}.")
    return subject, (
        f"Dear {request['name']},\n\nI recommend preserving the proposed pricing and capacity while Legal "
        "removes the blanket waiver and protects the existing delay terms. "
        f"Target signature by {contract['renewal_deadline']}. This is a recommendation, not approval.\n\n"
        f"Exposure: the draft waives historic delay claims estimated at EUR {case['impact_eur']:,.2f}. "
        f"The amount is not a booked recovery.\n{terms}\n{capacity or ''}\n\n"
        "A. Preserve rights (recommended). Keep the timely-signature prices and capacity. Strike the blanket "
        "waiver, retain the current delay clause and reconcile historical lines separately with Finance. "
        "Seek supplier management approval for this wording now.\n\n"
        "B. Limited trade. Only consider a release for named lines against a documented credit or priced "
        "capacity guarantee. Compare its value with verified claims before accepting anything.\n\n"
        "C. Sign as offered. This preserves the proposed commercial terms if timely, but releases existing "
        "claims and weakens future remedies. We do not recommend this option.\n\n"
        "Route: Legal owns the redline; obtain CPO review before the commercial decision. "
        "If timing slips, seek a written bridge preserving pricing, capacity and claims. "
        "No settlement, waiver or signature is inferred from email.\n\n"
        f"Regards,\nTakt Procurement Operations\n\n[Ref: {cid}]"
    )
