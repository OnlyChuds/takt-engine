"""Offline unit & integration tests for unseen portal syncs, checksum gating, and edge-case resilience."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import openpyxl

from backend.app.agents.action_agent import (
    _build_itemized_po_schedule,
    _match_case_for_message,
    poll_and_process_replies,
    run_autonomous_chases,
)
from backend.app.comms.mail_client import _decode_bytes
from backend.app.detect.detector import (
    DEFAULT_FX_TO_EUR,
    _rush_clause_applies_to_material,
    _to_eur,
    run_detectors,
)
from backend.app.extract.doc_extractor import _select_priority_files, extract_priority_documents
from backend.app.store.db import TaktDB
from backend.app.sync.portal_sync import classify_file, sync_from_portal


def _write_csv(path: Path, content: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode(encoding))


def _write_tracker_xlsx(path: Path, rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Shipments"
    ws.append(["Shipment", "Carrier", "Mode", "Container/AWB", "Supplier", "POs", "ETD", "ETA", "Status", "Comment"])
    for r in rows:
        ws.append(r)
    wb.save(path)
    wb.close()


class _FakeGeminiClient:
    """Offline mock matching GeminiClient's async generate_json / embed_text interface."""

    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self.payload = payload or {
            "notice_kind": "downtime",
            "language": "en",
            "effective_date": "2026-12-12",
            "start_datetime": "2026-12-14",
            "end_datetime": "2026-12-16",
            "cutoff_datetime": "2026-12-11 16:00",
            "affected_lines": ["Line-A"],
            "available_capacity": "0%",
            "price_changes": [],
            "summary": "Scheduled maintenance shutdown",
            "verbatim_quotes": [{"locator": "p.1", "quote": "Factory closed Dec 14-16"}],
            "confidence": 0.96,
        }
        self.calls: list[str] = []

    async def generate_json(
        self,
        prompt: str,
        files: list[str | Path] | None = None,
        reasoning: bool = False,
        max_output_tokens: int = 4096,
        temperature: float = 0.0,
    ) -> tuple[dict[str, Any], str]:
        self.calls.append(prompt)
        return dict(self.payload), "mock-gemini"

    async def embed_text(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3, 0.4]


class TestUnseenSyncAndResilience(unittest.TestCase):
    def _seed_minimal_portal(self, root: Path) -> None:
        _write_csv(
            root / "acme/master/products.csv",
            "product_id,name,plan_weekly_units,assembly_line,std_cost_eur\n"
            "FG-001,Drive Unit,500,Line-1,120.0\n",
        )
        _write_csv(
            root / "acme/master/components.csv",
            "component_id,description,category,uom,abc_class,critical,drawing_rev\n"
            "CMP-001,Housing Cast,Castings,pcs,A,Y,RevA\n",
        )
        _write_csv(
            root / "acme/master/bom.csv",
            "parent_id,child_id,qty_per,valid_from,valid_to\n"
            "FG-001,CMP-001,2,2026-01-01,9999-12-31\n",
        )
        _write_csv(
            root / "acme/context/contacts.csv",
            "name,role,email,department,site,note\n"
            "Anna Weber,Head of Procurement,anna@acme.example,Procurement,HQ,\n"
            "Max Klein,Plant Manager,max@acme.example,Operations,PLT-1,\n",
        )
        _write_csv(
            root / "acme/erp/stock_snapshot.csv",
            "snapshot_date,site,material_id,batch,quantity,uom,safety_stock,days_of_cover,last_count\n"
            "2026-12-11,PLT-1,CMP-001,GR-1001,5000,pcs,1000,25,2026-12-01\n",
        )
        _write_csv(
            root / "acme/erp/purchase_orders_erp.csv",
            "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
            "4500099001,1,SUP-0099,CMP-001,PLT-1,1000,12.50,EUR,2026-12-01,2026-12-20,,,open,Anna Weber,DAP,\n",
        )
        _write_csv(
            root / "acme/erp/goods_receipts.csv",
            "gr_number,gr_date,po_number,po_line,supplier_id,material_id,plant,qty_ordered,qty_received,delivery_note,inspector,remark\n"
            "5000413001,2026-11-15,4500099000,1,SUP-0099,CMP-001,PLT-1,500,500,DN-1001,Max Klein,\n",
        )
        _write_csv(
            root / "acme/erp/open_shipments.csv",
            "shipment_id,carrier_id,mode,reference,supplier_id,po_numbers,material_ids,route_id,origin,destination,dest_site,etd,eta,status,updated_at,note\n"
            "SHP-9001,DHL,sea,CONT-9001,SUP-0099,4500099001,CMP-001,R1,Hamburg,Plant1,PLT-1,2026-12-02,2026-12-15,in_transit,2026-12-11,\n",
        )
        _write_tracker_xlsx(
            root / "acme/logistics/open_shipments_tracker_v37.xlsx",
            [["SHP-9001", "DHL", "sea", "CONT-9001", "Acme New", "4500099001", "2026-12-02", "2026-12-15", "In Transit", "On schedule"]],
        )
        _write_csv(
            root / "suppliers/SUP-0099_Acme_New/profile.csv",
            "supplier_id,name,category,country,city,currency,payment_terms,incoterm,status,qualification_status,contact_name,contact_email,preferred_language\n"
            "SUP-0099,Acme New GmbH,Castings,DE,Hamburg,EUR,NET30,DAP,active,qualified,Hans,hans@acmenew.example,de\n",
        )
        _write_csv(
            root / "suppliers/SUP-0099_Acme_New/components.csv",
            "supplier_id,component_id,description,share,unit_price,currency,lead_time_days,moq,is_primary\n"
            "SUP-0099,CMP-001,Housing Cast,1.0,12.50,EUR,14,100,Y\n",
        )

    def test_idempotent_resync_no_duplicate_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                res1 = asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                res2 = asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                self.assertEqual(res1["tables"], res2["tables"])
                self.assertEqual(res1["files_seen"], res2["files_seen"])

                for tbl in (
                    "stock_batches",
                    "purchase_orders",
                    "goods_receipts",
                    "shipments",
                    "logistics_tracker",
                    "suppliers",
                    "products",
                    "bom",
                    "components",
                    "supplier_components",
                    "contacts",
                ):
                    cnt = db.conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                    self.assertEqual(cnt, res1["tables"][tbl], f"Mismatch for {tbl}")
                    self.assertEqual(cnt, 1 if tbl != "contacts" else 2)

                # Replace tracker v37 with v38 and ensure no stale tracker rows remain
                (portal_dir / "acme/logistics/open_shipments_tracker_v37.xlsx").unlink()
                _write_tracker_xlsx(
                    portal_dir / "acme/logistics/open_shipments_tracker_v38.xlsx",
                    [["SHP-9002", "Maersk", "sea", "CONT-9002", "Acme New", "4500099001", "2026-12-03", "2026-12-18", "In Transit", "Updated v38"]],
                )
                res3 = asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                self.assertEqual(res3["tables"]["logistics_tracker"], 1)
                row = db.conn.execute("SELECT shipment_id, source_file FROM logistics_tracker").fetchone()
                self.assertEqual(row["shipment_id"], "SHP-9002")
                self.assertIn("v38", row["source_file"])
            finally:
                db.close()

    def test_unseen_file_variants_and_german_sap_csv(self) -> None:
        self.assertEqual(classify_file("acme/context/weekly_plan_2026-W52.xlsx"), ("weekly_plan", None))
        self.assertEqual(classify_file("acme/logistics/open_shipments_tracker_v38.xlsx"), ("logistics_tracker", None))
        self.assertEqual(classify_file("acme/receiving/PLT-HAM/inspection_report_5000413999.pdf"), ("inspection_report", None))
        self.assertEqual(classify_file("suppliers/SUP-0099_Acme_New/notices/shutdown.pdf"), ("notice", "SUP-0099"))
        self.assertEqual(classify_file("suppliers/sup-0099_lowercase/profile.csv"), ("supplier_profile", "SUP-0099"))
        self.assertEqual(classify_file("suppliers/VEND-01_Test/notices/update.xlsx"), ("notice", "VEND-01"))
        self.assertEqual(classify_file("suppliers/VEND-01_Test/profile.csv"), ("supplier_profile", "VEND-01"))
        self.assertEqual(classify_file("suppliers/NewVendor/contracts/msa.pdf"), ("contract", "NewVendor"))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)

            # German SAP legacy CSV: semicolon delimiter, BOM, comma decimals, MM/DD/YYYY + DD.MM.YYYY, EBELP 00010, ZZSTAT GL/LO
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_legacy_de.csv",
                "EBELN;EBELP;LIFNR;MATNR;WERKS;MENGE;NETPR;WAERS;BEDAT;EINDT;ZZCONF;WEDAT;ZZSTAT;ERNAM;INCO1\n"
                "4500099010;00010;99;CMP-001;PLT-HAM;1.200,5;3,3300;EUR;11/05/2026;11/20/2026;11/25/2026;28.11.2026;GL;K. Meyer;DAP\n"
                "4500099011;00020;99;CMP-001;PLT-HAM;500;4,5000;CHF;12/01/2026;12/20/2026;;;LO;K. Meyer;EXW\n",
                encoding="utf-8-sig",
            )
            # Also add unseen folder files
            (portal_dir / "acme/receiving/PLT-HAM").mkdir(parents=True, exist_ok=True)
            (portal_dir / "acme/receiving/PLT-HAM/inspection_report_5000413999.pdf").write_bytes(b"%PDF-1.4 test")
            (portal_dir / "suppliers/SUP-0099_Acme_New/notices").mkdir(parents=True, exist_ok=True)
            (portal_dir / "suppliers/SUP-0099_Acme_New/notices/holiday.pdf").write_bytes(b"%PDF-1.4 notice")
            _write_tracker_xlsx(portal_dir / "acme/context/weekly_plan_2026-W52.xlsx", [])

            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                res = asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                self.assertEqual(res["tables"]["purchase_orders"], 3)

                po1 = db.conn.execute(
                    "SELECT * FROM purchase_orders WHERE po_number = '4500099010'"
                ).fetchone()
                self.assertEqual(po1["po_line"], "1")
                self.assertEqual(po1["supplier_id"], "SUP-0099")
                self.assertAlmostEqual(po1["quantity"], 1200.5)
                self.assertAlmostEqual(po1["unit_price"], 3.33)
                self.assertEqual(po1["order_date"], "2026-11-05")
                self.assertEqual(po1["actual_delivery_date"], "2026-11-28")
                self.assertEqual(po1["status"], "delivered")

                po2 = db.conn.execute(
                    "SELECT * FROM purchase_orders WHERE po_number = '4500099011'"
                ).fetchone()
                self.assertEqual(po2["po_line"], "2")
                self.assertEqual(po2["status"], "cancelled")
                self.assertEqual(po2["currency"], "CHF")
            finally:
                db.close()

    def test_checksum_gated_incremental_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                # Seed 82 already-'done' priority files on disk and in synced_files
                notices_dir = portal_dir / "suppliers/SUP-0099_Acme_New/notices"
                notices_dir.mkdir(parents=True, exist_ok=True)
                for i in range(82):
                    (notices_dir / f"notice_{i:03d}.pdf").write_bytes(f"%PDF-1.4 notice {i}".encode())

                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        "UPDATE synced_files SET extraction_status = 'done', extracted_at = '2026-12-11T10:00:00+01:00' "
                        "WHERE file_role = 'notice'"
                    )

                sel0, skip0 = _select_priority_files(db)
                self.assertEqual(len(sel0), 0)
                self.assertEqual(skip0, 82)

                # Add 1 brand-new OA PDF matching open PO 4500099001
                oa_dir = portal_dir / "suppliers/SUP-0099_Acme_New/order_confirmations"
                oa_dir.mkdir(parents=True, exist_ok=True)
                oa_path = oa_dir / "OA_4500099001.pdf"
                oa_path.write_bytes(b"%PDF-1.4 OA 4500099001")

                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                sel1, skip1 = _select_priority_files(db)
                self.assertEqual(skip1, 82)
                self.assertEqual(len(sel1), 1)
                self.assertEqual(sel1[0]["path"], "suppliers/SUP-0099_Acme_New/order_confirmations/OA_4500099001.pdf")

                # Extract the 1 new file using mocked GeminiClient
                fake_gemini = _FakeGeminiClient(
                    payload={
                        "oa_number": "OA-99001",
                        "po_number": "4500099001",
                        "order_date": "2026-12-02",
                        "incoterm": "DAP",
                        "payment_terms": "NET30",
                        "lines": [],
                        "language": "en",
                        "verbatim_quotes": [{"locator": "p.1", "quote": "Confirmed DAP"}],
                        "confidence": 0.99,
                    }
                )
                ext_res = asyncio.run(extract_priority_documents(db, fake_gemini, data_dir=portal_dir))
                self.assertEqual(ext_res["selected"], 1)
                self.assertEqual(ext_res["skipped_done"], 82)
                self.assertEqual(ext_res["extracted"], 1)
                self.assertEqual(len(fake_gemini.calls), 1)

                # Now modify sha256 of 1 existing 'done' notice -> ONLY that 1 resets to pending & gets selected
                changed_notice = notices_dir / "notice_005.pdf"
                changed_notice.write_bytes(b"%PDF-1.4 notice 5 UPDATED")
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))

                sel2, skip2 = _select_priority_files(db)
                self.assertEqual(skip2, 82)  # 81 remaining notices + 1 OA
                self.assertEqual(len(sel2), 1)
                self.assertEqual(sel2[0]["path"], "suppliers/SUP-0099_Acme_New/notices/notice_005.pdf")
            finally:
                db.close()

    def test_auto_resolution_of_sent_cases_on_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                cases1 = run_detectors(db)
                case_ids1 = {c["case_id"] for c in cases1}
                self.assertIn("missing_oa:SUP-0099:4500099001", case_ids1)

                # Simulate agent sending chases & various preserved statuses
                with db.conn:
                    db.conn.execute(
                        "UPDATE cases SET status = 'agent_sent' WHERE case_id = 'missing_oa:SUP-0099:4500099001'"
                    )
                    # Add synthetic awaiting_reply, emailed, and reply_received cases to verify exact status policy
                    for cid, st in (
                        ("synthetic:awaiting", "awaiting_reply"),
                        ("synthetic:emailed", "emailed"),
                        ("synthetic:replied", "reply_received"),
                        ("synthetic:approved", "approved"),
                        ("synthetic:dismissed", "dismissed"),
                    ):
                        db.conn.execute(
                            """
                            INSERT INTO cases (
                                case_id, case_type, severity, title, summary,
                                options_json, evidence_json, autonomy_policy_key, status,
                                created_at, updated_at
                            ) VALUES (?, 'execution_gap', 'medium', ?, 'sum', '[]', '[]', 'routine_oa_chase', ?, '2026-12-10', '2026-12-10')
                            """,
                            (cid, cid, st),
                        )

                # Subsequent portal sync delivers the missing OA PDF for PO 4500099001
                oa_dir = portal_dir / "suppliers/SUP-0099_Acme_New/order_confirmations"
                oa_dir.mkdir(parents=True, exist_ok=True)
                (oa_dir / "OA_4500099001.pdf").write_bytes(b"%PDF-1.4 OA 4500099001")

                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                cases2 = run_detectors(db)
                self.assertNotIn("missing_oa:SUP-0099:4500099001", {c["case_id"] for c in cases2})

                statuses = {
                    r["case_id"]: r["status"]
                    for r in db.conn.execute("SELECT case_id, status FROM cases").fetchall()
                }
                self.assertEqual(statuses["missing_oa:SUP-0099:4500099001"], "resolved")
                self.assertEqual(statuses["synthetic:awaiting"], "resolved")
                self.assertEqual(statuses["synthetic:emailed"], "resolved")
                self.assertEqual(statuses["synthetic:replied"], "reply_received")
                self.assertEqual(statuses["synthetic:approved"], "approved")
                self.assertEqual(statuses["synthetic:dismissed"], "dismissed")

                audit_rows = db.conn.execute(
                    "SELECT case_id, actor, action, details_json FROM audit_log WHERE action = 'resolved_by_erp_sync'"
                ).fetchall()
                resolved_audit_ids = {r["case_id"] for r in audit_rows}
                self.assertEqual(
                    resolved_audit_ids,
                    {"missing_oa:SUP-0099:4500099001", "synthetic:awaiting", "synthetic:emailed"},
                )
                for r in audit_rows:
                    self.assertEqual(r["actor"], "Takt Sync")
                    self.assertIn("no longer flagged", r["details_json"])
            finally:
                db.close()

    def test_unknown_currency_and_blank_fields_resilience(self) -> None:
        self.assertAlmostEqual(_to_eur(100.0, "GBP", DEFAULT_FX_TO_EUR), 118.0)
        self.assertAlmostEqual(_to_eur(100.0, "CHF", DEFAULT_FX_TO_EUR), 107.0)
        self.assertAlmostEqual(_to_eur(1000.0, "JPY", DEFAULT_FX_TO_EUR), 6.2)
        self.assertAlmostEqual(_to_eur(100.0, "ZZZ", DEFAULT_FX_TO_EUR), 100.0)
        self.assertAlmostEqual(_to_eur(None, "ZZZ", DEFAULT_FX_TO_EUR), 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)

            # Overwrite POs and shipments with unseen currencies and blank optional fields
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099001,1,SUP-0099,CMP-001,PLT-1,1000,12.50,GBP,2026-12-01,,,,open,,,\n"
                "4500099002,1,SUP-0099,CMP-001,PLT-1,,,ZZZ,,2026-12-20,2026-12-30,,open,,,\n"
                "4500099003,1,SUP-0099,CMP-001,PLT-1,500,1500,JPY,2026-11-01,2026-11-10,2026-11-10,2026-11-25,delivered,,,\n",
            )
            _write_csv(
                portal_dir / "acme/erp/open_shipments.csv",
                "shipment_id,carrier_id,mode,reference,supplier_id,po_numbers,material_ids,route_id,origin,destination,dest_site,etd,eta,status,updated_at,note\n"
                "SHP-9001,DHL,,CONT-9001,SUP-0099,4500099001,CMP-001,,,Hamburg,PLT-1,,,arrived_port,,\n",
            )
            _write_csv(
                portal_dir / "acme/erp/stock_snapshot.csv",
                "snapshot_date,site,material_id,batch,quantity,uom,safety_stock,days_of_cover,last_count\n"
                "2026-12-11,PLT-1,CMP-001,GR-1001,500,pcs,,,\n",
            )
            _write_tracker_xlsx(
                portal_dir / "acme/logistics/open_shipments_tracker_v38.xlsx",
                [["SHP-9001", "", "", "CONT-9001", "", "4500099001", "", "", "In Transit", ""]],
            )

            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                cases = run_detectors(db)
                self.assertGreaterEqual(len(cases), 2)
                case_map = {c["case_id"]: c for c in cases}
                self.assertIn("missing_oa:SUP-0099:4500099001", case_map)
                # 1000 * 12.50 * 1.18 (GBP) = 14750.0 EUR
                self.assertAlmostEqual(case_map["missing_oa:SUP-0099:4500099001"]["impact_eur"], 14750.0)
                self.assertIn("tracker_stale:SHP-9001", case_map)
            finally:
                db.close()

    def test_rush_clause_material_scope_exclusion(self) -> None:
        clause = (
            "On Buyer's written request Supplier produces up to 50,000 printed parts "
            "(labels, leaflets) within 36 hours at a surcharge of 35%."
        )
        self.assertFalse(_rush_clause_applies_to_material(clause, "Shipping Carton with Insert"))
        self.assertTrue(_rush_clause_applies_to_material(clause, "Type Label (PET, laser-markable)"))
        self.assertTrue(_rush_clause_applies_to_material(clause, "Installation Leaflet (12 languages)"))
        self.assertTrue(_rush_clause_applies_to_material("48h air expedite on all orders", "Shipping Carton with Insert"))

    def test_notice_window_price_drift_and_premature_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)

            # Seed two POs: one inside the 60d notice window (2026-10-15) and one after 60d (2026-12-05)
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099010,1,SUP-0099,CMP-001,PLT-1,100,14.50,EUR,2026-10-15,2026-10-30,2026-10-30,2026-10-30,delivered,Anna Weber,EXW,\n"
                "4500099011,1,SUP-0099,CMP-001,PLT-1,200,14.50,EUR,2026-12-05,2026-12-20,2026-12-20,,open,Anna Weber,EXW,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO contract_terms (
                            supplier_id, contract_no, effective_date, incoterm, payment_terms,
                            price_change_rule, price_notice_days, price_fixed_calendar_year,
                            price_requires_written_agreement, annex_prices_json, verbatim_clauses_json, source_file
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "SUP-0099",
                            "PC-0099-2025",
                            "2025-01-01",
                            "EXW",
                            "NET30",
                            "60 days written notice",
                            60,
                            0,
                            0,
                            json.dumps([{"material_id": "CMP-001", "unit_price": 12.5, "currency": "EUR"}]),
                            json.dumps([{"section": "§ 3", "title": "Price", "quote": "60 days written notice."}]),
                            "suppliers/SUP-0099_Acme_New/contracts/msa.pdf",
                        ),
                    )
                    # Immediate Oct 1, 2026 price hike notice (0d notice) + premature future notice (21d vs 60d)
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (?, 'notice', 'SUP-0099', '2026-10-01', ?, '[]', 0.99, '2026-12-11T10:00:00+01:00')
                        """,
                        (
                            "suppliers/SUP-0099_Acme_New/notices/Price_list_20261001.xlsx",
                            json.dumps({
                                "notice_kind": "price_list",
                                "effective_date": "2026-10-01",
                                "price_changes": [{"part_code": "CMP-001", "old_price": 12.5, "new_price": 14.5, "currency": "EUR"}],
                            }),
                        ),
                    )
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (?, 'notice', 'SUP-0099', '2027-01-01', ?, '[]', 0.99, '2026-12-11T10:00:00+01:00')
                        """,
                        (
                            "suppliers/SUP-0099_Acme_New/notices/Price_adjustment_notice_2026-12-11.pdf",
                            json.dumps({
                                "notice_kind": "price_list",
                                "effective_date": "2027-01-01",
                                "price_changes": [{"part_code": "CMP-001", "old_price": 14.5, "new_price": 15.5, "currency": "EUR"}],
                            }),
                        ),
                    )

                cases = run_detectors(db)
                pd_case = next(c for c in cases if c["case_id"] == "price_drift:SUP-0099")
                # Only the in-window PO (100 * 2.00 = 200 EUR) is strictly enforceable; full drift is 600 EUR
                self.assertAlmostEqual(pd_case["impact_eur"], 200.0)
                self.assertIn("600", pd_case["impact_label"])
                ev_labels = [e["label"] for e in json.loads(pd_case["evidence_json"])]
                self.assertTrue(any("Notice-Window Breach" in lbl for lbl in ev_labels))
                self.assertTrue(any("Premature Upcoming Price Notice" in lbl for lbl in ev_labels))
            finally:
                db.close()

    def test_mail_binary_charset_decode_and_po_updates_projection(self) -> None:
        self.assertEqual(_decode_bytes(b"hello", "binary"), "hello")
        self.assertEqual(_decode_bytes(b"hello", "x-nonexistent-charset"), "hello")

        class _FakeMailClient:
            address = "desk@acme.example"

            def fetch_messages(self, from_filter: str | None = None, limit: int = 100, skip_message_ids: set[str] | None = None) -> list[dict[str, str]]:
                return [
                    {
                        "uid": "1",
                        "message_id": "<msg-multi-po@supplier.example>",
                        "in_reply_to": "",
                        "references": "",
                        "from_raw": "Hans <hans@acmenew.example>",
                        "from_email": "hans@acmenew.example",
                        "subject": "Re: Schedule Update [Ref: missing_oa:SUP-0099:4500099001]",
                        "date": "Fri, 11 Dec 2026 22:00:00 +0100",
                        "body": "PO 4500099001 confirmed 2026-12-22; PO 4500099002 confirmed 2026-12-29.",
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099001,1,SUP-0099,CMP-001,PLT-1,1000,12.50,EUR,2026-12-01,2026-12-20,,,open,Anna Weber,DAP,\n"
                "4500099002,1,SUP-0099,CMP-001,PLT-1,500,12.50,EUR,2026-12-02,2026-12-22,,,open,Anna Weber,DAP,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                run_detectors(db)

                fake_gemini = _FakeGeminiClient(
                    payload={
                        "summary_en": "Confirmed PO 4500099001 for 2026-12-22 and PO 4500099002 for 2026-12-29.",
                        "sentiment": "cooperative",
                        "commitment_made": True,
                        "new_promised_date": "2026-12-22",
                        "confirmed_qty": 1500,
                        "po_updates": [
                            {"po_number": "4500099001", "material_id": "CMP-001", "confirmed_date": "2026-12-22", "qty": 1000, "delivery_status": "confirmed"},
                            {"po_number": "4500099002", "material_id": "CMP-001", "confirmed_date": "2026-12-29", "qty": 500, "delivery_status": "confirmed"},
                        ],
                        "shutdown_dates": None,
                        "dispute_response": None,
                        "next_recommended_action": "Monitor deliveries",
                        "resolves_case": False,
                    }
                )
                res = asyncio.run(poll_and_process_replies(db, _FakeMailClient(), fake_gemini, data_dir=portal_dir))
                self.assertEqual(res["processed"], 1)
                p1 = db.conn.execute("SELECT promised_date FROM purchase_orders WHERE po_number = '4500099001'").fetchone()
                p2 = db.conn.execute("SELECT promised_date FROM purchase_orders WHERE po_number = '4500099002'").fetchone()
                self.assertEqual(p1["promised_date"], "2026-12-22")
                self.assertEqual(p2["promised_date"], "2026-12-29")
            finally:
                db.close()

    def test_redline_amendment_does_not_overwrite_contract_and_flags_trap(self) -> None:
        class _ContractGeminiClient:
            async def generate_json(
                self,
                prompt: str,
                files: list[str | Path] | None = None,
                reasoning: bool = False,
                max_output_tokens: int = 4096,
                temperature: float = 0.0,
            ) -> tuple[dict[str, Any], str]:
                if "PROPOSED/REDLINE AMENDMENT" in prompt:
                    return (
                        {
                            "contract_no": "PC-0099-2022",
                            "effective_date": None,
                            "expiry_date": "2029-12-31",
                            "renewal_deadline": None,
                            "incoterm": "DAP Hamburg",
                            "payment_terms": "NET30",
                            "price_change_rule": "Tiered pricing upon signature.",
                            "price_notice_days": None,
                            "price_fixed_calendar_year": False,
                            "price_requires_written_agreement": True,
                            "ld_rate_per_week": 0.005,
                            "ld_cap": 0.05,
                            "ld_claim_window_months": 12,
                            "ack_days": 3,
                            "conditional_release_date": "2026-12-15",
                            "conditional_days_limit": None,
                            "rush_order_clause": None,
                            "shutdown_notice_deadline": None,
                            "force_majeure_notes": None,
                            "is_proposed_amendment": True,
                            "waives_prior_claims": True,
                            "waiver_clause_quote": "With signature, all prior claims under § 7 are settled and waived.",
                            "annex_prices": [{"material_id": "CMP-001", "unit_price": 12.50, "currency": "EUR"}],
                            "part_xref": {"CMP-001": "CMP-001"},
                            "verbatim_clauses": [
                                {"section": "§ 4", "title": "LD", "quote": "0.5% per week capped at 5%; all prior claims under § 7 are settled and waived."}
                            ],
                            "language": "en",
                            "confidence": 0.97,
                        },
                        "mock-gemini",
                    )
                return (
                    {
                        "contract_no": "PC-0099-2022",
                        "effective_date": "2022-01-01",
                        "expiry_date": "2026-12-31",
                        "renewal_deadline": "2026-12-15",
                        "incoterm": "DAP Hamburg",
                        "payment_terms": "NET45",
                        "price_change_rule": "Prices fixed.",
                        "price_notice_days": None,
                        "price_fixed_calendar_year": True,
                        "price_requires_written_agreement": True,
                        "ld_rate_per_week": 0.02,
                        "ld_cap": 0.10,
                        "ld_claim_window_months": 12,
                        "ack_days": 3,
                        "conditional_release_date": None,
                        "conditional_days_limit": None,
                        "rush_order_clause": None,
                        "shutdown_notice_deadline": None,
                        "force_majeure_notes": None,
                        "annex_prices": [{"material_id": "CMP-001", "unit_price": 12.50, "currency": "EUR"}],
                        "part_xref": {"CMP-001": "CMP-001"},
                        "verbatim_clauses": [
                            {"section": "§ 7", "title": "Liquidated damages", "quote": "2% per week capped at 10%."}
                        ],
                        "language": "en",
                        "confidence": 0.99,
                    },
                    "mock-gemini",
                )

            async def embed_text(self, text: str) -> list[float]:
                return [0.1, 0.2, 0.3, 0.4]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            (portal_dir / "suppliers/SUP-0099_Acme_New/contracts").mkdir(parents=True, exist_ok=True)
            (portal_dir / "suppliers/SUP-0099_Acme_New/contracts/SUP-0099_LTA_2022.pdf").write_bytes(b"%PDF-1.4 active")
            (portal_dir / "suppliers/SUP-0099_Acme_New/contracts/SUP-0099_LTA_Amendment_3_redline.pdf").write_bytes(b"%PDF-1.4 redline")
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099000,1,SUP-0099,CMP-001,PLT-1,1000,12.50,EUR,2026-11-01,2026-11-10,2026-11-10,2026-11-25,delivered,Anna Weber,DAP,\n",
            )

            self.assertEqual(classify_file("suppliers/SUP-0099_Acme_New/contracts/SUP-0099_LTA_Amendment_3_redline.pdf"), ("contract_amendment_draft", "SUP-0099"))

            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                asyncio.run(extract_priority_documents(db, _ContractGeminiClient(), data_dir=portal_dir))

                ct = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id = 'SUP-0099'").fetchone()
                self.assertIsNotNone(ct)
                self.assertEqual(ct["source_file"], "suppliers/SUP-0099_Acme_New/contracts/SUP-0099_LTA_2022.pdf")
                self.assertAlmostEqual(float(ct["ld_rate_per_week"]), 0.02)
                self.assertEqual(ct["renewal_deadline"], "2026-12-15")

                cases = run_detectors(db)
                case_by_id = {c["case_id"]: c for c in cases}
                self.assertIn("contract_cliff:SUP-0099", case_by_id)
                self.assertIn("amendment_trap:SUP-0099", case_by_id)
                self.assertEqual(case_by_id["amendment_trap:SUP-0099"]["severity"], "critical")
                self.assertNotIn("governance_block:SUP-0099", case_by_id)
            finally:
                db.close()

    def test_market_news_ingestion_and_evidence_enrichment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/erp/stock_snapshot.csv",
                "snapshot_date,site,material_id,batch,quantity,uom,safety_stock,days_of_cover,last_count\n"
                "2026-12-11,PLT-1,CMP-001,GR-1001,600,pcs,1000,3,2026-12-01\n",
            )
            news_path = portal_dir / "acme/news/2026-12-12_test.json"
            news_path.parent.mkdir(parents=True, exist_ok=True)
            news_path.write_text(
                json.dumps(
                    {
                        "items": [
                            {
                                "id": "NEWS-TEST-01",
                                "published_at": "2026-12-12T08:00:00+01:00",
                                "source": "Foundry Wire",
                                "headline": "European casting alloy bottleneck tightens housing deliveries",
                                "summary": "Foundries report 2-week casting delays across Germany.",
                                "regions": ["DE"],
                                "tags": ["castings", "housing"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            self.assertEqual(classify_file("acme/news/2026-12-12_test.json"), ("market_news", None))

            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                fake = _FakeGeminiClient()
                ext_res = asyncio.run(extract_priority_documents(db, fake, data_dir=portal_dir))
                self.assertEqual(ext_res["errors"], [])
                self.assertEqual(len(fake.calls), 0)

                chunk_row = db.conn.execute(
                    "SELECT doc_type, content FROM doc_chunks WHERE doc_type = 'market_news'"
                ).fetchone()
                self.assertIsNotNone(chunk_row)
                self.assertIn("Foundry Wire", chunk_row["content"])

                cases = run_detectors(db)
                ls = next(c for c in cases if c["case_id"] == "line_stop:CMP-001")
                evidence = json.loads(ls["evidence_json"])
                self.assertTrue(any(ev["label"].startswith("Market Intelligence:") for ev in evidence))
            finally:
                db.close()

    def test_email_subject_routing_for_multi_case_supplier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    for cid, title, subj in [
                        ("incoterm_clash:SUP-0099", "Incoterm Clash: Acme New", "Incoterm Alignment Required"),
                        ("price_drift:SUP-0099", "Unauthorized price drift: Acme New", "Formal Commercial Notice: Unauthorized Price Variance"),
                        ("ld_claim:SUP-0099", "Claimable Liquidated Damages: Acme New", "Notice of Liquidated Damages Claim"),
                    ]:
                        db.conn.execute(
                            """
                            INSERT INTO cases (
                                case_id, case_type, severity, title, summary, supplier_id,
                                options_json, evidence_json,
                                status, autonomy_policy_key, draft_to, draft_subject, draft_body, created_at, updated_at
                            ) VALUES (?, 'commercial_leakage', 'high', ?, ?, 'SUP-0099', '[]', '[]', 'open', 'price_dispute', 'hans@acmenew.example', ?, '', '2026-12-12T10:00:00+01:00', '2026-12-12T10:00:00+01:00')
                            """,
                            (cid, title, title, subj),
                        )

                m_price = _match_case_for_message(
                    db,
                    {
                        "from_email": "hans@acmenew.example",
                        "subject": "Re: Formal Commercial Notice: Unauthorized Price Variance",
                        "body": "We dispute the Annex A overcharge calculation.",
                    },
                )
                self.assertIsNotNone(m_price)
                self.assertEqual(m_price["case_id"], "price_drift:SUP-0099")

                m_ld = _match_case_for_message(
                    db,
                    {
                        "from_email": "hans@acmenew.example",
                        "subject": "Re: Notice of Liquidated Damages Claim",
                        "body": "We are reviewing the late delivery penalty lines.",
                    },
                )
                self.assertIsNotNone(m_ld)
                self.assertEqual(m_ld["case_id"], "ld_claim:SUP-0099")
            finally:
                db.close()

    def test_ooo_auto_escalation_and_internal_redirect(self) -> None:
        class _RedirectMailClient:
            address = "desk@acme.example"

            def __init__(self, msgs: list[dict[str, str]]) -> None:
                self._msgs = msgs

            def fetch_messages(self, from_filter: str | None = None, limit: int = 100, skip_message_ids: set[str] | None = None) -> list[dict[str, str]]:
                return list(self._msgs)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/context/contacts.csv",
                "name,role,email,department,site,note\n"
                "Anna Weber,Head of Procurement,anna@acme.example,Procurement,HQ,\n"
                "Max Klein,Plant Manager,max@acme.example,Operations,PLT-1,\n"
                "Tobias Lead,Category Lead Electronics,tobias@acme.example,Procurement,HQ,\n"
                "Nils IT,IT & Systems Lead,nils@acme.example,IT,HQ,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    for cid in ("contract_cliff:SUP-0099", "amendment_trap:SUP-0099"):
                        db.conn.execute(
                            """
                            INSERT INTO cases (
                                case_id, case_type, severity, title, summary, supplier_id,
                                options_json, evidence_json, status, autonomy_policy_key,
                                draft_to, draft_subject, draft_body, created_at, updated_at
                            ) VALUES (?, 'commercial_leakage', 'critical', ?, ?, 'SUP-0099', '[]', '[]', 'reply_received', 'contract_renewal', 'tobias@acme.example', ?, '', '2026-12-12T10:00:00+01:00', '2026-12-12T10:00:00+01:00')
                            """,
                            (cid, cid, cid, cid),
                        )
                    db.conn.execute(
                        """
                        INSERT INTO cases (
                            case_id, case_type, severity, title, summary, supplier_id,
                            options_json, evidence_json, status, autonomy_policy_key,
                            draft_to, draft_subject, draft_body, created_at, updated_at
                        ) VALUES ('scan_mismatch:500001', 'erp_governance', 'critical', 'Scan Mismatch', 'Scan Mismatch', 'SUP-0099', '[]', '[]', 'reply_received', 'sap_correction', 'nils@acme.example', 'MIGO Reversal', '', '2026-12-12T10:00:00+01:00', '2026-12-12T10:00:00+01:00')
                        """
                    )

                ooo_mail = _RedirectMailClient([
                    {
                        "uid": "10",
                        "message_id": "<ooo-1@acme.example>",
                        "in_reply_to": "",
                        "references": "",
                        "from_raw": "Tobias Lead <tobias@acme.example>",
                        "from_email": "tobias@acme.example",
                        "subject": "Automatic reply: Urgent [Ref: contract_cliff:SUP-0099]",
                        "date": "Sat, 12 Dec 2026 11:00:00 +0100",
                        "body": "I am out of the office until 2026-12-21 with no access to email.",
                    }
                ])
                ooo_gemini = _FakeGeminiClient(
                    payload={
                        "summary_en": "Tobias is out of the office until 2026-12-21.",
                        "sentiment": "delayed",
                        "commitment_made": False,
                        "sender_out_of_office": True,
                        "redirect_to_role_or_person": None,
                        "next_recommended_action": "Escalate to Head of Procurement",
                        "resolves_case": False,
                    }
                )
                asyncio.run(poll_and_process_replies(db, ooo_mail, ooo_gemini, data_dir=portal_dir))

                c1 = db.conn.execute("SELECT draft_to FROM cases WHERE case_id = 'contract_cliff:SUP-0099'").fetchone()
                c2 = db.conn.execute("SELECT draft_to FROM cases WHERE case_id = 'amendment_trap:SUP-0099'").fetchone()
                self.assertEqual(c1["draft_to"], "anna@acme.example")
                self.assertEqual(c2["draft_to"], "anna@acme.example")

                redir_mail = _RedirectMailClient([
                    {
                        "uid": "11",
                        "message_id": "<redir-1@acme.example>",
                        "in_reply_to": "",
                        "references": "",
                        "from_raw": "Nils IT <nils@acme.example>",
                        "from_email": "nils@acme.example",
                        "subject": "Re: MIGO Reversal [Ref: scan_mismatch:500001]",
                        "date": "Sat, 12 Dec 2026 11:05:00 +0100",
                        "body": "IT cannot do MIGO reversals. Contact the Plant Manager.",
                    }
                ])
                redir_gemini = _FakeGeminiClient(
                    payload={
                        "summary_en": "Nils pushed back; Plant Manager must initiate MIGO reversal.",
                        "sentiment": "pushback",
                        "commitment_made": False,
                        "sender_out_of_office": False,
                        "redirect_to_role_or_person": "Plant Manager",
                        "next_recommended_action": "Route to Plant Manager",
                        "resolves_case": False,
                    }
                )
                asyncio.run(poll_and_process_replies(db, redir_mail, redir_gemini, data_dir=portal_dir))

                c3 = db.conn.execute("SELECT draft_to FROM cases WHERE case_id = 'scan_mismatch:500001'").fetchone()
                self.assertEqual(c3["draft_to"], "max@acme.example")
            finally:
                db.close()

    def test_po_updates_persist_across_portal_resync(self) -> None:
        class _PoMailClient:
            address = "desk@acme.example"

            def fetch_messages(self, from_filter: str | None = None, limit: int = 100, skip_message_ids: set[str] | None = None) -> list[dict[str, str]]:
                return [
                    {
                        "uid": "1",
                        "message_id": "<msg-persist@supplier.example>",
                        "in_reply_to": "",
                        "references": "",
                        "from_raw": "Hans <hans@acmenew.example>",
                        "from_email": "hans@acmenew.example",
                        "subject": "Re: Schedule Update [Ref: missing_oa:SUP-0099:4500099001]",
                        "date": "Sat, 12 Dec 2026 12:00:00 +0100",
                        "body": "PO 4500099001 confirmed 2026-12-22.",
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                run_detectors(db)
                fake_gemini = _FakeGeminiClient(
                    payload={
                        "summary_en": "Confirmed PO 4500099001 for 2026-12-22.",
                        "sentiment": "cooperative",
                        "commitment_made": True,
                        "new_promised_date": "2026-12-22",
                        "po_updates": [
                            {"po_number": "4500099001", "material_id": "CMP-001", "confirmed_date": "2026-12-22", "qty": 1000, "delivery_status": "confirmed"}
                        ],
                        "next_recommended_action": "Track shipment",
                        "resolves_case": False,
                    }
                )
                asyncio.run(poll_and_process_replies(db, _PoMailClient(), fake_gemini, data_dir=portal_dir))

                # Resync portal (reloads purchase_orders CSV) and verify confirmed date persists without duplicate note
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                po_row = db.conn.execute("SELECT promised_date, note FROM purchase_orders WHERE po_number = '4500099001'").fetchone()
                self.assertEqual(po_row["promised_date"], "2026-12-22")
                self.assertEqual(po_row["note"].count("Reply confirmed:"), 1)
            finally:
                db.close()

    def test_line_stop_multi_supplier_attribution(self) -> None:
        class _AqlGeminiClient(_FakeGeminiClient):
            async def generate_json(
                self,
                prompt: str,
                files: list[str | Path] | None = None,
                reasoning: bool = False,
                max_output_tokens: int = 4096,
                temperature: float = 0.0,
            ) -> tuple[dict[str, Any], str]:
                return (
                    {
                        "gr_number": "GR-2002",
                        "po_number": "4500088001",
                        "supplier_id": "SUP-0088",
                        "material_id": "CMP-001",
                        "lot_size": 4500,
                        "sample_size": 125,
                        "defective_count": 9,
                        "aql_passed": False,
                        "booked_status": "unrestricted",
                        "required_action": "Block lot GR-2002",
                        "verbatim_quotes": [{"locator": "p.1", "quote": "AQL FAILED 9/125 leaks"}],
                        "language": "en",
                        "confidence": 0.98,
                    },
                    "mock-gemini",
                )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "suppliers/SUP-0088_Alt_Works/profile.csv",
                "supplier_id,name,category,country,city,currency,payment_terms,incoterm,status,qualification_status,contact_name,contact_email,preferred_language\n"
                "SUP-0088,Alt Castings Ltd,Castings,IN,Pune,EUR,NET30,FOB,active,conditional,Rajesh,rajesh@alt.example,en\n",
            )
            _write_csv(
                portal_dir / "suppliers/SUP-0088_Alt_Works/components.csv",
                "supplier_id,component_id,description,share,unit_price,currency,lead_time_days,moq,is_primary\n"
                "SUP-0088,CMP-001,Housing Cast,0.2,13.00,EUR,21,100,N\n",
            )
            _write_csv(
                portal_dir / "acme/erp/goods_receipts.csv",
                "gr_number,gr_date,po_number,po_line,supplier_id,material_id,plant,qty_ordered,qty_received,delivery_note,inspector,remark\n"
                "GR-2002,2026-12-08,4500088001,1,SUP-0088,CMP-001,PLT-1,4500,4500,DN-2002,Max Klein,\n",
            )
            _write_csv(
                portal_dir / "acme/erp/stock_snapshot.csv",
                "snapshot_date,site,material_id,batch,quantity,uom,safety_stock,days_of_cover,last_count\n"
                "2026-12-11,PLT-1,CMP-001,GR-2002,4500,pcs,1000,22,2026-12-08\n"
                "2026-12-11,PLT-1,CMP-001,GR-1001,500,pcs,1000,2,2026-12-01\n",
            )
            (portal_dir / "acme/receiving/PLT-HAM").mkdir(parents=True, exist_ok=True)
            (portal_dir / "acme/receiving/PLT-HAM/inspection_report_GR-2002.pdf").write_bytes(b"%PDF-1.4 aql fail")

            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                asyncio.run(extract_priority_documents(db, _AqlGeminiClient(), data_dir=portal_dir))
                cases = run_detectors(db)
                ls = next(c for c in cases if c["case_id"] == "line_stop:CMP-001")
                self.assertIn("SUP-0088", ls["summary"])
                self.assertIn("do not attribute the defect to SUP-0099", ls["summary"])
                ev_labels = [ev["label"] for ev in json.loads(ls["evidence_json"])]
                self.assertTrue(any("SUP-0088" in lbl for lbl in ev_labels))
            finally:
                db.close()

    def test_policy_retroactive_window_and_lead_time_shock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "suppliers/SUP-0099_Acme_New/profile.csv",
                "supplier_id,name,category,country,city,currency,payment_terms,incoterm,status,qualification_status,contact_name,contact_email,preferred_language\n"
                "SUP-0099,Acme New GmbH,Castings,DE,Hamburg,EUR,NET30,DAP,active,conditional,Hans,hans@acmenew.example,de\n",
            )
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099001,1,SUP-0099,CMP-001,PLT-1,1000,12.50,EUR,2026-12-01,2026-12-20,,,awaiting_approval,Anna Weber,DAP,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO contract_terms (
                            supplier_id, contract_no, effective_date, incoterm, payment_terms,
                            conditional_release_date, conditional_days_limit, source_file
                        ) VALUES ('SUP-0099', 'PC-0099', '2026-08-01', 'DAP', 'NET30', '2026-08-01', 90, 'contracts/c.pdf')
                        """
                    )
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (
                            'acme/context/approval_policy_PP-07_v3.3_change_sheet.pdf', 'policy', NULL, ?, ?, 1.0, '2026-12-12T10:00:00+01:00'
                        )
                        """,
                        (
                            json.dumps({"doc_type": "policy", "conditional_release_days_limit": 60}),
                            json.dumps([{"locator": "Sec 5", "quote": "A conditional release that has expired may be extended retroactively within 60 days of its expiry."}]),
                        ),
                    )
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (
                            'suppliers/SUP-0099_Acme_New/notices/Lead_time_notice_2026-12-12.pdf', 'notice', 'SUP-0099', '2027-01-01', ?, ?, 1.0, '2026-12-12T10:00:00+01:00'
                        )
                        """,
                        (
                            json.dumps({
                                "notice_kind": "other",
                                "effective_date": "2027-01-01",
                                "affected_lines": ["CMP-001"],
                                "summary": "Lead time for CMP-001 increases from 63 days to 77 days from 2027-01-01.",
                            }),
                            json.dumps([{"locator": "p.1", "quote": "lead time for CMP-001 is therefore 77 days instead of 63."}]),
                        ),
                    )
                cases = run_detectors(db)
                gov = next(c for c in cases if c["case_id"] == "governance_block:SUP-0099")
                # 2026-08-01 + 90d = 2026-10-30 -> 42d past expiry on 2026-12-11 (within 60d retro window, 18d left)
                self.assertIn("42d past expiry", gov["summary"])
                self.assertIn("60d retroactive extension window", gov["summary"])
                lt = next(c for c in cases if c["case_id"] == "lead_time_shock:SUP-0099")
                self.assertEqual(lt["case_type"], "line_stop_risk")
                self.assertIn("63d -> 77d", lt["title"])
            finally:
                db.close()

    def test_po_updates_delivered_material_does_not_stamp_open_sibling(self) -> None:
        class _FakeMailClient:
            address = "desk@acme.example"

            def fetch_messages(self, from_filter: str | None = None, limit: int = 100, skip_message_ids: set[str] | None = None) -> list[dict[str, str]]:
                return [
                    {
                        "uid": "1",
                        "message_id": "<msg-sibling@supplier.example>",
                        "in_reply_to": "",
                        "references": "",
                        "from_raw": "Hans <hans@acmenew.example>",
                        "from_email": "hans@acmenew.example",
                        "subject": "Re: Status [Ref: missing_oa:SUP-0099:4500099001]",
                        "date": "Sat, 12 Dec 2026 12:00:00 +0100",
                        "body": "CMP-001 delivered 2026-12-08; CMP-002 ETA 2026-12-20.",
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099001,1,SUP-0099,CMP-001,PLT-1,500,12.50,EUR,2026-12-01,2026-12-08,2026-12-08,2026-12-08,delivered,Anna Weber,DAP,\n"
                "4500099001,2,SUP-0099,CMP-002,PLT-1,500,5.00,EUR,2026-12-01,2026-12-20,,,open,Anna Weber,DAP,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                run_detectors(db)
                fake_gemini = _FakeGeminiClient(
                    payload={
                        "summary_en": "CMP-001 delivered Dec 8; CMP-002 confirmed Dec 20.",
                        "sentiment": "cooperative",
                        "commitment_made": True,
                        "po_updates": [
                            {"po_number": "4500099001", "material_id": "CMP-001", "confirmed_date": "2026-12-08", "delivery_status": "delivered"},
                            {"po_number": "4500099001", "material_id": "CMP-002", "confirmed_date": "2026-12-20", "delivery_status": "in_transit"},
                        ],
                        "next_recommended_action": "Track CMP-002",
                        "resolves_case": False,
                    }
                )
                asyncio.run(poll_and_process_replies(db, _FakeMailClient(), fake_gemini, data_dir=portal_dir))
                sib = db.conn.execute(
                    "SELECT promised_date, note FROM purchase_orders WHERE po_number = '4500099001' AND material_id = 'CMP-002'"
                ).fetchone()
                self.assertEqual(sib["promised_date"], "2026-12-20")
                self.assertNotIn("Supplier reported delivered", sib["note"] or "")
            finally:
                db.close()

    def test_itemized_po_schedule_for_ld_and_price_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099010,1,SUP-0099,CMP-001,PLT-1,100,11.00,EUR,2026-10-01,2026-10-10,2026-10-10,2026-10-17,delivered,Anna Weber,DAP,\n"
                "4500099011,1,SUP-0099,CMP-001,PLT-1,200,11.00,EUR,2026-10-05,2026-10-15,2026-10-15,2026-10-29,delivered,Anna Weber,DAP,\n"
                "4500099012,1,SUP-0099,CMP-001,PLT-1,300,11.00,EUR,2026-11-01,2026-11-10,2026-11-10,2026-11-24,delivered,Anna Weber,DAP,\n"
                "4500099013,1,SUP-0099,CMP-001,PLT-1,400,10.00,EUR,2026-11-15,2026-11-20,2026-11-20,2026-11-27,delivered,Anna Weber,DAP,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO contract_terms (
                            supplier_id, contract_no, effective_date, expiry_date,
                            price_fixed_calendar_year, ld_rate_per_week, ld_cap, ld_claim_window_months,
                            annex_prices_json, source_file
                        ) VALUES ('SUP-0099', 'PC-0099', '2026-01-01', '2027-12-31', 1, 0.02, 0.10, 12, ?, 'contract.pdf')
                        """,
                        (json.dumps([{"material_id": "CMP-001", "unit_price": 10.00, "currency": "EUR"}]),),
                    )
                run_detectors(db)
                ct = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id = 'SUP-0099'").fetchone()

                ld_case = db.conn.execute("SELECT * FROM cases WHERE case_id = 'ld_claim:SUP-0099'").fetchone()
                self.assertIsNotNone(ld_case)
                ld_sched = _build_itemized_po_schedule(db, ld_case, ct)
                self.assertEqual(ld_sched["schedule_type"], "liquidated_damages")
                self.assertEqual(ld_sched["total_lines"], 4)
                self.assertEqual({x["po_number"] for x in ld_sched["items"]}, {"4500099010", "4500099011", "4500099012", "4500099013"})
                by_po_ld = {x["po_number"]: x for x in ld_sched["items"]}
                self.assertEqual(by_po_ld["4500099010"]["delay_days"], 7)
                self.assertAlmostEqual(by_po_ld["4500099010"]["ld_amount"], 22.0)

                pd_case = db.conn.execute("SELECT * FROM cases WHERE case_id = 'price_drift:SUP-0099'").fetchone()
                self.assertIsNotNone(pd_case)
                pd_sched = _build_itemized_po_schedule(db, pd_case, ct)
                self.assertEqual(pd_sched["schedule_type"], "price_variance")
                self.assertEqual(pd_sched["total_lines"], 3)
                self.assertEqual({x["po_number"] for x in pd_sched["items"]}, {"4500099010", "4500099011", "4500099012"})
                self.assertAlmostEqual(pd_sched["total_variance_native"], 600.0)
            finally:
                db.close()

    def test_pre_send_ooo_guard_redirects_before_sending(self) -> None:
        class _DummyMail:
            address = "desk@acme.example"

        class _DraftGemini(_FakeGeminiClient):
            async def generate_json(
                self,
                prompt: str,
                files: list[str | Path] | None = None,
                reasoning: bool = False,
                max_output_tokens: int = 4096,
                temperature: float = 0.0,
            ) -> tuple[dict[str, Any], str]:
                return (
                    {
                        "subject": "Escalation Notice",
                        "body": "Please approve [Ref: amendment_trap:SUP-0099]",
                        "language_note": "English",
                    },
                    "mock-gemini",
                )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/context/contacts.csv",
                "name,role,email,department,site,note\n"
                "Anna Weber,Head of Procurement,anna@acme.example,Procurement,HQ,\n"
                "Tobias Lead,Category Lead Electronics,tobias@acme.example,Procurement,HQ,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO email_threads (
                            case_id, direction, message_id, in_reply_to, from_email, to_email,
                            subject, body, parsed_update_json, timestamp
                        ) VALUES (
                            'other:case', 'inbound', '<ooo@acme>', '', 'tobias@acme.example', 'desk@acme.example',
                            'Automatic reply', 'Out of office until Dec 21', '{"sender_out_of_office": true}', '2026-12-12T09:00:00+01:00'
                        )
                        """
                    )
                    db.conn.execute(
                        """
                        INSERT INTO cases (
                            case_id, case_type, severity, title, summary, supplier_id,
                            options_json, evidence_json, status, autonomy_policy_key,
                            draft_to, draft_subject, draft_body, created_at, updated_at
                        ) VALUES (
                            'amendment_trap:SUP-0099', 'commercial_leakage', 'critical', 'Redline Trap', 'Trap', 'SUP-0099',
                            '[]', '[]', 'open', 'routine_oa_chase', 'tobias@acme.example', 'Subj', '', '2026-12-12T10:00:00+01:00', '2026-12-12T10:00:00+01:00'
                        )
                        """
                    )

                res = asyncio.run(run_autonomous_chases(db, _DummyMail(), _DraftGemini(), dry_run=True))
                self.assertEqual(len(res["processed"]), 1)
                self.assertEqual(res["processed"][0]["to"], "anna@acme.example")
                updated = db.conn.execute("SELECT draft_to FROM cases WHERE case_id = 'amendment_trap:SUP-0099'").fetchone()
                self.assertEqual(updated["draft_to"], "anna@acme.example")
            finally:
                db.close()

    def test_poll_deduplicates_identical_message_id_within_same_batch(self) -> None:
        class _DupBatchMail:
            address = "desk@acme.example"

            def fetch_messages(self, from_filter: str | None = None, limit: int = 100, skip_message_ids: set[str] | None = None) -> list[dict[str, str]]:
                msg = {
                    "uid": "10",
                    "message_id": "<dup-ses-id@mail.example>",
                    "in_reply_to": "",
                    "references": "",
                    "from_raw": "Hans <hans@acmenew.example>",
                    "from_email": "hans@acmenew.example",
                    "subject": "Re: Status [Ref: missing_oa:SUP-0099:4500099001]",
                    "date": "Sat, 12 Dec 2026 16:00:00 +0100",
                    "body": "Confirmed ETA 2026-12-19.",
                }
                return [msg, dict(msg, uid="11")]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                run_detectors(db)
                fake_gemini = _FakeGeminiClient(
                    payload={
                        "summary_en": "Confirmed Dec 19.",
                        "sentiment": "cooperative",
                        "commitment_made": True,
                        "po_updates": [{"po_number": "4500099001", "material_id": "CMP-001", "confirmed_date": "2026-12-19", "delivery_status": "confirmed"}],
                        "next_recommended_action": "Monitor",
                        "resolves_case": False,
                    }
                )
                res = asyncio.run(poll_and_process_replies(db, _DupBatchMail(), fake_gemini, data_dir=portal_dir))
                self.assertEqual(res["processed"], 1)
                cnt = db.conn.execute("SELECT COUNT(*) FROM email_threads WHERE message_id = '<dup-ses-id@mail.example>'").fetchone()[0]
                self.assertEqual(cnt, 1)
            finally:
                db.close()

    def test_ld_claim_excludes_cancelled_reversal_lines_and_matches_schedule(self) -> None:
        from backend.app.agents.action_agent import _build_itemized_po_schedule

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099010,1,SUP-0099,CMP-001,PLT-1,1000,10.00,EUR,2026-08-01,2026-08-10,2026-08-10,2026-08-17,delivered,Anna Weber,DAP,\n"
                "4500099010,2,SUP-0099,CMP-001,PLT-1,2000,10.00,EUR,2026-08-01,2026-08-10,2026-08-10,2026-08-17,delivered,Anna Weber,DAP,\n"
                "4500099010,52,SUP-0099,CMP-001,PLT-1,-2000,10.00,EUR,2026-08-01,2026-08-10,2026-08-10,,cancelled,Anna Weber,DAP,cancellation\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO contract_terms (
                            supplier_id, contract_no, effective_date, incoterm, payment_terms,
                            ld_rate_per_week, ld_cap, ld_claim_window_months, source_file
                        ) VALUES ('SUP-0099', 'PC-0099', '2025-01-01', 'DAP', 'NET30', 0.01, 0.05, 12, 'contracts/c.pdf')
                        """
                    )
                cases = run_detectors(db)
                ld_case = next(c for c in cases if c["case_id"] == "ld_claim:SUP-0099")
                self.assertAlmostEqual(ld_case["impact_eur"], 100.0, places=2)
                ct_row = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id = 'SUP-0099'").fetchone()
                c_row = db.conn.execute("SELECT * FROM cases WHERE case_id = 'ld_claim:SUP-0099'").fetchone()
                sched = _build_itemized_po_schedule(db, c_row, ct_row)
                self.assertEqual(sched["total_lines"], 1)
                self.assertAlmostEqual(sched["total_native"], 100.0, places=2)
            finally:
                db.close()

    def test_price_drift_itemized_schedule_scoped_to_notice_window(self) -> None:
        from backend.app.agents.action_agent import _build_itemized_po_schedule

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099021,1,SUP-0099,CMP-001,PLT-1,100,11.00,EUR,2026-03-10,2026-04-01,2026-04-01,2026-04-01,delivered,Anna Weber,DAP,\n"
                "4500099022,1,SUP-0099,CMP-001,PLT-1,5000,11.00,EUR,2026-10-01,2026-10-20,2026-10-20,2026-10-20,delivered,Anna Weber,DAP,\n",
            )
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO contract_terms (
                            supplier_id, contract_no, effective_date, incoterm, payment_terms,
                            price_notice_days, price_fixed_calendar_year, price_requires_written_agreement,
                            annex_prices_json, source_file
                        ) VALUES ('SUP-0099', 'PC-0099', '2025-01-01', 'DAP', 'NET30', 60, 0, 0, ?, 'contracts/c.pdf')
                        """,
                        (json.dumps([{"material_id": "CMP-001", "unit_price": 10.0, "currency": "EUR"}]),),
                    )
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (
                            'suppliers/SUP-0099_Acme_New/notices/Price_list_20260301.xlsx', 'notice', 'SUP-0099', '2026-03-01', ?, '[]', 1.0, '2026-12-12T10:00:00+01:00'
                        )
                        """,
                        (
                            json.dumps({
                                "notice_kind": "price_list",
                                "effective_date": "2026-03-01",
                                "price_changes": [{"part_code": "CMP-001", "old_price": 10.0, "new_price": 11.0}],
                            }),
                        ),
                    )
                run_detectors(db)
                ct_row = db.conn.execute("SELECT * FROM contract_terms WHERE supplier_id = 'SUP-0099'").fetchone()
                c_row = db.conn.execute("SELECT * FROM cases WHERE case_id = 'price_drift:SUP-0099'").fetchone()
                sched = _build_itemized_po_schedule(db, c_row, ct_row)
                self.assertEqual(sched["schedule_scope"], "notice_window_breach")
                self.assertEqual(sched["total_lines"], 1)
                self.assertEqual(sched["items"][0]["po_number"], "4500099021")
                self.assertAlmostEqual(sched["total_variance_native"], 100.0, places=2)
            finally:
                db.close()

    def test_ecn_compliance_flags_unconfirmed_rev_supplier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "acme/erp/purchase_orders_erp.csv",
                "po_number,po_line,supplier_id,material_id,plant,quantity,unit_price,currency,order_date,requested_date,promised_date,actual_delivery_date,status,buyer,incoterm,note\n"
                "4500099031,1,SUP-0099,CMP-001,PLT-1,1000,12.50,EUR,2026-12-01,2026-12-20,2026-12-20,,open,Anna Weber,DAP,\n",
            )
            self.assertEqual(classify_file("acme/context/engineering_change_ECN-2026-118_119.pdf")[0], "ecn")
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (
                            'acme/context/engineering_change_ECN-2026-118_119.pdf', 'ecn', NULL, '2026-12-14', ?, ?, 1.0, '2026-12-12T10:00:00+01:00'
                        )
                        """,
                        (
                            json.dumps({
                                "doc_type": "ecn",
                                "effective_date": "2026-12-14",
                                "changes": [{"ecn_id": "ECN-2026-118", "material_id": "CMP-001", "old_rev": "B", "new_rev": "C", "disposition": "New POs Rev C only", "reason": "Reinforced hub"}],
                            }),
                            json.dumps([{"locator": "Page 1", "quote": "Purchasing informs every supplier of the part and has the new revision confirmed in writing."}]),
                        ),
                    )
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (
                            'suppliers/SUP-0099_Acme_New/notices/Quotation_2027.pdf', 'notice', 'SUP-0099', '2027-01-01', ?, '[]', 1.0, '2026-12-12T12:00:00+01:00'
                        )
                        """,
                        (json.dumps({"summary": "CMP-001 quoted to drawing rev. B"}),),
                    )
                cases = run_detectors(db)
                ecn_case = next(c for c in cases if c["case_id"] == "ecn_compliance:ECN-2026-118:SUP-0099")
                self.assertEqual(ecn_case["case_type"], "erp_governance")
                self.assertEqual(ecn_case["severity"], "critical")
                self.assertIn("Rev. B -> Rev. C", ecn_case["title"])
            finally:
                db.close()

    def test_sourcing_award_computes_dual_source_tier_savings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portal_dir = tmp_path / "portal"
            self._seed_minimal_portal(portal_dir)
            _write_csv(
                portal_dir / "suppliers/SUP-0088_Alt_Works/profile.csv",
                "supplier_id,name,category,country,city,currency,payment_terms,incoterm,status,qualification_status,contact_name,contact_email,preferred_language\n"
                "SUP-0088,Alt Castings Ltd,Castings,DE,Hamburg,EUR,NET30,DAP,active,qualified,Rajesh,rajesh@alt.example,en\n",
            )
            _write_csv(
                portal_dir / "suppliers/SUP-0088_Alt_Works/components.csv",
                "supplier_id,component_id,description,share,unit_price,currency,lead_time_days,moq,is_primary\n"
                "SUP-0088,CMP-001,Housing Cast,0.2,13.00,EUR,21,100,N\n",
            )
            self.assertEqual(classify_file("acme/context/memo_2027_volume_round.docx")[0], "sourcing_memo")
            db = TaktDB(db_path=tmp_path / "takt.db")
            try:
                asyncio.run(sync_from_portal(db, data_dir=portal_dir, fetch_remote=False))
                with db.conn:
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (
                            'acme/context/memo_2027_volume_round.docx', 'sourcing_memo', NULL, '2026-12-11', ?, ?, 1.0, '2026-12-12T10:00:00+01:00'
                        )
                        """,
                        (
                            json.dumps({
                                "doc_type": "sourcing_memo",
                                "min_share_pct": 20.0,
                                "parts": [{
                                    "material_id": "CMP-001",
                                    "annual_volume": 100000,
                                    "current_splits": [
                                        {"supplier_name": "Acme New GmbH", "share_pct": 80.0},
                                        {"supplier_name": "Alt Castings Ltd", "share_pct": 20.0},
                                    ],
                                }],
                                "rules": ["No source below 20%."],
                            }),
                            json.dumps([{"locator": "Memo", "quote": "No source below 20%."}]),
                        ),
                    )
                    db.conn.execute(
                        """
                        INSERT INTO extracted_documents (
                            source_file, doc_type, supplier_id, effective_date, extracted_json, verbatim_quotes_json, confidence, updated_at
                        ) VALUES (
                            'suppliers/SUP-0088_Alt_Works/notices/Quotation_2027.pdf', 'notice', 'SUP-0088', '2027-01-01', ?, '[]', 1.0, '2026-12-12T12:00:00+01:00'
                        )
                        """,
                        (
                            json.dumps({
                                "notice_kind": "price_list",
                                "price_changes": [
                                    {"part_code": "CMP-001", "new_price": 10.0, "currency": "EUR", "reason": "60% or more share"},
                                ],
                            }),
                        ),
                    )
                cases = run_detectors(db)
                award = next(c for c in cases if c["case_id"] == "sourcing_award:CMP-001")
                self.assertEqual(award["case_type"], "commercial_leakage")
                self.assertGreater(award["impact_eur"], 100000.0)
                self.assertIn("Alt Castings Ltd", award["title"])
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
