# Takt

[![CI](https://github.com/OnlyChuds/takt-engine/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/OnlyChuds/takt-engine/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-5856D6)](LICENSE)

> **Keep the line on Takt. Keep every euro on contract.**

**Takt is a procurement agent for manufacturers.** It checks ERP records against signed delivery slips, shipment updates and supplier contracts. When the records disagree, Takt shows buyers the original evidence, flags production risks and follows up with suppliers under the plant’s approval rules.

[![Watch the Takt demo (3:50)](docs/takt-demo.jpg)](#video-demo)

[Quickstart](#quickstart) · [Video demo](#video-demo) · [Architecture](#architecture) · [Capabilities](#capabilities) · [API](#api-reference) · [Docs](#docs) · [Team](#team)

---

## Quickstart

You can run the tests and open the Command Center **without credentials**. The tests create temporary data. A fresh workspace starts with an empty inbox because the pilot dataset is not distributed with the code.

Install Python 3.11+, [uv](https://docs.astral.sh/uv/) and Node.js 20+. From a macOS or Linux shell:

```bash
git clone https://github.com/OnlyChuds/takt-engine.git
cd takt-engine

uv venv .venv
uv pip install -e ./backend
.venv/bin/python -m unittest discover -s backend/tests
npm ci --prefix frontend
```

Start each service in its own terminal from the repository root.

```bash
# Terminal 1 — FastAPI, with background mail and portal polling off
MAIL_POLL_INTERVAL_SECONDS=0 AUTOPILOT_CONTINUOUS=0 .venv/bin/uvicorn backend.app.api.main:app --port 8000
```

```bash
# Terminal 2 — Next.js
npm run dev --prefix frontend
```

[Open the Command Center](http://localhost:3000) · [Explore the API](http://localhost:8000/docs) · [Check backend health](http://localhost:8000/api/health)

<details>
<summary><strong>Connect a plant or process a local snapshot</strong></summary>

Copy [`.env.example`](.env.example) to `.env` and configure the [integrations](#environment-variables) you need. Set `GEMINI_API_KEY` for document extraction, drafting and brief generation. For remote sync, supply `PORTAL_BASE_URL` and `PORTAL_TOKEN`. For local sync, place your snapshot in `acme-data/`.

Choose one pipeline command:

```bash
.venv/bin/python scripts/run_pipeline.py --remote        # Fetch changed files and process them
.venv/bin/python scripts/run_pipeline.py                 # Process a local snapshot
.venv/bin/python scripts/run_pipeline.py --skip-extract  # Reuse previously extracted documents
```

To enable live email, configure a registered sender and its mailbox, run `.venv/bin/python scripts/discovery_mail.py --verify`, then restart the API without the two temporary overrides. Use **Policies** to choose which actions require approval.

</details>

---

## Video demo

In the [Lio Challenge](docs/CHALLENGE.md) pilot, the ERP recorded **80,000 labels**. The signed slip said **8,000**. Watch Takt trace the discrepancy back to the document and request a correction.

https://github.com/user-attachments/assets/0cff2b9f-c323-4cfa-9513-f419e0cb8145

[Download the full-resolution demo](https://raw.githubusercontent.com/OnlyChuds/takt-engine/main/docs/takt-demo.mp4) (1080p MP4, 3:50)

| Time | What to watch for |
| --- | --- |
| **0:00** | A handwritten correction exposes 72,000 labels that exist only on paper. |
| **0:50** | Takt follows up on a 32-day-old order, records the supplier’s reply and spots a freight discrepancy. |
| **1:51** | A supplier promises an update, not a delivery. Takt keeps the case open. |
| **2:55** | Two ERP export formats feed the same workflow. The team explains the proposed rollout. |

---

## Architecture

[![Takt architecture: portal sync, document extraction, reconciliation and policy-controlled actions](docs/architecture.svg)](docs/architecture.svg)

1. **Sync changed files.** [Portal sync](backend/app/sync/portal_sync.py) compares SHA-256 checksums, maps German and English ERP headers, and normalizes dates and quantities.
2. **Read the evidence.** [Gemini extraction](backend/app/extract/doc_extractor.py) reads scans and multilingual documents. Buyers can inspect the source file, original wording and conflicting values in each case.
3. **Calculate the impact.** [Python and SQL](backend/app/detect/detector.py) calculate stock cover, price differences and late-delivery penalties. The dashboard and brief use [the same metrics](backend/app/store/metrics.py).
4. **Act and reconcile.** The [action agent](backend/app/agents/action_agent.py) checks plant policy, sends or queues a draft for approval, then matches supplier replies to order lines. Confirmed dates survive the next import.

---

## Capabilities

Takt checks for 18 types of procurement issues. It prioritizes shortages that could stop production, then shows buyers where inventory, order confirmations or contract terms need attention.

<details>
<summary><strong>Detection rules by category</strong></summary>

| Category | Case Prefixes | Coverage |
|---|---|---|
| **Line-Stop Risk** (`line_stop_risk`) | `line_stop:`, `tracker_stale:`, `lead_time_shock:` | True vs. ERP stock cover, lagging logistics trackers, lead-time expansions |
| **ERP Governance** (`erp_governance`) | `scan_mismatch:`, `aql_stock:`, `unordered_gr:`, `governance_block:`, `ecn_compliance:` | Handwritten scan vs. GR mismatches, failed-AQL unrestricted lots, unordered receipts, expired `PP-07` releases, unconfirmed ECN revisions |
| **Execution Gap** (`execution_gap`) | `missing_oa:`, `incoterm_clash:`, `delivery_slip:`, `overdue_notice:` | Missing order confirmations, `DDP` vs. `EXW` clashes, open PO slips, overdue shutdown notices |
| **Commercial Leakage** (`commercial_leakage`) | `contract_cliff:`, `amendment_trap:`, `price_notice:`, `price_drift:`, `ld_claim:`, `sourcing_award:` | Expiring LTAs, stealth redline waivers/cuts, premature/unauthorized price hikes, notice-window breaches, claimable LD (excluding cancelled reversals), dual-source savings |

</details>

<details>
<summary><strong>How automated actions and approvals work</strong></summary>

- **Background Loops ([`main.py`](backend/app/api/main.py)):** Continuously polls IMAP `INBOX` + Spam/Junk (default `10s`), runs eligible `auto_act` actions with SMTP cooldowns, syncs remote portal drops (`300s`), and runs a `15s` local evidence review loop ([`reviews.py`](backend/app/agents/reviews.py), [`progress.py`](backend/app/agents/progress.py)).
- **Closed-Loop PO Projection ([`action_agent.py`](backend/app/agents/action_agent.py), [`confirmations.py`](backend/app/detect/confirmations.py)):** Parses multilingual replies (`en`, `de`, `zh`, `ko`, `pl`), deduplicates `Message-ID`s, projects verified delivery dates onto exact `(supplier_id, po_number, po_line)` rows, and replays updates across re-syncs.
- **Safety & Governance ([`resolution.py`](backend/app/agents/resolution.py), [`followups.py`](backend/app/agents/followups.py), [`recipients.py`](backend/app/comms/recipients.py)):** Enforces 7 live-editable policies (`auto_act` vs. `human_approve`, `threshold_eur` caps), anti-impersonation signature stripping, pre-send OOO escalation, `do_not_contact` / `do_not_resend` holds, local-time deadline follow-ups, simulation cutoffs, and audit URL query redaction.
- **Verified Documents & Brief ([`documents.py`](backend/app/agents/documents.py), [`brief_agent.py`](backend/app/agents/brief_agent.py)):** Generates formula-safe `.xlsx` schedules and `.pdf` decision/settlement briefs archived in `case_documents`, plus a Line-Down-First 1-Page Executive Brief with shared dashboard KPI parity.

</details>

### Command Center

The Next.js interface streams updates from FastAPI. Use **⌘K / Ctrl+K** to search contract clauses or **Connect Plant** to configure a new workspace.

| View | What you can do |
| --- | --- |
| **Inbox** | Compare ERP values with source documents, review supplier replies and approve drafts. |
| **Agents** | Follow a message from dispatch to reconciliation, inspect holds and pause Autopilot. |
| **Brief** | See which parts threaten production first, who owns each decision and what to do next. |
| **Policies** | Set approval rules and spending thresholds for seven types of action. |

---

## API reference

Browse the running backend at [localhost:8000/docs](http://localhost:8000/docs). The [supplier portal specification](docs/openapi.json) describes the upstream data source.

<details>
<summary><strong>SQLite tables and FastAPI endpoints</strong></summary>

[`TaktDB`](backend/app/store/db.py) runs SQLite WAL (`busy_timeout=5000`, foreign keys on) with 21 relational tables + `doc_chunks_fts` (Unicode FTS5 + 768-dim cosine `hybrid_search()`):
- **Master & ERP:** `synced_files`, `suppliers`, `products`, `bom`, `components`, `supplier_components`, `contacts`, `purchase_orders`, `goods_receipts`, `stock_batches`, `shipments`, `logistics_tracker`
- **Extraction & Ops:** `extracted_documents`, `contract_terms`, `doc_chunks`, `doc_chunks_fts`, `policies`, `cases`, `email_threads`, `case_reviews`, `case_documents`, `audit_log`

All endpoints in [`routes.py`](backend/app/api/routes.py) are mounted under `/api`:

| Group | Endpoints |
|---|---|
| **Overview & Stream** | `GET /health`, `GET /dashboard`, `GET /brief`, `GET /events` (SSE) |
| **Cases & Actions** | `GET /cases`, `GET /cases/{case_id}`, `POST /cases/{case_id}/draft`, `POST /cases/{case_id}/approve`, `POST /cases/{case_id}/status` |
| **Archived Docs & Files** | `GET /case-documents`, `GET /case-documents/{document_id}`, `GET /case-documents/{document_id}/sheets`, `GET /files/raw`, `GET /files/preview` |
| **Autopilot, Mail & Sync** | `GET /agents/autopilot`, `POST /agents/autopilot`, `POST /agents/run-autopilot`, `POST /mail/poll`, `POST /sync` |
| **Policies, Search & Setup** | `GET /policies`, `PATCH /policies/{policy_key}`, `GET /search`, `GET /onboard`, `POST /onboard` |

</details>

### Environment variables

<details>
<summary><strong>Portal, Gemini, email and runtime configuration</strong></summary>

Core credentials live in `.env` (copy from [`.env.example`](.env.example)):

| Variable | Purpose | Default / Example |
|---|---|---|
| `PORTAL_BASE_URL`, `PORTAL_TOKEN` | Supplier Portal API URL & Bearer token | `https://your-portal-host.example` |
| `GEMINI_API_KEY` | Gemini Developer API key | *(required for extraction/drafting/brief)* |
| `GEMINI_FAST_MODEL`, `GEMINI_REASONING_MODEL`, `GEMINI_FALLBACK_MODEL`, `GEMINI_EMBED_MODEL` | Gemini model selection | `gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`, `gemini-embedding-001` |
| `MAIL_ADDRESS`, `MAIL_APP_PASSWORD`, `MAIL_SENDER_NAME` | Registered Portal Mail Sender & credentials | `Takt Supply Desk` |
| `SMTP_HOST` / `SMTP_PORT`, `IMAP_HOST` / `IMAP_PORT` | Outbound SMTP & inbound IMAP SSL endpoints | `smtp.gmail.com:465`, `imap.gmail.com:993` |
| `TAKT_DB_PATH`, `TAKT_DATA_DIR` | Override SQLite DB & local data directory | `backend/data/takt.db`, `acme-data` |
| `AUTOPILOT_CONTINUOUS`, `MAIL_POLL_INTERVAL_SECONDS`, `PORTAL_SYNC_INTERVAL_SECONDS` | Enable Autopilot, set mail polling frequency and set portal sync frequency. Setting mail polling to `0` stops the shared background loop, including portal sync. | `1`, `10`, `300` |
| `AUTOPILOT_SEND_DELAY_SECONDS`, `SMTP_COOLDOWN_SECONDS`, `MAIL_INBOUND_FILTER` | Outbound throttle delay, 4xx cooldown, and optional IMAP `FROM` filter | `2.5`, `300`, *(unset)* |
| `BACKEND_INTERNAL_URL` | Upstream FastAPI URL for Next.js `/api/*` & SSE proxy | `http://127.0.0.1:8000` |

</details>

### Repository layout

<details>
<summary><strong>Source tree and entry points</strong></summary>

```text
.
├── backend/
│   ├── pyproject.toml                       # Python 3.11+ dependencies
│   ├── app/
│   │   ├── sync/portal_sync.py              # SHA-256 sync & schema-agnostic CSV/XLSX/DOCX/JSON loader
│   │   ├── extract/                         # gemini_client.py, doc_extractor.py
│   │   ├── store/                           # db.py (22 tables + Hybrid RAG), metrics.py, events.py
│   │   ├── detect/                          # detector.py (18 detectors), confirmations.py
│   │   ├── agents/                          # action_agent.py, brief_agent.py, documents.py, followups.py, progress.py, resolution.py, reviews.py
│   │   ├── comms/                           # mail_client.py, recipients.py
│   │   └── api/                             # main.py (loops), routes.py (24 endpoints)
│   └── tests/                               # test_agent_controls.py, test_api_and_guardrails.py, test_signature_guardrail.py, test_unseen_sync.py
├── frontend/src/
│   ├── app/                                 # page.tsx, layout.tsx, globals.css, api/events/route.ts
│   ├── components/                          # TopBar, PriorityQueue, CaseWorkbench, DocumentLink, EvidenceViewer, AgentTopologyView, ExecutiveBriefView, PolicyGuardrailsView, ClauseSearchModal, OnboardingModal
│   └── lib/                                 # api.ts, format.ts, types.ts
├── scripts/                                 # run_pipeline.py, discovery_mail.py, generate_architecture_svg.py
├── docs/                                    # architecture.svg, specs, insights & research docs
├── .env.example
└── GEMINI.md
```

</details>

---

## Docs

- **Pilot:** [Challenge brief](docs/CHALLENGE.md) · [Data findings](docs/INSIGHTS.md) · [Interviews and supplier replies](docs/PITCH_EMAIL_DISCOVERIES.md)
- **Results:** [Agent performance report](docs/AGENT_PERFORMANCE_REPORT.md) · [Market research](docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md)
- **Engineering:** [Project guide](GEMINI.md) · [Architecture diagram](docs/architecture.svg) · [Portal API](docs/openapi.json) · [Implementation plan](docs/PLAN.md)

## Contributing

Use [Issues](https://github.com/OnlyChuds/takt-engine/issues) to report bugs or suggest improvements. For a new detector, include a small synthetic input and the expected result. Keep credentials, customer files and runtime databases out of pull requests.

Run the same checks as [CI](.github/workflows/ci.yml) before submitting:

```bash
.venv/bin/python -m unittest discover -s backend/tests -v
cd frontend
npx tsc --noEmit
npm run build
```

## Team

Built for the **CSEE × OpenAI Hackathon 2026** by [Sebastian Duica](https://github.com/pireu2), [Razvan Cosma](https://github.com/razvicosma) and [Cosmin Tianu](https://github.com/cosmintianu).

## License

Takt’s source code is available under the [MIT License](LICENSE). Copyright © 2026 Sebastian Duica, Razvan Cosma, and Cosmin Tianu.
