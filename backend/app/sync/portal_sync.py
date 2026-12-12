"""Checksum-gated portal sync and schema-agnostic canonical tabular loader."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import openpyxl

from backend.app.comms.mail_client import load_env
from backend.app.store.db import TaktDB

IGNORED_FILENAMES = {
    "files_manifest.json",
    "discovery_sent.json",
    "discovery_replies.json",
    ".DS_Store",
}

SUPPLIER_PATH_RE = re.compile(r"(?:^|/)suppliers/([^/]+)/(.*)", re.IGNORECASE)
SUPPLIER_ID_PREFIX_RE = re.compile(r"^([A-Za-z0-9]+-\d+)(?:_|$)")
DRAFT_CONTRACT_RE = re.compile(
    r"(?:^|[_\-\s.])(redline|draft|proposed|markup)(?:$|[_\-\s.])",
    re.IGNORECASE,
)
IMAGE_OR_PDF_EXTS = {".jpg", ".jpeg", ".png", ".pdf"}
TABULAR_EXTS = {".csv", ".tsv", ".xlsx", ".xls"}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_supplier_id_from_folder(folder: str) -> str:
    m = SUPPLIER_ID_PREFIX_RE.match(folder.strip())
    if m:
        return m.group(1).upper()
    return folder.strip()


def classify_file(rel_path: str) -> tuple[str, str | None]:
    """Classify a relative portal file path into (file_role, supplier_id) generically."""
    norm = rel_path.replace("\\", "/").lstrip("/")
    sup_match = SUPPLIER_PATH_RE.search("/" + norm)
    if sup_match:
        folder, sub = sup_match.group(1), sup_match.group(2)
        supplier_id = _extract_supplier_id_from_folder(folder)
        sub_lower = sub.lower()
        if sub_lower == "profile.csv":
            return "supplier_profile", supplier_id
        if sub_lower == "components.csv":
            return "supplier_components", supplier_id
        if sub_lower.startswith("contracts/"):
            if DRAFT_CONTRACT_RE.search(Path(sub).stem):
                return "contract_amendment_draft", supplier_id
            return "contract", supplier_id
        if sub_lower.startswith("order_confirmations/"):
            return "order_confirmation", supplier_id
        if sub_lower.startswith("notices/"):
            return "notice", supplier_id
        return "supplier_other", supplier_id

    # Strip optional leading "acme/" or tenant root prefix
    parts = norm.split("/")
    sub_path = "/".join(parts[1:]) if len(parts) > 1 and parts[0] not in {
        "master", "erp", "logistics", "receiving", "context", "news"
    } else norm
    low = sub_path.lower()
    fname = Path(norm).name.lower()
    ext = Path(norm).suffix.lower()

    if low == "master/products.csv":
        return "master_products", None
    if low == "master/bom.csv":
        return "master_bom", None
    if low == "master/components.csv":
        return "master_components", None
    if low.startswith("erp/purchase_orders") and ext == ".csv":
        return "erp_po", None
    if low.startswith("erp/goods_receipts") and ext == ".csv":
        return "erp_gr", None
    if low.startswith("erp/stock") and ext == ".csv":
        return "erp_stock", None
    if low.startswith("erp/open_shipments") and ext == ".csv":
        return "erp_shipments", None
    if low.startswith("logistics/") and ext == ".xlsx":
        return "logistics_tracker", None
    if low.startswith("receiving/"):
        if "inspection_report" in fname:
            return "inspection_report", None
        if ext in IMAGE_OR_PDF_EXTS:
            return "receiving_scan", None
    if low.startswith("context/approval_policy"):
        return "policy", None
    if low.startswith("context/org_chart"):
        return "org_chart", None
    if low == "context/contacts.csv":
        return "contacts", None
    if low.startswith("context/weekly_plan") and ext == ".xlsx":
        return "weekly_plan", None
    if low.startswith("context/") and ("ecn" in fname or "engineering_change" in fname):
        return "ecn", None
    if low.startswith("context/") and any(tok in fname for tok in ("memo", "volume_round", "sourcing", "award")):
        return "sourcing_memo", None
    if low.startswith("news/") and ext == ".json":
        return "market_news", None

    return "other", None


def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _sniff_delimiter(sample: str) -> str:
    lines = [ln for ln in sample.splitlines()[:10] if ln.strip()]
    header = lines[0] if lines else ""
    snippet = "\n".join(lines)
    try:
        dialect = csv.Sniffer().sniff(snippet, delimiters=",;\t")
        if dialect.delimiter in (",", ";", "\t"):
            return dialect.delimiter
    except csv.Error:
        pass
    counts = {d: header.count(d) for d in (";", ",", "\t")}
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] > 0 else ","


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    text = _decode_text(path.read_bytes())
    if not text.strip():
        return []
    delim = _sniff_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    rows: list[dict[str, str]] = []
    for raw_row in reader:
        cleaned: dict[str, str] = {}
        for k, v in raw_row.items():
            if k is None:
                continue
            cleaned[k.strip()] = (v or "").strip()
        if any(cleaned.values()):
            rows.append(cleaned)
    return rows


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.strip().lower()).strip("_")


def _build_norm_row(row: dict[str, Any]) -> dict[str, Any]:
    return {_norm_key(str(k)): v for k, v in row.items() if k is not None}


def _pick(norm_row: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    for alias in aliases:
        if alias in norm_row:
            val = norm_row[alias]
            if val is not None and str(val).strip() != "":
                return val
    return None


def _pick_str(norm_row: dict[str, Any], aliases: tuple[str, ...]) -> str | None:
    val = _pick(norm_row, aliases)
    if val is None:
        return None
    s = str(val).strip()
    return s if s != "" else None


def _parse_number(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    s = str(val).strip()
    if not s or s.lower() in ("-", "n/a", "na", "null", "none", "tbd"):
        return None
    s = re.sub(r"[^\d,.\-+]", "", s)
    if not s:
        return None

    has_comma = "," in s
    has_dot = "." in s
    if has_comma and has_dot:
        if s.rfind(",") > s.rfind("."):
            # European 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:
            # US 1,234.56
            s = s.replace(",", "")
    elif has_comma:
        if re.match(r"^[+-]?[1-9]\d{0,2}(,\d{3})+$", s):
            # US comma-thousands: "10,000", "2,500", "1,234,567"
            s = s.replace(",", "")
        elif s.count(",") == 1:
            # European decimal comma: "3,3300", "12,50", "0,125"
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")

    try:
        return float(s)
    except ValueError:
        return None


def _parse_int(val: Any) -> int | None:
    num = _parse_number(val)
    return int(round(num)) if num is not None else None


def _parse_date(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()
    if not s or s.lower() in ("-", "n/a", "na", "null", "none", "tbd"):
        return None

    iso_match = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$", s)
    if iso_match:
        return f"{iso_match.group(1)}-{iso_match.group(2)}-{iso_match.group(3)}"

    slash_match = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if slash_match:
        p1, p2, yr = int(slash_match.group(1)), int(slash_match.group(2)), int(slash_match.group(3))
        if p1 > 12:
            day, month = p1, p2
        elif p2 > 12:
            month, day = p1, p2
        else:
            # SAP / US MM/DD/YYYY convention when both <= 12
            month, day = p1, p2
        try:
            return date(yr, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return s

    dot_match = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$", s)
    if dot_match:
        day, month, yr = int(dot_match.group(1)), int(dot_match.group(2)), int(dot_match.group(3))
        try:
            return date(yr, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return s

    ymd_slash = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", s)
    if ymd_slash:
        yr, month, day = int(ymd_slash.group(1)), int(ymd_slash.group(2)), int(ymd_slash.group(3))
        try:
            return date(yr, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return s

    return s


def _normalize_supplier_id(val: str | None) -> str | None:
    if val is None:
        return None
    s = val.strip()
    if not s:
        return None
    if s.isdigit():
        return f"SUP-{int(s):04d}"
    return s.upper() if s.lower().startswith("sup-") else s


def _normalize_po_line(val: str | None, from_sap: bool = False) -> str:
    if val is None:
        return "1"
    s = val.strip()
    if not s:
        return "1"
    if s.isdigit():
        num = int(s)
        # SAP EBELP uses 5-digit increments of 10 (e.g. 00010 -> 1, 00020 -> 2, 00520 -> 52)
        if (from_sap or (len(s) >= 4 and s.startswith("0"))) and num >= 10 and num % 10 == 0:
            return str(num // 10)
        return str(num)
    return s


def _normalize_po_status(val: str | None) -> str | None:
    if val is None:
        return None
    s = val.strip()
    low = s.lower()
    mapping = {
        "gl": "delivered",
        "lo": "cancelled",
        "open": "open",
        "delivered": "delivered",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "awaiting_approval": "awaiting_approval",
    }
    return mapping.get(low, low)


async def _download_remote_files(db: TaktDB, root: Path) -> int:
    load_env()
    base_url = (os.getenv("PORTAL_BASE_URL") or "").strip().rstrip("/")
    token = (os.getenv("PORTAL_TOKEN") or "").strip()
    if not base_url or not token:
        raise ValueError("PORTAL_BASE_URL and PORTAL_TOKEN must be set when fetch_remote=True")

    existing_sha: dict[str, str] = {
        r["path"]: r["sha256"]
        for r in db.conn.execute("SELECT path, sha256 FROM synced_files").fetchall()
    }

    headers = {"Authorization": f"Bearer {token}"}
    downloaded = 0
    async with httpx.AsyncClient(timeout=45.0, headers=headers) as client:
        resp = await client.get(f"{base_url}/api/v1/files")
        resp.raise_for_status()
        payload = resp.json()
        remote_files = payload.get("files") or []

        for item in remote_files:
            rel_path = (item.get("path") or "").lstrip("/")
            if not rel_path or Path(rel_path).name in IGNORED_FILENAMES:
                continue
            remote_sha = (item.get("sha256") or "").strip()
            local_path = root / rel_path
            local_sha = _sha256_file(local_path) if local_path.exists() else None
            db_sha = existing_sha.get(rel_path)

            if local_path.exists() and remote_sha and (local_sha == remote_sha or db_sha == remote_sha):
                continue

            file_url = item.get("url") or f"{base_url}/api/v1/files/{rel_path}"
            f_resp = await client.get(file_url)
            f_resp.raise_for_status()
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(f_resp.content)
            downloaded += 1

    return downloaded


def _upsert_synced_files(db: TaktDB, root: Path) -> list[tuple[str, str, str | None, Path]]:
    existing = {
        r["path"]: (r["sha256"], r["file_role"])
        for r in db.conn.execute("SELECT path, sha256, file_role FROM synced_files").fetchall()
    }
    discovered: list[tuple[str, str, str | None, Path]] = []

    with db.conn:
        for file_path in sorted(root.rglob("*")):
            if not file_path.is_file():
                continue
            if file_path.name in IGNORED_FILENAMES or file_path.name.startswith("."):
                continue

            rel_path = file_path.relative_to(root).as_posix()
            raw = file_path.read_bytes()
            sha256 = _sha256_bytes(raw)
            size_bytes = len(raw)
            file_role, supplier_id = classify_file(rel_path)
            if file_role == "other" and file_path.suffix.lower() in TABULAR_EXTS:
                file_role = _infer_tabular_file_role(file_path)
            discovered.append((rel_path, file_role, supplier_id, file_path))

            if rel_path in existing and existing[rel_path] == (sha256, file_role):
                db.conn.execute(
                    """
                    UPDATE synced_files
                    SET bytes = ?, file_role = ?, supplier_id = ?
                    WHERE path = ?
                    """,
                    (size_bytes, file_role, supplier_id, rel_path),
                )
            else:
                db.conn.execute(
                    """
                    INSERT INTO synced_files (
                        path, sha256, bytes, file_role, supplier_id,
                        extracted_at, extraction_status, extraction_json
                    )
                    VALUES (?, ?, ?, ?, ?, NULL, 'pending', NULL)
                    ON CONFLICT(path) DO UPDATE SET
                        sha256 = excluded.sha256,
                        bytes = excluded.bytes,
                        file_role = excluded.file_role,
                        supplier_id = excluded.supplier_id,
                        extracted_at = NULL,
                        extraction_status = 'pending',
                        extraction_json = NULL
                    """,
                    (rel_path, sha256, size_bytes, file_role, supplier_id),
                )

    return discovered


def _infer_role_from_headers(headers: set[str], is_xlsx: bool = False) -> str:
    """Infer canonical table role from normalized column headers for unseen paths."""
    if not headers:
        return "other"
    if ({"gr_number", "mblnr", "receipt_no"} & headers) or (
        {"qty_received", "received_qty"} & headers and {"po_number", "ebeln", "po_no"} & headers
    ):
        return "erp_gr"
    if (
        ({"po_number", "ebeln", "po_no", "order_number"} & headers)
        and ({"material_id", "matnr", "component_id", "quantity", "menge", "qty", "unit_price", "netpr", "price", "po_line", "ebelp"} & headers)
        and not ({"shipment_id", "shipment"} & headers)
    ):
        return "erp_po"
    if ({"material_id", "matnr", "component_id"} & headers) and (
        {"snapshot_date", "safety_stock", "min_stock", "days_of_cover", "stock_qty", "batch", "charg", "lot"} & headers
    ):
        return "erp_stock"
    if ({"shipment_id"} & headers) and (
        {"carrier_id", "route_id", "dest_site", "origin", "destination", "material_ids"} & headers
    ):
        return "erp_shipments"
    if ({"shipment", "shipment_id"} & headers) and (
        {"container_awb", "container_ref", "supplier", "supplier_name", "pos", "po_numbers", "etd", "eta"} & headers
    ):
        return "logistics_tracker" if (is_xlsx or "shipment" in headers or "container_awb" in headers) else "erp_shipments"
    if ("parent_id" in headers and "child_id" in headers) or (
        ({"parent", "parent_id", "product_id"} & headers)
        and ({"child", "child_id"} & headers)
        and ({"qty_per", "quantity", "qty"} & headers)
    ):
        return "master_bom"
    if ({"product_id", "fg_id"} & headers) and (
        {"plan_weekly_units", "weekly_plan", "weekly_units", "assembly_line", "std_cost_eur", "std_cost", "cost_eur", "product_line"} & headers
    ):
        return "master_products"
    if ({"component_id", "material_id", "matnr"} & headers) and (
        {"unit_price", "price", "netpr", "lead_time_days", "lead_time", "moq", "min_order_qty", "share", "allocation_share"} & headers
    ):
        return "supplier_components"
    if ({"component_id", "material_id"} & headers) and (
        {"uom", "abc_class", "drawing_rev", "critical", "is_critical", "description"} & headers
    ):
        return "master_components"
    if ({"supplier_id", "lifnr"} & headers) or (
        ({"name", "supplier_name"} & headers)
        and ({"payment_terms", "incoterm", "inco_terms", "qualification_status", "qual_status", "contact_email", "preferred_language", "legal_name"} & headers)
    ):
        return "supplier_profile"
    if (
        ({"name", "full_name"} & headers)
        and ({"role", "title"} & headers)
        and ({"email", "mail", "department", "dept"} & headers)
        and not ({"supplier_id", "carrier_id", "component_id", "product_id"} & headers)
    ):
        return "contacts"
    return "other"


def _infer_tabular_file_role(path: Path) -> str:
    """Sniff headers of an unclassified CSV/TSV/XLSX file to infer its canonical role."""
    ext = path.suffix.lower()
    if ext in {".csv", ".tsv"}:
        try:
            text = _decode_text(path.read_bytes())
        except OSError:
            return "other"
        if not text.strip():
            return "other"
        delim = "\t" if ext == ".tsv" else _sniff_delimiter(text)
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        for row in reader:
            cleaned = [c.strip() for c in row if c is not None and c.strip()]
            if not cleaned:
                continue
            return _infer_role_from_headers({_norm_key(c) for c in cleaned}, is_xlsx=False)
        return "other"

    if ext in {".xlsx", ".xls"}:
        try:
            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        except Exception:
            return "other"
        try:
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                    if idx > 10:
                        break
                    cells = [str(c).strip() if c is not None else "" for c in row]
                    if sum(1 for c in cells if c) < 2:
                        continue
                    role = _infer_role_from_headers({_norm_key(c) for c in cells if c}, is_xlsx=True)
                    if role != "other":
                        return role
        finally:
            wb.close()
    return "other"


def _read_xlsx_rows(path: Path) -> list[dict[str, Any]]:
    """Read rows from an XLSX workbook using the first recognized or non-empty header row."""
    try:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    except Exception:
        return []
    results: list[dict[str, Any]] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(values_only=True)
            headers: list[str] | None = None
            header_row_idx = 0
            fallback_headers: tuple[int, list[str]] | None = None
            buffered_after_fallback: list[tuple[int, tuple[Any, ...]]] = []

            for idx, row in enumerate(rows_iter, start=1):
                cells = [str(c).strip() if c is not None else "" for c in row]
                non_empty = [c for c in cells if c]
                if len(non_empty) < 2:
                    if fallback_headers is not None:
                        buffered_after_fallback.append((idx, row))
                    continue
                if _infer_role_from_headers({_norm_key(c) for c in non_empty}, is_xlsx=True) != "other":
                    headers = cells
                    header_row_idx = idx
                    break
                if fallback_headers is None:
                    fallback_headers = (idx, cells)
                else:
                    buffered_after_fallback.append((idx, row))
                if idx >= 10:
                    break

            if headers is None and fallback_headers is not None:
                header_row_idx, headers = fallback_headers
                for idx, row in buffered_after_fallback:
                    if not row or not any(v is not None and str(v).strip() != "" for v in row):
                        continue
                    rec: dict[str, Any] = {
                        headers[i]: row[i] if i < len(row) else None
                        for i in range(len(headers))
                        if headers[i]
                    }
                    rec["_source_row"] = idx
                    results.append(rec)

            if not headers:
                continue

            for idx, row in enumerate(rows_iter, start=header_row_idx + 1):
                if not row or not any(v is not None and str(v).strip() != "" for v in row):
                    continue
                rec = {
                    headers[i]: row[i] if i < len(row) else None
                    for i in range(len(headers))
                    if headers[i]
                }
                rec["_source_row"] = idx
                results.append(rec)
    finally:
        wb.close()
    return results


def _read_tabular_rows(path: Path) -> list[dict[str, Any]]:
    ext = path.suffix.lower()
    if ext in {".xlsx", ".xls"}:
        return _read_xlsx_rows(path)
    return _read_csv_rows(path)


def _load_logistics_tracker_xlsx(path: Path) -> list[dict[str, Any]]:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    results: list[dict[str, Any]] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(values_only=True)
            headers: list[str] | None = None
            header_row_idx = 0
            for idx, row in enumerate(rows_iter, start=1):
                cells = [str(c).strip() if c is not None else "" for c in row]
                if not any(cells):
                    continue
                norm_cells = [_norm_key(c) for c in cells]
                if "shipment" in norm_cells or "shipment_id" in norm_cells or "container_awb" in norm_cells:
                    headers = cells
                    header_row_idx = idx
                    break
            if not headers:
                continue

            for idx, row in enumerate(rows_iter, start=header_row_idx + 1):
                if not row or not any(v is not None and str(v).strip() != "" for v in row):
                    continue
                rec = {
                    headers[i]: row[i] if i < len(row) else None
                    for i in range(len(headers))
                    if headers[i]
                }
                rec["_source_row"] = idx
                results.append(rec)
    finally:
        wb.close()
    return results


def _reload_canonical_tables(
    db: TaktDB,
    discovered: list[tuple[str, str, str | None, Path]],
) -> dict[str, int]:
    tables_to_clear = (
        "suppliers",
        "products",
        "bom",
        "components",
        "supplier_components",
        "purchase_orders",
        "goods_receipts",
        "stock_batches",
        "shipments",
        "logistics_tracker",
        "contacts",
    )
    by_role: dict[str, list[tuple[str, str | None, Path]]] = {}
    for rel_path, role, sup_id, abs_path in discovered:
        by_role.setdefault(role, []).append((rel_path, sup_id, abs_path))

    counts: dict[str, int] = {t: 0 for t in tables_to_clear}

    with db.conn:
        for tbl in tables_to_clear:
            db.conn.execute(f"DELETE FROM {tbl}")

        # 1. suppliers
        supplier_currency: dict[str, str] = {}
        for rel_path, sup_id, abs_path in by_role.get("supplier_profile", []):
            for row in _read_tabular_rows(abs_path):
                row.pop("_source_row", None)
                nr = _build_norm_row(row)
                sid = _normalize_supplier_id(_pick_str(nr, ("supplier_id", "id", "lifnr"))) or sup_id
                if not sid:
                    continue
                curr = _pick_str(nr, ("currency", "waers"))
                if curr:
                    supplier_currency[sid] = curr
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO suppliers (
                        supplier_id, name, legal_name, category, country, city,
                        currency, payment_terms, incoterm, supplier_since, status,
                        qualification_status, contact_name, contact_email, phone,
                        preferred_language, notes, source_file
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        _pick_str(nr, ("name", "supplier_name")),
                        _pick_str(nr, ("legal_name",)),
                        _pick_str(nr, ("category",)),
                        _pick_str(nr, ("country",)),
                        _pick_str(nr, ("city",)),
                        curr,
                        _pick_str(nr, ("payment_terms",)),
                        _pick_str(nr, ("incoterm", "inco_terms")),
                        _parse_date(_pick(nr, ("supplier_since", "since"))),
                        _pick_str(nr, ("status",)),
                        _pick_str(nr, ("qualification_status", "qual_status")),
                        _pick_str(nr, ("contact_name", "contact")),
                        _pick_str(nr, ("contact_email", "email")),
                        _pick_str(nr, ("phone", "telephone")),
                        _pick_str(nr, ("preferred_language", "language", "lang")),
                        _pick_str(nr, ("notes", "note")),
                        rel_path,
                    ),
                )
                counts["suppliers"] += 1

        # 2. products
        for rel_path, _, abs_path in by_role.get("master_products", []):
            for row in _read_tabular_rows(abs_path):
                row.pop("_source_row", None)
                nr = _build_norm_row(row)
                pid = _pick_str(nr, ("product_id", "id", "fg_id"))
                if not pid:
                    continue
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO products (
                        product_id, name, plan_weekly_units, assembly_line, std_cost_eur, source_file
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        _pick_str(nr, ("name", "product_name", "description")),
                        _parse_number(_pick(nr, ("plan_weekly_units", "weekly_plan", "weekly_units"))),
                        _pick_str(nr, ("assembly_line", "line")),
                        _parse_number(_pick(nr, ("std_cost_eur", "std_cost", "cost_eur"))),
                        rel_path,
                    ),
                )
                counts["products"] += 1

        # 3. bom
        for rel_path, _, abs_path in by_role.get("master_bom", []):
            for row in _read_tabular_rows(abs_path):
                row.pop("_source_row", None)
                nr = _build_norm_row(row)
                parent_id = _pick_str(nr, ("parent_id", "product_id", "parent"))
                child_id = _pick_str(nr, ("child_id", "component_id", "material_id", "child"))
                qty_per = _parse_number(_pick(nr, ("qty_per", "quantity", "qty")))
                if not parent_id or not child_id or qty_per is None:
                    continue
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO bom (
                        parent_id, child_id, qty_per, valid_from, valid_to, source_file
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        parent_id,
                        child_id,
                        qty_per,
                        _parse_date(_pick(nr, ("valid_from",))),
                        _parse_date(_pick(nr, ("valid_to",))),
                        rel_path,
                    ),
                )
                counts["bom"] += 1

        # 4. components
        for rel_path, _, abs_path in by_role.get("master_components", []):
            for row in _read_tabular_rows(abs_path):
                row.pop("_source_row", None)
                nr = _build_norm_row(row)
                cid = _pick_str(nr, ("component_id", "material_id", "id"))
                if not cid:
                    continue
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO components (
                        component_id, description, category, uom, abc_class,
                        critical, drawing_rev, source_file
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        _pick_str(nr, ("description", "name")),
                        _pick_str(nr, ("category",)),
                        _pick_str(nr, ("uom", "unit")),
                        _pick_str(nr, ("abc_class", "abc")),
                        _pick_str(nr, ("critical", "is_critical")),
                        _pick_str(nr, ("drawing_rev", "rev")),
                        rel_path,
                    ),
                )
                counts["components"] += 1

        # 5. supplier_components
        for rel_path, sup_id, abs_path in by_role.get("supplier_components", []):
            for row in _read_tabular_rows(abs_path):
                row.pop("_source_row", None)
                nr = _build_norm_row(row)
                sid = _normalize_supplier_id(_pick_str(nr, ("supplier_id", "lifnr"))) or sup_id
                cid = _pick_str(nr, ("component_id", "material_id", "matnr"))
                if not sid or not cid:
                    continue
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO supplier_components (
                        supplier_id, component_id, description, share, unit_price,
                        currency, lead_time_days, moq, is_primary, note, source_file
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        cid,
                        _pick_str(nr, ("description", "name")),
                        _parse_number(_pick(nr, ("share", "allocation_share"))),
                        _parse_number(_pick(nr, ("unit_price", "price", "netpr"))),
                        _pick_str(nr, ("currency", "waers")) or supplier_currency.get(sid),
                        _parse_int(_pick(nr, ("lead_time_days", "lead_time"))),
                        _parse_int(_pick(nr, ("moq", "min_order_qty"))),
                        _pick_str(nr, ("is_primary", "primary")),
                        _pick_str(nr, ("note", "notes")),
                        rel_path,
                    ),
                )
                counts["supplier_components"] += 1

        # 6. purchase_orders
        for rel_path, _, abs_path in by_role.get("erp_po", []):
            for idx, row in enumerate(_read_tabular_rows(abs_path), start=2):
                src_row = int(row.pop("_source_row", idx))
                nr = _build_norm_row(row)
                po_num = _pick_str(nr, ("po_number", "ebeln", "po_no", "order_number"))
                if not po_num:
                    continue
                from_sap = "ebelp" in nr or "ebeln" in nr
                po_line = _normalize_po_line(_pick_str(nr, ("po_line", "ebelp", "line", "line_no")), from_sap=from_sap)
                sid = _normalize_supplier_id(_pick_str(nr, ("supplier_id", "lifnr", "vendor")))
                curr = _pick_str(nr, ("currency", "waers")) or (supplier_currency.get(sid) if sid else None)
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO purchase_orders (
                        po_number, po_line, supplier_id, material_id, plant, quantity,
                        unit_price, currency, order_date, requested_date, promised_date,
                        actual_delivery_date, status, buyer, incoterm, note,
                        source_file, source_row
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        po_num,
                        po_line,
                        sid,
                        _pick_str(nr, ("material_id", "matnr", "component_id")),
                        _pick_str(nr, ("plant", "werks", "site")),
                        _parse_number(_pick(nr, ("quantity", "menge", "qty"))),
                        _parse_number(_pick(nr, ("unit_price", "netpr", "price"))),
                        curr,
                        _parse_date(_pick(nr, ("order_date", "bedat", "po_date"))),
                        _parse_date(_pick(nr, ("requested_date", "eindt", "req_date"))),
                        _parse_date(_pick(nr, ("promised_date", "zzconf", "confirmed_date"))),
                        _parse_date(_pick(nr, ("actual_delivery_date", "wedat", "delivery_date"))),
                        _normalize_po_status(_pick_str(nr, ("status", "zzstat"))),
                        _pick_str(nr, ("buyer", "ernam")),
                        _pick_str(nr, ("incoterm", "inco1")),
                        _pick_str(nr, ("note", "notes", "remark")),
                        rel_path,
                        src_row,
                    ),
                )
                counts["purchase_orders"] += 1

        # 7. goods_receipts
        for rel_path, _, abs_path in by_role.get("erp_gr", []):
            for idx, row in enumerate(_read_tabular_rows(abs_path), start=2):
                src_row = int(row.pop("_source_row", idx))
                nr = _build_norm_row(row)
                gr_num = _pick_str(nr, ("gr_number", "mblnr", "receipt_no"))
                if not gr_num:
                    continue
                from_sap = "ebelp" in nr or "ebeln" in nr
                po_line = _normalize_po_line(_pick_str(nr, ("po_line", "ebelp", "line", "line_no")), from_sap=from_sap)
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO goods_receipts (
                        gr_number, gr_date, po_number, po_line, supplier_id,
                        material_id, plant, qty_ordered, qty_received,
                        delivery_note, inspector, remark, source_file, source_row
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gr_num,
                        _parse_date(_pick(nr, ("gr_date", "budat", "receipt_date"))),
                        _pick_str(nr, ("po_number", "ebeln")),
                        po_line,
                        _normalize_supplier_id(_pick_str(nr, ("supplier_id", "lifnr"))),
                        _pick_str(nr, ("material_id", "matnr", "component_id")),
                        _pick_str(nr, ("plant", "werks", "site")),
                        _parse_number(_pick(nr, ("qty_ordered", "ordered_qty"))),
                        _parse_number(_pick(nr, ("qty_received", "received_qty", "menge"))),
                        _pick_str(nr, ("delivery_note", "lfsnr", "dn_number")),
                        _pick_str(nr, ("inspector", "receiver")),
                        _pick_str(nr, ("remark", "note", "notes")),
                        rel_path,
                        src_row,
                    ),
                )
                counts["goods_receipts"] += 1

        # 8. stock_batches
        for rel_path, _, abs_path in by_role.get("erp_stock", []):
            for idx, row in enumerate(_read_tabular_rows(abs_path), start=2):
                src_row = int(row.pop("_source_row", idx))
                nr = _build_norm_row(row)
                mat_id = _pick_str(nr, ("material_id", "matnr", "component_id"))
                if not mat_id:
                    continue
                db.conn.execute(
                    """
                    INSERT INTO stock_batches (
                        snapshot_date, site, material_id, batch, quantity, uom,
                        safety_stock, days_of_cover, last_count, source_file, source_row
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _parse_date(_pick(nr, ("snapshot_date", "date"))),
                        _pick_str(nr, ("site", "plant", "werks")),
                        mat_id,
                        _pick_str(nr, ("batch", "charg", "lot")),
                        _parse_number(_pick(nr, ("quantity", "qty", "stock_qty"))),
                        _pick_str(nr, ("uom", "unit")),
                        _parse_number(_pick(nr, ("safety_stock", "min_stock"))),
                        _parse_number(_pick(nr, ("days_of_cover", "doc"))),
                        _parse_date(_pick(nr, ("last_count", "count_date"))),
                        rel_path,
                        src_row,
                    ),
                )
                counts["stock_batches"] += 1

        # 9. shipments
        for rel_path, _, abs_path in by_role.get("erp_shipments", []):
            for idx, row in enumerate(_read_tabular_rows(abs_path), start=2):
                src_row = int(row.pop("_source_row", idx))
                nr = _build_norm_row(row)
                shp_id = _pick_str(nr, ("shipment_id", "id"))
                if not shp_id:
                    continue
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO shipments (
                        shipment_id, carrier_id, mode, reference, supplier_id,
                        po_numbers, material_ids, route_id, origin, destination,
                        dest_site, etd, eta, status, updated_at, note,
                        source_file, source_row
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shp_id,
                        _pick_str(nr, ("carrier_id", "carrier")),
                        _pick_str(nr, ("mode",)),
                        _pick_str(nr, ("reference", "container_awb", "container_ref")),
                        _normalize_supplier_id(_pick_str(nr, ("supplier_id", "lifnr"))),
                        _pick_str(nr, ("po_numbers", "pos", "po_number")),
                        _pick_str(nr, ("material_ids", "materials", "material_id")),
                        _pick_str(nr, ("route_id", "route")),
                        _pick_str(nr, ("origin", "from")),
                        _pick_str(nr, ("destination", "to")),
                        _pick_str(nr, ("dest_site", "site", "plant")),
                        _parse_date(_pick(nr, ("etd",))),
                        _parse_date(_pick(nr, ("eta",))),
                        _pick_str(nr, ("status",)),
                        _pick_str(nr, ("updated_at",)),
                        _pick_str(nr, ("note", "notes")),
                        rel_path,
                        src_row,
                    ),
                )
                counts["shipments"] += 1

        # 10. logistics_tracker
        for rel_path, _, abs_path in by_role.get("logistics_tracker", []):
            for row in _load_logistics_tracker_xlsx(abs_path):
                src_row = int(row.pop("_source_row", 0))
                nr = _build_norm_row(row)
                shp_id = _pick_str(nr, ("shipment", "shipment_id"))
                if not shp_id:
                    continue
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO logistics_tracker (
                        shipment_id, carrier, mode, container_ref, supplier_name,
                        po_numbers, etd, eta, status, comment, source_file, source_row
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        shp_id,
                        _pick_str(nr, ("carrier", "carrier_id")),
                        _pick_str(nr, ("mode",)),
                        _pick_str(nr, ("container_awb", "container_ref", "reference")),
                        _pick_str(nr, ("supplier", "supplier_name")),
                        _pick_str(nr, ("pos", "po_numbers", "po_number")),
                        _parse_date(_pick(nr, ("etd",))),
                        _parse_date(_pick(nr, ("eta",))),
                        _pick_str(nr, ("status",)),
                        _pick_str(nr, ("comment", "comments", "note")),
                        rel_path,
                        src_row,
                    ),
                )
                counts["logistics_tracker"] += 1

        # 11. contacts
        for rel_path, _, abs_path in by_role.get("contacts", []):
            for row in _read_tabular_rows(abs_path):
                row.pop("_source_row", None)
                nr = _build_norm_row(row)
                name = _pick_str(nr, ("name", "full_name"))
                role = _pick_str(nr, ("role", "title")) or ""
                if not name or not role:
                    continue
                db.conn.execute(
                    """
                    INSERT OR REPLACE INTO contacts (
                        email, name, role, department, site, note, source_file
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _pick_str(nr, ("email", "mail")),
                        name,
                        role,
                        _pick_str(nr, ("department", "dept")),
                        _pick_str(nr, ("site", "plant", "location")),
                        _pick_str(nr, ("note", "notes")),
                        rel_path,
                    ),
                )
                counts["contacts"] += 1

    return counts


async def sync_from_portal(
    db: TaktDB,
    data_dir: str | Path = "acme-data",
    fetch_remote: bool = False,
) -> dict[str, Any]:
    """Incrementally sync portal files by SHA-256 and reload canonical SQL tables."""
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    if fetch_remote:
        downloaded = await _download_remote_files(db, root)

    discovered = _upsert_synced_files(db, root)
    table_counts = _reload_canonical_tables(db, discovered)
    from backend.app.agents.action_agent import replay_po_updates_from_threads

    replayed = replay_po_updates_from_threads(db)
    db.log_audit(
        case_id=None,
        actor="sync_worker",
        action="portal_sync",
        details={
            "fetch_remote": fetch_remote,
            "files_seen": len(discovered),
            "downloaded": downloaded,
            "po_updates_replayed": replayed,
            "tables": table_counts,
        },
    )
    return {
        "files_seen": len(discovered),
        "downloaded": downloaded,
        "tables": table_counts,
    }
