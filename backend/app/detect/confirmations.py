"""Match dated supplier acknowledgments to individual ERP lines without editing ERP."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
from datetime import date
from functools import lru_cache
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from backend.app.store.db import TaktDB


def verified_pdf(db: TaktDB, sid: str, source: str, roles: tuple[str, ...]) -> bytes | None:
    """Read only supplier PDFs whose bytes still match the portal inventory."""
    if not source.startswith(f"suppliers/{sid}_") or not source.lower().endswith(".pdf"):
        return None
    meta = db.conn.execute(
        "SELECT sha256,bytes,file_role FROM synced_files WHERE path=? AND supplier_id=?", (source, sid),
    ).fetchone()
    if not meta or meta["file_role"] not in roles:
        return None
    return _checked_pdf(source, meta)


def inspection_pdf(db: TaktDB, case: sqlite3.Row) -> tuple[str, bytes] | None:
    """Match a failed inspection to the exact receipt, supplier, order, part and site."""
    if not case["case_id"].startswith("aql_stock:"):
        return None
    gr = case["case_id"].split(":", 1)[1]
    docs = db.conn.execute(
        """SELECT s.path,s.sha256,s.bytes,g.plant,g.qty_received,d.extracted_json
           FROM goods_receipts g JOIN extracted_documents d ON d.gr_number=g.gr_number
             AND d.supplier_id=g.supplier_id AND d.doc_type='inspection_report'
           JOIN synced_files s ON d.source_file=s.path AND s.file_role='inspection_report'
           WHERE g.gr_number=? AND g.supplier_id=? AND g.po_number=? AND g.material_id=?
             AND (coalesce(s.supplier_id,'')='' OR s.supplier_id=g.supplier_id)""",
        (gr, case["supplier_id"], case["po_number"], case["material_id"]),
    ).fetchall()
    if len(docs) != 1:
        return None
    doc = docs[0]
    path = Path(doc["path"])
    if path.parent.as_posix() != f"acme/receiving/{doc['plant']}" or not re.fullmatch(r"[\w.-]+\.pdf", path.name):
        return None
    report = json.loads(doc["extracted_json"])
    if (report.get("aql_passed") is not False or report.get("lot_size") != doc["qty_received"]
            or any(report.get(k) != case[k] for k in ("supplier_id", "material_id", "po_number"))):
        return None
    data = _checked_pdf(doc["path"], doc)
    if not data or not all(k in _pdf_text(data) for k in (gr, case["po_number"], case["material_id"], case["supplier_id"])):
        return None
    return path.name, data


def _checked_pdf(source: str, meta: sqlite3.Row) -> bytes | None:
    data = checked_source(source, meta)
    return data if data and data.startswith(b"%PDF-") else None


def checked_source(source: str, meta: sqlite3.Row) -> bytes | None:
    """Read the exact bounded file inventoried by the portal, including internal sources."""
    if not 0 < meta["bytes"] <= 4_000_000 or ".." in Path(source).parts:
        return None
    root = Path(os.getenv("TAKT_DATA_DIR") or Path(__file__).resolve().parents[3] / "acme-data").resolve()
    try:
        path = (root / source).resolve()
        if not path.is_relative_to(root) or path.stat().st_size != meta["bytes"]:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if hashlib.sha256(data).hexdigest() == meta["sha256"]:
        return data
    return None


def verified_text(db: TaktDB, sid: str, source: str, role: str) -> str:
    data = verified_pdf(db, sid, source, (role,))
    return " ".join(_pdf_text(data).split()) if data else ""


@lru_cache(maxsize=512)
def _pdf_text(contents: bytes) -> str:
    try:
        return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(contents)).pages)
    except (PyPdfError, ValueError, OSError, KeyError):
        return ""


_NON_OA_PREFIX_RE = re.compile(r"^(?:pl_|packing|shipping|awb|bol|bl_|dn_|wz[-_])", re.I)


def confirmation_date(db: TaktDB, line: sqlite3.Row) -> tuple[date, str] | None:
    """Require one document and one matching item, material, quantity, currency and price."""
    po = line["po_number"]
    docs = db.conn.execute(
        """SELECT s.path,d.extracted_json FROM synced_files s
           LEFT JOIN extracted_documents d ON d.source_file=s.path AND d.supplier_id=s.supplier_id
           WHERE s.supplier_id=? AND s.file_role='order_confirmation' AND s.path LIKE ?""",
        (line["supplier_id"], f"%_{po}.pdf"),
    ).fetchall()
    if len(docs) > 1:
        filtered = [d for d in docs if not _NON_OA_PREFIX_RE.match(Path(d["path"]).name)]
        if filtered:
            docs = filtered
    if len(docs) != 1 or not str(line["po_line"]).isdigit():
        return None
    doc = docs[0]
    contents = verified_pdf(db, line["supplier_id"], doc["path"], ("order_confirmation",))
    if not contents:
        return None
    item = f"{int(line['po_line']) * 10:05d}"
    material = line["material_id"]
    parts = {material}
    try:
        annex = db.conn.execute("SELECT annex_prices_json FROM contract_terms WHERE supplier_id=?",
                                (line["supplier_id"],)).fetchone()
        if annex:
            parts.update(a["supplier_part_no"] for a in json.loads(annex[0] or "[]")
                         if isinstance(a, dict) and a.get("material_id") == material and a.get("supplier_part_no"))
        if doc["extracted_json"]:
            data = json.loads(doc["extracted_json"])
            if not isinstance(data, dict) or str(data.get("po_number")) != po:
                return None
            matches = [
                r["confirmed_date"] for r in data.get("lines", []) if isinstance(r, dict)
                and str(r.get("item")).zfill(5) == item and r.get("material_id") in parts
                and float(r["qty"]) == line["quantity"] and float(r["unit_price"]) == line["unit_price"]
                and r.get("currency") == line["currency"]
            ]
        else:
            text = _pdf_text(contents)
            if not re.search(rf"\b{re.escape(po)}\b", text):
                return None
            matches = []
            for block in re.split(r"(?m)(?=^0\d{4}\s)", text):
                if not block.startswith(item + " ") or block.split()[1] not in parts:
                    continue
                match = re.search(r"([\d,]+)\s+(\d+(?:\.\d+)?)\s+([A-Z]{3})\s+(\d{4}-\d\d-\d\d)", block)
                if (match and float(match[1].replace(",", "")) == line["quantity"]
                        and float(match[2]) == line["unit_price"] and match[3] == line["currency"]):
                    matches.append(match[4])
        if len(matches) == 1:
            return date.fromisoformat(matches[0]), doc["path"]
    except (ValueError, TypeError, KeyError, IndexError, OSError):
        return None
    return None
