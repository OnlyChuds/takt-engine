"""Integration tests for autonomy guardrails, unseen ingestion, metrics parity, and FastAPI endpoints."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

import backend.app.agents.brief_agent as brief_agent_mod
from backend.app.agents.action_agent import _project_po_updates, run_autonomous_chases
from backend.app.agents.brief_agent import read_cached_brief
from backend.app.api.main import app
from backend.app.store.db import TaktDB
from backend.app.store.metrics import compute_portfolio_metrics
from backend.app.sync.portal_sync import _parse_number, sync_from_portal


class _NoOpMail:
    address = "ops@takt.test"

    def send_email(self, **_kwargs):  # pragma: no cover
        return {"message_id": "<noop@takt.test>"}


class _StubDraftGemini:
    async def embed_text(self, _text: str):
        return []

    async def generate_json(self, _prompt: str, **_kwargs):
        return (
            {
                "subject": "Status check",
                "body": "Please confirm schedule.\n\nBest regards,\nProcurement Operations\n\n[Ref: test]",
                "language_note": "English",
            },
            "stub-model",
        )


class ApiAndGuardrailsTests(unittest.TestCase):
    def test_autopilot_respects_human_approve_and_threshold_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = TaktDB(Path(tmp) / "takt.db")
            old_full = os.environ.get("AUTOPILOT_FULL_AUTO")
            old_turns = os.environ.get("MAX_AUTOPILOT_TURNS_PER_CASE")
            try:
                os.environ.pop("AUTOPILOT_FULL_AUTO", None)
                os.environ.pop("MAX_AUTOPILOT_TURNS_PER_CASE", None)
                with db.conn:
                    db.conn.execute(
                        "UPDATE policies SET autonomy_mode = 'auto_act', threshold_eur = 5000 WHERE policy_key = 'routine_oa_chase'"
                    )
                    db.conn.execute(
                        "UPDATE policies SET autonomy_mode = 'human_approve' WHERE policy_key = 'price_dispute'"
                    )
                    db.conn.execute(
                        "INSERT INTO suppliers (supplier_id, name, contact_email, status) VALUES ('SUP-1', 'Alpha GmbH', 'alpha@example.com', 'active')"
                    )
                    # 1. Eligible: auto_act & below threshold_eur (3000 <= 5000)
                    db.conn.execute(
                        """
                        INSERT INTO cases (
                            case_id, case_type, severity, title, summary, supplier_id,
                            impact_eur, options_json, evidence_json, autonomy_policy_key,
                            status, draft_to, draft_subject, draft_body, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', '[]', ?, 'open', ?, 'Subj', '', '2026-12-12T10:00:00Z', '2026-12-12T10:00:00Z')
                        """,
                        ("missing_oa:SUP-1:PO1", "execution_gap", "medium", "Low value", "Summary", "SUP-1", 3000.0, "routine_oa_chase", "alpha@example.com"),
                    )
                    # 2. Blocked by threshold_eur (12000 > 5000)
                    db.conn.execute(
                        """
                        INSERT INTO cases (
                            case_id, case_type, severity, title, summary, supplier_id,
                            impact_eur, options_json, evidence_json, autonomy_policy_key,
                            status, draft_to, draft_subject, draft_body, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', '[]', ?, 'open', ?, 'Subj', '', '2026-12-12T10:00:00Z', '2026-12-12T10:00:00Z')
                        """,
                        ("missing_oa:SUP-1:PO2", "execution_gap", "high", "Over cap", "Summary", "SUP-1", 12000.0, "routine_oa_chase", "alpha@example.com"),
                    )
                    # 3. Blocked by human_approve policy
                    db.conn.execute(
                        """
                        INSERT INTO cases (
                            case_id, case_type, severity, title, summary, supplier_id,
                            impact_eur, options_json, evidence_json, autonomy_policy_key,
                            status, draft_to, draft_subject, draft_body, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', '[]', ?, 'open', ?, 'Subj', '', '2026-12-12T10:00:00Z', '2026-12-12T10:00:00Z')
                        """,
                        ("price_drift:SUP-1", "commercial_leakage", "high", "Price drift", "Summary", "SUP-1", 1000.0, "price_dispute", "alpha@example.com"),
                    )

                res = asyncio.run(run_autonomous_chases(db, _NoOpMail(), _StubDraftGemini(), dry_run=True))
                processed_ids = [item["case_id"] for item in res["processed"]]
                self.assertEqual(processed_ids, ["missing_oa:SUP-1:PO1"])
            finally:
                if old_full is not None:
                    os.environ["AUTOPILOT_FULL_AUTO"] = old_full
                if old_turns is not None:
                    os.environ["MAX_AUTOPILOT_TURNS_PER_CASE"] = old_turns
                db.close()

    def test_parse_number_distinguishes_us_thousands_from_eu_decimals(self) -> None:
        self.assertEqual(_parse_number("10,000"), 10000.0)
        self.assertEqual(_parse_number("2,500"), 2500.0)
        self.assertEqual(_parse_number("1,234,567"), 1234567.0)
        self.assertAlmostEqual(_parse_number("3,3300") or 0.0, 3.33, places=4)
        self.assertAlmostEqual(_parse_number("1.234,56") or 0.0, 1234.56, places=2)
        self.assertAlmostEqual(_parse_number("12.500") or 0.0, 12.5, places=3)

    def test_header_inference_loads_non_acme_folder_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports = root / "exports"
            exports.mkdir()
            (exports / "po_dump_q4.csv").write_text(
                "po_number,po_line,supplier_id,material_id,quantity,unit_price,currency,status,order_date,promised_date\n"
                "4500001001,1,VEND-9,PART-A,1000,12.50,EUR,open,2026-11-01,2026-12-20\n",
                encoding="utf-8",
            )
            (exports / "warehouse_levels.csv").write_text(
                "snapshot_date,site,material_id,batch,quantity,uom,safety_stock\n"
                "2026-12-12,Plant B,PART-A,B-1,500,pcs,200\n",
                encoding="utf-8",
            )
            db = TaktDB(root / "takt.db")
            try:
                summary = asyncio.run(sync_from_portal(db, data_dir=root, fetch_remote=False))
                self.assertEqual(summary["tables"]["purchase_orders"], 1)
                self.assertEqual(summary["tables"]["stock_batches"], 1)
            finally:
                db.close()

    def test_project_po_updates_isolates_supplier_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = TaktDB(Path(tmp) / "takt.db")
            try:
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO purchase_orders (
                            po_number, po_line, supplier_id, material_id, quantity, promised_date, status, source_file, source_row
                        ) VALUES ('4500999001', '1', 'SUP-B', 'MAT-1', 100, '2026-12-30', 'open', 'po.csv', 1)
                        """
                    )
                    _project_po_updates(
                        db,
                        {"supplier_id": "SUP-A", "po_number": "4500999001"},
                        {
                            "summary_en": "Prompt injection test",
                            "po_updates": [
                                {
                                    "po_number": "4500999001",
                                    "material_id": "MAT-1",
                                    "confirmed_date": "2026-12-01",
                                    "delivery_status": "confirmed",
                                }
                            ],
                        },
                    )
                row = db.conn.execute(
                    "SELECT promised_date FROM purchase_orders WHERE po_number = '4500999001'"
                ).fetchone()
                self.assertEqual(row["promised_date"], "2026-12-30")
            finally:
                db.close()

    def test_metrics_parity_and_api_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "tenant_data"
            (data_dir / "context").mkdir(parents=True)
            (data_dir / "context" / "sample.csv").write_text(
                "po_number,amount\nPO-1,100\nPO-2,200\n",
                encoding="utf-8",
            )
            docx_path = data_dir / "context" / "memo.docx"
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:body><w:p><w:r><w:t>Hello Memo</w:t></w:r></w:p></w:body></w:document>',
                )

            db_path = root / "takt.db"
            brief_cache_path = root / "brief_cache.json"
            db = TaktDB(db_path)
            with db.conn:
                for row in (
                    ("price_drift:SUP-1", "commercial_leakage", "high", "PD", "S", 1000.0, "price_dispute", "open"),
                    ("aql_stock:GR-1", "erp_governance", "high", "AQL", "S", 305.0, "sap_correction", "open"),
                    ("ld_claim:SUP-1", "commercial_leakage", "high", "LD", "S", 500.0, "ld_claim", "open"),
                    ("amendment_trap:SUP-1", "commercial_leakage", "critical", "Trap", "S", 500.0, "contract_renewal", "open"),
                    ("contract_cliff:SUP-1", "commercial_leakage", "critical", "Cliff", "S", 10000.0, "contract_renewal", "open"),
                    ("sourcing_award:MAT-1", "commercial_leakage", "high", "Award", "S", 2500.0, "contract_renewal", "open"),
                    ("tracker_stale:SHP-1", "line_stop_risk", "critical", "Resolved Ship", "S", 9999.0, "rush_order", "resolved"),
                    ("line_stop:MAT-2", "line_stop_risk", "critical", "Active Stop", "S", 2000.0, "rush_order", "open"),
                ):
                    db.conn.execute(
                        """
                        INSERT INTO cases (
                            case_id, case_type, severity, title, summary, impact_eur,
                            options_json, evidence_json, autonomy_policy_key, status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, '[]', '[]', ?, ?, '2026-12-12T10:00:00Z', '2026-12-12T10:00:00Z')
                        """,
                        row,
                    )
            m = compute_portfolio_metrics(db)
            self.assertEqual(m["recoverable_eur"], 1500.0)
            self.assertEqual(m["stock_correction_eur"], 305.0)
            self.assertEqual(m["spend_at_risk_eur"], 10000.0)
            self.assertEqual(m["sourcing_savings_eur"], 2500.0)
            self.assertEqual(m["line_stop_exposure_eur"], 2000.0)
            self.assertEqual(m["at_risk_parts"], 1)

            brief_cache_path.write_text(
                json.dumps(
                    {
                        "_cache_key": {"stale": True},
                        "brief": {
                            "metrics": {"recoverable_eur": 999999.0},
                            "commercial_recovery_summary": {"total_recoverable_eur": 999999.0, "breakdown": []},
                        },
                    }
                ),
                encoding="utf-8",
            )

            old_db_env = os.environ.get("TAKT_DB_PATH")
            old_data_env = os.environ.get("TAKT_DATA_DIR")
            old_cache_path = brief_agent_mod.DEFAULT_BRIEF_CACHE_PATH
            try:
                os.environ["TAKT_DB_PATH"] = str(db_path)
                os.environ["TAKT_DATA_DIR"] = str(data_dir)
                brief_agent_mod.DEFAULT_BRIEF_CACHE_PATH = brief_cache_path

                cached, is_fresh = read_cached_brief(db)
                self.assertFalse(is_fresh)
                assert cached is not None
                self.assertEqual(cached["metrics"]["recoverable_eur"], 1500.0)
                self.assertEqual(cached["commercial_recovery_summary"]["total_recoverable_eur"], 1500.0)

                client = TestClient(app)
                self.assertEqual(client.get("/api/health").status_code, 200)
                dash = client.get("/api/dashboard")
                self.assertEqual(dash.status_code, 200)
                dash_json = dash.json()
                self.assertEqual(dash_json["recoverable_eur"], 1500.0)
                self.assertEqual(dash_json["spend_at_risk_eur"], 10000.0)
                self.assertEqual(dash_json["sourcing_savings_eur"], 2500.0)

                bad_mode = client.patch("/api/policies/routine_oa_chase", json={"autonomy_mode": "invalid"})
                self.assertEqual(bad_mode.status_code, 400)
                bad_thresh = client.patch("/api/policies/routine_oa_chase", json={"threshold_eur": -5})
                self.assertEqual(bad_thresh.status_code, 400)

                prev_csv = client.get("/api/files/preview", params={"path": "context/sample.csv", "locator": "row 2"})
                self.assertEqual(prev_csv.status_code, 200)
                self.assertEqual(prev_csv.json()["kind"], "table")
                self.assertEqual(prev_csv.json()["highlighted_row"], 0)

                prev_csv_r3 = client.get("/api/files/preview", params={"path": "context/sample.csv", "locator": "row 3"})
                self.assertEqual(prev_csv_r3.status_code, 200)
                self.assertEqual(prev_csv_r3.json()["highlighted_row"], 1)

                prev_docx = client.get("/api/files/preview", params={"path": "context/memo.docx"})
                self.assertEqual(prev_docx.status_code, 200)
                self.assertIn("Hello Memo", prev_docx.json()["paragraphs"])

                prev_email = client.get("/api/files/preview", params={"path": "email:<123@ses>"})
                self.assertEqual(prev_email.status_code, 400)
            finally:
                if getattr(app.state, "db", None) is not None:
                    app.state.db.close()
                    app.state.db = None
                db.close()
                brief_agent_mod.DEFAULT_BRIEF_CACHE_PATH = old_cache_path
                for k, v in (
                    ("TAKT_DB_PATH", old_db_env),
                    ("TAKT_DATA_DIR", old_data_env),
                ):
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
