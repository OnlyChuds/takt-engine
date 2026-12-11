"""CLI to verify mail login, send the 5 Acme discovery emails, and poll replies."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.comms.mail_client import MailClient, load_env  # noqa: E402

SENT_LOG = ROOT_DIR / "acme-data" / "discovery_sent.json"
REPLIES_LOG = ROOT_DIR / "acme-data" / "discovery_replies.json"

DISCOVERY_EMAILS: list[dict[str, str]] = [
    {
        "person": "Dr. Maren Vogt",
        "role": "Head of Procurement",
        "to": "maren.vogt.acme@suppliers.juliansibbing.de",
        "subject": "Quick pilot scoping questions — contract leakage, approvals & priorities",
        "body": """Dear Dr. Vogt,

We reviewed Acme’s procurement data, contracts, and Policy PP-07 and noticed a few urgent issues: the Hwaseong LTA renewal deadline on 15 Dec (plus ~$164k in uncollected late-delivery damages), unapproved/mid-year price increases from Dongguan Precision and ProRotor (~4.2M CNY above Annex A), and three Pune Diecast POs blocked in awaiting_approval while the Category Lead Castings seat is vacant.

To focus our product on what creates the highest ROI for you:
1. Between stopping line-downs, recovering contract/price leakage, and fixing governance/data bottlenecks, which pain would you actually pay to solve first — and what KPI or cost of a line-stop matters most to you?
2. Under PP-07 § 6, how are Castings approvals and exceptions handled while the Category Lead role is vacant?
3. What actions would you allow an AI agent to execute autonomously (e.g., chasing confirmations, disputing price deviations, claiming liquidated damages), and what must strictly require human sign-off?

Best regards,
{sender_name}""",
    },
    {
        "person": "Felix Brunner",
        "role": "Senior Buyer (Electronics)",
        "to": "felix.brunner.acme@suppliers.juliansibbing.de",
        "subject": "Questions on Electronics suppliers, Hwaseong renewal & daily workflow",
        "body": """Hi Felix,

Looking through your Electronics POs and confirmations for Hwaseong and Boise Semi, a few things stood out: Hwaseong’s LTA renewal cutoff is 15 Dec and recent shipments have averaged ~7 days late; meanwhile, SAP shows Boise POs as DDP Hamburg, but Boise’s order acknowledgements state EXW Boise and pass freight/duties onto the invoice. Also, PO 4500318972 (due 14 Dec) and 4500318973 have no order confirmation on file.

Could you share a quick reality check:
1. What eats most of your week across Hwaseong and Boise right now (chasing confirmations, expediting air freight, checking invoices/terms, or something else)?
2. Are you aware of the Boise EXW/DDP mismatch and the Hwaseong 15 Dec renewal deadline — what’s the current status?
3. If an agent handled supplier follow-ups or price/term checks for you, what would make you trust it vs. immediately reject it?

Thanks,
{sender_name}""",
    },
    {
        "person": "Raj Patel",
        "role": "Logistics Planner",
        "to": "raj.patel.acme@suppliers.juliansibbing.de",
        "subject": "Hamburg inbound visibility, CTA pickup & W51 shortage risks",
        "body": """Hi Raj,

We compared weekly_plan_2026-W51.xlsx, open_shipments.csv, and open_shipments_tracker_v37_FINAL_final2.xlsx and spotted a few gaps:
- SHP-2026-04234 (42,000 rotors CMP-ECP-004) still shows "in transit / call terminal" in your tracker, while carrier/ERP data shows it discharged at CTA Hamburg on 10 Dec.
- 11 air/road/new sea shipments in open_shipments.csv aren’t in the Excel tracker yet.
- CMP-ECP-009 cartons are at 4.2 days cover right as Karton Nowak has a planned Poznań maintenance shutdown (12–14 Dec) and PO 4500318981 lacks a confirmation.

Quick questions:
1. Which part or line in Hamburg are you most worried about stopping next week, and how much does a day of downtime cost?
2. Why do you maintain the separate Excel tracker alongside ERP — what information is missing from SAP?
3. How do dock slots (PP-07 § 3) and customs/port pickups actually fail in practice?

Thanks,
{sender_name}""",
    },
    {
        "person": "Nils Berger",
        "role": "IT & Systems Lead (Procurement)",
        "to": "nils.berger.acme@suppliers.juliansibbing.de",
        "subject": "Technical questions on SAP exports, receiving bookings & master data",
        "body": """Hi Nils,

Four precise questions after inspecting the portal exports:
1. Why did GR 5000413588 (PO 4500318976, CMP-ECP-011) book 80,000 into SAP when the signed delivery note WZ-261208-286 was corrected to 8,000 — is there any tolerance check in SAP receiving?
2. Why was GR 5000413585 (CMP-ECP-007, failed AQL inspection) posted to unrestricted stock instead of quality-inspection stock?
3. Are open_shipments.csv and stock_snapshot.csv direct automated feeds (and what is their latency vs. actual plant consumption/counting)?
4. What is the intended integration surface if our agent surfaces discrepancies or proposes PO/stock corrections (API/webhook, email alerts, or export file)?

Best regards,
{sender_name}""",
    },
    {
        "person": "Clara Weiss",
        "role": "Quality & Compliance Manager",
        "to": "clara.weiss.acme@suppliers.juliansibbing.de",
        "subject": "Questions on Pune Diecast release/AQL block & supplier compliance",
        "body": """Hi Clara,

While reviewing quality and compliance docs we flagged three items:
- SUP-0018 (Pune Diecast) conditional release from 2026-08-01 appears past its 90-day PP-07 limit, blocking 3 POs.
- GR 5000413585 (1,400 CMP-ECP-007 housings) failed the pressure-test AQL (9/125 leaks) on 8 Dec, yet still sits in SAP stock_snapshot.csv as unrestricted stock.
- Dongguan (SUP-0019) sent 3 shipments of DG-CAP-040 (78,000 red transport caps) with no PO, booked to consumables.

Could you clarify:
1. Has Pune Diecast’s lot 5000413585 actually been physically quarantined in Hamburg, and what blocks extending/closing their PPAP release?
2. Are there other recurring compliance or document gaps across the 6 suppliers (e.g., CMRT/REACH, PCNs, drawing/artwork revisions under § 6.2, or rare-earth sub-supplier disclosures)?
3. What proof or audit trail would you require before accepting an AI agent’s compliance/receiving flags?

Best regards,
{sender_name}""",
    },
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Acme discovery email helper")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify", action="store_true", help="Verify SMTP and IMAP login")
    group.add_argument("--dry-run", action="store_true", help="Print all 5 discovery emails")
    group.add_argument("--send", action="store_true", help="Send all 5 discovery emails")
    group.add_argument("--poll", action="store_true", help="Poll inbox for replies")
    args = parser.parse_args()

    load_env(ROOT_DIR / ".env")
    client = MailClient()
    sender_name = client.sender_name or "Team"

    if args.verify:
        result = client.verify_login()
        print(json.dumps(result, indent=2))
        return 0

    if args.dry_run:
        for i, item in enumerate(DISCOVERY_EMAILS, 1):
            print(f"=== [{i}/5] {item['person']} ({item['role']}) <{item['to']}> ===")
            print(f"Subject: {item['subject']}\n")
            print(item["body"].format(sender_name=sender_name))
            print()
        return 0

    if args.send:
        sent_records = []
        for item in DISCOVERY_EMAILS:
            res = client.send_email(
                to=item["to"],
                subject=item["subject"],
                body=item["body"].format(sender_name=sender_name),
            )
            res["person"] = item["person"]
            res["role"] = item["role"]
            sent_records.append(res)
            print(f"Sent to {item['person']} <{item['to']}> | Message-ID={res['message_id']}")
        SENT_LOG.parent.mkdir(parents=True, exist_ok=True)
        SENT_LOG.write_text(json.dumps(sent_records, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved sent log to {SENT_LOG}")
        return 0

    if args.poll:
        messages = client.fetch_messages(from_filter="suppliers.juliansibbing.de", limit=50)
        REPLIES_LOG.parent.mkdir(parents=True, exist_ok=True)
        REPLIES_LOG.write_text(json.dumps(messages, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Fetched {len(messages)} message(s). Saved to {REPLIES_LOG}")
        for m in messages:
            print("-" * 72)
            print(f"From: {m['from_raw']} | Date: {m['date']}")
            print(f"Subject: {m['subject']}")
            print(f"Message-ID: {m['message_id']} | In-Reply-To: {m['in_reply_to']}")
            print()
            print(m["body"])
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
