"""Offline regression checks for agent actions, replay, and reporting."""

import asyncio
import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import closing
from email.message import EmailMessage
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from openpyxl import Workbook, load_workbook
from pypdf import PdfReader

from backend.app.agents import action_agent as agent
from backend.app.agents import brief_agent
from backend.app.agents.documents import extract_tables, render_pdf, source_proofs
from backend.app.agents.followups import next_followup_at
from backend.app.agents.reviews import review_due_cases
from backend.app.agents.resolution import commercial_question, confirmed_shutdown, verified_commitment
from backend.app.api.routes import AutopilotToggleRequest, dashboard, list_cases, set_autopilot_status
from backend.app.comms.mail_client import MailClient, _extract_attachments
from backend.app.agents.handoffs import next_handoffs, opaque_ref_tag
from backend.app.agents.packets import _escalate_release, pending_packet
from backend.app.agents.progress import next_action as progress_next_action
from backend.app.agents.returns import extract_prose_rfq, incoming_files
from backend.app.agents.tasks import pending_tasks, refresh_tasks
from backend.app.detect.confirmations import confirmation_date
from backend.app.detect.detector import commercial_schedule, run_detectors
from backend.app.response_dates import response_date
from backend.app.store.db import TaktDB
from backend.app.sync.portal_sync import sync_from_portal
from backend.tests import test_unseen_sync as fixtures


class TestAgentControls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.portal = self.root / "portal"
        fixtures.TestUnseenSyncAndResilience()._seed_minimal_portal(self.portal)
        self.db = TaktDB(self.root / "test.db")
        self.addCleanup(self.db.close)
        self.conn = self.db.conn
        self.sync()
        self.cid = "missing_oa:SUP-0099:4500099001"
        self.conn.execute("UPDATE cases SET autonomy_policy_key='routine_oa_chase'")
        self.conn.commit()
        self.mail = Mock(address="buyer@acme.example")

    def sync(self):
        asyncio.run(sync_from_portal(self.db, self.portal, fetch_remote=False))
        run_detectors(self.db)

    def message(self, direction, payload, body=""):
        with self.conn:
            self.conn.execute(
                """INSERT INTO email_threads
                   (case_id,direction,from_email,to_email,body,parsed_update_json,timestamp)
                   VALUES (?,?,'hans@acmenew.example','buyer@acme.example',?,?,'2025-01-01')""",
                (self.cid, direction, body, json.dumps(payload)),
            )

    def test_response_and_port_dates_cannot_change_po_on_replay(self):
        self.message("inbound", {"new_promised_date": "2026-12-26"}, "Finance review on 2026-12-26.")
        update = {"po_number": "4500099001", "delivery_status": "confirmed", "confirmed_date": "2026-12-14"}
        self.message("inbound", {"po_updates": [update]}, "PO 4500099001 customs release confirmed 2026-12-14.")
        self.message("inbound", {"po_updates": [dict(update, material_id="WRONG")]},
                     "PO 4500099001 delivery confirmed 2026-12-14.")
        self.sync()
        self.assertFalse(self.conn.execute("SELECT promised_date FROM purchase_orders").fetchone()[0])

    def test_line_scope_and_sender_are_required(self):
        with self.conn:
            self.conn.execute("""INSERT INTO purchase_orders
                (po_number,po_line,supplier_id,material_id,status,source_file,source_row)
                VALUES ('4500099001','2','SUP-0099','CMP-001','open','erp.csv',3)""")
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        update = {"po_number": "4500099001", "material_id": "CMP-001", "delivery_status": "confirmed",
                  "confirmed_date": "2026-12-14"}
        parsed = {"from_email": "hans@acmenew.example", "po_updates": [update],
                  "body": "PO 4500099001 line 2 delivery confirmed 2026-12-14."}
        agent._project_po_updates(self.db, case, parsed)
        self.assertFalse(self.conn.execute("SELECT COUNT(*) FROM purchase_orders WHERE promised_date != ''").fetchone()[0])
        update["po_line"] = "2"
        agent._project_po_updates(self.db, case, dict(parsed, from_email="wrong@example.com"))
        self.assertFalse(self.conn.execute("SELECT COUNT(*) FROM purchase_orders WHERE promised_date != ''").fetchone()[0])
        agent._project_po_updates(self.db, case, parsed)
        rows = list(self.conn.execute("SELECT po_line,promised_date FROM purchase_orders ORDER BY po_line"))
        self.assertFalse(rows[0][1])
        self.assertEqual(rows[1][1], "2026-12-14")

    def test_reminders_and_immediate_replies_share_holds_and_policies(self):
        self.message("inbound", {"commitment_made": True, "response_due_date": (date.today()+timedelta(days=3)).isoformat()})
        self.message("outbound", {})
        with patch.dict(os.environ, AUTOPILOT_FULL_AUTO="1"):
            for status in ("agent_sent", "reply_received"):
                self.conn.execute("UPDATE cases SET status=?", (status,))
                result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
                self.assertEqual(result["eligible"], 0)
            self.conn.execute("DELETE FROM email_threads WHERE direction='inbound'")
            self.conn.execute("UPDATE cases SET status='agent_sent'")
            self.assertEqual(len(agent._collect_followup_plan(self.db, agent._RECIPIENT_CLAUSE)), 1)
            self.conn.execute("UPDATE policies SET autonomy_mode='human_approve'")
            self.assertEqual(agent._collect_followup_plan(self.db, agent._RECIPIENT_CLAUSE), [])
        self.mail.send_email.assert_not_called()

    def test_unanswered_mail_uses_one_hour_or_explicit_deadline(self):
        sent = datetime(2026, 12, 12, 10, 30, tzinfo=timezone.utc)
        examples = {
            "Any news?": sent + timedelta(hours=1),
            "Order date 2026-12-01.\n> Please reply by 2027-02-01": sent + timedelta(hours=1),
            "Please respond within two hours.": sent + timedelta(hours=2),
            "Please reply by EOD tomorrow.": sent.replace(day=13, hour=17, minute=0),
            "Please confirm by December 14, 2026, 12:00 CET.": sent.replace(day=14, hour=11, minute=0),
            "Please respond by 15 December 2026.": sent.replace(day=15, hour=23, minute=59, second=59, microsecond=999999),
        }
        for body, due in examples.items():
            with self.subTest(body=body):
                self.assertEqual(next_followup_at(sent, body), due)

    def test_signing_target_is_not_a_response_deadline_in_new_or_existing_mail(self):
        when = date.today() + timedelta(days=3)
        due = when.isoformat()
        signing = f"We would like the amendment signed well before {when.day} {when:%B} to retain pricing."
        promise = f"We will send the reconciliation by {due}."
        self.assertIsNone(response_date(due, signing, signing, absent=False))
        self.assertIsNone(response_date(due, promise, signing, absent=False))
        undated = "I will refer this for review."
        self.assertIsNone(response_date(due, undated, undated + " " + signing, absent=False))
        self.assertEqual(response_date(due, promise, signing + " " + promise, absent=False), due)
        self.conn.execute("UPDATE cases SET draft_to='hans@acmenew.example'")
        self.message("inbound", {"response_due_date": due, "commitment_made": True,
                                 "summary_en": signing}, signing)
        self.message("inbound", {}, "Please send the PO numbers for review.")
        with closing(TaktDB(self.db.db_path)) as repaired:
            self.assertFalse(agent._contact_on_hold(repaired, self.cid))

    def test_contact_hold_explains_supplier_deadline_after_internal_outbound(self):
        due = (date.today() + timedelta(days=3)).isoformat()
        self.conn.execute("UPDATE cases SET status='agent_sent',draft_to='hans@acmenew.example'")
        self.message("inbound", {"response_due_date": due}, f"We will report by {due}.")
        source = self.conn.execute("SELECT max(id) FROM email_threads").fetchone()[0]
        self.message("outbound", {}, "Internal review requested.")
        self.conn.execute("UPDATE email_threads SET to_email='anna@acme.example' WHERE direction='outbound'")
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        item = agent.automation_summary(self.db, case)
        self.assertEqual(item["autopilot_state"], "contact_hold")
        self.assertIn(f"reply #{source}", item["agent_reason"])
        self.assertIn(due, item["agent_reason"])

    def test_renewal_decision_remains_on_hold_after_restart(self):
        due = (date.today() + timedelta(days=28)).isoformat()
        body = f"We will send you our written decision on the renewal by {due}."
        self.conn.execute("UPDATE cases SET draft_to='hans@acmenew.example',status='reply_received'")
        self.message("inbound", {"response_due_date": response_date(due, body, body, absent=False),
                                 "commitment_made": True}, body)
        with closing(TaktDB(self.db.db_path)) as reopened:
            case = reopened.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
            summary = agent.automation_summary(reopened, case)
            self.assertEqual(summary["autopilot_state"], "contact_hold")
            self.assertIn(due, summary["agent_reason"])

    def test_response_deadline_needs_current_sender_promise_and_matching_date(self):
        due = "2027-01-09"
        sent = "Fri, 8 Jan 2027 22:30:00 -0500"
        for body in (
            "We are reviewing this.",
            "We will report by 2027-01-19.",
            "Please send your report by 2027-01-09.",
            "We will reply. We want the agreement signed by 2027-01-09.",
            "We will reply and ship by 2027-01-09.",
            "We will respond by January 9, 2028.",
            "We will respond tomorrow.",
        ):
            with self.subTest(body=body):
                received = "2027-01-07" if "tomorrow" in body else sent
                self.assertIsNone(response_date(due, body, body, absent=False, sent_at=received))
        for body in ("We will reply by tomorrow.", "We will provide the reconciliation by January 9."):
            self.assertEqual(response_date(due, body, body, absent=False, sent_at=sent), due)
            self.assertIsNone(response_date(due, body, "Not yet.\n> " + body, absent=False, sent_at=sent))
        absence = "I am out of the office until 2027-01-09."
        self.assertEqual(response_date(due, absence, absence, absent=True, sent_at=sent), due)

    def test_queue_matches_dispatch_for_reopened_and_due_mail(self):
        def queue_item():
            cases = asyncio.run(list_cases(None, None, None, None, self.db))
            return next(c for c in cases if c["case_id"] == self.cid)

        sent = datetime.now(timezone.utc) - timedelta(hours=3)
        deadline = (sent + timedelta(days=3)).date()
        self.conn.execute("UPDATE cases SET status='open', draft_to='hans@acmenew.example'")
        self.message("outbound", {}, f"Please confirm by {deadline.isoformat()}.")
        self.conn.execute("UPDATE email_threads SET timestamp=?", (sent.isoformat(),))
        item = queue_item()
        self.assertEqual(item["autopilot_state"], "waiting_for_reply")
        self.assertEqual(datetime.fromisoformat(item["followup_due_at"]).date(), deadline)
        result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
        self.assertEqual(result["eligible"], 0)
        self.mail.send_email.assert_not_called()

        self.conn.execute("UPDATE email_threads SET body='Any news?'")
        self.conn.execute("UPDATE cases SET status='agent_sent'")
        self.assertEqual(queue_item()["autopilot_state"], "eligible")
        self.conn.execute("UPDATE cases SET draft_to='unverified@example.com'")
        self.assertEqual(queue_item()["autopilot_state"], "unverified_recipient")

    def test_simulation_checks_after_ten_minutes_preserves_holds_and_stops_at_cutoff(self):
        now = datetime.now(timezone.utc)
        end = now + timedelta(hours=5)
        request = Mock()
        request.app.state.db = self.db
        request.app.state.autopilot_wake = None
        for enabled, cutoff in [(True, end), (False, None), (True, None)]:
            payload = AutopilotToggleRequest(enabled=enabled, simulation_ends_at=cutoff)
            asyncio.run(set_autopilot_status(request, payload, asyncio.Lock()))
            self.assertEqual(self.db.autopilot_settings(), (enabled, end))
        self.conn.execute("UPDATE cases SET status='agent_sent',draft_to='hans@acmenew.example'")
        self.message("outbound", {}, "Please respond within two days.")
        self.conn.execute("UPDATE email_threads SET timestamp=?", ((now - timedelta(minutes=9)).isoformat(),))
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.assertEqual(agent.autopilot_decision(self.db, case), ("waiting_for_reply", now + timedelta(minutes=1)))
        self.conn.execute("UPDATE email_threads SET timestamp=?", ((now - timedelta(minutes=11)).isoformat(),))
        self.assertTrue(agent._allowed_to_automate(self.db, case))
        self.message("inbound", {"commitment_made": True, "response_due_date": (now.date()+timedelta(days=2)).isoformat()})
        self.assertEqual(agent.autopilot_decision(self.db, case)[0], "contact_hold")
        self.conn.execute("DELETE FROM email_threads WHERE direction='inbound'")
        self.db.log_audit(None, "User", "autopilot_toggled",
                          {"enabled": True, "simulation_ends_at": (now - timedelta(seconds=1)).isoformat()})
        self.assertTrue(self.db.autopilot_paused())
        self.assertEqual(asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))["eligible"], 0)
        self.mail.send_email.assert_not_called()

    def test_review_clock_does_not_repeat_a_request_or_mistake_another_owner_for_a_reply(self):
        end = datetime.now(timezone.utc) + timedelta(hours=1)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.conn.execute("UPDATE cases SET status='agent_sent',draft_to='anna@acme.example'")
        self.message("outbound", {}, "Please identify the posting approval path.")
        self.conn.execute("UPDATE email_threads SET to_email='anna@acme.example'")
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.assertEqual(agent.autopilot_decision(self.db, case)[0], "awaiting_evidence")
        self.assertFalse(asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))["processed"])
        self.mail.send_email.assert_not_called()
        self.message("inbound", {}, "The supplier has no posting authority.")
        self.assertEqual(agent.autopilot_decision(self.db, case)[0], "awaiting_evidence")
        self.conn.execute("UPDATE cases SET status='reply_received'")
        self.conn.execute("UPDATE email_threads SET from_email='anna@acme.example' WHERE direction='inbound'")
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.assertEqual(agent.autopilot_decision(self.db, case)[0], "eligible")
        self.message("inbound", {"redirect_to_role_or_person": "Receiving"}, "Receiving owns the count.")
        self.conn.execute("UPDATE email_threads SET from_email='anna@acme.example' WHERE direction='inbound'")
        self.assertEqual(agent.autopilot_decision(self.db, case)[0], "owner_needed")

    def test_no_reply_escalates_to_verified_buyer_without_forwarding_or_looping(self):
        now = datetime.now(timezone.utc)
        self.db.log_audit(None, "User", "autopilot_toggled",
                          {"enabled": True, "simulation_ends_at": (now+timedelta(hours=2)).isoformat()})
        self.conn.execute("UPDATE contacts SET role='Buyer' WHERE name='Anna Weber'")
        self.conn.execute("UPDATE cases SET status='agent_sent',draft_to='hans@acmenew.example'")
        self.message("outbound", {}, "Supplier-only text")
        self.conn.execute("UPDATE email_threads SET to_email='hans@acmenew.example',timestamp=?",
                          ((now-timedelta(minutes=9)).isoformat(),))
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.assertIsNone(agent._pending_review(self.db, case))
        self.conn.execute("UPDATE email_threads SET timestamp=?", ((now-timedelta(minutes=11)).isoformat(),))
        self.db.log_audit(None, "User", "internal_inboxes_configured", {"emails": []})
        self.assertIsNone(agent._pending_review(self.db, case))
        self.db.log_audit(None, "User", "internal_inboxes_configured", {"emails": ["anna@acme.example"]})
        self.mail.send_email.return_value = {"message_id": "<handoff@example.org>"}
        result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
        self.assertFalse(result["errors"])
        args = self.mail.send_email.call_args.kwargs
        self.assertEqual(args["to"], "anna@acme.example")
        self.assertNotIn("Supplier-only text", args["body"])
        self.assertNotIn("attachments", args)
        self.assertFalse(args["references"])
        self.conn.execute("UPDATE email_threads SET timestamp=?", ((now-timedelta(minutes=11)).isoformat(),))
        self.assertEqual(agent.autopilot_decision(self.db, case)[0], "awaiting_evidence")
        self.assertFalse(asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))["processed"])
        self.mail.send_email.assert_called_once()

    def test_silent_internal_followup_survives_other_reply_and_each_escalation_has_its_own_clock(self):
        now = datetime.now(timezone.utc)
        self.db.log_audit(None, "User", "autopilot_toggled",
                          {"enabled": True, "simulation_ends_at": (now+timedelta(hours=2)).isoformat()})
        self.conn.execute("UPDATE cases SET status='agent_sent',draft_to='hans@acmenew.example' WHERE case_id=?", (self.cid,))
        self.conn.execute("""INSERT INTO contacts(name,role,email) VALUES
                          ('Casey Red','Logistics Planner','logistics@acme.example'),
                          ('Alice Buyer','Buyer','buyer2@acme.example'),
                          ('Elena Rostova','Head of Procurement','head@acme.example')""")
        self.db.log_audit(None, "User", "internal_inboxes_configured", {
            "emails": ["logistics@acme.example", "buyer2@acme.example", "head@acme.example"],
        })
        self.message("outbound", {"internal_review": "Shipment reference"}, "Private detail")
        self.conn.execute("""UPDATE email_threads SET to_email='logistics@acme.example',
                          subject='Shipment reference', timestamp=?""", ((now-timedelta(minutes=9)).isoformat(),))
        self.message("inbound", {"response_due_date": (now.date()+timedelta(days=2)).isoformat()}, "Checking.")
        self.conn.execute("UPDATE email_threads SET timestamp=? WHERE direction='inbound'", (now.isoformat(),))
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        refresh_tasks(self.db, case)
        self.assertIsNone(agent._pending_review(self.db, case))
        self.conn.execute("UPDATE email_threads SET timestamp=? WHERE direction='outbound'", ((now-timedelta(minutes=10)).isoformat(),))
        self.assertEqual(agent.autopilot_decision(self.db, case)[0], "eligible")
        self.mail.send_email.return_value = {"message_id": "<escalation@example.org>"}
        result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
        self.assertFalse(result["errors"])
        sent = self.mail.send_email.call_args.kwargs
        self.assertEqual(sent["to"], "buyer2@acme.example")
        self.assertIn("Shipment reference", sent["body"])
        self.assertNotIn("Private detail", sent["body"])
        self.assertIsNone(agent._pending_review(self.db, case))
        self.conn.execute("UPDATE email_threads SET timestamp=? WHERE message_id='<escalation@example.org>'",
                          ((now-timedelta(minutes=10)).isoformat(),))
        self.assertEqual(agent._pending_review(self.db, case)[0], "head@acme.example")
        self.message("inbound", {}, "I have the record.")
        self.conn.execute("UPDATE email_threads SET from_email='buyer2@acme.example',timestamp=? WHERE id=(SELECT max(id) FROM email_threads)",
                          (now.isoformat(),))
        refresh_tasks(self.db, case)
        self.assertIsNone(agent._pending_review(self.db, case))

    def test_old_absence_and_third_party_deadline_do_not_block_the_actual_buyer(self):
        now = datetime.now(timezone.utc)
        self.db.log_audit(None, "User", "autopilot_toggled",
                          {"enabled": True, "simulation_ends_at": (now+timedelta(hours=2)).isoformat()})
        self.conn.execute("UPDATE contacts SET role='Buyer' WHERE name='Anna Weber'")
        self.conn.execute("UPDATE cases SET status='agent_sent',draft_to='hans@acmenew.example'")
        self.message("inbound", {"sender_out_of_office": True,
                                 "response_due_date": (now.date()-timedelta(days=1)).isoformat()})
        self.conn.execute("UPDATE email_threads SET from_email='anna@acme.example'")
        self.message("inbound", {"response_due_date": (now.date()+timedelta(days=5)).isoformat()})
        self.message("outbound", {}, "We have sent the evidence.")
        self.conn.execute("UPDATE email_threads SET to_email='hans@acmenew.example' WHERE direction='outbound'")
        self.message("inbound", {"sender_out_of_office": True,
                                 "response_due_date": (now.date()+timedelta(days=8)).isoformat()})
        self.conn.execute("UPDATE email_threads SET from_email='max@acme.example' WHERE id=(SELECT max(id) FROM email_threads)")
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.assertTrue(agent._contact_on_hold(self.db, self.cid))
        self.assertEqual(agent._pending_review(self.db, case)[0], "anna@acme.example")
        self.conn.execute("UPDATE cases SET draft_to='anna@acme.example'")
        self.assertFalse(agent._contact_on_hold(self.db, self.cid))
        self.assertTrue(agent._absent(self.db, "max@acme.example"))
        self.assertFalse(agent._absent(self.db, "anna@acme.example"))

    def test_local_review_rechecks_on_source_change_and_obeys_pause(self):
        self.seed_claim()
        end = datetime.now(timezone.utc) + timedelta(hours=1)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.assertGreater(review_due_cases(self.db), 0)
        self.assertEqual(review_due_cases(self.db), 0)
        self.assertIn("€500.00", self.conn.execute(
            "SELECT finding FROM case_reviews WHERE case_id=?", (self.cid,),
        ).fetchone()[0])
        self.message("inbound", {"commitment_made": True}, "Finance review is pending.")
        self.assertEqual(review_due_cases(self.db), 1)
        self.conn.execute("UPDATE case_reviews SET next_check_at='2020-01-01'")
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": False, "simulation_ends_at": end.isoformat()})
        self.assertEqual(review_due_cases(self.db), 0)

    def test_undated_review_can_propose_reversal_investigation_only_with_receipt(self):
        self.seed_claim()
        self.conn.execute("UPDATE cases SET draft_to='hans@acmenew.example',status='reply_received' WHERE case_id=?",
                          (self.cid,))
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        end = datetime.now(timezone.utc) + timedelta(hours=1)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.message("inbound", {"commitment_made": True}, "PO 4500099001 line 1 and reversal 51 are separate.")
        self.conn.execute("""INSERT INTO purchase_orders
            (po_number,po_line,supplier_id,material_id,quantity,unit_price,currency,status,source_file,source_row)
            VALUES ('4500099001','51','SUP-0099','CMP-001',-1000,12.5,'EUR','cancelled','test.csv',3)""")
        self.conn.execute("DELETE FROM goods_receipts")
        self.assertIsNone(commercial_question(self.db, case))
        self.conn.execute("""INSERT INTO goods_receipts
            (gr_number,po_number,po_line,supplier_id,material_id,qty_received,gr_date,source_file,source_row)
            VALUES ('5000410000','4500099001','1','SUP-0099','CMP-001',1000,'2026-12-10','test.csv',3)""")
        self.assertIn("5000410000", commercial_question(self.db, case)[1])
        self.conn.execute("UPDATE email_threads SET timestamp=?", (datetime.now(timezone.utc).isoformat(),))
        self.assertIsNone(commercial_question(self.db, case))
        self.conn.execute("UPDATE email_threads SET timestamp='2025-01-01',parsed_update_json=?",
                          (json.dumps({"commitment_made": True,"do_not_follow_up": True}),))
        self.assertIsNone(commercial_question(self.db, case))

    def test_all_policies_auto_and_unlimited_reminders_to_same_recipient(self):
        policies = self.conn.execute("SELECT * FROM policies").fetchall()
        self.assertEqual(len(policies), 7)
        self.assertTrue(all(p["enabled"] and p["autonomy_mode"] == "auto_act" for p in policies))
        self.cid = "contract_cliff:SUP-0099"
        self.conn.execute("""UPDATE cases SET case_id=?, status='agent_sent',
            autonomy_policy_key='contract_renewal',draft_to='hans@acmenew.example'""", (self.cid,))
        for _ in range(5):
            self.message("outbound", {}, "Please confirm.")
            self.db.log_audit(self.cid, "Takt Autopilot", "auto_followup")
        self.mail.send_email.return_value = {"message_id": "<reminder@example.com>"}
        llm = fixtures._FakeGeminiClient({"subject": "Renewal", "body": "Dear Hans,\nPlease confirm."})
        with patch.dict(os.environ, MAX_AUTOPILOT_TURNS_PER_CASE="3"):
            result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, llm))
        self.assertEqual(len(result["processed"]), 1)
        self.assertEqual(self.mail.send_email.call_args.kwargs["to"], "hans@acmenew.example")
        self.assertEqual(agent._collect_followup_plan(self.db, agent._RECIPIENT_CLAUSE), [])

    def test_schedule_opt_out_only_permits_an_exact_status_question(self):
        self.cid = "ld_claim:SUP-0099"
        self.conn.execute("""UPDATE cases SET case_id=?,status='reply_received',
                          draft_to='hans@acmenew.example',autonomy_policy_key='ld_claim'""", (self.cid,))
        end = datetime.now(timezone.utc) + timedelta(hours=2)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.message("inbound", {"do_not_follow_up": True}, "No need to resend the schedule.")
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        subject, body = commercial_question(self.db, case)
        with self.assertRaises(ValueError):
            asyncio.run(agent.approve_and_send_case(
                self.db, self.mail, Mock(), self.cid, actor="Takt Autopilot",
                draft_subject=subject, draft_body=body + "\nERP schedule (EUR)",
            ))
        self.mail.send_email.return_value = {"message_id": "<status@example.com>"}
        result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
        self.assertEqual(len(result["processed"]), 1)
        self.assertEqual(self.mail.send_email.call_args.kwargs["body"], body)
        self.assertNotIn("ERP schedule", body)
        self.assertIsNone(commercial_question(self.db, case))
        self.message("inbound", {"sentiment": "pushback"}, "Do not contact us again.")
        self.assertIsNone(commercial_question(self.db, case))
        self.assertTrue(agent._declined_resend(self.db, self.cid, case["draft_to"]))

    def test_written_promise_does_not_close_a_notice_request(self):
        promise = "We will issue the final notice on Friday."
        data = {"commitment_made": True, "firm_commitment": True, "commitment_quote": promise}
        self.assertEqual(verified_commitment(data, promise), promise)
        self.assertIsNone(verified_commitment(data, "No.\n> " + promise))
        self.assertFalse(confirmed_shutdown(data, promise))
        quote = "Final shutdown: 2027-01-28. Production restarts 2027-02-10."
        notice = {"formal_shutdown_notice": True, "formal_shutdown_quote": quote,
                  "shutdown_start": "2027-01-28", "restart_date": "2027-02-10"}
        self.assertTrue(confirmed_shutdown(notice, quote))
        self.assertFalse(confirmed_shutdown(notice, "Pending approval: " + quote))
        self.assertFalse(confirmed_shutdown(notice, promise))

    def test_dashboard_separates_flags_quotes_and_unsupported_closures(self):
        self.message("inbound", {"commitment_made": True, "commitment_quote": "Made up."}, "Still reviewing.")
        self.conn.execute("UPDATE cases SET status='resolved' WHERE case_id=?", (self.cid,))
        self.db.log_audit(self.cid, "Buyer", "case_status_changed", {"new_status": "resolved", "note": None})
        performance = asyncio.run(dashboard(self.db))["agent_performance"]
        self.assertEqual(performance["commitment_flags"], 1)
        self.assertEqual(performance["commitments_secured"], 0)
        self.assertEqual(performance["documented_closures"], 0)
        quote = "We will send the schedule by Friday."
        self.message("inbound", {"commitment_made": True, "commitment_quote": quote}, quote)
        self.db.log_audit(self.cid, "Buyer", "case_status_changed",
                          {"new_status": "resolved", "note": "Confirmed by signed OA 712."})
        performance = asyncio.run(dashboard(self.db))["agent_performance"]
        self.assertEqual(performance["commitments_secured"], 1)
        self.assertEqual(performance["documented_closures"], 1)

    def test_ooo_absence_does_not_delay_the_reachable_recipient(self):
        self.db.log_audit(None, "User", "internal_inboxes_configured", {"emails": ["anna@acme.example"]})
        self.conn.execute("UPDATE cases SET draft_to='anna@acme.example', status='reply_received'")
        self.message("inbound", {"sender_out_of_office": True,
                                 "response_due_date": (date.today()+timedelta(days=10)).isoformat()})
        self.conn.execute("UPDATE email_threads SET from_email='anna@acme.example'")
        self.assertTrue(agent._contact_on_hold(self.db, self.cid))
        self.conn.execute("UPDATE cases SET draft_to='hans@acmenew.example'")
        self.assertFalse(agent._contact_on_hold(self.db, self.cid))

    def test_pausing_while_drafting_prevents_smtp_and_persists(self):
        async def pause(*args, **kwargs):
            self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": False})
            return {"draft_subject": "Hello", "draft_body": "Message"}

        with patch.object(agent, "generate_case_draft", side_effect=pause) as draft:
            asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
            draft.assert_awaited_once()
        self.mail.send_email.assert_not_called()
        reopened = TaktDB(self.db.db_path)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.autopilot_paused())

    def test_internal_recipient_gets_review_instead_of_supplier_demand(self):
        llm = fixtures._FakeGeminiClient({
            "subject": "Amendment", "body": "Dear Hans,\n\nSend us the revised agreement.",
        })
        draft = asyncio.run(agent.generate_case_draft(
            self.db, llm, self.cid, draft_to="ANNA@acme.example"
        ))
        self.assertTrue(draft["draft_body"].startswith("Dear Anna Weber,"))
        self.assertIn("Please review", draft["draft_body"])
        self.assertNotIn("Send us the revised agreement", draft["draft_body"])

    def test_final_recipient_wins_on_approval_without_losing_inline_content(self):
        self.mail.send_email.return_value = {"message_id": "<mock@example.com>"}
        asyncio.run(agent.approve_and_send_case(
            self.db, self.mail, Mock(), self.cid, draft_to="anna@acme.example",
            draft_body="Dear Alex Weber, Please review.\n\n> Dear Hans,",
        ))
        expected = "Dear Anna Weber, Please review.\n\n> Dear Hans,"
        self.assertEqual(self.mail.send_email.call_args.kwargs["body"], expected)
        self.assertEqual(self.conn.execute("SELECT body FROM email_threads").fetchone()[0], expected)

    def seed_claim(self):
        with self.conn:
            self.conn.execute("""UPDATE purchase_orders SET promised_date='2026-12-02',
                actual_delivery_date='2026-12-10',status='delivered'""")
            self.conn.execute("""INSERT INTO contract_terms
                (supplier_id,contract_no,ld_rate_per_week,ld_cap,source_file)
                VALUES ('SUP-0099','PC-0099',0.02,0.10,'contract.pdf')""")
        run_detectors(self.db)
        self.cid = "ld_claim:SUP-0099"
        return self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()

    def add_pdf(self, path, role, text):
        content = render_pdf("Test document", self.cid, text)[1]
        local = self.portal / path
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(content)
        self.conn.execute("""INSERT INTO synced_files(path,sha256,bytes,file_role,supplier_id)
                             VALUES(?,?,?,?,'SUP-0099')""",
                          (path, hashlib.sha256(content).hexdigest(), len(content), role))
        return content

    def test_unsupported_document_promises_block_before_smtp(self):
        for line in ("Please find the artwork attached.", "W załączeniu przesyłamy pakiet.",
                     "随函附上新图纸。", "We are transmitting the official package.",
                     "We have enclosed the file.\nA | B\nX | Y"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "Attachment"):
                asyncio.run(agent.approve_and_send_case(self.db, self.mail, Mock(), self.cid, draft_body=line))
        self.mail.send_email.assert_not_called()

    def test_sourcing_initiates_with_authorized_memo_and_keeps_quotes_separate(self):
        self.cid = "sourcing_award:CMP-001"
        path = "context/volume.docx"
        vendor = self.conn.execute("SELECT name FROM suppliers WHERE supplier_id='SUP-0099'").fetchone()[0]
        memo = {"date": "2026-12-11", "min_share_pct": 20,
                "parts": [{"annual_volume": 50000, "material_id": "CMP-001",
                           "current_splits": [{"supplier_name": vendor, "share_pct": 60},
                                              {"supplier_name": "Second Vendor", "share_pct": 40}]}]}
        text = (f"2027 CMP-001: 50,000 pieces. {vendor} 60 %, Second Vendor 40 %. "
                "Request a quotation from both suppliers. No source below 20 %. Internal budget: 1234567.")
        f = self.portal / path
        f.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("word/document.xml", f'<root xmlns:w="urn:t"><w:t>{text}</w:t></root>')
        data = f.read_bytes()
        self.conn.execute("INSERT INTO synced_files(path,sha256,bytes,file_role) VALUES(?,?,?,'sourcing_memo')",
                          (path, hashlib.sha256(data).hexdigest(), len(data)))
        self.conn.execute("""INSERT INTO extracted_documents
            (source_file,doc_type,extracted_json,verbatim_quotes_json,updated_at)
            VALUES (?,'sourcing_memo',?,'[]','2026-12-12')""", (path, json.dumps(memo)))
        self.conn.execute("""INSERT INTO suppliers(supplier_id,name,contact_name,contact_email,qualification_status,status)
                          VALUES('SUP-0100','Second Vendor','Bea','bea@second.example','qualified','active')""")
        self.conn.execute("""INSERT INTO supplier_components(supplier_id,component_id,source_file)
                          VALUES('SUP-0100','CMP-001','file.csv')""")
        self.conn.execute("UPDATE cases SET case_id=?, evidence_json=?,draft_to='anna@acme.example'",
                          (self.cid, json.dumps([{"source_file":path}])))
        self.mail.send_email.side_effect = [{"message_id": "<rfq-1>"}, {"message_id": "<rfq-2>"}]
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            for count in (1, 1, 0):
                result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
                self.assertFalse(result["errors"])
                self.assertEqual(result["eligible"], count)
        first, second = [x.kwargs for x in self.mail.send_email.call_args_list]
        self.assertEqual((first["to"], second["to"]), ("hans@acmenew.example", "bea@second.example"))
        self.assertNotIn("Second Vendor", first["body"])
        self.assertNotIn(vendor, second["body"])
        book = load_workbook(io.BytesIO(first["attachments"][0][1]))
        self.assertNotIn("1234567", str(list(book.active.values)))
        self.assertEqual([r[2] for r in list(book.active.values)[1:]], [10000, 25000, 40000])
        for n in range(2, 5):
            for j, value in enumerate([10, "EUR", "DDP", "included", 15, 4500, "2099-01-01"], 4):
                book.active.cell(n, j, value)
        stream = io.BytesIO()
        book.save(stream)
        case = dict(self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone())
        reply = {"from_email": first["to"], "in_reply_to": "<rfq-1>", "attachments": [("quote.xlsx", stream.getvalue())]}
        self.assertEqual(incoming_files(self.db, case, reply)[1][0]["state"], "matched")
        reply["from_email"] = second["to"]
        self.assertFalse(incoming_files(self.db, case, reply)[0])

    def test_ecn_bound_extract_schedule_and_separate_quality_request(self):
        self.cid = "ecn_compliance:ECN-2026-81:SUP-0099"
        path = "context/change.pdf"
        disposition = ("Parts in stock and on purchase orders placed before the effective date may be "
                       "used up in all products. New purchase orders to rev. D only.")
        record = {"effective_date": "2026-12-19", "requires_supplier_written_confirmation": True,
                  "changes": [{"ecn_id": "ECN-2026-81", "material_id": "CMP-001", "description": "Rotor",
                               "old_rev": "C", "new_rev": "D", "disposition": disposition}]}
        self.conn.execute("""UPDATE cases SET case_id=?,evidence_json=?,status='reply_received',
                           draft_to='hans@acmenew.example'""", (self.cid, json.dumps([{"source_file": path}])))
        self.conn.execute("INSERT INTO contacts(name,role,email) VALUES ('Lee Green','Quality Manager','lee@example.org')")
        original = self.add_pdf(path, "ecn", "released 2024-12-10 effective 2026-12-19\n\n"
                                f"ECN-2026-81 CMP-001 Rotor C D {disposition}\n\n"
                                "Another supplier confidential\n\nQuality release: Lee Green")
        self.conn.execute("UPDATE synced_files SET supplier_id=NULL WHERE path=?", (path,))
        self.conn.execute("""INSERT INTO extracted_documents
            (source_file,doc_type,extracted_json,verbatim_quotes_json,updated_at)
            VALUES (?,'ecn',?,'[]','2026-12-12')""", (path, json.dumps(record)))
        self.message("inbound", {"sentiment": "pushback"}, "Please send the drawing and change order.")
        self.db.log_audit(None, "User", "autopilot_toggled",
                          {"enabled": True, "simulation_ends_at": (datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})
        self.db.log_audit(None, "User", "internal_inboxes_configured", {"emails": ["lee@example.org"]})
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.mail.send_email.side_effect = [{"message_id": "<scope>"}, {"message_id": "<release>"}]
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            to, subject, body, _ = agent._pending_review(self.db, case)
            with self.assertRaises(ValueError):
                asyncio.run(agent.approve_and_send_case(self.db, self.mail, Mock(), self.cid, actor="Takt Autopilot",
                            draft_subject=subject, draft_body=body, draft_to="other@example.org"))
            (self.portal / path).write_bytes(original[:-1] + b"!")
            self.assertIsNone(agent._pending_review(self.db, case))
            with self.assertRaises(ValueError):
                asyncio.run(agent.approve_and_send_case(self.db, self.mail, Mock(), self.cid, actor="Takt Autopilot",
                            draft_subject=subject, draft_body=body, draft_to=to))
            self.mail.send_email.assert_not_called()
            (self.portal / path).write_bytes(original)
            self.conn.execute("UPDATE email_threads SET parsed_update_json=?", (json.dumps({"do_not_resend": True}),))
            self.assertEqual(agent._pending_review(self.db, case)[0], "lee@example.org")
            self.conn.execute("UPDATE email_threads SET parsed_update_json='{}'")
            self.conn.execute("""INSERT INTO purchase_orders
                (po_number,po_line,supplier_id,material_id,quantity,order_date,status,source_file,source_row)
                VALUES ('4500099099','1','SUP-0099','OTHER',500,'2026-12-02','open','erp.csv',3)""")
            for expected in (1, 1, 0):
                result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
                self.assertEqual(result["errors"], [])
                self.assertEqual(result["eligible"], expected)
        external, internal = [call.kwargs for call in self.mail.send_email.call_args_list]
        self.assertEqual(external["to"], "hans@acmenew.example")
        self.assertEqual(internal["to"], "lee@example.org")
        self.assertEqual(internal["attachments"][0][1], original)
        files = dict(external["attachments"])
        self.assertEqual(len(files), 2)
        for filename in files:
            self.assertIn(filename, external["body"])
        pdf = next(blob for name, blob in files.items() if name.endswith(".pdf"))
        text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        self.assertIn("Revision C to D", text)
        self.assertNotIn("Another supplier", text)
        book = load_workbook(io.BytesIO(next(blob for name, blob in files.items() if name.endswith(".xlsx"))))
        self.assertEqual(list(book.active.values)[1][0], "4500099001")
        self.assertEqual(book.active.max_row, 2)
        self.assertEqual(set(files.values()) | {original},
                         {r[0] for r in self.conn.execute("SELECT content FROM case_documents")})
        # A later internal handoff must not erase the promised supplier workbook.
        inbound = {"from_email": to, "message_id": "<promise>", "in_reply_to": "<scope>",
                   "body": "We will check with our plant, then update your workbook.", "subject": subject}
        api = Mock()
        api.generate_json = AsyncMock(return_value=({"commitment_made": True}, "offline"))
        def ingest(messages):
            with patch.object(agent, "run_detectors"):
                return asyncio.run(agent._ingest_replies(self.db, self.mail, api, self.portal, messages))
        ingest([inbound])
        self.assertIn("promised", [t["state"] for t in pending_tasks(self.db, self.cid)])
        book.active["F2"], book.active["G2"] = "C", 425
        def response():
            stream = io.BytesIO()
            book.save(stream)
            mime = EmailMessage()
            mime.set_content("Return for review.")
            mime.add_attachment(stream.getvalue(), maintype="application", subtype="octet-stream",
                                filename="../../return.XLSX")
            return dict(inbound, message_id="<return>", in_reply_to="<promise>", references="<scope> <promise>",
                        attachments=_extract_attachments(mime), body="Here is the completed workbook.")
        returned = response()
        for col, bad in (("A2", "wrong"), ("D2", "2020-01-01"), ("F2", "E"), ("G2", 1001), ("G2", "=3+2")):
            old = book.active[col].value
            book.active[col] = bad
            self.assertEqual(incoming_files(self.db, dict(case), response())[1][0]["state"], "exception")
            book.active[col] = old
        self.assertFalse(incoming_files(self.db, dict(case), dict(returned, from_email="stranger@example.org"))[0])
        self.assertEqual(ingest([returned, returned])["processed"], 1)
        archived = self.conn.execute("SELECT filename,content FROM case_documents WHERE kind='received'").fetchone()
        self.assertEqual(tuple(archived), ("1-return.xlsx", returned["attachments"][0][1]))
        tasks = pending_tasks(self.db, self.cid)
        self.assertIn("Rev. C: 425", next(t["note"] for t in tasks if t["state"] == "matched"))
        self.assertEqual(self.conn.execute("SELECT quantity FROM purchase_orders WHERE po_number='4500099001'").fetchone()[0], 1000)

    def test_schedule_mime_archive_and_finance_confirmation(self):
        self.seed_claim()
        self.message("inbound", {"sentiment": "pushback"}, "Please send the PO numbers and claimed basis.")
        self.conn.execute("UPDATE cases SET status='reply_received',draft_to='hans@acmenew.example' WHERE case_id=?",
                          (self.cid,))
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        path = "suppliers/SUP-0099_Acme_New/contracts/terms.pdf"
        pdf = self.add_pdf(path, "contract", "Contract PC-0099")
        self.conn.execute("UPDATE contract_terms SET source_file=?", (path,))
        subject, body = agent._resolution_question(self.db, case)
        smtp = MagicMock()
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)), patch.object(MailClient, "_smtp_session",
                                                                                 return_value=smtp):
            client = MailClient(address="ops@example.org", app_password="test")
            asyncio.run(agent.approve_and_send_case(self.db, client, Mock(), self.cid,
                                                    draft_subject=subject, draft_body=body))
            msg = smtp.__enter__.return_value.send_message.call_args.args[0]
            self.assertNotIn("4500099001", msg.get_body().get_content())
            excel, original = list(msg.iter_attachments())
            self.assertEqual(original.get_payload(decode=True), pdf)
            self.assertEqual(excel.get_content_subtype(), "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            book = load_workbook(io.BytesIO(excel.get_payload(decode=True)))
            sheet = book["Schedule"]
            self.assertEqual(sheet["A2"].value, "4500099001")
            self.assertEqual(sheet["E2"].value.date(), date(2026, 12, 2))
            self.assertEqual(sheet["I2"].value, 500)
            self.assertEqual(sheet["I3"].value, 500)
            self.assertEqual(sheet.auto_filter.ref, "A1:I2")
            self.assertIn("PC-0099", book["Calculation basis"]["A2"].value)
            self.assertEqual([r[0] for r in self.conn.execute("SELECT content FROM case_documents ORDER BY id")],
                             [excel.get_payload(decode=True), pdf])
            self.assertFalse(source_proofs(self.db, case, case["draft_to"], body, brief=False, schedule=True))
            self.assertIsNone(agent._resolution_question(self.db, case))
            run_detectors(self.db)
            action = self.conn.execute("SELECT recommended_action FROM cases WHERE case_id=?", (self.cid,)).fetchone()[0]
            self.assertIn("written line-by-line position", action)
        self.message("inbound", {}, "The reconciled amount is EUR 500.00. Please send a formal settlement document.")
        self.conn.execute("UPDATE cases SET status='reply_received' WHERE case_id=?", (self.cid,))
        self.assertEqual(agent.prepare_finance_documents(self.db), 0)
        self.conn.execute("UPDATE email_threads SET in_reply_to=? WHERE direction='inbound'", (str(msg["Message-ID"]),))
        self.conn.execute("UPDATE purchase_orders SET quantity=900")
        self.assertEqual(agent.prepare_finance_documents(self.db), 0)
        self.conn.execute("UPDATE purchase_orders SET quantity=1000")
        self.assertEqual(agent.prepare_finance_documents(self.db), 1)
        agent.prepare_finance_documents(self.db)
        packets = self.conn.execute("SELECT content FROM case_documents WHERE kind='settlement'").fetchall()
        self.assertEqual(len(packets), 1)
        self.assertIn("NOT authorized", PdfReader(io.BytesIO(packets[0][0])).pages[0].extract_text())

    def test_proofs_require_case_supplier_recipient_and_matching_bytes(self):
        self.seed_claim()
        path = "suppliers/SUP-0099_Acme_New/contracts/terms.pdf"
        pdf = self.add_pdf(path, "contract", "Signed terms")
        self.conn.execute("UPDATE contract_terms SET source_file=?", (path,))
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        def proofs(address="hans@acmenew.example"):
            return source_proofs(self.db, case, address, "", brief=False, schedule=True)
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            self.assertEqual(proofs(), [("terms.pdf", pdf)])
            self.assertFalse(proofs("other@elsewhere.example"))
            self.conn.execute("UPDATE synced_files SET supplier_id='SUP-0100' WHERE path=?", (path,))
            self.assertFalse(proofs())
            self.conn.execute("UPDATE synced_files SET supplier_id='SUP-0099' WHERE path=?", (path,))
            (self.portal / path).write_bytes(pdf[:-1] + b"!")
            self.assertFalse(proofs())

    def test_correct_incomplete_buyer_schedule_once_using_all_materials(self):
        self.cid = "incoterm_clash:SUP-0099"
        self.conn.execute("UPDATE contacts SET role='Buyer' WHERE name='Anna Weber'")
        self.conn.execute("""UPDATE cases SET case_id=?,draft_to='anna@acme.example',
                          status='agent_sent',impact_eur=12700 WHERE case_id LIKE 'missing_oa:%'""", (self.cid,))
        self.conn.execute("""INSERT INTO purchase_orders
            (po_number,po_line,supplier_id,material_id,quantity,unit_price,currency,order_date,status,
             buyer,incoterm,source_file,source_row)
            VALUES ('4500099001','2','SUP-0099','CMP-002',100,2,'EUR','2026-12-02','open',
                    'Anna Weber','DAP','erp.csv',3)""")
        self.conn.execute("""INSERT INTO extracted_documents
            (source_file,doc_type,supplier_id,po_number,extracted_json,verbatim_quotes_json,confidence,updated_at)
            VALUES ('oa.pdf','order_confirmation','SUP-0099','4500099001','{"incoterm":"EXW"}','[]',1,'2026-12-03')""")
        prior = "| PO | Line | Date |\n| 4500099001 | 1 | 202-12-01 |\nTotal €12,700.00"
        self.message("outbound", {}, prior)
        self.conn.execute("UPDATE email_threads SET to_email='anna@acme.example'")
        self.db.log_audit(None, "User", "autopilot_toggled", {
            "enabled": True, "simulation_ends_at": (datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),
        })
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.assertEqual(agent._build_itemized_po_schedule(self.db, case, None)["total_lines"], 2)
        self.conn.execute("UPDATE purchase_orders SET order_date='202-12-02' WHERE po_line='2'")
        self.assertIsNone(agent._pending_review(self.db, case))
        self.conn.execute("UPDATE purchase_orders SET order_date='2026-12-02',unit_price=3 WHERE po_line='2'")
        self.assertIsNone(agent._pending_review(self.db, case))
        self.conn.execute("UPDATE purchase_orders SET unit_price=2 WHERE po_line='2'")
        with self.assertRaisesRegex(ValueError, "Inline order"):
            asyncio.run(agent.approve_and_send_case(self.db, self.mail, Mock(), self.cid, draft_body=prior))
        self.mail.send_email.return_value = {"message_id": "<corrected@example.com>"}
        asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
        args = self.mail.send_email.call_args.kwargs
        self.assertEqual(args["to"], "anna@acme.example")
        self.assertNotIn("202-12", args["body"])
        rows = list(load_workbook(io.BytesIO(args["attachments"][0][1])).active.values)
        self.assertEqual([r[2] for r in rows[1:-1]], ["CMP-001", "CMP-002"])
        self.assertEqual(rows[-1][-1], 12700)
        self.assertIsNone(agent._pending_review(self.db, case))
        self.mail.send_email.assert_called_once()

    def test_two_column_table_moves_to_excel_without_formula_execution(self):
        cover, (_, data) = extract_tables("test", "Please review.\nPO | Item\n00007 | =1+1\n\nRegards")
        self.assertNotIn("00007", cover)
        sheet = load_workbook(io.BytesIO(data)).active
        self.assertEqual(sheet["A2"].value, "00007")
        self.assertEqual(sheet["B2"].data_type, "s")

    def test_inspection_review_requires_named_reachable_owner_and_exact_lot(self):
        self.cid = "aql_stock:5000413001"
        self.conn.execute("""UPDATE cases SET case_id=?, po_number='4500099000',status='reply_received',
                          draft_to='quality@example.org' WHERE case_id LIKE 'missing_oa:%'""", (self.cid,))
        self.conn.execute("""INSERT INTO contacts(name,role,email) VALUES
                          ('Morgan Green','Quality Manager','quality@example.org'),
                          ('Casey Red','Logistics Planner','logistics@example.org')""")
        self.message("inbound", {"sentiment": "pushback"}, "Physical containment is with the plant and Casey.")
        self.conn.execute("UPDATE email_threads SET from_email='quality@example.org'")
        path = "acme/receiving/PLT-1/inspection.pdf"
        pdf = self.add_pdf(path, "inspection_report", "5000413001 4500099000 CMP-001 SUP-0099")
        details = {"supplier_id": "SUP-0099", "material_id": "CMP-001", "po_number": "4500099000",
                   "lot_size": 500, "aql_passed": False}
        self.conn.execute("""INSERT INTO extracted_documents
            (source_file,supplier_id,gr_number,doc_type,extracted_json,verbatim_quotes_json,updated_at)
            VALUES (?,'SUP-0099','5000413001','inspection_report',?,'[]','2026-12-12')""",
            (path, json.dumps(details)))
        end = datetime.now(timezone.utc) + timedelta(hours=2)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            self.db.log_audit(None, "User", "internal_inboxes_configured", {"emails": ["quality@example.org"]})
            self.assertIsNone(agent._pending_review(self.db, case))
            self.db.log_audit(None, "User", "internal_inboxes_configured",
                              {"emails": ["quality@example.org", "logistics@example.org"]})
            self.conn.execute("UPDATE goods_receipts SET qty_received=400")
            self.assertIsNone(agent._pending_review(self.db, case))
            self.conn.execute("UPDATE goods_receipts SET qty_received=500")
            _, subject, body, _ = agent._pending_review(self.db, case)
            with self.assertRaises(ValueError):
                asyncio.run(agent.approve_and_send_case(self.db, self.mail, Mock(), self.cid, actor="Takt Autopilot",
                                                        draft_subject=subject, draft_body=body, draft_to="other@example.org"))
            self.mail.send_email.return_value = {"message_id": "<internal@example.org>"}
            result = asyncio.run(agent.run_autonomous_chases(self.db, self.mail, Mock()))
            self.assertFalse(result["errors"])
            self.assertEqual(self.mail.send_email.call_args.kwargs["to"], "logistics@example.org")
            self.assertEqual(self.mail.send_email.call_args.kwargs["attachments"], (("inspection.pdf", pdf),))
            self.assertIsNone(agent._pending_review(self.db, case))
            self.assertEqual(self.conn.execute("SELECT draft_to FROM cases WHERE case_id=?", (self.cid,)).fetchone()[0],
                             "quality@example.org")

    def test_authenticated_confirmation_and_exact_price_reversal(self):
        self.seed_claim()
        path = "suppliers/SUP-0099_Acme_New/order_confirmations/OA123_4500099001.pdf"
        self.add_pdf(path, "order_confirmation", "PO 4500099001\n00010 CMP-001 1000 12.50 EUR 2026-12-12")
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            self.assertFalse(commercial_schedule(self.db, self.cid))
            self.assertEqual(self.conn.execute("SELECT promised_date FROM purchase_orders").fetchone()[0], "2026-12-02")
            self.conn.execute("UPDATE synced_files SET sha256='wrong' WHERE path=?", (path,))
            self.assertEqual(len(commercial_schedule(self.db, self.cid)), 1)
        self.conn.execute("""UPDATE contract_terms SET annex_prices_json=?,price_requires_written_agreement=1""",
                          (json.dumps([{"material_id": "CMP-001", "unit_price": 10, "currency": "EUR"}]),))
        self.conn.execute("""INSERT INTO purchase_orders
            (po_number,po_line,supplier_id,material_id,quantity,unit_price,currency,status,source_file,source_row)
            VALUES ('4500099001','51','SUP-0099','CMP-001',-1000,12.51,'EUR','cancelled','test.csv',3)""")
        self.assertEqual(len(commercial_schedule(self.db, "price_drift:SUP-0099")), 1)
        self.conn.execute("UPDATE purchase_orders SET unit_price=12.50 WHERE po_line='51'")
        self.assertFalse(commercial_schedule(self.db, "price_drift:SUP-0099"))
        self.assertFalse(commercial_schedule(self.db, self.cid))

    def test_disputed_reference_requires_matching_receipt_and_respects_no_resend(self):
        self.seed_claim()
        self.conn.execute("UPDATE cases SET status='reply_received',draft_to='hans@acmenew.example' WHERE case_id=?",
                          (self.cid,))
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        self.message("outbound", {}, "PO 4500099002 Line 1, PO 4500099001 Line 1 Promised 2026-12-02 Delivered 2026-12-10")
        self.conn.execute("UPDATE email_threads SET to_email='hans@acmenew.example' WHERE direction='outbound'")
        self.message("inbound", {"do_not_resend": True}, "Please clarify 4500099002 versus 4500099001. Do not resend.")
        self.assertNotIn("Correction", commercial_question(self.db, case)[0])
        self.conn.execute("""UPDATE goods_receipts SET po_number='4500099001',qty_received=1000,gr_date='2026-12-10'""")
        subject, body = commercial_question(self.db, case)
        self.assertIn("Correction", subject)
        self.assertIn("receipt 5000413001", body)
        self.assertNotIn("ERP schedule", body)
        self.message("inbound", {}, "Do not contact us again.")
        self.assertIsNone(commercial_question(self.db, case))

    def test_claim_tampering_and_stale_routing_stop_before_smtp(self):
        self.seed_claim()
        cid = self.cid
        llm = fixtures._FakeGeminiClient({"body":"Invented PO 4500000000", "subject":"Claim"})
        draft = asyncio.run(agent.generate_case_draft(self.db, llm, cid))
        body = draft["draft_body"]
        self.assertNotIn("4500000000", body)
        self.assertIn("EUR 500.00", body)
        for edit in ({"draft_to":"other@supplier.example"}, {"draft_body":body.replace("500.00","800.00")},
                     {"draft_body":body.replace("4500099001","4500099002")}, {"draft_subject":"PO 123"}):
            with self.assertRaises(ValueError):
                asyncio.run(agent.approve_and_send_case(self.db, self.mail, llm, cid, **edit))
        self.conn.execute("UPDATE purchase_orders SET quantity=900")
        with self.assertRaises(ValueError):
            asyncio.run(agent.approve_and_send_case(self.db, self.mail, llm, cid))
        self.mail.send_email.assert_not_called()

    def test_sync_cannot_close_contract_and_stale_brief_is_rejected(self):
        cid = "contract_cliff:SUP-0099"
        self.conn.execute("UPDATE cases SET case_id=?, case_type='commercial_leakage',status='agent_sent'", (cid,))
        run_detectors(self.db)
        self.assertEqual(self.conn.execute("SELECT status FROM cases WHERE case_id=?", (cid,)).fetchone()[0], "agent_sent")
        self.conn.execute("UPDATE cases SET status='resolved' WHERE case_id=?", (cid,))
        self.db.log_audit(cid, "Takt Sync", "resolved_by_erp_sync")
        run_detectors(self.db)
        self.assertEqual(self.conn.execute("SELECT status FROM cases WHERE case_id=?", (cid,)).fetchone()[0], "awaiting_approval")
        llm = Mock(generate_json=AsyncMock(return_value=({"top_decisions":[{"case_id":cid}]}, "fake")))
        with patch.object(brief_agent, "DEFAULT_BRIEF_CACHE_PATH", self.root/"brief.json"):
            asyncio.run(brief_agent.generate_executive_brief(self.db, llm))
            self.conn.execute("UPDATE cases SET status='resolved'")
            self.assertEqual(brief_agent.read_cached_brief(self.db), (None, False))
            brief = asyncio.run(brief_agent.generate_executive_brief(self.db, llm))
            self.assertEqual(brief["top_decisions"], [])
            self.assertEqual(brief["metrics"]["spend_at_risk_eur"], 0)
        self.assertEqual(asyncio.run(dashboard(self.db))["agent_performance"]["coverage_pct"], 0)

    def test_audit_redacts_http_query_strings_on_insert_and_reopen(self):
        details = {"errors":["429 https://example.org/generate?key=sample&x=y"]}
        self.db.log_audit(None, "extractor", "test", details)
        self.conn.execute("INSERT INTO audit_log(actor,action,details_json,timestamp) VALUES ('old','test',?,'2026')",
                          (json.dumps(details),))
        self.conn.commit()
        reopened = TaktDB(self.db.db_path)
        self.addCleanup(reopened.close)
        for row in reopened.conn.execute("SELECT details_json FROM audit_log WHERE action='test'"):
            self.assertEqual(json.loads(row[0])["errors"], ["429 https://example.org/generate"])

    def _xlsx_bytes(self, rows: list[list[object]], sheet_title: str = "Schedule") -> bytes:
        wb = Workbook()
        ws = wb.active
        ws.title = sheet_title
        for row in rows:
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def test_rfq_structured_tiers_exceptions_and_comparison_brief(self):
        self.conn.execute("""INSERT INTO contacts(name,role,email)
                          VALUES ('Elena Rostova','Head of Procurement','head@acme.example')""")
        self.db.log_audit(None, "User", "internal_inboxes_configured", {"emails": ["head@acme.example"]})
        self.conn.execute("""INSERT INTO suppliers(supplier_id,name,contact_name,contact_email,status,qualification_status)
                          VALUES ('SUP-0088','Beta Supply','Bea Beta','bea@beta.example','active','qualified')""")
        self.conn.execute("""INSERT OR IGNORE INTO supplier_components(supplier_id,component_id,lead_time_days,moq,unit_price,currency)
                          VALUES ('SUP-0099','CMP-001',14,100,10,'EUR'),('SUP-0088','CMP-001',14,100,11,'EUR')""")
        cid = "sourcing_award:CMP-001"
        memo_path = "context/volume_rfq.docx"
        vendor = self.conn.execute("SELECT name FROM suppliers WHERE supplier_id='SUP-0099'").fetchone()[0]
        memo = {"date": "2026-12-11", "min_share_pct": 20, "award_year": "2027",
                "parts": [{"annual_volume": 12000, "material_id": "CMP-001",
                           "current_splits": [{"supplier_name": vendor, "share_pct": 60},
                                              {"supplier_name": "Beta Supply", "share_pct": 40}]}]}
        doc_text = (f"2027 CMP-001: 12,000 pieces. {vendor} 60 %, Beta Supply 40 %. "
                    "Request a quotation from both suppliers. No source below 20 %. Signed Elena Rostova.")
        memo_file = self.portal / memo_path
        memo_file.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(memo_file, "w") as z:
            z.writestr("word/document.xml", f'<root xmlns:w="urn:t"><w:t>{doc_text}</w:t></root>')
        memo_bytes = memo_file.read_bytes()
        self.conn.execute("INSERT INTO synced_files(path,sha256,bytes,file_role) VALUES(?,?,?,'sourcing_memo')",
                          (memo_path, hashlib.sha256(memo_bytes).hexdigest(), len(memo_bytes)))
        self.conn.execute("""INSERT INTO extracted_documents
            (source_file,doc_type,extracted_json,verbatim_quotes_json,updated_at)
            VALUES (?,'sourcing_memo',?,'[]','2026-12-12')""", (memo_path, json.dumps(memo)))
        self.conn.execute("""INSERT OR REPLACE INTO cases
            (case_id,case_type,severity,status,supplier_id,material_id,title,summary,impact_eur,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
            VALUES (?,'sourcing_award','high','awaiting_approval','SUP-0099','CMP-001','Sourcing','Annual RFQ',0,?,?,'routine_oa_chase','2026-12-01','2026-12-01')""",
            (cid, json.dumps({"annual_volume": 12000, "baseline": "100% SUP-0099"}), json.dumps([{"source_file": memo_path}])))
        rfq_headers = [
            "Material", "Year", "Indicative annual qty", "Unit price", "Currency",
            "Delivery term", "Freight & duty basis", "Lead time (days)", "Firm monthly capacity", "Valid until",
        ]
        sent_rfq = self._xlsx_bytes([
            rfq_headers,
            ["CMP-001", "2027", 12000, "", "", "", "", "", "", ""],
        ])
        for req_id, msg_id, to_mail in ((101, "<rfq-a@takt>", "hans@acmenew.example"), (102, "<rfq-b@takt>", "bea@beta.example")):
            self.conn.execute(
                """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,message_id,timestamp)
                   VALUES (?,?,'outbound','buyer@acme.example',?,'Volume RFQ | 2027 | CMP-001','Please quote',?,'2026-12-01T10:00:00Z')""",
                (req_id, cid, to_mail, msg_id),
            )
            self.conn.execute(
                "INSERT INTO case_documents(case_id,thread_id,kind,filename,content,created_at) VALUES (?,?,'sent','RFQ.xlsx',?,'2026-12-01')",
                (cid, req_id, sent_rfq),
            )
        case = dict(self.conn.execute("SELECT * FROM cases WHERE case_id=?", (cid,)).fetchone())
        bad_quote = self._xlsx_bytes([
            rfq_headers,
            ["CMP-001", "2027", 12000, 9.5, "ZZZ", "TBD", "N/A", 20, 400, "2020-01-01"],
        ])
        good_quote = self._xlsx_bytes([
            rfq_headers,
            ["CMP-001", "2027", 12000, 10.2, "EUR", "DDP", "Supplier pays freight & duty", 21, 1200, "2099-12-31"],
        ])
        _, docs_a = incoming_files(self.db, case, {
            "from_email": "hans@acmenew.example", "in_reply_to": "<rfq-a@takt>",
            "attachments": [("rfq_a.xlsx", bad_quote)],
        })
        self.assertEqual(docs_a[0]["state"], "exception")
        self.assertEqual(docs_a[0]["tiers"][0]["source_cells"], "Schedule!D2:J2")
        exceptions_joined = " ".join(docs_a[0]["exceptions"])
        for marker in ("unrecognized currency ZZZ", "invalid delivery term TBD", "short by 600/mo", "expired"):
            self.assertIn(marker, exceptions_joined)
        _, docs_b = incoming_files(self.db, case, {
            "from_email": "bea@beta.example", "in_reply_to": "<rfq-b@takt>",
            "attachments": [("rfq_b.xlsx", good_quote)],
        })
        self.assertEqual(docs_b[0]["state"], "matched")
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,parsed_update_json,timestamp)
               VALUES (201,?,'inbound','hans@acmenew.example','buyer@acme.example','<rfq-a@takt>','Re: Volume RFQ',?,'2026-12-02T10:00:00Z'),
                      (202,?,'inbound','bea@beta.example','buyer@acme.example','<rfq-b@takt>','Re: Volume RFQ',?,'2026-12-02T11:00:00Z')""",
            (cid, json.dumps({"documents": docs_a}), cid, json.dumps({"documents": docs_b})),
        )
        case_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (cid,)).fetchone()
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            packet = pending_packet(self.db, case_row, lambda _: True)
        self.assertIsNotNone(packet)
        self.assertEqual(packet[0], "head@acme.example")
        self.assertEqual(packet[1], "RFQ comparison | 2027 | CMP-001")
        pdf_text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(packet[3][1])).pages)
        self.assertIn("Acme New", pdf_text)
        self.assertIn("Beta Supply", pdf_text)
        self.assertIn("Schedule!D2:J2", pdf_text)

    def test_manual_match_broken_chain_and_confirmation_list_filter(self):
        rev_headers = ["PO", "Line", "Material", "Order date", "Open qty", "Revision", "Supplier units made"]
        sent_rev = self._xlsx_bytes([rev_headers, ["4500099001", "1", "CMP-001", "2026-12-01", 100, "", ""]])
        returned_rev = self._xlsx_bytes([rev_headers, ["4500099001", "1", "CMP-001", "2026-12-01", 100, "B", 25]])
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,message_id,timestamp)
               VALUES (301,?,'outbound','buyer@acme.example','hans@acmenew.example','Revision scope | ECN-1 | CMP-001','Fill sheet','<rev-1@takt>','2026-12-01T10:00:00Z'),
                      (302,?,'outbound','buyer@acme.example','hans@acmenew.example','Tooling alternatives | ECN-1 | CMP-001','Tooling','<tool-1@takt>','2026-12-02T10:00:00Z')""",
            (self.cid, self.cid),
        )
        self.conn.execute(
            "INSERT INTO case_documents(case_id,thread_id,kind,filename,content,created_at) VALUES (?,301,'sent','rev.xlsx',?,'2026-12-01')",
            (self.cid, sent_rev),
        )
        case = dict(self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone())
        # Same sender replies on secondary outbound (#302) without References back to #301 -> manual_match
        files_chain, docs_chain = incoming_files(self.db, case, {
            "from_email": "hans@acmenew.example", "in_reply_to": "<tool-1@takt>",
            "attachments": [("filled.xlsx", returned_rev)],
        })
        self.assertEqual(len(files_chain), 1)
        self.assertEqual(docs_chain[0]["state"], "manual_match")
        self.assertEqual(docs_chain[0]["candidate_request_id"], 301)
        # Headerless subject-only return from verified sender -> manual_match
        files_nohdr, docs_nohdr = incoming_files(self.db, case, {
            "from_email": "hans@acmenew.example", "attachments": [("filled.xlsx", returned_rev)],
        })
        self.assertEqual(len(files_nohdr), 1)
        self.assertEqual(docs_nohdr[0]["state"], "manual_match")
        # Packing list sharing PO suffix must be ignored when an OA PDF exists
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            self.add_pdf("suppliers/SUP-0099_Acme_New/PL_NHMU_4500099001.pdf", "order_confirmation",
                         "PO 4500099001\n00010 CMP-001 1000 12.50 EUR 2026-12-01")
            self.add_pdf("suppliers/SUP-0099_Acme_New/OA999_4500099001.pdf", "order_confirmation",
                         "PO 4500099001\n00010 CMP-001 1000 12.50 EUR 2026-12-05")
            line = self.conn.execute("SELECT * FROM purchase_orders WHERE po_number='4500099001'").fetchone()
            confirmed = confirmation_date(self.db, line)
            self.assertEqual(confirmed, (date(2026, 12, 5), "suppliers/SUP-0099_Acme_New/OA999_4500099001.pdf"))

    def test_alternate_stock_opaque_ref_and_multi_turn_handoffs(self):
        self.conn.execute("""INSERT INTO contacts(name,role,email) VALUES
                          ('Elena Rostova','Head of Procurement','head@acme.example'),
                          ('Alice Buyer','Buyer','buyer2@acme.example'),
                          ('Casey Red','Logistics Planner','logistics@acme.example')""")
        self.db.log_audit(None, "User", "internal_inboxes_configured",
                          {"emails": ["head@acme.example", "buyer2@acme.example", "logistics@acme.example"]})
        # 1. Alternate stock inquiry uses [Ref: TKT-...] and hides incumbent case_id; reply resolves back & triggers Alternate stock decision
        self.conn.execute("""INSERT INTO suppliers(supplier_id,name,contact_name,contact_email,status,qualification_status)
                          VALUES ('SUP-0077','Nordic Backup','Nora Nord','nora@nordic.example','active','qualified')""")
        self.conn.execute("""INSERT OR IGNORE INTO supplier_components(supplier_id,component_id,lead_time_days,moq,unit_price,currency)
                          VALUES ('SUP-0077','CMP-001',10,50,12,'EUR')""")
        self.conn.execute("""UPDATE purchase_orders SET buyer='Alice Buyer',requested_date='2026-12-01',
                          promised_date='2026-12-15' WHERE po_number='4500099001'""")
        slip_cid = "delivery_slip:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
                          VALUES (?,'delivery_slip','high','agent_sent','SUP-0099','CMP-001','Slip','Slip','[]','[]','routine_oa_chase','2026-12-01','2026-12-01')""", (slip_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,message_id,timestamp)
               VALUES (401,?,'outbound','buyer@acme.example','buyer2@acme.example','Alternate capacity check | CMP-001','Check','<alt-chk@takt>','2026-12-01T10:00:00Z'),
                      (402,?,'inbound','buyer2@acme.example','buyer@acme.example','Re: Alternate capacity check | CMP-001','Please ask them directly: Nordic Backup.','<alt-reply@ext>','2026-12-01T11:00:00Z')""",
            (slip_cid, slip_cid),
        )
        self.conn.execute("UPDATE email_threads SET in_reply_to='<alt-chk@takt>' WHERE id=402")
        slip_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (slip_cid,)).fetchone()
        handoffs = list(next_handoffs(self.db, slip_row))
        self.assertEqual(len(handoffs), 1)
        to_alt, subj_alt, body_alt, _ = handoffs[0]
        self.assertEqual(to_alt, "nora@nordic.example")
        self.assertNotIn("SUP-0099", body_alt)
        tag = opaque_ref_tag(slip_cid, "nora@nordic.example")
        self.assertIn(tag, body_alt)
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,message_id,timestamp)
               VALUES (403,?,'outbound','buyer@acme.example','nora@nordic.example',?,?,?,'2026-12-01T12:00:00Z')""",
            (slip_cid, subj_alt, body_alt, "<stock-q@takt>"),
        )
        self.assertEqual(
            agent._match_case_for_message(self.db, {"subject": "Stock quote", "body": f"Here is stock. {tag}"})["case_id"],
            slip_cid,
        )
        # Pure checking acknowledgement must NOT trigger Alternate stock decision yet
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (404,?,'inbound','nora@nordic.example','buyer@acme.example','<stock-q@takt>','Re: Stock','I need to check current finished stock before giving firm quantities.',?,'2026-12-01T13:00:00Z')""",
            (slip_cid, json.dumps({"summary_en": "Need to check finished stock."})),
        )
        self.assertEqual(list(next_handoffs(self.db, slip_row)), [])
        # Concrete unit availability & date triggers Alternate stock decision
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (405,?,'inbound','nora@nordic.example','buyer@acme.example','<stock-q@takt>','Re: Stock','500 units ready 2026-12-10.',?,'2026-12-01T13:30:00Z')""",
            (slip_cid, json.dumps({"summary_en": "500 units ready Dec 10."})),
        )
        dec_handoffs = list(next_handoffs(self.db, slip_row))
        self.assertEqual((dec_handoffs[0][0], dec_handoffs[0][1]), ("buyer2@acme.example", "Alternate stock decision | CMP-001"))
        # 2. line_stop Shipment reference | handoff
        stop_cid = "line_stop:CMP-001:4500099001"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,po_number,days_of_cover_true,title,summary,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
                          VALUES (?,'line_stop','critical','agent_sent','SUP-0099','CMP-001','4500099001',1.5,'Stop','Stop','[]','[]','routine_oa_chase','2026-12-01','2026-12-01')""",
                          (stop_cid,))
        self.conn.execute("INSERT INTO shipments(shipment_id,supplier_id,po_numbers,reference,status,eta,source_file,source_row) VALUES ('SHP-1','SUP-0099','4500099001','AWB-778','in_transit','2026-12-14','shipments.csv',1)")
        self.conn.execute("INSERT INTO stock_batches(material_id,quantity,snapshot_date,source_file,source_row) VALUES ('CMP-001',250,'2026-12-01','stock.csv',1)")
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (410,?,'outbound','buyer@acme.example','buyer2@acme.example','Contingency review | CMP-001','<c@takt>',?),
                      (411,?,'outbound','buyer@acme.example','logistics@acme.example','Receiving window | CMP-001 | PO 4500099001','<rw@takt>',?)""",
            (stop_cid, old_ts, stop_cid, old_ts),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,timestamp)
               VALUES (412,?,'inbound','logistics@acme.example','buyer@acme.example','<rw@takt>','Re: Receiving window','Need shipment reference or AWB.',?)""",
            (stop_cid, old_ts),
        )
        stop_handoffs = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (stop_cid,)).fetchone()))
        self.assertEqual((stop_handoffs[0][0], stop_handoffs[0][1]), ("logistics@acme.example", "Shipment reference | CMP-001 | PO 4500099001"))
        self.assertIn("AWB-778", stop_handoffs[0][2])
        # 3. price_drift Commercial counteroffer | escalation after supplier responds to Counterproposal |
        self.conn.execute("""UPDATE purchase_orders SET unit_price=12.50,currency='EUR' WHERE po_number='4500099001'""")
        self.conn.execute("""INSERT OR REPLACE INTO contract_terms(supplier_id,annex_prices_json,source_file)
                          VALUES ('SUP-0099',?,'contract.pdf')""",
                          (json.dumps([{"material_id": "CMP-001", "unit_price": 10, "currency": "EUR"}]),))
        pd_cid = "price_drift:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,po_number,title,summary,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
                          VALUES (?,'price_drift','high','reply_received','SUP-0099','CMP-001','4500099001','Drift','Drift','[]','[]','routine_oa_chase','2026-12-01','2026-12-01')""", (pd_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (420,?,'outbound','buyer@acme.example','hans@acmenew.example','Re: Interim protection for open orders','<ip@takt>','2026-12-01T10:00:00Z'),
                      (422,?,'outbound','buyer@acme.example','hans@acmenew.example','Counterproposal | PO 4500099001 | CMP-001','<cp@takt>','2026-12-01T12:00:00Z')""",
            (pd_cid, pd_cid),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (421,?,'inbound','hans@acmenew.example','buyer@acme.example','<ip@takt>','Re: Interim','We propose to hold EUR 12.50 on PO 4500099001.',?,'2026-12-01T11:00:00Z'),
                      (423,?,'inbound','hans@acmenew.example','buyer@acme.example','<cp@takt>','Re: Counterproposal','Best we can offer is EUR 11.80.',?,'2026-12-01T13:00:00Z')""",
            (pd_cid, "{}", pd_cid, json.dumps({"summary_en": "Offered EUR 11.80 counter."})),
        )
        pd_handoffs = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (pd_cid,)).fetchone()))
        self.assertEqual((pd_handoffs[0][0], pd_handoffs[0][1]), ("head@acme.example", "Commercial counteroffer | PO 4500099001 | CMP-001"))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (424,?,'outbound','buyer@acme.example','head@acme.example','Commercial counteroffer | PO 4500099001 | CMP-001','<cc@takt>','2026-12-01T14:00:00Z')""",
            (pd_cid,),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,timestamp)
               VALUES (425,?,'inbound','head@acme.example','buyer@acme.example','<cc@takt>','Re: Commercial counteroffer','Keep it open and ask them to check Annex A asap. No concession.', '2026-12-01T15:00:00Z')""",
            (pd_cid,),
        )
        annex_handoffs = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (pd_cid,)).fetchone()))
        self.assertEqual((annex_handoffs[0][0], annex_handoffs[0][1]), ("hans@acmenew.example", "Annex A confirmation required | PO 4500099001 | CMP-001"))
        # 4. ecn_compliance Tooling review | & Engineering custodian needed | loop-breaker
        self.conn.execute("""INSERT INTO contacts(name,role,email) VALUES ('Morgan Green','Quality Manager','quality@acme.example')""")
        self.db.log_audit(None, "User", "internal_inboxes_configured", {
            "emails": ["head@acme.example", "buyer2@acme.example", "logistics@acme.example", "quality@acme.example"],
        })
        ecn_cid = "ecn_compliance:ECN-1:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
                          VALUES (?,'ecn_compliance','high','reply_received','SUP-0099','CMP-001','ECN','ECN','[]','[]','routine_oa_chase','2026-12-01','2026-12-01')""", (ecn_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (430,?,'outbound','buyer@acme.example','quality@acme.example','Controlled release needed | ECN-1 | CMP-001','<q@takt>','2026-12-01T10:00:00Z'),
                      (432,?,'outbound','buyer@acme.example','head@acme.example','Engineering owner needed | ECN-1 | CMP-001','<eo@takt>','2026-12-01T12:00:00Z'),
                      (434,?,'outbound','buyer@acme.example','hans@acmenew.example','Tooling alternatives | ECN-1 | CMP-001','<ta@takt>','2026-12-01T14:00:00Z')""",
            (ecn_cid, ecn_cid, ecn_cid),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (431,?,'inbound','quality@acme.example','buyer@acme.example','<q@takt>','Re: Controlled release','We do not hold these files.',?,'2026-12-01T11:00:00Z'),
                      (433,?,'inbound','head@acme.example','buyer@acme.example','<eo@takt>','Re: Engineering owner','Please check with Morgan in Quality.',?,'2026-12-01T13:00:00Z'),
                      (435,?,'inbound','hans@acmenew.example','buyer@acme.example','<ta@takt>','Re: Tooling','Capped amortization EUR 15,000.',?,'2026-12-01T15:00:00Z')""",
            (ecn_cid, "{}", ecn_cid, "{}", ecn_cid, json.dumps({"summary_en": "Capped amortization EUR 15,000."})),
        )
        ecn_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ecn_cid,)).fetchone()
        ecn_handoffs = list(next_handoffs(self.db, ecn_row))
        self.assertEqual((ecn_handoffs[0][0], ecn_handoffs[0][1]), ("head@acme.example", "Tooling review | ECN-1 | CMP-001"))
        review = agent._pending_review(self.db, ecn_row)
        self.assertIsNotNone(review)
        self.assertEqual((review[0], review[1]), ("head@acme.example", "Tooling review | ECN-1 | CMP-001"))
        custodian = list(_escalate_release(self.db, ecn_row, "ECN-1", "Rev. B drawing"))
        self.assertEqual((custodian[0][0], custodian[0][1]), ("head@acme.example", "Engineering custodian needed | ECN-1 | CMP-001"))

    def test_prose_rfq_lead_time_net_position_task_consolidation_and_progress(self):
        # 1. Prose RFQ parser extracts tiers, Incoterms, capacity shortfalls & flags missing workbook
        tiers, exc = extract_prose_rfq(
            "For 2027 planning, we can quote CMP-001 at USD 10.65 per unit for a 50% award scenario and "
            "USD 10.43 per unit for a 70% award scenario, EXW Boise. Lead time is 28 days. "
            "Available monthly capacity after existing commitments is 500 units in January and 700 units in February.",
            "CMP-001", "2027", 12000,
        )
        self.assertEqual([(t["indicative_qty"], t["unit_price"], t["currency"]) for t in tiers], [(6000, 10.65, "USD"), (8400, 10.43, "USD")])
        self.assertEqual((tiers[0]["delivery_term"], tiers[0]["lead_time_days"], tiers[0]["firm_monthly_capacity"]), ("EXW", 28.0, 500.0))
        self.assertIn("email prose without returning", " ".join(exc))
        self.assertIn("short by 200/mo", " ".join(exc))
        # 2. Prose quote + .xlsx quote combine into RFQ comparison | packet
        self.conn.execute("""INSERT INTO contacts(name,role,email) VALUES
                          ('Elena Rostova','Head of Procurement','head@acme.example'),
                          ('Alice Buyer','Buyer','buyer2@acme.example'),
                          ('Casey Red','Logistics Planner','logistics@acme.example'),
                          ('Morgan Green','Quality Manager','quality@acme.example')""")
        self.db.log_audit(None, "User", "internal_inboxes_configured", {
            "emails": ["head@acme.example", "buyer2@acme.example", "logistics@acme.example", "quality@acme.example"],
        })
        self.conn.execute("""INSERT INTO suppliers(supplier_id,name,contact_name,contact_email,status,qualification_status)
                          VALUES ('SUP-0088','Beta Supply','Bea Beta','bea@beta.example','active','qualified')""")
        self.conn.execute("""INSERT OR IGNORE INTO supplier_components(supplier_id,component_id,lead_time_days,moq,unit_price,currency)
                          VALUES ('SUP-0088','CMP-001',14,100,11,'EUR')""")
        cid = "sourcing_award:CMP-001"
        memo_path = "context/volume_prose.docx"
        vendor = self.conn.execute("SELECT name FROM suppliers WHERE supplier_id='SUP-0099'").fetchone()[0]
        memo = {"date": "2026-12-11", "min_share_pct": 20, "award_year": "2027",
                "parts": [{"annual_volume": 12000, "material_id": "CMP-001",
                           "current_splits": [{"supplier_name": vendor, "share_pct": 60},
                                              {"supplier_name": "Beta Supply", "share_pct": 40}]}]}
        doc_text = (f"2027 CMP-001: 12,000 pieces. {vendor} 60 %, Beta Supply 40 %. "
                    "Request a quotation from both suppliers. No source below 20 %. Signed Elena Rostova.")
        memo_file = self.portal / memo_path
        memo_file.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(memo_file, "w") as z:
            z.writestr("word/document.xml", f'<root xmlns:w="urn:t"><w:t>{doc_text}</w:t></root>')
        memo_bytes = memo_file.read_bytes()
        self.conn.execute("INSERT INTO synced_files(path,sha256,bytes,file_role) VALUES(?,?,?,'sourcing_memo')",
                          (memo_path, hashlib.sha256(memo_bytes).hexdigest(), len(memo_bytes)))
        self.conn.execute("""INSERT INTO extracted_documents(source_file,doc_type,extracted_json,verbatim_quotes_json,updated_at)
                          VALUES (?,'sourcing_memo',?,'[]','2026-12-12')""", (memo_path, json.dumps(memo)))
        self.conn.execute("""INSERT OR REPLACE INTO cases
            (case_id,case_type,severity,status,supplier_id,material_id,title,summary,impact_eur,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
            VALUES (?,'sourcing_award','high','reply_received','SUP-0099','CMP-001','Sourcing','Annual RFQ',0,?,?,'routine_oa_chase','2026-12-01','2026-12-01')""",
            (cid, json.dumps({"annual_volume": 12000, "baseline": "100% SUP-0099"}), json.dumps([{"source_file": memo_path}])))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (601,?,'outbound','buyer@acme.example','hans@acmenew.example','Volume RFQ | 2027 | CMP-001','<rfq-hans>','2026-12-01T10:00:00Z'),
                      (602,?,'outbound','buyer@acme.example','bea@beta.example','Volume RFQ | 2027 | CMP-001','<rfq-bea>','2026-12-01T10:00:00Z')""",
            (cid, cid),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (603,?,'inbound','hans@acmenew.example','buyer@acme.example','<rfq-hans>','Re: Volume RFQ','We can quote CMP-001 at USD 10.65 per unit for a 50% award scenario and USD 10.43 for 70%, EXW. Lead time is 28 days.',?,'2026-12-01T11:00:00Z'),
                      (604,?,'inbound','bea@beta.example','buyer@acme.example','<rfq-bea>','Re: Volume RFQ','Attached workbook.',?,'2026-12-01T12:00:00Z')""",
            (cid, "{}", cid, json.dumps({"documents": [{
                "request_id": 602, "filename": "1-rfq.xlsx", "state": "matched",
                "tiers": [{"material_id": "CMP-001", "year": "2027", "indicative_qty": 12000, "unit_price": 10.5,
                           "currency": "EUR", "delivery_term": "DDP", "freight_duty_basis": "Included",
                           "lead_time_days": 21, "firm_monthly_capacity": 1200, "valid_until": "2099-12-31", "source_cells": "Schedule!D2:J2"}],
                "exceptions": [],
            }]})),
        )
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            comp = pending_packet(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (cid,)).fetchone(), lambda _: True)
        self.assertIsNotNone(comp)
        self.assertEqual((comp[0], comp[1]), ("head@acme.example", "RFQ comparison | 2027 | CMP-001"))
        # 3. sourcing_award Engineering custodian loop-breaker
        ecn_cid = "ecn_compliance:ECN-9:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
                          VALUES (?,'ecn_compliance','high','reply_received','SUP-0099','CMP-001','ECN','ECN','[]','[]','routine_oa_chase','2026-12-01','2026-12-01')""", (ecn_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (610,?,'inbound','quality@acme.example','buyer@acme.example','','Re: Controlled release','We do not hold the Engineering files.','{}','2026-12-01T10:00:00Z'),
                      (612,?,'inbound','head@acme.example','buyer@acme.example','<rpg>','Re: Revision pricing gate','Clara in Quality owns drawings.','{}','2026-12-01T12:00:00Z')""",
            (ecn_cid, cid),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (611,?,'outbound','buyer@acme.example','head@acme.example','Revision pricing gate | CMP-001 | 2027','<rpg>','2026-12-01T11:00:00Z')""",
            (cid,),
        )
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            gate_cust = pending_packet(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (cid,)).fetchone(), lambda _: True)
        self.assertIsNotNone(gate_cust)
        self.assertEqual((gate_cust[0], gate_cust[1]), ("head@acme.example", "Engineering custodian needed | CMP-001 | 2027"))
        # 4. lead_time_shock Net position and plant impact |
        lts_cid = "lead_time_shock:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
                          VALUES (?,'lead_time_shock','high','reply_received','SUP-0099','CMP-001','LTS','LTS','[]','[]','routine_oa_chase','2026-12-01','2026-12-01')""", (lts_cid,))
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        self.conn.execute("""UPDATE purchase_orders SET promised_date='2026-12-20',order_date='2026-12-01' WHERE po_number='4500099001'""")
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,message_id,timestamp)
               VALUES (620,?,'outbound','buyer@acme.example','head@acme.example','Planning input needed | CMP-001','Check','<pin@takt>',?),
                      (622,?,'outbound','buyer@acme.example','logistics@acme.example','Consumption check | CMP-001','Check','<cc2@takt>',?),
                      (623,?,'outbound','buyer@acme.example','buyer2@acme.example','Order coverage check | CMP-001','Check','<occ@takt>',?),
                      (626,?,'outbound','buyer@acme.example','head@acme.example','Planning recommendation | CMP-001','Rec','<prec@takt>',?)""",
            (lts_cid, old_ts, lts_cid, old_ts, lts_cid, old_ts, lts_cid, old_ts),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (621,?,'inbound','head@acme.example','buyer@acme.example','<pin@takt>','Re: Planning','Ask Casey (planning) and Alice (open order) for a one-page brief.',?,'2026-12-01T10:30:00Z'),
                      (624,?,'inbound','logistics@acme.example','buyer@acme.example','<cc2@takt>','Re: Consumption','Stock checked.','{}','2026-12-01T11:00:00Z'),
                      (625,?,'inbound','buyer2@acme.example','buyer@acme.example','<occ@takt>','Re: Coverage','Orders checked.','{}','2026-12-01T11:05:00Z'),
                      (627,?,'inbound','head@acme.example','buyer@acme.example','<prec@takt>','Re: Recommendation','Show plant impact and net position in one place. Casey owns shipment reality.','{}','2026-12-01T12:00:00Z')""",
            (lts_cid, "{}", lts_cid, lts_cid, lts_cid),
        )
        lts_ho = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (lts_cid,)).fetchone()))
        self.assertEqual((lts_ho[0][0], lts_ho[0][1]), ("logistics@acme.example", "Net position and plant impact | CMP-001"))
        # 5. Correction | supersedes waiting task + Re: supersedes same-due-date promised task + progress surfaces manual_match
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,message_id,parsed_update_json,timestamp) VALUES
               (630,?,'outbound','buyer@acme.example','hans@acmenew.example','Re: Review delivery terms','v1','<dt1@takt>','{}','2026-12-01T10:00:00Z'),
               (631,?,'outbound','buyer@acme.example','hans@acmenew.example','Correction | Complete order lines','v2','<dt2@takt>','{}','2026-12-01T11:00:00Z'),
               (632,?,'outbound','buyer@acme.example','bea@beta.example','Schedule Notice | PO 1','v1','<sn1@takt>','{}','2026-12-01T10:00:00Z'),
               (633,?,'inbound','bea@beta.example','buyer@acme.example','Re: Schedule Notice','Confirmed 1','<sn1@takt>',?,'2026-12-01T11:00:00Z'),
               (634,?,'outbound','buyer@acme.example','bea@beta.example','Re: Carrier release evidence','Follow up','<sn2@takt>','{}','2026-12-01T12:00:00Z'),
               (635,?,'inbound','bea@beta.example','buyer@acme.example','Re: Carrier release evidence','Confirmed 2','<sn2@takt>',?,'2026-12-01T13:00:00Z')""",
            (
                self.cid, self.cid, self.cid, self.cid,
                json.dumps({"response_due_date": "2026-12-14", "commitment_made": True, "summary_en": "Promise 1"}),
                self.cid, self.cid,
                json.dumps({"response_due_date": "2026-12-14", "commitment_made": True, "summary_en": "Promise 2",
                            "documents": [{"request_id": 634, "state": "manual_match", "note": "Unlinked return."}]}),
            ),
        )
        self.conn.execute("UPDATE cases SET status='reply_received', recommended_action='' WHERE case_id=?", (self.cid,))
        case_obj = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        refresh_tasks(self.db, case_obj)
        open_t = pending_tasks(self.db, self.cid)
        self.assertEqual({t["deliverable"] for t in open_t}, {"Correction | Complete order lines", "Re: Carrier release evidence"})
        self.assertIn("manual_match", progress_next_action(self.db, case_obj) or "")

    def test_relaxed_holds_stale_escalation_and_packet_unblockers(self):
        # 1. pushback sentiment alone does not freeze _contact_on_hold; expired undated commitment clears
        end = datetime.now(timezone.utc) + timedelta(hours=2)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.conn.execute("UPDATE cases SET draft_to='hans@acmenew.example', status='reply_received' WHERE case_id=?", (self.cid,))
        self.message("inbound", {"sentiment": "pushback", "commitment_made": False}, "We disagree on the schedule.")
        self.assertFalse(agent._contact_on_hold(self.db, self.cid))
        self.conn.execute("DELETE FROM email_threads WHERE case_id=?", (self.cid,))
        self.message("inbound", {"commitment_made": True}, "Checking internally now.")
        self.conn.execute("UPDATE email_threads SET timestamp=? WHERE case_id=?", ((datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(), self.cid))
        self.assertTrue(agent._contact_on_hold(self.db, self.cid))
        self.conn.execute("UPDATE email_threads SET timestamp=? WHERE case_id=?", ((datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat(), self.cid))
        self.assertFalse(agent._contact_on_hold(self.db, self.cid))
        # Future response_due_date, OOO, and STOP_CONTACT still hold
        self.conn.execute("DELETE FROM email_threads WHERE case_id=?", (self.cid,))
        self.message("inbound", {"commitment_made": True, "response_due_date": (date.today() + timedelta(days=2)).isoformat()}, "Reply in 2 days.")
        self.assertTrue(agent._contact_on_hold(self.db, self.cid))
        self.conn.execute("DELETE FROM email_threads WHERE case_id=?", (self.cid,))
        self.message("inbound", {}, "Please do not contact us again.")
        self.assertTrue(agent._contact_on_hold(self.db, self.cid))

        # 2. Stale unanswered outbound escalates to another active internal owner and obeys 2-escalation cap
        self.conn.execute("""INSERT INTO contacts(name,role,email) VALUES
                          ('Elena Rostova','Head of Procurement','head@acme.example'),
                          ('Alice Buyer','Buyer','buyer2@acme.example'),
                          ('Casey Red','Logistics Planner','logistics@acme.example'),
                          ('Morgan Green','Quality Manager','quality@acme.example')""")
        self.db.log_audit(None, "User", "internal_inboxes_configured", {
            "emails": ["head@acme.example", "buyer2@acme.example", "logistics@acme.example", "quality@acme.example"],
        })
        stale_cid = "incoterm_clash:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'incoterm_clash','high','agent_sent','SUP-0099','CMP-001','Terms','Terms','[]','[]','routine_oa_chase','buyer2@acme.example','2026-12-01','2026-12-01')""",
                          (stale_cid,))
        fresh_ts = (datetime.now(timezone.utc) - timedelta(minutes=9, seconds=59)).isoformat()
        stale_ts = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (701,?,'outbound','buyer@acme.example','buyer2@acme.example','Terms check','<tc1@takt>',?)""",
            (stale_cid, fresh_ts),
        )
        stale_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (stale_cid,)).fetchone()
        self.assertEqual(list(next_handoffs(self.db, stale_row)), [])
        self.conn.execute("UPDATE email_threads SET timestamp=? WHERE id=701", (stale_ts,))
        esc = list(next_handoffs(self.db, stale_row))
        self.assertEqual((esc[0][0], esc[0][1]), ("head@acme.example", "Escalation: action needed | CMP-001"))
        # Cap at 2 escalations
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp) VALUES
               (702,?,'outbound','buyer@acme.example','head@acme.example','Escalation: action needed | CMP-001','<esc1@takt>',?),
               (703,?,'outbound','buyer@acme.example','logistics@acme.example','Escalation: action needed | SUP-0099','<esc2@takt>',?)""",
            (stale_cid, stale_ts, stale_cid, stale_ts),
        )
        self.assertEqual(list(next_handoffs(self.db, stale_row)), [])

        # 3. Line stop supplier future promise / pushback triggers Internal escalation | without breaking hold
        ls_cid = "line_stop:CMP-001:4500099099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,po_number,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'line_stop','critical','reply_received','SUP-0099','CMP-001','4500099099','Stop','Stop','[]','[]','routine_oa_chase','hans@acmenew.example','2026-12-01','2026-12-01')""",
                          (ls_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,parsed_update_json,timestamp)
               VALUES (710,?,'inbound','hans@acmenew.example','buyer@acme.example','Re: Expedite','Shipping Dec 20.',?,'2026-12-01T10:00:00Z')""",
            (ls_cid, json.dumps({"sentiment": "pushback", "response_due_date": (date.today() + timedelta(days=5)).isoformat(), "summary_en": "Shipping Dec 20."})),
        )
        ls_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ls_cid,)).fetchone()
        self.assertEqual(agent.autopilot_decision(self.db, ls_row)[0], "eligible")
        ls_ho = list(next_handoffs(self.db, ls_row))
        self.assertEqual((ls_ho[0][0], ls_ho[0][1]), ("logistics@acme.example", "Internal escalation | CMP-001"))

        # 4. ecn_compliance Engineering escalation via Quality | bridge
        ecn_b = "ecn_compliance:ECN-7:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'ecn_compliance','high','reply_received','SUP-0099','CMP-001','ECN7','ECN7','[]','[]','routine_oa_chase','head@acme.example','2026-12-01','2026-12-01')""",
                          (ecn_b,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (720,?,'outbound','buyer@acme.example','head@acme.example','Engineering custodian needed | ECN-7 | CMP-001','<ec7@takt>','2026-12-01T10:00:00Z')""",
            (ecn_b,),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,timestamp)
               VALUES (721,?,'inbound','head@acme.example','buyer@acme.example','<ec7@takt>','Re: Custodian','Take the controlled route up with Engineering via Quality.','2026-12-01T11:00:00Z')""",
            (ecn_b,),
        )
        ecn_b_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ecn_b,)).fetchone()
        q_ho = list(next_handoffs(self.db, ecn_b_row))
        self.assertEqual((q_ho[0][0], q_ho[0][1]), ("quality@acme.example", "Engineering escalation via Quality | ECN-7 | CMP-001"))

        # 5. RFQ follow-up after ten minutes for a silent supplier
        self.conn.execute("UPDATE cases SET status='resolved' WHERE case_id=?", (ecn_b,))
        self.conn.execute("""INSERT INTO suppliers(supplier_id,name,contact_name,contact_email,status,qualification_status)
                          VALUES ('SUP-0088','Beta Supply','Bea Beta','bea@beta.example','active','qualified')""")
        self.conn.execute("""INSERT OR IGNORE INTO supplier_components(supplier_id,component_id,lead_time_days,moq,unit_price,currency)
                          VALUES ('SUP-0088','CMP-001',14,100,11,'EUR')""")
        sa_cid = "sourcing_award:CMP-001"
        memo_path = "context/volume_fup.docx"
        vendor = self.conn.execute("SELECT name FROM suppliers WHERE supplier_id='SUP-0099'").fetchone()[0]
        memo = {"date": "2026-12-11", "min_share_pct": 20, "award_year": "2027",
                "parts": [{"annual_volume": 12000, "material_id": "CMP-001",
                           "current_splits": [{"supplier_name": vendor, "share_pct": 60},
                                              {"supplier_name": "Beta Supply", "share_pct": 40}]}]}
        doc_text = (f"2027 CMP-001: 12,000 pieces. {vendor} 60 %, Beta Supply 40 %. "
                    "Request a quotation from both suppliers. No source below 20 %. Signed Elena Rostova.")
        memo_file = self.portal / memo_path
        memo_file.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(memo_file, "w") as z:
            z.writestr("word/document.xml", f'<root xmlns:w="urn:t"><w:t>{doc_text}</w:t></root>')
        mb = memo_file.read_bytes()
        self.conn.execute("INSERT INTO synced_files(path,sha256,bytes,file_role) VALUES(?,?,?,'sourcing_memo')",
                          (memo_path, hashlib.sha256(mb).hexdigest(), len(mb)))
        self.conn.execute("""INSERT INTO extracted_documents(source_file,doc_type,extracted_json,verbatim_quotes_json,updated_at)
                          VALUES (?,'sourcing_memo',?,'[]','2026-12-12')""", (memo_path, json.dumps(memo)))
        self.conn.execute("""INSERT OR REPLACE INTO cases
            (case_id,case_type,severity,status,supplier_id,material_id,title,summary,impact_eur,options_json,evidence_json,autonomy_policy_key,created_at,updated_at)
            VALUES (?,'sourcing_award','high','reply_received','SUP-0099','CMP-001','Sourcing','RFQ',0,?,?,'routine_oa_chase','2026-12-01','2026-12-01')""",
            (sa_cid, json.dumps({"annual_volume": 12000, "baseline": "100% SUP-0099"}), json.dumps([{"source_file": memo_path}])))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (730,?,'outbound','buyer@acme.example','hans@acmenew.example','Volume RFQ | 2027 | CMP-001','<r1>',?),
                      (731,?,'outbound','buyer@acme.example','bea@beta.example','Volume RFQ | 2027 | CMP-001','<r2>',?)""",
            (sa_cid, stale_ts, sa_cid, stale_ts),
        )
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            sa_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (sa_cid,)).fetchone()
            self.conn.execute("UPDATE email_threads SET timestamp=? WHERE case_id=?", (fresh_ts, sa_cid))
            self.assertIsNone(pending_packet(self.db, sa_row, lambda _: True))
            self.conn.execute("UPDATE email_threads SET timestamp=? WHERE case_id=?", (stale_ts, sa_cid))
            self.conn.execute(
                """INSERT INTO email_threads(case_id,direction,from_email,to_email,subject,body,timestamp)
                   VALUES (?,'inbound','hans@acmenew.example','buyer@acme.example','Re: RFQ','Checking',?)""",
                (sa_cid, datetime.now(timezone.utc).isoformat()),
            )
            fup = pending_packet(self.db, sa_row, lambda _: True)
        self.assertIsNotNone(fup)
        self.assertEqual(fup[0], "bea@beta.example")
        self.assertEqual(fup[1], "RFQ follow-up | 2027 | CMP-001")

    def test_task_supersede_deduplicate_and_main_db_lock(self):
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,message_id,parsed_update_json,timestamp) VALUES
               (501,?,'outbound','buyer@acme.example','hans@acmenew.example','Planning recommendation | CMP-001','v1','<pr1@takt>','{}','2026-12-01T10:00:00Z'),
               (502,?,'outbound','buyer@acme.example','hans@acmenew.example','Planning recommendation | CMP-001','Supersedes v1','<pr2@takt>','{}','2026-12-01T11:00:00Z'),
               (503,?,'inbound','hans@acmenew.example','buyer@acme.example','Re: PR','Will return by Dec 20','<pr1@takt>',?,'2026-12-01T12:00:00Z'),
               (504,?,'inbound','hans@acmenew.example','buyer@acme.example','Re: PR2','Updated commitment by Dec 20','<pr2@takt>',?,'2026-12-01T13:00:00Z')""",
            (
                self.cid, self.cid, self.cid,
                json.dumps({"response_due_date": "2026-12-20", "commitment_made": True, "summary_en": "First promise"}),
                self.cid,
                json.dumps({"response_due_date": "2026-12-20", "commitment_made": True, "summary_en": "Updated promise"}),
            ),
        )
        case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (self.cid,)).fetchone()
        refresh_tasks(self.db, case)
        open_tasks = pending_tasks(self.db, self.cid)
        self.assertEqual(len(open_tasks), 1)
        self.assertEqual(open_tasks[0]["note"], "Updated promise")
        main_src = (Path(__file__).resolve().parents[1] / "app" / "api" / "main.py").read_text(encoding="utf-8")
        self.assertIn("db_lock=app.state.db_lock", main_src)

    def test_directed_followup_and_four_deterministic_erp_briefs(self):
        end = datetime.now(timezone.utc) + timedelta(hours=2)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.conn.execute("""INSERT INTO contacts(name,role,email) VALUES
                          ('Elena Rostova','Head of Procurement','head@acme.example'),
                          ('Casey Red','Logistics Planner','logistics@acme.example'),
                          ('Alice Buyer','Buyer','buyer2@acme.example')""")
        self.db.log_audit(None, "User", "internal_inboxes_configured", {
            "emails": ["head@acme.example", "logistics@acme.example", "buyer2@acme.example"],
        })
        self.conn.execute("INSERT OR IGNORE INTO products(product_id,name,plan_weekly_units,source_file) VALUES ('PROD-1','Motor',1000,'p.csv')")
        self.conn.execute("INSERT OR IGNORE INTO bom(parent_id,child_id,qty_per,source_file) VALUES ('PROD-1','CMP-001',2,'bom.csv')")
        self.conn.execute("INSERT OR IGNORE INTO stock_batches(snapshot_date,site,material_id,quantity,days_of_cover,source_file,source_row) VALUES ('2026-12-12','PLT-1','CMP-001',5000,12.5,'s.csv',1)")

        # 1. Directed follow-up bypasses _outstanding_request for target when leadership directs chasing directly
        ls_cid = "line_stop:CMP-001:4500099001"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,po_number,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'line_stop','critical','reply_received','SUP-0099','CMP-001','4500099001','Stop','Stop','[]','[]','routine_oa_chase','logistics@acme.example','2026-12-01','2026-12-01')""",
                          (ls_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp) VALUES
               (801,?,'outbound','buyer@acme.example','logistics@acme.example','Receiving window','<rwa@takt>','2026-12-12T18:00:00Z'),
               (802,?,'outbound','buyer@acme.example','head@acme.example','Escalation: action needed | CMP-001','<esc_h@takt>','2026-12-12T18:20:00Z')""",
            (ls_cid, ls_cid),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (803,?,'inbound','head@acme.example','buyer@acme.example','<esc_h@takt>','Re: Escalation','Casey owns the slot, please chase him directly.','{}','2026-12-12T18:25:00Z')""",
            (ls_cid,),
        )
        ls_case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ls_cid,)).fetchone()
        self.assertTrue(agent._outstanding_request(self.db, ls_cid, "logistics@acme.example"))
        pr = agent._pending_review(self.db, ls_case)
        self.assertIsNotNone(pr)
        self.assertEqual((pr[0], pr[1]), ("logistics@acme.example", "Directed follow-up | CMP-001"))

        # 2. tracker_stale Port release urgency |
        ts_cid = "tracker_stale:SHP-900"
        self.conn.execute("INSERT INTO shipments(shipment_id,supplier_id,po_numbers,material_ids,reference,eta,status,source_file,source_row) VALUES ('SHP-900','SUP-0099','4500099001','CMP-001','CNTR-1','2026-12-12','arrived_port','sh.csv',1)")
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'tracker_stale','high','reply_received','SUP-0099','CMP-001','Stale','Stale','[]','[]','routine_oa_chase','logistics@acme.example','2026-12-01','2026-12-01')""",
                          (ts_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,body,parsed_update_json,timestamp)
               VALUES (810,?,'inbound','logistics@acme.example','buyer@acme.example','Re: Verify','Need free-day clock and whether the parts are needed.','{}','2026-12-12T18:30:00Z')""",
            (ts_cid,),
        )
        ts_ho = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ts_cid,)).fetchone()))
        self.assertEqual((ts_ho[0][0], ts_ho[0][1]), ("logistics@acme.example", "Port release urgency | SHP-900"))
        self.assertIn("burn 3,000/wk", ts_ho[0][2])

        # 3. lead_time_shock ERP net position | PDF
        lts_cid = "lead_time_shock:SUP-0099"
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        self.conn.execute("""UPDATE purchase_orders SET promised_date='2026-12-20',order_date='2026-12-01' WHERE po_number='4500099001'""")
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'lead_time_shock','high','agent_sent','SUP-0099','CMP-001','LTS','LTS','[]','[]','routine_oa_chase','head@acme.example','2026-12-01','2026-12-01')""",
                          (lts_cid,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp) VALUES
               (820,?,'outbound','buyer@acme.example','head@acme.example','Planning input needed | CMP-001','<pi8@takt>',?),
               (822,?,'outbound','buyer@acme.example','logistics@acme.example','Consumption check | CMP-001','<cc8@takt>',?),
               (823,?,'outbound','buyer@acme.example','buyer2@acme.example','Order coverage check | CMP-001','<oc8@takt>',?),
               (826,?,'outbound','buyer@acme.example','head@acme.example','Planning recommendation | CMP-001','<pr8@takt>',?),
               (828,?,'outbound','buyer@acme.example','logistics@acme.example','Net position and plant impact | CMP-001','<np8@takt>',?)""",
            (lts_cid, old_ts, lts_cid, old_ts, lts_cid, old_ts, lts_cid, old_ts, lts_cid, old_ts),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp) VALUES
               (821,?,'inbound','head@acme.example','buyer@acme.example','<pi8@takt>','Re: Planning','Ask Casey (planning) and Alice (open order) for a one-page brief.','{}','2026-12-12T18:00:00Z'),
               (824,?,'inbound','logistics@acme.example','buyer@acme.example','<cc8@takt>','Re: Consumption','Stock checked.','{}','2026-12-12T18:05:00Z'),
               (825,?,'inbound','buyer2@acme.example','buyer@acme.example','<oc8@takt>','Re: Coverage','Orders checked.','{}','2026-12-12T18:06:00Z'),
               (827,?,'inbound','head@acme.example','buyer@acme.example','<pr8@takt>','Re: Rec','Show plant impact and net position in one place. Casey owns shipment reality.','{}','2026-12-12T18:10:00Z'),
               (829,?,'inbound','logistics@acme.example','buyer@acme.example','<np8@takt>','Re: Net','Build it directly from stock_snapshot.csv and weekly_plan.','{}','2026-12-12T18:15:00Z')""",
            (lts_cid, lts_cid, lts_cid, lts_cid, lts_cid),
        )
        erp_ho = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (lts_cid,)).fetchone()))
        self.assertEqual((erp_ho[0][0], erp_ho[0][1]), ("head@acme.example", "ERP net position | CMP-001"))
        self.assertIsNotNone(erp_ho[0][3])

        # 4. ecn_compliance Tooling commercial brief | PDF
        ecn_t = "ecn_compliance:ECN-8:SUP-0099"
        self.conn.execute("""INSERT INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'ecn_compliance','high','reply_received','SUP-0099','CMP-001','ECN8','ECN8','[]','[]','routine_oa_chase','head@acme.example','2026-12-01','2026-12-01')""",
                          (ecn_t,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp) VALUES
               (830,?,'outbound','buyer@acme.example','hans@acmenew.example','Tooling alternatives | ECN-8 | CMP-001','<ta8@takt>',?),
               (832,?,'outbound','buyer@acme.example','head@acme.example','Tooling review | ECN-8 | CMP-001','<tr8@takt>',?)""",
            (ecn_t, old_ts, ecn_t, old_ts),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp) VALUES
               (831,?,'inbound','hans@acmenew.example','buyer@acme.example','<ta8@takt>','Re: Tooling','USD 18,000 provisional.',?,'2026-12-12T18:10:00Z'),
               (833,?,'inbound','head@acme.example','buyer@acme.example','<tr8@takt>','Re: Tooling review','Need a one-page decision with 2027 volume implication and commercial give/get.','{}','2026-12-12T18:20:00Z')""",
            (ecn_t, json.dumps({"summary_en": "USD 18,000 provisional."}), ecn_t),
        )
        t_ho = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ecn_t,)).fetchone()))
        self.assertEqual((t_ho[0][0], t_ho[0][1]), ("head@acme.example", "Tooling commercial brief | ECN-8 | CMP-001"))
        self.assertIn("Decision needed:", t_ho[0][2])
        self.assertIn("Recommendation:", t_ho[0][2])
        self.assertIsNotNone(t_ho[0][3])
        # Plain-text Decision ask | follows up when executive asks what decision is needed on mobile
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (834,?,'outbound','buyer@acme.example','head@acme.example','Tooling commercial brief | ECN-8 | CMP-001','<tcb8@takt>',?)""",
            (ecn_t, old_ts),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (835,?,'inbound','head@acme.example','buyer@acme.example','<tcb8@takt>','Re: Tooling commercial brief','what do you need me to decide here? send one decision.','{}','2026-12-12T18:25:00Z')""",
            (ecn_t,),
        )
        ask_ho = list(next_handoffs(self.db, self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ecn_t,)).fetchone()))
        self.assertEqual((ask_ho[0][0], ask_ho[0][1], ask_ho[0][3]), ("head@acme.example", "Decision ask | ECN-8 | CMP-001", None))
        self.assertIn("Decision needed", ask_ho[0][2])

        # 5. ld_claim Claim evidence & strategy | PDF + bounce-back & cooperative-owner guards
        self.seed_claim()
        ld_c = "ld_claim:SUP-0099"
        self.conn.execute("""INSERT OR REPLACE INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
                          VALUES (?,'ld_claim','high','reply_received','SUP-0099','CMP-001','LD','LD','[]','[]','routine_oa_chase','head@acme.example','2026-12-01','2026-12-01')""",
                          (ld_c,))
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (840,?,'outbound','buyer@acme.example','head@acme.example','Escalation: owner alignment | CMP-001','<eo8@takt>',?)""",
            (ld_c, old_ts),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (841,?,'inbound','head@acme.example','buyer@acme.example','<eo8@takt>','Re: Owner','Need the delivery record and waiver trail without wrecking the renewal.',?,'2026-12-12T18:20:00Z')""",
            (ld_c, json.dumps({"sentiment": "cooperative", "commitment_made": True})),
        )
        ld_row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ld_c,)).fetchone()
        ld_ho = list(next_handoffs(self.db, ld_row))
        self.assertEqual((ld_ho[0][0], ld_ho[0][1]), ("head@acme.example", "Claim evidence & strategy | SUP-0099"))
        self.assertIsNotNone(ld_ho[0][3])
        # Once Claim evidence & strategy is sent and Head gave a cooperative commitment without redirect, generic escalation must NOT bounce back to prior repliers
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (842,?,'outbound','buyer@acme.example','head@acme.example','Claim evidence & strategy | SUP-0099','<ces8@takt>',?)""",
            (ld_c, (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()),
        )
        self.assertEqual(list(next_handoffs(self.db, ld_row)), [])

        # 6. Carrier booking details | replies directly with mode & booking reference when planner asks for container/carrier arrival
        self.conn.execute("DELETE FROM shipments WHERE shipment_id='SHP-900'")
        self.conn.execute("INSERT INTO shipments(shipment_id,supplier_id,po_numbers,material_ids,mode,reference,status,eta,source_file,source_row) VALUES ('SHP-CAR-1','SUP-0099','4500099001','CMP-001','road','PO 1896D','booked','2026-12-14','sh.csv',2)")
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,subject,message_id,timestamp)
               VALUES (850,?,'outbound','buyer@acme.example','buyer2@acme.example','Contingency review | CMP-001','<cr_c@takt>',?),
                      (851,?,'outbound','buyer@acme.example','logistics@acme.example','Receiving window | CMP-001 | PO 4500099001','<rw_c@takt>',?)""",
            (ls_cid, old_ts, ls_cid, old_ts),
        )
        self.conn.execute(
            """INSERT INTO email_threads(id,case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (852,?,'inbound','logistics@acme.example','buyer@acme.example','<df_c@takt>','Re: Directed follow-up','Need carrier arrival or container reference before dock slot.','{}','2026-12-12T18:30:00Z')""",
            (ls_cid,),
        )
        self.conn.execute("UPDATE cases SET days_of_cover_true=6.8 WHERE case_id=?", (ls_cid,))
        ls_case_updated = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ls_cid,)).fetchone()
        car_ho = list(next_handoffs(self.db, ls_case_updated))
        self.assertEqual((car_ho[0][0], car_ho[0][1]), ("logistics@acme.example", "Carrier booking details | CMP-001 | PO 4500099001"))
        self.assertIn("road booking", car_ho[0][2])
        self.assertIn("PO 1896D", car_ho[0][2])

        # 7. Duplicate schedule.xlsx and contract proof are suppressed on second send to same recipient
        self.mail.send_email.reset_mock()
        self.mail.send_email.return_value = {"message_id": "<ld1@takt>"}
        self.conn.execute("UPDATE cases SET status='awaiting_approval',draft_to='hans@acmenew.example',draft_subject='Claim',draft_body='Dear Hans,\nPlease review PO 4500099001 (€500.00).\n\nRegards,\nTakt Procurement Operations' WHERE case_id=?", (ld_c,))
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            first_draft = asyncio.run(agent.generate_case_draft(self.db, fixtures._FakeGeminiClient({"subject": "Claim", "body": "PO 4500099001 €500.00"}), ld_c))
            asyncio.run(agent.approve_and_send_case(self.db, self.mail, Mock(), ld_c, actor="User",
                                                    draft_to="hans@acmenew.example", draft_subject=first_draft["draft_subject"], draft_body=first_draft["draft_body"]))
            self.assertGreaterEqual(len(self.mail.send_email.call_args.kwargs.get("attachments") or ()), 1)
            self.mail.send_email.reset_mock()
            self.mail.send_email.return_value = {"message_id": "<ld2@takt>"}
            asyncio.run(agent.approve_and_send_case(self.db, self.mail, Mock(), ld_c, actor="User",
                                                    draft_to="hans@acmenew.example", draft_subject=first_draft["draft_subject"], draft_body=first_draft["draft_body"]))
            self.assertFalse(self.mail.send_email.call_args.kwargs.get("attachments"))
            second_body = self.mail.send_email.call_args.kwargs["body"]
            self.assertNotIn("ERP schedule (", second_body)
            self.assertIn("previously sent ERP schedule workbook", second_body)

    def test_claim_pushback_gets_grounded_model_reply_without_repeating_schedule(self):
        end = datetime.now(timezone.utc) + timedelta(hours=2)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.seed_claim()
        ld_c = "ld_claim:SUP-0099"
        self.conn.execute(
            """INSERT OR REPLACE INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
               VALUES (?,'ld_claim','high','open','SUP-0099','CMP-001','LD claim','LD','[]','[]','ld_claim','hans@acmenew.example','2026-12-01','2026-12-01')""",
            (ld_c,),
        )
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=25)).isoformat()
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            draft = asyncio.run(agent.generate_case_draft(self.db, fixtures._FakeGeminiClient({"subject": "Claim", "body": "Please review."}), ld_c))
            self.mail.send_email.return_value = {"message_id": "<cr1@takt>"}
            asyncio.run(agent.approve_and_send_case(
                self.db, self.mail, Mock(), ld_c, actor="User",
                draft_to="hans@acmenew.example", draft_subject=draft["draft_subject"], draft_body=draft["draft_body"]))
            self.conn.execute("UPDATE email_threads SET timestamp=? WHERE message_id='<cr1@takt>'", (old_ts,))
            expired_ts = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
            self.conn.execute(
                """INSERT INTO email_threads(case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
                   VALUES (?,'inbound','hans@acmenew.example','buyer@acme.example','<cr1@takt>','Re: Claim',
                           'We do not recognise PO 4500099001 line 1.',?,?)""",
                (ld_c, json.dumps({"sentiment": "pushback", "commitment_made": True, "response_due_date": None}), expired_ts))
            self.conn.execute("UPDATE cases SET status='reply_received' WHERE case_id=?", (ld_c,))
            case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ld_c,)).fetchone()
            self.assertEqual(agent.autopilot_decision(self.db, case)[0], "eligible")
            reply = fixtures._FakeGeminiClient({
                "subject": "Re: PO 4500099001", "body": "Dear Hans,\n\nOur ERP records PO 4500099001 line 1; please confirm in writing.\n\n[Ref: ld_claim:SUP-0099]"})
            drafted = asyncio.run(agent.generate_case_draft(self.db, reply, ld_c))
            self.assertNotIn("ERP schedule (", drafted["draft_body"])
            with self.assertRaisesRegex(ValueError, "not grounded"):
                agent._validate_claim_reply(self.db, case, "hans@acmenew.example", "Re", "Total is 987654 owed.")
            self.mail.send_email.reset_mock()
            self.mail.send_email.return_value = {"message_id": "<cr2@takt>"}
            asyncio.run(agent.approve_and_send_case(
                self.db, self.mail, Mock(), ld_c, actor="Takt Autopilot",
                draft_to="hans@acmenew.example", draft_subject=drafted["draft_subject"], draft_body=drafted["draft_body"]))
            self.assertFalse(self.mail.send_email.call_args.kwargs.get("attachments"))

    def test_claim_already_sent_schedule_awaits_evidence_after_grace(self):
        end = datetime.now(timezone.utc) + timedelta(hours=2)
        self.db.log_audit(None, "User", "autopilot_toggled", {"enabled": True, "simulation_ends_at": end.isoformat()})
        self.seed_claim()
        ld_c = "ld_claim:SUP-0099"
        self.conn.execute(
            """INSERT OR REPLACE INTO cases(case_id,case_type,severity,status,supplier_id,material_id,title,summary,options_json,evidence_json,autonomy_policy_key,draft_to,created_at,updated_at)
               VALUES (?,'ld_claim','high','open','SUP-0099','CMP-001','LD claim','LD','[]','[]','ld_claim','hans@acmenew.example','2026-12-01','2026-12-01')""",
            (ld_c,),
        )
        # Exhaust escalation slots so no internal handoff is pending; only the schedule fallback path could fire.
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=25)).isoformat()
        self.conn.execute(
            """INSERT INTO email_threads(case_id,direction,from_email,to_email,subject,message_id,timestamp) VALUES
               (?,'outbound','buyer@acme.example','anna@acme.example','Internal escalation | CMP-001','<ie1@takt>',?),
               (?,'outbound','buyer@acme.example','anna@acme.example','Escalation: action needed | CMP-001','<ie2@takt>',?)""",
            (ld_c, old_ts, ld_c, old_ts),
        )
        with patch.dict(os.environ, TAKT_DATA_DIR=str(self.portal)):
            draft = asyncio.run(agent.generate_case_draft(self.db, fixtures._FakeGeminiClient({"subject": "Claim", "body": "PO 4500099001 €500.00"}), ld_c))
            self.mail.send_email.return_value = {"message_id": "<ldc1@takt>"}
            asyncio.run(agent.approve_and_send_case(
                self.db, self.mail, Mock(), ld_c, actor="User",
                draft_to="hans@acmenew.example", draft_subject=draft["draft_subject"], draft_body=draft["draft_body"],
            ))
        self.conn.execute("UPDATE email_threads SET timestamp=? WHERE message_id='<ldc1@takt>'", (old_ts,))
        expired_ts = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        self.conn.execute(
            """INSERT INTO email_threads(case_id,direction,from_email,to_email,in_reply_to,subject,body,parsed_update_json,timestamp)
               VALUES (?,'inbound','hans@acmenew.example','buyer@acme.example','<ldc1@takt>','Re: Claim',
                       'Our team is checking the records.',?,?)""",
            (ld_c, json.dumps({"sentiment": "cooperative", "commitment_made": True, "response_due_date": None, "summary_en": "Checking records"}), expired_ts),
        )
        self.conn.execute("UPDATE cases SET status='reply_received' WHERE case_id=?", (ld_c,))
        ld_case = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (ld_c,)).fetchone()
        self.assertEqual(agent.autopilot_decision(self.db, ld_case)[0], "awaiting_evidence")
        with self.assertRaises(ValueError):
            asyncio.run(agent.approve_and_send_case(
                self.db, self.mail, Mock(), ld_c, actor="Takt Autopilot",
                draft_to="hans@acmenew.example", draft_subject=draft["draft_subject"], draft_body=draft["draft_body"],
            ))
