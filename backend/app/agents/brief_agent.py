"""1-Page Executive Brief agent combining deterministic SQL metrics with LLM synthesis."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from backend.app.extract.gemini_client import GeminiClient
from backend.app.store.db import TaktDB, utc_now_iso
from backend.app.store.metrics import compute_portfolio_metrics

logger = logging.getLogger(__name__)

DEFAULT_BRIEF_CACHE_PATH = Path(__file__).resolve().parents[2] / "data" / "brief_cache.json"


@contextlib.asynccontextmanager
async def _maybe_lock(lock: asyncio.Lock | None) -> AsyncIterator[None]:
    if lock is None:
        yield
    else:
        async with lock:
            yield


def _safe_json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def _build_deterministic_commercial_summary(
    metrics: dict[str, Any],
    llm_summary: Any = None,
) -> dict[str, Any]:
    """Build exact Python-computed commercial recovery breakdown matching portfolio metrics."""
    price_drift_eur = round(float(metrics.get("price_drift_eur") or 0.0), 2)
    ld_claim_eur = round(float(metrics.get("ld_claim_eur") or 0.0), 2)
    stock_correction_eur = round(float(metrics.get("stock_correction_eur") or 0.0), 2)
    total_recoverable_eur = round(
        float(
            metrics.get("recoverable_eur")
            if metrics.get("recoverable_eur") is not None
            else (price_drift_eur + ld_claim_eur + stock_correction_eur)
        ),
        2,
    )
    sourcing_savings_eur = round(float(metrics.get("sourcing_savings_eur") or 0.0), 2)

    llm_actions: dict[str, str] = {}
    if isinstance(llm_summary, dict) and isinstance(llm_summary.get("breakdown"), list):
        for item in llm_summary["breakdown"]:
            if not isinstance(item, dict):
                continue
            cat = str(item.get("category") or "").strip().lower()
            act = str(item.get("action") or "").strip()
            if cat and act:
                llm_actions[cat] = act

    def _pick_action(keys: tuple[str, ...], default: str) -> str:
        for cat, act in llm_actions.items():
            if any(k in cat for k in keys):
                return act
        return default

    return {
        "total_recoverable_eur": total_recoverable_eur,
        "sourcing_savings_eur": sourcing_savings_eur,
        "breakdown": [
            {
                "category": "Price Drift",
                "amount_eur": price_drift_eur,
                "action": _pick_action(
                    ("price", "drift"),
                    "Issue formal credit-note demands and reset open PO prices to signed Annex A baselines.",
                ),
            },
            {
                "category": "Liquidated Damages",
                "amount_eur": ld_claim_eur,
                "action": _pick_action(
                    ("ld", "liquidated", "damage"),
                    "Enforce contractual late-delivery LD claims or apply as negotiation offset on LTA renewals.",
                ),
            },
            {
                "category": "ERP & Quality Stock Valuation",
                "amount_eur": stock_correction_eur,
                "action": _pick_action(
                    ("erp", "quality", "stock", "migo", "aql"),
                    "Post SAP MIGO reversals and block or re-inspect AQL-failed inventory lots.",
                ),
            },
        ],
    }


def _compute_deterministic_brief_context(
    db: TaktDB,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str, str]:
    """Compute exact SQL aggregates, live reply summaries, and prioritized case lists for the executive brief."""
    portfolio_metrics = compute_portfolio_metrics(db)

    agg_row = db.conn.execute(
        "SELECT COALESCE(MAX(updated_at), '') AS latest_updated_at FROM cases"
    ).fetchone()
    latest_updated_at = str(agg_row["latest_updated_at"]) if agg_row else ""
    thread_ts_row = db.conn.execute("SELECT COALESCE(MAX(timestamp), '') AS latest_ts FROM email_threads").fetchone()
    latest_thread_ts = str(thread_ts_row["latest_ts"]) if thread_ts_row else ""

    latest_replies: dict[str, dict[str, Any]] = {}
    for tr in db.conn.execute(
        """
        SELECT case_id, from_email, parsed_update_json, timestamp
        FROM email_threads
        WHERE direction = 'inbound'
        ORDER BY id DESC
        """
    ).fetchall():
        cid = str(tr["case_id"])
        parsed_u = _safe_json_loads(tr["parsed_update_json"], {})
        if not isinstance(parsed_u, dict):
            parsed_u = {}
        reply_entry = {
            "from_email": str(tr["from_email"] or ""),
            "timestamp": str(tr["timestamp"] or ""),
            "sentiment": str(parsed_u.get("sentiment") or ""),
            "summary": str(parsed_u.get("summary_en") or ""),
            "sender_out_of_office": bool(parsed_u.get("sender_out_of_office", False)),
            "redirect_to_role_or_person": parsed_u.get("redirect_to_role_or_person"),
        }
        if cid not in latest_replies:
            latest_replies[cid] = {
                "latest_reply_from": reply_entry["from_email"],
                "latest_reply_sentiment": reply_entry["sentiment"],
                "latest_reply_summary": reply_entry["summary"],
                "recent_inbound_replies": [reply_entry],
            }
        elif len(latest_replies[cid]["recent_inbound_replies"]) < 3:
            latest_replies[cid]["recent_inbound_replies"].append(reply_entry)

    escalations_by_case: dict[str, list[dict[str, Any]]] = {}
    for ar in db.conn.execute(
        """
        SELECT case_id, action, details_json, timestamp
        FROM audit_log
        WHERE action IN ('auto_escalated_ooo', 'auto_redirected_recipient')
          AND COALESCE(case_id, '') != ''
        ORDER BY id DESC
        """
    ).fetchall():
        cid = str(ar["case_id"])
        details = _safe_json_loads(ar["details_json"], {})
        if not isinstance(details, dict):
            details = {}
        escalations_by_case.setdefault(cid, []).append(
            {
                "action": str(ar["action"]),
                "from": details.get("from"),
                "to": details.get("to"),
                "to_name": details.get("to_name"),
                "reason": details.get("reason"),
                "timestamp": str(ar["timestamp"] or ""),
            }
        )

    contacts = [
        {"name": str(r["name"]), "role": str(r["role"])}
        for r in db.conn.execute("SELECT name, role FROM contacts WHERE COALESCE(name, '') != '' ORDER BY name").fetchall()
    ]

    by_type = {
        r["case_type"]: int(r["cnt"])
        for r in db.conn.execute("SELECT case_type, COUNT(*) AS cnt FROM cases WHERE status NOT IN ('resolved','dismissed') GROUP BY case_type").fetchall()
    }
    by_severity = {
        r["severity"]: int(r["cnt"])
        for r in db.conn.execute("SELECT severity, COUNT(*) AS cnt FROM cases WHERE status NOT IN ('resolved','dismissed') GROUP BY severity").fetchall()
    }

    active_threads_row = db.conn.execute(
        "SELECT COUNT(*) AS cnt FROM cases WHERE status IN ('agent_sent', 'reply_received')"
    ).fetchone()
    email_threads_row = db.conn.execute("SELECT COUNT(*) AS cnt FROM email_threads").fetchone()
    active_threads = int(active_threads_row["cnt"]) if active_threads_row else 0
    total_thread_messages = int(email_threads_row["cnt"]) if email_threads_row else 0

    line_stop_rows = db.conn.execute(
        """
        SELECT case_id, title, summary, supplier_id, material_id, po_number,
               severity, impact_eur, impact_label, days_of_cover_erp, days_of_cover_true,
               owner_name, owner_email, recommended_action, options_json, status
        FROM cases
        WHERE case_type = 'line_stop_risk'
          AND status NOT IN ('resolved', 'dismissed')
        ORDER BY
          CASE LOWER(severity) WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END ASC,
          COALESCE(days_of_cover_true, 9999.0) ASC,
          COALESCE(impact_eur, 0.0) DESC
        """
    ).fetchall()

    line_stop_cases: list[dict[str, Any]] = []
    for r in line_stop_rows:
        reply_meta = latest_replies.get(r["case_id"], {})
        esc_meta = escalations_by_case.get(r["case_id"], [])
        line_stop_cases.append(
            {
                "case_id": r["case_id"],
                "title": r["title"],
                "summary": r["summary"],
                "supplier_id": r["supplier_id"],
                "material_id": r["material_id"],
                "po_number": r["po_number"],
                "severity": r["severity"],
                "impact_eur": round(float(r["impact_eur"] or 0.0), 2),
                "impact_label": r["impact_label"],
                "days_of_cover_erp": r["days_of_cover_erp"],
                "days_of_cover_true": r["days_of_cover_true"],
                "owner_name": r["owner_name"],
                "owner_email": r["owner_email"],
                "recommended_action": r["recommended_action"],
                "options": _safe_json_loads(r["options_json"], []),
                "status": r["status"],
                **reply_meta,
                **({"owner_escalations": esc_meta} if esc_meta else {}),
            }
        )

    commercial_rows = db.conn.execute(
        """
        SELECT case_id, case_type, severity, title, summary, supplier_id, material_id,
               po_number, impact_eur, impact_label, owner_name, owner_email, recommended_action, status
        FROM cases
        WHERE case_type IN ('commercial_leakage', 'erp_governance')
          AND status NOT IN ('resolved', 'dismissed')
        ORDER BY COALESCE(impact_eur, 0.0) DESC,
          CASE LOWER(severity) WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END ASC
        """
    ).fetchall()

    commercial_cases = []
    for r in commercial_rows:
        esc_meta = escalations_by_case.get(r["case_id"], [])
        commercial_cases.append(
            {
                "case_id": r["case_id"],
                "case_type": r["case_type"],
                "severity": r["severity"],
                "title": r["title"],
                "summary": r["summary"],
                "supplier_id": r["supplier_id"],
                "material_id": r["material_id"],
                "po_number": r["po_number"],
                "impact_eur": round(float(r["impact_eur"] or 0.0), 2),
                "impact_label": r["impact_label"],
                "owner_name": r["owner_name"],
                "owner_email": r["owner_email"],
                "recommended_action": r["recommended_action"],
                "status": r["status"],
                **latest_replies.get(r["case_id"], {}),
                **({"owner_escalations": esc_meta} if esc_meta else {}),
            }
        )

    metrics = {
        **portfolio_metrics,
        "by_type": by_type,
        "by_severity": by_severity,
        "active_threads": active_threads,
        "total_thread_messages": total_thread_messages,
    }
    return metrics, line_stop_cases, commercial_cases, contacts, latest_updated_at, latest_thread_ts


def _cache_key(db: TaktDB, metrics: dict[str, Any], updated: str, thread_ts: str) -> dict[str, Any]:
    return {
        "db_path": str(db.db_path), "metrics": metrics, "latest_updated_at": updated,
        "latest_thread_ts": thread_ts,
        "active_cases": [list(r) for r in db.conn.execute(
            "SELECT case_id,status FROM cases WHERE status NOT IN ('resolved','dismissed') ORDER BY case_id"
        )],
    }


def read_cached_brief(db: TaktDB) -> tuple[dict[str, Any] | None, bool]:
    """Return (cached_brief, is_fresh) without calling the LLM. Brief is None if no cache exists."""
    if not DEFAULT_BRIEF_CACHE_PATH.exists():
        return None, False
    try:
        payload = json.loads(DEFAULT_BRIEF_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, False
    if not isinstance(payload.get("brief"), dict):
        return None, False
    metrics, _, _, _, latest_updated_at, latest_thread_ts = _compute_deterministic_brief_context(db)
    cache_key = _cache_key(db, metrics, latest_updated_at, latest_thread_ts)
    stored_key = payload.get("_cache_key") if isinstance(payload.get("_cache_key"), dict) else {}
    if "active_cases" in stored_key and stored_key.get("active_cases") != cache_key["active_cases"]:
        return None, False
    if "db_path" in stored_key and stored_key.get("db_path") != cache_key["db_path"]:
        return None, False
    fresh = stored_key == cache_key
    result = dict(payload["brief"])
    result["metrics"] = metrics
    if isinstance(result.get("commercial_recovery_summary"), dict) or "commercial_recovery_summary" in result:
        result["commercial_recovery_summary"] = _build_deterministic_commercial_summary(
            metrics,
            result.get("commercial_recovery_summary"),
        )
    result["cached"] = True
    return result, fresh


async def generate_executive_brief(
    db: TaktDB,
    gemini: GeminiClient,
    force_refresh: bool = False,
    db_lock: asyncio.Lock | None = None,
) -> dict[str, Any]:
    """Generate (or return cached) 1-Page Executive Brief with Line-Down Risk first."""
    async with _maybe_lock(db_lock):
        metrics, line_stop_cases, commercial_cases, contacts, latest_updated_at, latest_thread_ts = (
            _compute_deterministic_brief_context(db)
        )
        cache_key = _cache_key(db, metrics, latest_updated_at, latest_thread_ts)

    if not force_refresh and DEFAULT_BRIEF_CACHE_PATH.exists():
        try:
            cached_payload = json.loads(DEFAULT_BRIEF_CACHE_PATH.read_text(encoding="utf-8"))
            if cached_payload.get("_cache_key") == cache_key and isinstance(cached_payload.get("brief"), dict):
                result = dict(cached_payload["brief"])
                result["metrics"] = metrics
                result["commercial_recovery_summary"] = _build_deterministic_commercial_summary(
                    metrics,
                    result.get("commercial_recovery_summary"),
                )
                result["cached"] = True
                return result
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Ignoring unreadable brief cache %s: %s", DEFAULT_BRIEF_CACHE_PATH, exc)

    prompt = f"""You are Takt's Executive Chief of Staff preparing a 1-Page Executive Brief for the Head of Procurement / Operations.

Follow this strict prioritization rule:
1. **Line-Down Risk First**: Highlight assembly/production continuity threats with true vs. ERP days of cover, concrete decision options, trade-offs, and a clear recommendation.
2. **Top Decisions Needed**: Surface the highest-impact decisions requiring executive or owner sign-off (line-down escalations, expiring contracts, commercial claims, ERP governance blocks).
3. **Commercial Recovery & Valuation Summary**: Report only estimated open price and delay claims, never realized savings. Exclude inventory adjustments and duplicate waiver exposure.

Strict grounding rules:
- Use ONLY exact `case_id`s, numbers, days of cover, owner names, and EUR totals from the deterministic data below.
- Always assign each case's current active `owner_name` (respecting any `owner_escalations` / out-of-office redirects rather than an out-of-office contact).
- Do not fabricate any figures or case IDs.

Deterministic Portfolio Metrics:
{json.dumps(metrics, ensure_ascii=False, indent=2)}

Line-Stop Risk Cases (ordered by urgency):
{json.dumps(line_stop_cases, ensure_ascii=False, indent=2)}

Top Commercial Leakage & ERP Governance Cases (ordered by EUR impact):
{json.dumps(commercial_cases, ensure_ascii=False, indent=2)}

Internal Stakeholders Directory:
{json.dumps(contacts, ensure_ascii=False, indent=2)}

Return strictly valid JSON with this exact structure:
{{
  "headline": "concise 1-line status headline",
  "executive_summary": "2-3 sentence summary grounded in exact numbers",
  "line_down_priorities": [
    {{
      "case_id": "...",
      "part_or_shipment": "...",
      "true_cover_days": float or null,
      "erp_cover_days": float or null,
      "recommended_option": "...",
      "trade_off": "...",
      "urgency": "immediate|this_week"
    }}
  ],
  "top_decisions": [
    {{
      "case_id": "...",
      "decision_title": "...",
      "owner": "...",
      "impact_eur": float,
      "recommendation": "...",
      "supplier_ask": "concise supplier position or renewal ask from case/latest reply, or null",
      "our_give": "concise leverage, LD offset, or concession we offer, or null",
      "validation_owner": "named internal role/person from Internal Stakeholders Directory to validate first, or null",
      "prerequisite": "concrete precondition before sign-off (e.g., commercial check / recovery plan), or null"
    }}
  ],
  "commercial_recovery_summary": {{
    "total_recoverable_eur": {metrics["recoverable_eur"]},
    "sourcing_savings_eur": {metrics["sourcing_savings_eur"]},
    "breakdown": [
      {{"category": "...", "amount_eur": float, "action": "..."}}
    ]
  }}
}}
"""

    parsed, model_used = await gemini.generate_json(prompt, reasoning=True, temperature=0.1)

    commercial_summary = _build_deterministic_commercial_summary(
        metrics,
        parsed.get("commercial_recovery_summary"),
    )

    line_ids = {c["case_id"] for c in line_stop_cases}
    decision_ids = line_ids | {c["case_id"] for c in commercial_cases}
    brief: dict[str, Any] = {
        "headline": str(parsed.get("headline") or f"Supply & Commercial Brief ({metrics['as_of_date']})").strip(),
        "executive_summary": str(parsed.get("executive_summary") or "").strip(),
        "line_down_priorities": [r for r in parsed.get("line_down_priorities") or []
                                 if isinstance(r, dict) and r.get("case_id") in line_ids],
        "top_decisions": [r for r in parsed.get("top_decisions") or []
                          if isinstance(r, dict) and r.get("case_id") in decision_ids],
        "commercial_recovery_summary": commercial_summary,
        "metrics": metrics,
        "generated_at": utc_now_iso(),
        "model_used": model_used,
        "cached": False,
    }

    try:
        DEFAULT_BRIEF_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_BRIEF_CACHE_PATH.write_text(
            json.dumps({"_cache_key": cache_key, "brief": brief}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("Failed to write brief cache %s: %s", DEFAULT_BRIEF_CACHE_PATH, exc)

    return brief
