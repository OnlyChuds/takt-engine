"""Shared portfolio KPI metrics computed directly from canonical SQLite cases."""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.app.store.db import TaktDB

_INACTIVE_STATUSES = ("resolved", "dismissed")


def compute_portfolio_metrics(db: TaktDB) -> dict[str, Any]:
    """Compute canonical portfolio KPI totals from active cases and stock snapshots."""
    snap_row = db.conn.execute("SELECT MAX(snapshot_date) AS max_d FROM stock_batches").fetchone()
    as_of_date = str(snap_row["max_d"]).strip() if snap_row and snap_row["max_d"] else date.today().isoformat()

    rows = [
        dict(r)
        for r in db.conn.execute(
            "SELECT case_id, case_type, material_id, impact_eur, status FROM cases"
        ).fetchall()
    ]
    total_cases = len(rows)
    active = [c for c in rows if str(c.get("status") or "").strip().lower() not in _INACTIVE_STATUSES]

    line_stop_active = [c for c in active if c.get("case_type") == "line_stop_risk"]
    at_risk_parts = len({str(c.get("material_id") or c.get("case_id")) for c in line_stop_active})
    line_stop_exposure_eur = round(sum(float(c.get("impact_eur") or 0.0) for c in line_stop_active), 2)

    price_drift_eur = round(
        sum(float(c.get("impact_eur") or 0.0) for c in active if str(c.get("case_id") or "").startswith("price_drift:")),
        2,
    )
    ld_claim_eur = round(
        sum(float(c.get("impact_eur") or 0.0) for c in active if str(c.get("case_id") or "").startswith("ld_claim:")),
        2,
    )
    stock_correction_eur = round(
        sum(
            float(c.get("impact_eur") or 0.0)
            for c in active
            if str(c.get("case_id") or "").startswith(("scan_mismatch:", "aql_stock:"))
        ),
        2,
    )
    recoverable_eur = round(price_drift_eur + ld_claim_eur + stock_correction_eur, 2)

    sourcing_savings_eur = round(
        sum(float(c.get("impact_eur") or 0.0) for c in active if str(c.get("case_id") or "").startswith("sourcing_award:")),
        2,
    )
    # Exclude amendment_trap: to prevent double-counting accrued LD claims already tracked under ld_claim:.
    spend_at_risk_eur = round(
        sum(
            float(c.get("impact_eur") or 0.0)
            for c in active
            if str(c.get("case_id") or "").startswith(("contract_cliff:", "governance_block:"))
        ),
        2,
    )

    return {
        "as_of_date": as_of_date,
        "total_cases": total_cases,
        "at_risk_parts": at_risk_parts,
        "line_stop_exposure_eur": line_stop_exposure_eur,
        "price_drift_eur": price_drift_eur,
        "ld_claim_eur": ld_claim_eur,
        "stock_correction_eur": stock_correction_eur,
        "recoverable_eur": recoverable_eur,
        "sourcing_savings_eur": sourcing_savings_eur,
        "spend_at_risk_eur": spend_at_risk_eur,
    }
