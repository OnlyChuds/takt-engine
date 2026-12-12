"""Tests for outbound email identity & anti-impersonation signature guardrail."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from backend.app.agents.action_agent import _sanitize_impersonated_signature, approve_and_send_case
from backend.app.store.db import TaktDB


class _StubMailClient:
    def __init__(self) -> None:
        self.address = "ops@takt.test"
        self.sent: list[dict[str, object]] = []

    def send_email(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        in_reply_to: str | None = None,
        references: str | None = None,
    ) -> dict[str, str]:
        self.sent.append(
            {
                "to": to,
                "subject": subject,
                "body": body,
                "in_reply_to": in_reply_to,
                "references": references,
            }
        )
        return {"message_id": "<stub-sent-1@takt.test>"}


class _StubGeminiClient:
    pass


class SignatureGuardrailTests(unittest.TestCase):
    def test_strips_recipient_executive_signature_and_preserves_ref(self) -> None:
        body = (
            "Dear Dr. Maren Vogt,\n\n"
            "Please review the retroactive conditional release extension for SUP-0018.\n"
            "Clara Weiss confirmed the 60-day window under PP-07 v3.3.\n\n"
            "Best regards,\n"
            "Dr. Maren Vogt\n"
            "Head of Procurement\n\n"
            "[Ref: governance_block:SUP-0018]"
        )
        cleaned = _sanitize_impersonated_signature(
            body,
            forbidden_names=["Dr. Maren Vogt", "Clara Weiss", "Raj Patel"],
            fallback_signature="Takt Procurement Operations",
        )
        self.assertIn("Dear Dr. Maren Vogt,", cleaned)
        self.assertIn("Clara Weiss confirmed", cleaned)
        self.assertIn("Best regards,\nTakt Procurement Operations", cleaned)
        self.assertNotIn("Head of Procurement", cleaned)
        self.assertTrue(cleaned.endswith("[Ref: governance_block:SUP-0018]"))

    def test_strips_on_behalf_of_colleague_signature(self) -> None:
        body = (
            "Hi Felix,\n\n"
            "Please validate the Hwaseong LTA dates.\n\n"
            "Best regards,\n"
            "On behalf of Tobias Brandt\n"
            "Category Lead Electronics\n"
            "[Ref: contract_cliff:SUP-0010]"
        )
        cleaned = _sanitize_impersonated_signature(
            body,
            forbidden_names=["Tobias Brandt", "Felix Brunner"],
            fallback_signature="Takt Procurement Operations",
        )
        self.assertIn("Best regards,\nTakt Procurement Operations", cleaned)
        self.assertNotIn("Tobias Brandt", cleaned)

    def test_strips_impersonated_signature_in_first_bilingual_section(self) -> None:
        body = (
            "Dear Chen Jie,\n\n"
            "We reject the unauthorized price increase.\n"
            "Tobias Brandt noted this discrepancy earlier.\n\n"
            "Sincerely,\n"
            "Dr. Maren Vogt\n"
            "Head of Procurement\n\n"
            "---\n\n"
            "尊敬的陈杰：\n\n"
            "第1行\n第2行\n第3行\n第4行\n第5行\n第6行\n第7行\n第8行\n第9行\n第10行\n第11行\n\n"
            "此致\n"
            "Procurement Operations\n\n"
            "[Ref: price_drift:SUP-0019]"
        )
        cleaned = _sanitize_impersonated_signature(
            body,
            forbidden_names=["Dr. Maren Vogt", "Tobias Brandt"],
            fallback_signature="Procurement Operations",
        )
        self.assertIn("Tobias Brandt noted this discrepancy earlier.", cleaned)
        self.assertIn("Sincerely,\nProcurement Operations", cleaned)
        self.assertNotIn("Dr. Maren Vogt", cleaned)
        self.assertNotIn("Head of Procurement", cleaned)
        self.assertIn("此致\nProcurement Operations", cleaned)
        self.assertTrue(cleaned.endswith("[Ref: price_drift:SUP-0019]"))

    def test_preserves_clean_procurement_operations_signature(self) -> None:
        body = (
            "Dear Seo-yeon Kim,\n\n"
            "Please confirm PO 4500318973.\n\n"
            "Best regards,\n"
            "Procurement Operations\n\n"
            "[Ref: missing_oa:SUP-0010:4500318973]"
        )
        cleaned = _sanitize_impersonated_signature(
            body,
            forbidden_names=["Dr. Maren Vogt", "Felix Brunner", "Tobias Brandt"],
            fallback_signature="Procurement Operations",
        )
        self.assertEqual(cleaned, body)

    def test_approve_and_send_sanitizes_cached_impersonated_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = TaktDB(Path(tmpdir) / "takt_test.db")
            try:
                with db.conn:
                    db.conn.execute(
                        "INSERT INTO contacts (name, role, email) VALUES (?, ?, ?)",
                        ("Dr. Maren Vogt", "Head of Procurement", "maren.vogt@example.com"),
                    )
                    db.conn.execute(
                        """
                        INSERT INTO cases (
                            case_id, case_type, severity, title, summary, owner_name, owner_email,
                            options_json, evidence_json, autonomy_policy_key,
                            status, draft_to, draft_subject, draft_body, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "governance_block:SUP-TEST",
                            "erp_governance",
                            "high",
                            "Test case",
                            "Summary",
                            "Dr. Maren Vogt",
                            "maren.vogt@example.com",
                            "[]",
                            "[]",
                            "contract_renewal",
                            "open",
                            "maren.vogt@example.com",
                            "Test Subject",
                            (
                                "Hi Dr. Maren Vogt,\n\nPlease approve this exception.\n\n"
                                "Best regards,\nDr. Maren Vogt\nHead of Procurement\n\n"
                                "[Ref: governance_block:SUP-TEST]"
                            ),
                            "2026-12-12T10:00:00+01:00",
                            "2026-12-12T10:00:00+01:00",
                        ),
                    )
                mail = _StubMailClient()
                res = asyncio.run(
                    approve_and_send_case(
                        db=db,
                        mail=mail,  # type: ignore[arg-type]
                        gemini=_StubGeminiClient(),  # type: ignore[arg-type]
                        case_id="governance_block:SUP-TEST",
                        send_email=True,
                    )
                )
                self.assertEqual(res["status"], "agent_sent")
                self.assertEqual(len(mail.sent), 1)
                sent_body = str(mail.sent[0]["body"])
                self.assertIn("Best regards,\nTakt Procurement Operations", sent_body)
                self.assertNotIn("Head of Procurement", sent_body)
                self.assertTrue(sent_body.endswith("[Ref: governance_block:SUP-TEST]"))
            finally:
                db.close()

    def test_detector_templates_never_impersonate_or_hardcode_acme(self) -> None:
        detector_src = (
            Path(__file__).resolve().parents[1] / "app" / "detect" / "detector.py"
        ).read_text(encoding="utf-8")
        for forbidden in (
            "Sincerely,\\n{owner_name}",
            "Best regards,\\n{owner_name}",
            "Approved by: {",
            "Acme Engineering",
            "PP-07 release",
        ):
            self.assertNotIn(forbidden, detector_src)


if __name__ == "__main__":
    unittest.main()
