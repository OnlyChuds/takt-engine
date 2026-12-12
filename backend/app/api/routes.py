"""FastAPI REST, SSE, and raw evidence file endpoints for Takt."""

from __future__ import annotations

import asyncio
import csv
import imaplib
import inspect
import io
import json
import logging
import mimetypes
import os
import re
import smtplib
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

import httpx
import openpyxl
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from openpyxl import load_workbook
from pydantic import BaseModel, Field

from backend.app.agents.progress import closure_record
from backend.app.comms.mail_client import MailClient
from backend.app.detect.detector import run_detectors
from backend.app.extract.doc_extractor import extract_priority_documents
from backend.app.extract.gemini_client import GeminiClient
from backend.app.store.db import DEFAULT_DB_PATH, TaktDB, utc_now_iso
from backend.app.store.events import event_bus
from backend.app.store.metrics import compute_portfolio_metrics
from backend.app.agents.tasks import pending_tasks
from backend.app.sync.portal_sync import sync_from_portal

REPO_ROOT = Path(__file__).resolve().parents[3]

MEDIA_TYPE_MAP: dict[str, str] = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".json": "application/json",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

router = APIRouter()
logger = logging.getLogger(__name__)
_BRIEF_REFRESH_STATE: dict[str, bool] = {"running": False}


# ---------------------------------------------------------------------------
# Dependencies & Helpers
# ---------------------------------------------------------------------------


def get_data_dir() -> Path:
    return Path(os.getenv("TAKT_DATA_DIR") or (REPO_ROOT / "acme-data"))


def get_db(request: Request) -> TaktDB:
    """Return a shared TaktDB bound to TAKT_DB_PATH (reloading if tests override env)."""
    desired = Path(os.getenv("TAKT_DB_PATH") or DEFAULT_DB_PATH)
    cached: TaktDB | None = getattr(request.app.state, "db", None)
    if cached is None or Path(cached.db_path) != desired:
        if cached is not None:
            cached.close()
        cached = TaktDB(desired)
        request.app.state.db = cached
    return cached


def get_db_lock(request: Request) -> asyncio.Lock:
    lock: asyncio.Lock | None = getattr(request.app.state, "db_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.db_lock = lock
    return lock


def get_autopilot_lock(request: Request) -> asyncio.Lock:
    lock: asyncio.Lock | None = getattr(request.app.state, "autopilot_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.autopilot_lock = lock
    return lock


def get_gemini() -> GeminiClient:
    return GeminiClient()


def get_mail() -> MailClient:
    return MailClient()


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _loads_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return fallback


def _mask_token(token: str | None) -> str:
    if not token:
        return ""
    s = str(token).strip()
    if not s:
        return ""
    if len(s) <= 6:
        return "*" * len(s)
    return f"{s[:3]}...{s[-4:]}"


def _serialize_case(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["options"] = _loads_json(item.get("options_json"), [])
    item["evidence"] = _loads_json(item.get("evidence_json"), [])
    return item


def _get_case_detail(db: TaktDB, case_id: str) -> dict[str, Any]:
    row = db.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")

    case_dict = _serialize_case(row)

    thread_rows = db.conn.execute(
        "SELECT * FROM email_threads WHERE case_id = ? ORDER BY id ASC",
        (case_id,),
    ).fetchall()
    threads: list[dict[str, Any]] = []
    for tr in thread_rows:
        td = dict(tr)
        td["parsed_update"] = _loads_json(td.get("parsed_update_json"), None)
        threads.append(td)

    audit_rows = db.conn.execute(
        "SELECT * FROM audit_log WHERE case_id = ? ORDER BY id ASC",
        (case_id,),
    ).fetchall()
    audit_log: list[dict[str, Any]] = []
    for ar in audit_rows:
        ad = dict(ar)
        ad["details"] = _loads_json(ad.get("details_json"), {})
        audit_log.append(ad)

    policy_row = db.conn.execute(
        "SELECT * FROM policies WHERE policy_key = ?",
        (case_dict.get("autonomy_policy_key"),),
    ).fetchone()
    supplier_row = None
    if case_dict.get("supplier_id"):
        supplier_row = db.conn.execute(
            "SELECT * FROM suppliers WHERE supplier_id = ?",
            (case_dict["supplier_id"],),
        ).fetchone()

    return {
        **case_dict,
        **_import_action_agent().automation_summary(db, row),
        "closure_record": closure_record(db, case_id) if row["status"] == "resolved" else None,
        "tasks": pending_tasks(db, case_id),
        "documents": [dict(row) for row in db.conn.execute(
            """SELECT id,thread_id,kind,filename,created_at FROM case_documents
               WHERE case_id=? ORDER BY id DESC""", (case_id,),
        )],
        "threads": threads,
        "audit_log": audit_log,
        "policy": dict(policy_row) if policy_row else None,
        "supplier": dict(supplier_row) if supplier_row else None,
    }


def _workspace_config_path(db: TaktDB) -> Path:
    return Path(db.db_path).parent / "workspace_config.json"


def _read_workspace_config(db: TaktDB) -> dict[str, Any]:
    cfg_path = _workspace_config_path(db)
    if cfg_path.exists():
        data = _loads_json(cfg_path.read_text(encoding="utf-8"), {})
        if isinstance(data, dict):
            return data
    return {}


def _public_workspace_config(raw: dict[str, Any], configured: bool) -> dict[str, Any]:
    token = raw.get("portal_token") or ""
    return {
        "company_name": raw.get("company_name") or "",
        "portal_url": raw.get("portal_url") or os.getenv("PORTAL_BASE_URL", ""),
        "portal_token": _mask_token(token),
        "has_portal_token": bool(token),
        "mail_address": raw.get("mail_address") or os.getenv("MAIL_ADDRESS", ""),
        "updated_at": raw.get("updated_at"),
        "configured": configured,
    }


def _import_action_agent() -> Any:
    from backend.app.agents import action_agent

    return action_agent


def _import_brief_agent() -> Any:
    from backend.app.agents import brief_agent

    return brief_agent


def _supports_kwarg(fn: Any, name: str) -> bool:
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _raise_endpoint_http_error(exc: Exception) -> None:
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, (httpx.HTTPError, smtplib.SMTPException, imaplib.IMAP4.error)):
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if isinstance(exc, RuntimeError):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    raise exc


# ---------------------------------------------------------------------------
# Pydantic Request Schemas
# ---------------------------------------------------------------------------


class DraftRequest(BaseModel):
    instruction: str | None = None
    draft_to: str | None = None


class ApproveRequest(BaseModel):
    actor: str | None = None
    draft_to: str | None = None
    draft_subject: str | None = None
    draft_body: str | None = None
    use_llm_draft: bool = False
    send_email: bool = True


class StatusRequest(BaseModel):
    status: str = Field(..., min_length=1)
    actor: str = "User"
    note: str | None = None


class AutopilotRequest(BaseModel):
    dry_run: bool = False
    limit: int | None = Field(default=None, ge=1)


class AutopilotToggleRequest(BaseModel):
    enabled: bool
    simulation_ends_at: datetime | None = None


class SyncRequest(BaseModel):
    fetch_remote: bool = False
    skip_extract: bool = False


class PolicyPatchRequest(BaseModel):
    autonomy_mode: str | None = None
    threshold_eur: float | None = None
    enabled: int | bool | None = None


class OnboardRequest(BaseModel):
    company_name: str = Field(..., min_length=1)
    portal_url: str | None = None
    portal_token: str | None = None
    mail_address: str | None = None
    trigger_sync: bool = False


# ---------------------------------------------------------------------------
# Routes (CRITICAL: sub-paths /cases/{case_id:path}/* BEFORE GET /cases/{case_id:path})
# ---------------------------------------------------------------------------


@router.get("/health")
async def health(db: TaktDB = Depends(get_db)) -> dict[str, Any]:
    count = int(db.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0])
    return {
        "status": "ok",
        "db_path": str(db.db_path),
        "cases": count,
    }


@router.get("/dashboard")
async def dashboard(db: TaktDB = Depends(get_db)) -> dict[str, Any]:
    metrics = compute_portfolio_metrics(db)
    as_of_date = metrics["as_of_date"]

    case_rows = [dict(r) for r in db.conn.execute("SELECT * FROM cases").fetchall()]
    total_cases = metrics["total_cases"]
    at_risk_parts = metrics["at_risk_parts"]

    active_threads = sum(
        1 for c in case_rows if c.get("status") in ("agent_sent", "reply_received")
    )
    total_thread_messages = int(db.conn.execute("SELECT COUNT(*) FROM email_threads").fetchone()[0])

    by_type: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    line_stop_by_mat: dict[str, dict[str, Any]] = {}

    for c in case_rows:
        ctype = str(c.get("case_type") or "unknown")
        sev = str(c.get("severity") or "unknown")
        st = str(c.get("status") or "unknown")
        by_type[ctype] = by_type.get(ctype, 0) + 1
        by_severity[sev] = by_severity.get(sev, 0) + 1
        by_status[st] = by_status.get(st, 0) + 1

        if (
            ctype == "line_stop_risk"
            and c.get("material_id")
            and st.strip().lower() not in ("resolved", "dismissed")
        ):
            mat = str(c["material_id"])
            cov_true = c.get("days_of_cover_true")
            prev = line_stop_by_mat.get(mat)
            if prev is None or (
                cov_true is not None
                and (prev.get("days_of_cover_true") is None or float(cov_true) < float(prev["days_of_cover_true"]))
            ):
                line_stop_by_mat[mat] = c

    audit_rows = db.conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 15").fetchall()
    recent_audit: list[dict[str, Any]] = []
    for ar in audit_rows:
        ad = dict(ar)
        ad["details"] = _loads_json(ad.get("details_json"), {})
        recent_audit.append(ad)

    last_sync_row = db.conn.execute(
        "SELECT * FROM audit_log WHERE action = 'portal_sync' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    last_sync_details = _loads_json(last_sync_row["details_json"], {}) if last_sync_row else {}
    synced_files_count = int(db.conn.execute("SELECT COUNT(*) FROM synced_files").fetchone()[0])
    extracted_docs_count = int(db.conn.execute("SELECT COUNT(*) FROM extracted_documents").fetchone()[0])
    contract_terms_count = int(db.conn.execute("SELECT COUNT(*) FROM contract_terms").fetchone()[0])
    doc_chunks_count = int(db.conn.execute("SELECT COUNT(*) FROM doc_chunks").fetchone()[0])
    last_sync_tables = last_sync_details["tables"] if isinstance(last_sync_details.get("tables"), dict) else {}
    erp_rows_count = sum(
        int(v) for v in last_sync_tables.values() if isinstance(v, (int, float))
    )
    if erp_rows_count == 0:
        erp_rows_count = sum(
            int(db.conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
            for tbl in (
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
        )
    last_sync = {
        "timestamp": last_sync_row["timestamp"] if last_sync_row else None,
        "files_seen": int(last_sync_details.get("files_seen") or synced_files_count),
        "downloaded": int(last_sync_details.get("downloaded") or 0),
        "tables": last_sync_tables,
        "erp_rows": erp_rows_count,
        "extracted_documents": extracted_docs_count,
        "contract_terms": contract_terms_count,
        "doc_chunks": doc_chunks_count,
    }

    stock_rows = db.conn.execute(
        """
        SELECT sb.material_id,
               c.description,
               c.abc_class,
               c.critical,
               SUM(COALESCE(sb.quantity, 0)) AS erp_stock,
               MAX(COALESCE(sb.safety_stock, 0)) AS safety_stock,
               MAX(sb.days_of_cover) AS days_of_cover_erp,
               MAX(sb.uom) AS uom
        FROM stock_batches sb
        JOIN components c ON c.component_id = sb.material_id
        WHERE COALESCE(sb.snapshot_date, ?) = ?
        GROUP BY sb.material_id
        ORDER BY days_of_cover_erp ASC
        """,
        (as_of_date, as_of_date),
    ).fetchall()

    stock_summary: list[dict[str, Any]] = []
    for sr in stock_rows:
        mat = sr["material_id"]
        ls_case = line_stop_by_mat.get(mat)
        doc_erp = (
            float(ls_case["days_of_cover_erp"])
            if ls_case and ls_case.get("days_of_cover_erp") is not None
            else (float(sr["days_of_cover_erp"]) if sr["days_of_cover_erp"] is not None else None)
        )
        doc_true = (
            float(ls_case["days_of_cover_true"])
            if ls_case and ls_case.get("days_of_cover_true") is not None
            else doc_erp
        )
        stock_summary.append(
            {
                "material_id": mat,
                "description": sr["description"],
                "abc_class": sr["abc_class"],
                "critical": sr["critical"],
                "uom": sr["uom"],
                "erp_stock": round(float(sr["erp_stock"] or 0.0), 2),
                "safety_stock": round(float(sr["safety_stock"] or 0.0), 2),
                "days_of_cover_erp": round(doc_erp, 2) if doc_erp is not None else None,
                "days_of_cover_true": round(doc_true, 2) if doc_true is not None else None,
                "case_id": ls_case.get("case_id") if ls_case else None,
                "severity": ls_case.get("severity") if ls_case else None,
                "at_risk": ls_case is not None,
            }
        )

    stock_summary.sort(
        key=lambda x: (
            x["days_of_cover_true"] if x["days_of_cover_true"] is not None else 999999.0,
            x["erp_stock"],
        )
    )

    resolved_cases = sum(1 for c in case_rows if c.get("status") == "resolved")
    documented = {c["case_id"] for c in case_rows if c["status"] == "resolved" and closure_record(db, c["case_id"])}
    resolved_value_eur = round(
        sum(float(c.get("impact_eur") or 0.0) for c in case_rows if c["case_id"] in documented),
        2,
    )
    contacted_cases = db.conn.execute(
        """SELECT COUNT(DISTINCT t.case_id) FROM email_threads t JOIN cases USING(case_id)
           WHERE t.direction='outbound'"""
    ).fetchone()[0]
    inbound_rows = db.conn.execute(
        """SELECT t.case_id,t.body,t.parsed_update_json,s.supplier_id FROM email_threads t
           LEFT JOIN cases c ON c.case_id=t.case_id LEFT JOIN suppliers s
           ON s.supplier_id=c.supplier_id AND lower(s.contact_email)=lower(t.from_email)
           WHERE t.direction='inbound'"""
    ).fetchall()
    commitment_flags = len({
        r["case_id"] for r in inbound_rows
        if (_loads_json(r["parsed_update_json"], {}) or {}).get("commitment_made") is True
    })
    quoted = set()
    for r in inbound_rows:
        data = _loads_json(r["parsed_update_json"], {}) or {}
        quote = data.get("commitment_quote")
        if (r["supplier_id"] and data.get("commitment_made") is True and isinstance(quote, str)
                and quote.strip() and quote in (r["body"] or "")):
            quoted.add(r["case_id"])
    outbound_sent = int(
        db.conn.execute("SELECT COUNT(*) FROM email_threads WHERE direction = 'outbound'").fetchone()[0]
    )
    po_schedules_updated = int(
        db.conn.execute(
            "SELECT COUNT(*) FROM purchase_orders WHERE note LIKE '%Reply confirmed%'"
        ).fetchone()[0]
    )
    agent_performance = {
        "resolved_cases": resolved_cases,
        "resolved_value_eur": resolved_value_eur,
        "documented_closures": len(documented),
        "commitment_flags": commitment_flags,
        "commitments_secured": len(quoted),
        "settlements_pending_review": db.conn.execute(
            """SELECT count(DISTINCT d.case_id) FROM case_documents d JOIN cases c USING(case_id)
               WHERE d.kind='settlement' AND c.status NOT IN ('resolved','dismissed')"""
        ).fetchone()[0],
        "po_schedules_updated": po_schedules_updated,
        "outbound_sent": outbound_sent,
        "inbound_replies": len(inbound_rows),
        "coverage_pct": round((contacted_cases / total_cases) * 100.0, 1) if total_cases else 0.0,
    }

    return {
        "as_of_date": as_of_date,
        "total_cases": total_cases,
        "at_risk_parts": at_risk_parts,
        "active_threads": active_threads,
        "total_thread_messages": total_thread_messages,
        "recoverable_eur": metrics["recoverable_eur"],
        "spend_at_risk_eur": metrics["spend_at_risk_eur"],
        "line_stop_exposure_eur": metrics["line_stop_exposure_eur"],
        "sourcing_savings_eur": metrics["sourcing_savings_eur"],
        "price_drift_eur": metrics["price_drift_eur"],
        "ld_claim_eur": metrics["ld_claim_eur"],
        "stock_correction_eur": metrics["stock_correction_eur"],
        "agent_performance": agent_performance,
        "by_type": by_type,
        "by_severity": by_severity,
        "by_status": by_status,
        "recent_audit": recent_audit,
        "last_sync": last_sync,
        "stock_summary": stock_summary,
    }


@router.get("/case-documents")
async def sent_documents(db: TaktDB = Depends(get_db)) -> list[dict[str, Any]]:
    """List actual outbound attachments, including repeated files sent to different recipients."""
    return [dict(row) for row in db.conn.execute(
        """SELECT d.id,d.thread_id,d.filename,d.kind,d.created_at,d.case_id,
                  e.to_email,e.subject,e.timestamp AS sent_at,c.title AS case_title,
                  COALESCE((SELECT name FROM contacts WHERE lower(email)=lower(e.to_email) LIMIT 1),
                           (SELECT contact_name FROM suppliers WHERE supplier_id=c.supplier_id
                            AND lower(contact_email)=lower(e.to_email))) AS recipient
           FROM case_documents d JOIN email_threads e ON e.id=d.thread_id AND e.case_id=d.case_id
           JOIN cases c ON c.case_id=d.case_id
           WHERE d.kind='sent' AND e.direction='outbound'
           ORDER BY e.id DESC,d.id ASC"""
    )]


def _workbook_preview(content: bytes) -> list[dict[str, Any]]:
    """Display the archived values, never recompute a schedule from current ERP data."""
    book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
    try:
        sheets = []
        for sheet in book.worksheets:
            rows = []
            for row in sheet.iter_rows(max_row=min(sheet.max_row, 1000), max_col=min(sheet.max_column, 50)):
                values = []
                for cell in row:
                    value = cell.value
                    if isinstance(value, datetime):
                        value = value.date().isoformat()
                    elif isinstance(value, (float, int)) and cell.number_format == "#,##0.00":
                        value = f"{value:,.2f}"
                    values.append("" if value is None else str(value))
                rows.append(values)
            sheets.append({"name": sheet.title, "rows": rows,
                           "truncated": sheet.max_row > 1000 or sheet.max_column > 50})
        return sheets
    finally:
        book.close()


@router.get("/case-documents/{document_id}/sheets")
async def case_document_sheets(document_id: int, db: TaktDB = Depends(get_db)) -> list[dict[str, Any]]:
    row = db.conn.execute(
        "SELECT content FROM case_documents WHERE id=? AND lower(filename) LIKE '%.xlsx'", (document_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Workbook not found")
    try:
        return await asyncio.to_thread(_workbook_preview, row["content"])
    except (BadZipFile, KeyError, ValueError, OSError) as exc:
        raise HTTPException(422, "Unable to preview this workbook") from exc


@router.get("/case-documents/{document_id}")
async def case_document(document_id: int, db: TaktDB = Depends(get_db), inline: bool = False) -> Response:
    row = db.conn.execute("SELECT filename,content FROM case_documents WHERE id=?", (document_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    name = row["filename"]
    disposition = "inline" if inline and name.lower().endswith(".pdf") else "attachment"
    return Response(content=row["content"], media_type=MEDIA_TYPE_MAP[Path(name).suffix],
                    headers={"Content-Disposition": f'{disposition}; filename="{name}"', "Cache-Control": "private, no-store"})


@router.get("/cases")
async def list_cases(
    case_type: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    status: str | None = Query(default=None),
    supplier_id: str | None = Query(default=None),
    db: TaktDB = Depends(get_db),
) -> list[dict[str, Any]]:
    sql = """
        SELECT c.*,
               COALESCE(p.autonomy_mode, 'human_approve') AS autonomy_mode,
               COALESCE(t.thread_count, 0) AS thread_count,
               s.name AS supplier_name
        FROM cases c
        LEFT JOIN policies p ON p.policy_key = c.autonomy_policy_key
        LEFT JOIN suppliers s ON s.supplier_id = c.supplier_id
        LEFT JOIN (
            SELECT case_id, COUNT(*) AS thread_count
            FROM email_threads
            GROUP BY case_id
        ) t ON t.case_id = c.case_id
        WHERE 1=1
    """
    params: list[Any] = []
    if case_type:
        sql += " AND c.case_type = ?"
        params.append(case_type)
    if severity:
        sql += " AND c.severity = ?"
        params.append(severity)
    if status:
        sql += " AND c.status = ?"
        params.append(status)
    if supplier_id:
        sql += " AND c.supplier_id = ?"
        params.append(supplier_id)

    sql += """
        ORDER BY
            CASE c.severity
                WHEN 'critical' THEN 0
                WHEN 'high' THEN 1
                WHEN 'medium' THEN 2
                ELSE 3
            END ASC,
            COALESCE(c.impact_eur, 0) DESC,
            c.case_id ASC
    """
    rows = db.conn.execute(sql, params).fetchall()
    agent = _import_action_agent()
    result = []
    for row in rows:
        result.append({
            **_serialize_case(row),
            **agent.automation_summary(db, row),
        })
    return result


@router.post("/cases/{case_id:path}/draft")
async def generate_draft(
    case_id: str,
    payload: DraftRequest = Body(default_factory=DraftRequest),
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    async with db_lock:
        exists = db.conn.execute("SELECT 1 FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    if not exists:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")

    agent = _import_action_agent()
    try:
        gemini = get_gemini()
        kwargs: dict[str, Any] = {
            "instruction": payload.instruction,
            "draft_to": payload.draft_to,
        }
        if _supports_kwarg(agent.generate_case_draft, "db_lock"):
            kwargs["db_lock"] = db_lock
        await _maybe_await(
            agent.generate_case_draft(
                db,
                gemini,
                case_id,
                **kwargs,
            )
        )
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        _raise_endpoint_http_error(exc)
    async with db_lock:
        return _get_case_detail(db, case_id)


@router.post("/cases/{case_id:path}/approve")
async def approve_case(
    case_id: str,
    payload: ApproveRequest = Body(default_factory=ApproveRequest),
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    async with db_lock:
        exists = db.conn.execute("SELECT 1 FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    if not exists:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")

    agent = _import_action_agent()
    mail = get_mail()
    result: Any = None
    try:
        gemini = get_gemini()
        kwargs: dict[str, Any] = {
            "actor": payload.actor,
            "draft_to": payload.draft_to,
            "draft_subject": payload.draft_subject,
            "draft_body": payload.draft_body,
            "use_llm_draft": payload.use_llm_draft,
            "send_email": payload.send_email,
        }
        if _supports_kwarg(agent.approve_and_send_case, "db_lock"):
            kwargs["db_lock"] = db_lock
        result = await _maybe_await(
            agent.approve_and_send_case(
                db,
                mail,
                gemini,
                case_id,
                **kwargs,
            )
        )
    except (ValueError, RuntimeError, httpx.HTTPError, smtplib.SMTPException) as exc:
        _raise_endpoint_http_error(exc)
    async with db_lock:
        detail = _get_case_detail(db, case_id)
    if isinstance(result, dict):
        return {**result, "case": detail}
    return {"result": result, "case": detail}


@router.post("/cases/{case_id:path}/status")
async def update_case_status(
    case_id: str,
    payload: StatusRequest,
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    new_status = payload.status.strip()
    if not new_status:
        raise HTTPException(status_code=400, detail="Status must not be empty")
    if new_status == "resolved" and not (payload.note or "").strip():
        raise HTTPException(status_code=400, detail="Add the evidence or decision supporting closure.")

    now = utc_now_iso()
    async with db_lock:
        row = db.conn.execute("SELECT status FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")
        old_status = row["status"]
        with db.conn:
            db.conn.execute(
                "UPDATE cases SET status = ?, updated_at = ? WHERE case_id = ?",
                (new_status, now, case_id),
            )
        db.log_audit(
            case_id=case_id,
            actor=payload.actor,
            action="case_status_changed",
            details={
                "old_status": old_status,
                "new_status": new_status,
                "note": payload.note,
            },
        )
        detail = _get_case_detail(db, case_id)

    event_bus.publish(
        "case_status_changed",
        {
            "case_id": case_id,
            "old_status": old_status,
            "new_status": new_status,
            "actor": payload.actor,
            "note": payload.note,
        },
    )
    return detail


@router.get("/cases/{case_id:path}")
async def get_case(case_id: str, db: TaktDB = Depends(get_db)) -> dict[str, Any]:
    return _get_case_detail(db, case_id)


@router.get("/agents/autopilot")
async def get_autopilot_status(
    request: Request,
    db_lock: asyncio.Lock = Depends(get_autopilot_lock),
) -> dict[str, Any]:
    enabled = getattr(request.app.state, "autopilot_enabled", None)
    if enabled is None:
        enabled = os.getenv("AUTOPILOT_CONTINUOUS", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        request.app.state.autopilot_enabled = enabled
    allowed, end = request.app.state.db.autopilot_settings()
    return {
        "enabled": bool(enabled and allowed), "running": db_lock.locked(),
        "simulation_ends_at": end.isoformat() if end else None,
    }


@router.post("/agents/autopilot")
async def set_autopilot_status(
    request: Request,
    payload: AutopilotToggleRequest,
    db_lock: asyncio.Lock = Depends(get_autopilot_lock),
) -> dict[str, Any]:
    db = request.app.state.db
    _, end = db.autopilot_settings()
    settings: dict[str, Any] = {"enabled": bool(payload.enabled)}
    now = datetime.now(timezone.utc)
    if payload.simulation_ends_at is not None:
        requested = payload.simulation_ends_at
        if requested.tzinfo is None or not now < requested <= now + timedelta(hours=6):
            raise HTTPException(422, "Set a timezone-aware simulation cutoff within the next six hours.")
        end = min(end, requested) if end and end > now else requested
    if end and end > now:
        settings["simulation_ends_at"] = end.isoformat()
    request.app.state.autopilot_enabled = bool(payload.enabled)
    db.log_audit(None, "User", "autopilot_toggled", settings)
    if payload.enabled:
        wake_event: asyncio.Event | None = getattr(request.app.state, "autopilot_wake", None)
        if wake_event is not None and not db_lock.locked():
            wake_event.set()
    event_bus.publish("autopilot_toggled", {"enabled": bool(payload.enabled)})
    return {**settings, "running": db_lock.locked()}


@router.post("/agents/run-autopilot")
async def run_autopilot(
    payload: AutopilotRequest = Body(default_factory=AutopilotRequest),
    db: TaktDB = Depends(get_db),
    autopilot_lock: asyncio.Lock = Depends(get_autopilot_lock),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    if not payload.dry_run and autopilot_lock.locked():
        return {
            "eligible": 0,
            "processed": [],
            "dry_run": False,
            "queued": False,
            "already_running": True,
            "message": "Autopilot cycle is already running — live updates will stream via SSE",
        }

    agent = _import_action_agent()
    mail = get_mail()
    try:
        gemini = get_gemini()
        kwargs: dict[str, Any] = {
            "dry_run": payload.dry_run,
            "limit": payload.limit,
        }
        if _supports_kwarg(agent.run_autonomous_chases, "db_lock"):
            kwargs["db_lock"] = db_lock
        async with autopilot_lock:
            result = await _maybe_await(
                agent.run_autonomous_chases(
                    db,
                    mail,
                    gemini,
                    **kwargs,
                )
            )
    except (ValueError, RuntimeError, httpx.HTTPError, smtplib.SMTPException) as exc:
        _raise_endpoint_http_error(exc)
    return result if isinstance(result, dict) else {"result": result}


@router.post("/mail/poll")
async def poll_mail(
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    agent = _import_action_agent()
    mail = get_mail()
    try:
        gemini = get_gemini()
        result = await _maybe_await(
            agent.poll_and_process_replies(
                db,
                mail,
                gemini,
                data_dir=str(get_data_dir()),
                db_lock=db_lock,
            )
        )
    except (ValueError, RuntimeError, httpx.HTTPError, imaplib.IMAP4.error) as exc:
        _raise_endpoint_http_error(exc)
    return result if isinstance(result, dict) else {"result": result}


@router.post("/sync")
async def trigger_sync(
    payload: SyncRequest = Body(default_factory=SyncRequest),
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    data_dir = get_data_dir()
    try:
        async with db_lock:
            sync_summary = await sync_from_portal(
                db,
                data_dir=data_dir,
                fetch_remote=payload.fetch_remote,
            )

            extract_summary: dict[str, Any] | None = None
            if not payload.skip_extract:
                gemini = get_gemini()
                extract_summary = await extract_priority_documents(db, gemini, data_dir=data_dir)

            cases = run_detectors(db)
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        _raise_endpoint_http_error(exc)
    summary = {
        "sync": sync_summary,
        "extract": extract_summary,
        "cases_count": len(cases),
    }
    event_bus.publish("sync_completed", summary)
    return summary


@router.get("/brief")
async def get_brief(
    refresh: bool = Query(default=False),
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    agent = _import_brief_agent()

    # Stale-while-revalidate: serve cached brief instantly, regenerate in background.
    if not refresh and hasattr(agent, "read_cached_brief"):
        async with db_lock:
            cached, fresh = agent.read_cached_brief(db)
        if cached is not None:
            if fresh:
                return cached
            if not _BRIEF_REFRESH_STATE["running"]:
                _BRIEF_REFRESH_STATE["running"] = True

                async def _regen() -> None:
                    try:
                        gemini_bg = get_gemini()
                        bg_kwargs: dict[str, Any] = {"force_refresh": True}
                        if _supports_kwarg(agent.generate_executive_brief, "db_lock"):
                            bg_kwargs["db_lock"] = db_lock
                        await _maybe_await(
                            agent.generate_executive_brief(db, gemini_bg, **bg_kwargs)
                        )
                        event_bus.publish("brief_generated", {"refresh": True, "regenerated": True})
                    except Exception:  # noqa: BLE001
                        logger.exception("Background brief regeneration failed")
                    finally:
                        _BRIEF_REFRESH_STATE["running"] = False

                asyncio.create_task(_regen())
            return {**cached, "refreshing": True}

    try:
        gemini = get_gemini()
        fg_kwargs: dict[str, Any] = {"force_refresh": refresh}
        if _supports_kwarg(agent.generate_executive_brief, "db_lock"):
            fg_kwargs["db_lock"] = db_lock
        result = await _maybe_await(
            agent.generate_executive_brief(db, gemini, **fg_kwargs)
        )
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        _raise_endpoint_http_error(exc)
    event_bus.publish(
        "brief_generated",
        {
            "refresh": refresh,
            "cached": bool(result.get("cached")) if isinstance(result, dict) else False,
        },
    )
    return result if isinstance(result, dict) else {"brief": result}


@router.get("/policies")
async def list_policies(db: TaktDB = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.conn.execute("SELECT * FROM policies ORDER BY rowid ASC").fetchall()
    return [dict(r) for r in rows]


@router.patch("/policies/{policy_key}")
async def patch_policy(
    policy_key: str,
    payload: PolicyPatchRequest,
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    if payload.autonomy_mode is not None:
        candidate_mode = payload.autonomy_mode.strip()
        if candidate_mode not in {"auto_act", "human_approve"}:
            raise HTTPException(
                status_code=400,
                detail="autonomy_mode must be 'auto_act' or 'human_approve'",
            )
    if payload.threshold_eur is not None and float(payload.threshold_eur) < 0:
        raise HTTPException(status_code=400, detail="threshold_eur must be >= 0")

    async with db_lock:
        existing = db.conn.execute(
            "SELECT * FROM policies WHERE policy_key = ?",
            (policy_key,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail=f"Policy not found: {policy_key}")

        old = dict(existing)
        new_mode = (
            payload.autonomy_mode.strip()
            if payload.autonomy_mode is not None
            else old["autonomy_mode"]
        )
        new_thresh = (
            float(payload.threshold_eur)
            if payload.threshold_eur is not None
            else float(old["threshold_eur"])
        )
        if payload.enabled is not None:
            new_enabled = 1 if bool(payload.enabled) else 0
        else:
            new_enabled = int(old["enabled"])

        now = utc_now_iso()
        with db.conn:
            db.conn.execute(
                """
                UPDATE policies
                SET autonomy_mode = ?, threshold_eur = ?, enabled = ?, updated_at = ?
                WHERE policy_key = ?
                """,
                (new_mode, new_thresh, new_enabled, now, policy_key),
            )

        updated = dict(
            db.conn.execute("SELECT * FROM policies WHERE policy_key = ?", (policy_key,)).fetchone()
        )
        db.log_audit(
            case_id=None,
            actor="User",
            action="policy_updated",
            details={
                "policy_key": policy_key,
                "old": {
                    "autonomy_mode": old["autonomy_mode"],
                    "threshold_eur": old["threshold_eur"],
                    "enabled": old["enabled"],
                },
                "new": {
                    "autonomy_mode": updated["autonomy_mode"],
                    "threshold_eur": updated["threshold_eur"],
                    "enabled": updated["enabled"],
                },
            },
        )
    event_bus.publish("policy_updated", updated)
    return updated


@router.get("/search")
async def search_documents(
    q: str = Query(..., min_length=1),
    supplier_id: str | None = Query(default=None),
    top_k: int = Query(default=5, ge=1, le=50),
    db: TaktDB = Depends(get_db),
) -> list[dict[str, Any]]:
    query_embedding: list[float] | None = None
    try:
        gemini = get_gemini()
        emb = await gemini.embed_text(q)
        if emb:
            query_embedding = emb
    except Exception:  # noqa: BLE001
        query_embedding = None

    return db.hybrid_search(
        query=q,
        query_embedding=query_embedding,
        supplier_id=supplier_id,
        top_k=top_k,
    )


def _resolve_data_file(path: str) -> tuple[str, Path]:
    raw = path.strip()
    if not raw or "\x00" in raw or raw.lower().startswith("email:"):
        raise HTTPException(status_code=400, detail="Invalid file path")

    normalized = raw.replace("\\", "/")
    if normalized.startswith("/") or normalized.startswith("~"):
        raise HTTPException(status_code=400, detail="Absolute paths are not allowed")

    parts = Path(normalized).parts
    if ".." in parts:
        raise HTTPException(status_code=400, detail="Path traversal is not allowed")

    if normalized.startswith("acme-data/"):
        normalized = normalized[len("acme-data/") :]

    base_dir = get_data_dir().resolve()
    candidate = (base_dir / normalized).resolve()
    if not candidate.is_relative_to(base_dir):
        raise HTTPException(status_code=400, detail="Path resolves outside data directory")
    if not candidate.exists() or not candidate.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {normalized}")
    return normalized, candidate


def _parse_locator_row(locator: str | None) -> int | None:
    if not locator:
        return None
    m = re.search(r"\brow\s*(\d+)\b", locator, flags=re.IGNORECASE)
    if not m:
        return None
    try:
        val = int(m.group(1))
        return val if val >= 1 else None
    except ValueError:
        return None


def _sniff_csv_delim(text: str) -> str:
    header = text.splitlines()[0] if text.splitlines() else ""
    try:
        dialect = csv.Sniffer().sniff(header, delimiters=",;\t")
        if dialect.delimiter in (",", ";", "\t"):
            return dialect.delimiter
    except csv.Error:
        pass
    return ";" if header.count(";") > header.count(",") else ","


def _slice_table_preview(
    headers: list[str],
    rows_with_num: list[tuple[int, list[Any]]],
    target_file_row: int | None,
    max_rows: int = 25,
) -> dict[str, Any]:
    total_rows = len(rows_with_num)
    target_idx: int | None = None
    if target_file_row is not None and total_rows > 0:
        for idx, (file_row, _vals) in enumerate(rows_with_num):
            if file_row == target_file_row:
                target_idx = idx
                break
        if target_idx is None and target_file_row >= 2:
            fallback_idx = target_file_row - 2
            if 0 <= fallback_idx < total_rows:
                target_idx = fallback_idx

    if target_idx is not None:
        start = max(0, target_idx - max_rows // 2)
        end = min(total_rows, start + max_rows)
        if end - start < max_rows:
            start = max(0, end - max_rows)
        sliced = [vals for _rnum, vals in rows_with_num[start:end]]
        highlighted_row: int | None = target_idx - start
    else:
        sliced = [vals for _rnum, vals in rows_with_num[:max_rows]]
        highlighted_row = None

    return {
        "kind": "table",
        "headers": headers,
        "rows": sliced,
        "total_rows": total_rows,
        "highlighted_row": highlighted_row,
        "truncated": total_rows > len(sliced),
    }


def _preview_docx(candidate: Path) -> dict[str, Any]:
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(candidate, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError) as exc:
        raise HTTPException(status_code=422, detail=f"Unable to parse DOCX file: {exc}") from exc

    body = root.find(f"{w_ns}body")
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []
    if body is not None:
        for child in body:
            if child.tag == f"{w_ns}p":
                txt = "".join(t.text or "" for t in child.iter(f"{w_ns}t")).strip()
                if txt:
                    paragraphs.append(txt)
            elif child.tag == f"{w_ns}tbl":
                tbl_rows: list[list[str]] = []
                for tr in child.findall(f"{w_ns}tr"):
                    row_cells: list[str] = []
                    for tc in tr.findall(f"{w_ns}tc"):
                        cell_parts = [
                            "".join(t.text or "" for t in p.iter(f"{w_ns}t")).strip()
                            for p in tc.findall(f"{w_ns}p")
                        ]
                        row_cells.append(" ".join(p for p in cell_parts if p))
                    if any(row_cells):
                        tbl_rows.append(row_cells)
                if tbl_rows:
                    tables.append(tbl_rows)
    return {
        "kind": "document",
        "paragraphs": paragraphs,
        "tables": tables,
    }


@router.get("/files/raw")
async def serve_raw_file(path: str = Query(..., min_length=1)) -> FileResponse:
    _, candidate = _resolve_data_file(path)
    ext = candidate.suffix.lower()
    media_type = MEDIA_TYPE_MAP.get(ext) or mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
    return FileResponse(
        path=str(candidate),
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{candidate.name}"'},
    )


@router.get("/files/preview")
async def preview_file(
    path: str = Query(..., min_length=1),
    locator: str | None = Query(default=None),
) -> dict[str, Any]:
    normalized, candidate = _resolve_data_file(path)
    ext = candidate.suffix.lower()
    target_row = _parse_locator_row(locator)

    if ext in (".csv", ".tsv"):
        text = candidate.read_bytes().decode("utf-8-sig", errors="replace")
        delim = "\t" if ext == ".tsv" else _sniff_csv_delim(text)
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        all_rows = list(reader)
        headers = [str(c).strip() for c in all_rows[0]] if all_rows else []
        data_rows: list[tuple[int, list[Any]]] = []
        for idx, r in enumerate(all_rows[1:], start=2):
            if any(str(c).strip() for c in r):
                padded = [str(r[i]).strip() if i < len(r) else "" for i in range(max(len(headers), len(r)))]
                data_rows.append((idx, padded))
        return {"path": normalized, **_slice_table_preview(headers, data_rows, target_row)}

    if ext in (".xlsx", ".xls"):
        try:
            wb = openpyxl.load_workbook(candidate, data_only=True, read_only=True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=415,
                detail=f"Spreadsheet preview unsupported for {candidate.name}: {exc}",
            ) from exc
        try:
            ws = wb[wb.sheetnames[0]]
            headers = []
            header_row_idx = 0
            data_rows_xl: list[tuple[int, list[Any]]] = []
            for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                cells = [
                    cell.isoformat()[:10] if hasattr(cell, "isoformat") else (str(cell).strip() if cell is not None else "")
                    for cell in row
                ]
                if not any(cells):
                    continue
                if not headers:
                    headers = cells
                    header_row_idx = idx
                elif idx > header_row_idx:
                    data_rows_xl.append((idx, [cells[i] if i < len(cells) else "" for i in range(len(headers))]))
        finally:
            wb.close()
        return {"path": normalized, **_slice_table_preview(headers, data_rows_xl, target_row)}

    if ext == ".json":
        try:
            data = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid JSON file: {exc}") from exc
        return {"path": normalized, "kind": "json", "data": data}

    if ext == ".docx":
        return {"path": normalized, **_preview_docx(candidate)}

    if ext in (".txt", ".md"):
        text = candidate.read_bytes().decode("utf-8-sig", errors="replace")
        return {
            "path": normalized,
            "kind": "text",
            "text": text[:4000],
            "truncated": len(text) > 4000,
        }

    raise HTTPException(status_code=415, detail=f"Preview not available for {ext}; use /api/files/raw")


@router.get("/onboard")
async def get_onboard_config(db: TaktDB = Depends(get_db)) -> dict[str, Any]:
    raw = _read_workspace_config(db)
    return _public_workspace_config(raw, configured=bool(raw.get("company_name")))


@router.post("/onboard")
async def save_onboard_config(
    payload: OnboardRequest,
    db: TaktDB = Depends(get_db),
    db_lock: asyncio.Lock = Depends(get_db_lock),
) -> dict[str, Any]:
    existing = _read_workspace_config(db)
    now = utc_now_iso()
    token_to_save = (
        payload.portal_token.strip()
        if payload.portal_token is not None
        else str(existing.get("portal_token") or "")
    )
    portal_url_to_save = (
        payload.portal_url.strip()
        if payload.portal_url is not None
        else str(existing.get("portal_url") or "")
    )
    mail_address_to_save = (
        payload.mail_address.strip()
        if payload.mail_address is not None
        else str(existing.get("mail_address") or "")
    )

    if portal_url_to_save:
        if not portal_url_to_save.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="portal_url must start with http:// or https://")
        headers = {"Authorization": f"Bearer {token_to_save}"} if token_to_save else {}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(f"{portal_url_to_save.rstrip('/')}/api/v1/files", headers=headers)
                resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = 400 if exc.response.status_code in (400, 401, 403, 404) else 502
            raise HTTPException(
                status_code=status,
                detail=f"Portal connectivity check failed (HTTP {exc.response.status_code})",
            ) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Unable to reach portal at {portal_url_to_save}: {exc}",
            ) from exc

    config_data = {
        "company_name": payload.company_name.strip(),
        "portal_url": portal_url_to_save,
        "portal_token": token_to_save,
        "mail_address": mail_address_to_save,
        "updated_at": now,
    }

    if portal_url_to_save:
        os.environ["PORTAL_BASE_URL"] = portal_url_to_save
    if token_to_save:
        os.environ["PORTAL_TOKEN"] = token_to_save

    async with db_lock:
        cfg_path = _workspace_config_path(db)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(config_data, indent=2, ensure_ascii=False), encoding="utf-8")

        db.log_audit(
            case_id=None,
            actor="User",
            action="workspace_onboarded",
            details={
                "company_name": config_data["company_name"],
                "portal_url": config_data["portal_url"],
                "mail_address": config_data["mail_address"],
                "has_portal_token": bool(token_to_save),
                "trigger_sync": payload.trigger_sync,
            },
        )

    sync_result: dict[str, Any] | None = None
    if payload.trigger_sync:
        fetch_remote = bool(portal_url_to_save and token_to_save)
        data_dir = get_data_dir()
        try:
            async with db_lock:
                sync_result = await sync_from_portal(db, data_dir=data_dir, fetch_remote=fetch_remote)
                extract_summary: dict[str, Any] | None = None
                if (os.getenv("GEMINI_API_KEY") or "").strip():
                    gemini = get_gemini()
                    extract_summary = await extract_priority_documents(db, gemini, data_dir=data_dir)
                cases = run_detectors(db)
                sync_result["extract"] = extract_summary
                sync_result["cases_count"] = len(cases)
        except (ValueError, RuntimeError, httpx.HTTPError) as exc:
            _raise_endpoint_http_error(exc)
        event_bus.publish("sync_completed", sync_result)

    return {
        "status": "ok",
        "config": _public_workspace_config(config_data, configured=True),
        "sync": sync_result,
    }


@router.get("/events")
async def stream_events(request: Request) -> StreamingResponse:
    async def event_generator() -> AsyncIterator[str]:
        for evt in event_bus.recent(15):
            yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"

        sub = event_bus.subscribe()
        next_task: asyncio.Task[dict[str, Any]] = asyncio.create_task(sub.__anext__())
        try:
            while True:
                if await request.is_disconnected():
                    break
                done, _ = await asyncio.wait({next_task}, timeout=15.0)
                if next_task in done:
                    try:
                        evt = next_task.result()
                    except StopAsyncIteration:
                        break
                    yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                    next_task = asyncio.create_task(sub.__anext__())
                else:
                    yield ": keepalive\n\n"
        finally:
            if not next_task.done():
                next_task.cancel()
                try:
                    await next_task
                except (asyncio.CancelledError, StopAsyncIteration):
                    pass
            await sub.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
