# Lio Challenge — Keep the Line Running
**Event:** CSEE x OpenAI Hackathon 2026

## 1. Mission & Premise
- **Goal:** Found a procurement AI startup (name, brand, product, tech stack, business model) with **Acme Corporation** as your first paying pilot customer.
- **Generalizability:** Acme is your pilot, **not** your product. Build a product that generalizes to unseen data and any other manufacturer without code changes.
- **The One Rule:** **Agents do real work** — your AI must read, decide, and act. A dashboard on top of a spreadsheet is not enough.
- **Scope:** Do not try to fix all of procurement. Pick one pain point (or combine two) — informed by Acme's data and team interviews — and go deep.

## 2. Pilot Customer: Acme Corporation (Fictional)
- **Business:** Automotive supplier assembling **3 electric coolant pump products** at **1 plant in Hamburg**.
- **Supply Chain:** Buys **12 parts** (every part bought in) from **6 suppliers** across **5 countries** (South Korea, USA, India, China, Poland).
- **Data Scope:** **2 years** of historical transactions + live updates.
- **Core Operational Problems ("Normal business. Total mess."):**
  - **Messy data:** ERP stock vs. physical shelf disagree, sources conflict, missing fields.
  - **Shaky supply chain:** 6 suppliers operating differently; late confirmations, slipping shipments.
  - **Unchecked contracts:** Paper prices/terms drift from what actually gets ordered and delivered.

## 3. Environment, Portal, API & Email
- **Portal URL:** `https://start-hack-portal-cxh3crbdaef2f8gt.westeurope-01.azurewebsites.net`
- **Portal Setup:**
  1. Register team and log in (team name + password).
  2. Browse live data state folder by folder in Data view.
  3. Open **Settings** to get your **team API token** and **register sender email addresses**.
- **REST API** (authenticate with team token; full docs in portal):
  - `GET /api/v1/files` — List all files with size, checksum, and URL
  - `GET /api/v1/files/{path}` — Fetch a single file
  - `GET /api/v1/archive.zip` — Download all data at once
  - `GET /api/v1/openapi.json` — OpenAPI specification
- **Data Included:**
  - **System data:** 2 years of purchase orders (POs), goods receipts (GRs), stock levels, and shipments.
  - **Documents:** Contracts, order confirmations, and delivery-note scans in multiple formats and languages (1 folder per supplier).
  - **Contacts:** Supplier email in each supplier folder + Acme team emails in the data.
- **Live Syncs:** Portal syncs every few hours (day & night) with new orders, confirmations, receipts, and shipment updates. Always reflects current state; nothing is lost overnight.
- **Real Email Inboxes (Suppliers & Acme Team):**
  - **Critical constraint:** Register every human and agent sender email in Portal Settings first — **mail from unregistered addresses gets no reply**.
  - Normal emails work; **agents can send emails directly** (agent-to-agent supported).
  - All 6 suppliers and 5 Acme employees reply within minutes, in character.

## 4. Acme's Team (Customer Discovery Interviews)
Email addresses are inside the portal data.

| Person | Role | Ask About |
|---|---|---|
| **Dr. Maren Vogt** | Head of Procurement | Money, priorities, who signs what |
| **Felix Brunner** | Senior Buyer | Suppliers, orders, stock, how things really run |
| **Raj Patel** | Logistics Planner | Shipments, deliveries, production/logistics plan |
| **Nils Berger** | IT & Systems Lead | Data, files, systems (**precise questions only**) |
| **Clara Weiss** | Quality & Compliance | Quality, compliance, supplier documents |

**How Acme's team behaves:**
- They only answer what you ask; they do **not** volunteer information.
- Busy and slightly skeptical; respond much better when you have clearly read the data first.
- Only know what has happened so far (no future knowledge).
- Do not speak for suppliers (email suppliers directly for supplier info/actions).
- Talking to them does **not** change the data.

## 5. Suggested Directions / Use Cases
*(Not a checklist — pick one, combine two, or uncover your own from Acme's data/team.)*
1. **Supplier Chaser:** Follow up on late order confirmations and shipments by email.
2. **Contract Guard:** Check every order and price against agreed contract terms; flag drift.
3. **Data Detective:** Reconcile discrepancies across systems, documents/scans, and physical shelf.
4. **Negotiator:** Push back on supplier price increases via email.
5. **Shortage Radar:** Detect upcoming part shortages before the assembly line stops.
6. **Sourcing Scout:** Find and compare alternative suppliers before they are needed.

*(Inspiration from Lio's agent taxonomy: Order Confirmation, Tracking, Inventory, Supplier Quality, Complaint Management, Should-Cost, Invoice, Goods Receipt, Supply Chain Forecasting, Tendering, Contract Lifecycle.)*

## 6. Constraints & Rules
- **Tech stack:** Any language, framework, model, or orchestration.
- **No hardcoding / no mockups:** Must run on real data and handle unseen incoming updates cleanly.
- **Confidentiality:** Use Acme's data only for this hackathon; do not share outside your team.
- **Mentors:** Lio engineers are on site all weekend for technical help (not playing characters; no fixed office hours).

## 7. Deliverable & Judging
- **Deliverable:** A **creative pitch video** (launch film / ad / skit / story — not just a screen recording) showing:
  1. **The problem:** What hurts at Acme + what you learned by interviewing their team.
  2. **Your product:** Agents doing real work on real customer data (no mockups).
  3. **Your startup:** Name, brand, who pays and why, and who else would buy it.
- **Judging Criteria:**
  1. **Business case:** Who pays, why, and market beyond Acme.
  2. **Technical depth:** Real agents, nothing hardcoded.
  3. **Real product:** Runs on real data, no mockups.
  4. **Taste:** Product sense, craft, something people genuinely want to use.

## 8. Schedule *(verify against official hackathon schedule)*
- **Kickoff:** Friday 11 Dec, 19:00
- **Hacking ends:** Saturday 12 Dec, 23:59 (~29 hours)
- **Demos & jury:** Sunday 13 Dec, 17:00
