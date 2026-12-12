# Takt

> **Keep the line on Takt. Keep every euro on contract.**

**Takt** is an **Autonomous Supply & Commercial Ground-Truth Engine** for discrete manufacturers. It continuously ingests messy nightly ERP exports, handwritten dock receiving scans, carrier trackers, and multilingual supplier contracts/notices, computes true operational and commercial exposure deterministically, and executes policy-governed bilingual email loops that project verified commitments back into canonical ERP state—without hardcoding customer part numbers, supplier IDs, or ERP schemas.

---

## Contents

- [Core Capabilities](#core-capabilities)
- [System Architecture & Principles](#system-architecture--principles)
- [Command Center UI](#command-center-ui)
- [Canonical Data Store & Hybrid RAG (`TaktDB`)](#canonical-data-store--hybrid-rag-taktdb)
- [API Reference](#api-reference)
- [Repository Layout](#repository-layout)
- [Configuration & Environment Variables](#configuration--environment-variables)
- [Quickstart & CLI](#quickstart--cli)
- [Testing & Verification](#testing--verification)
- [Unseen Portal Syncs & Zero-Code Onboarding](#unseen-portal-syncs--zero-code-onboarding)
- [Documentation Index](#documentation-index)

---

## Core Capabilities

### 1. Deterministic 4-Category Anomaly & Risk Detection (`18` Case Types)

Every discrepancy is computed deterministically in Python/SQL inside [`backend/app/detect/detector.py`](backend/app/detect/detector.py) and [`backend/app/store/metrics.py`](backend/app/store/metrics.py), backed by verbatim evidence citations:

| Category | Case Prefix | What Takt Detects |
|---|---|---|
| **Line-Stop Risk** (`line_stop_risk`) | `line_stop:` | True days of stock cover below safety/BOM demand after accounting for handwritten scan adjustments, failed-AQL blocks, and supplier maintenance shutdowns |
| | `tracker_stale:` | Carrier/ERP port arrivals or terminal discharges lagging in manual logistics Excel trackers |
| | `lead_time_shock:` | Supplier lead-time expansion notices threatening upcoming reorder points |
| **ERP Governance** (`erp_governance`) | `scan_mismatch:` | Physical delivery-note quantity mismatches (e.g., handwritten cross-outs, European thousands dots) vs. ERP goods receipts |
| | `aql_stock:` | Failed-AQL inspection lots still posted in unrestricted stock |
| | `unordered_gr:` | Goods receipts booked without a matching purchase order (e.g., posted to consumables) |
| | `governance_block:` | Expired conditional supplier releases blocking POs in `awaiting_approval`, including `PP-07` retroactive extension windows |
| | `ecn_compliance:` | Open POs affected by engineering change notices (`ECN`) lacking supplier revision confirmation |
| **Execution Gap** (`execution_gap`) | `missing_oa:` | Open POs missing dated Order Confirmation / Acknowledgement documents past contractual `ack_days` |
| | `incoterm_clash:` | SAP PO Incoterms conflicting with signed contracts and supplier acknowledgements (e.g., `DDP` vs. `EXW`) |
| | `delivery_slip:` | Open POs slipped past requested/promised dates or verified OA commitments |
| | `overdue_notice:` | Missing contractual supplier notices (e.g., holiday/CNY shutdown schedules past deadline) |
| **Commercial Leakage** (`commercial_leakage`) | `contract_cliff:` | Expiring long-term agreements (`LTA`) and imminent renewal amendment deadlines |
| | `amendment_trap:` | Draft/redline contract amendments introducing stealth LD reductions, blanket claim waivers, or payment-term regressions |
| | `price_notice:` | Premature or non-compliant upcoming price adjustment notices |
| | `price_drift:` | Billed/PO unit prices exceeding signed Annex A baselines, split by contractual notice-window breaches (`N`-day notice) |
| | `ld_claim:` | Claimable contractual Liquidated Damages on late deliveries (excluding cancelled negative reversal lines and OA-approved extensions) |
| | `sourcing_award:` | Dual-source volume-tier arbitrage savings across qualified suppliers (`2027` allocation rules & prerequisites) |

### 2. Autonomous Closed-Loop Action & Control Guardrails

[`backend/app/agents/action_agent.py`](backend/app/agents/action_agent.py) orchestrates real `SMTP_SSL` / `IMAP4_SSL` outreach, reply ingestion, and safety controls:

- **Continuous Background Loops ([`backend/app/api/main.py`](backend/app/api/main.py)):**
  - **IMAP + Autopilot Loop:** Polls `INBOX` and Spam/Junk (default every `10s`), deduplicates `Message-ID`s in-batch and across DB history, handles `charset="binary"` MIME payloads, parses multilingual replies (`en`, `de`, `zh`, `ko`, `pl`), and executes eligible `auto_act` actions with configurable SMTP rate-limit cooldowns.
  - **Periodic Portal Sync Loop:** Automatically runs SHA-256 incremental portal syncs (`PORTAL_SYNC_INTERVAL_SECONDS`), extracts new/changed documents, and re-runs deterministic detectors.
  - **Local Evidence Review Loop (`15s`, [`backend/app/agents/reviews.py`](backend/app/agents/reviews.py) & [`backend/app/agents/progress.py`](backend/app/agents/progress.py)):** Evaluates due cases against fresh ERP/portal evidence, projects per-case blockers and next checks, and opens parallel internal reviews when a counterparty is unavailable.
- **Verified Commitment & `po_updates` Projection ([`backend/app/detect/confirmations.py`](backend/app/detect/confirmations.py)):** Matches supplier-verified delivery dates against exact `(supplier_id, po_number, po_line)` ERP rows, projects confirmed dates back into `purchase_orders`, and replays persisted updates across portal re-syncs without mutating closed/unrelated lines.
- **Control & Anti-Impersonation Guardrails:**
  - **Policy & Threshold Enforcement:** Seven live-editable policies (`routine_oa_chase`, `key_account_chase`, `price_dispute`, `ld_claim`, `rush_order`, `sap_correction`, `contract_renewal`) govern `auto_act` vs. `human_approve`, `threshold_eur` caps, and enablement.
  - **Anti-Impersonation & Salutation Hygiene ([`backend/app/comms/recipients.py`](backend/app/comms/recipients.py)):** Strips executive/employee names or `"On behalf of ..."` sign-offs before drafting and sending; aligns greetings strictly to the delivery address.
  - **OOO Guard & Escalation:** Redirects outbound drafts away from out-of-office internal owners to verified reachable colleagues and logs `auto_escalated_ooo` audit events.
  - **Opt-Out, No-Resend & Deadline Scheduling ([`backend/app/agents/resolution.py`](backend/app/agents/resolution.py), [`backend/app/agents/followups.py`](backend/app/agents/followups.py)):** Enforces `do_not_contact` / `do_not_follow_up` / `do_not_resend` instructions, prevents silent auto-closure on protected commercial cases, computes deadline-aware reminder windows in local time, and respects optional simulation cutoff clocks (`simulation_ends_at`).
  - **Audit Redaction ([`backend/app/store/db.py`](backend/app/store/db.py)):** Redacts HTTP query-string credentials from `audit_log` entries on insert and DB open.
- **Verified Case Documents ([`backend/app/agents/documents.py`](backend/app/agents/documents.py)):** Generates formula-safe Excel (`.xlsx` via `openpyxl`) schedules and PDF (`reportlab`) decision/settlement briefs directly from canonical SQLite/portal bytes, archives them in `case_documents`, and serves them for inline preview/download.
- **1-Page Executive Brief ([`backend/app/agents/brief_agent.py`](backend/app/agents/brief_agent.py)):** Produces a Line-Down-First executive brief separating hard `recoverable_eur` vs. `spend_at_risk_eur`, enforcing exact metrics parity with `/api/dashboard` and SWR caching (`brief_cache.json`).

---

## System Architecture & Principles

![Takt System Architecture](docs/architecture.svg)

1. **Extract-Once, Query-Fast:** [`portal_sync.py`](backend/app/sync/portal_sync.py) gates downloads and extraction by SHA-256 checksum. [`doc_extractor.py`](backend/app/extract/doc_extractor.py) runs multimodal extraction asynchronously (`Semaphore(4)`) only on new/changed priority documents (`extraction_status = 'pending'`). Subsequent deterministic reconciliation runs in **~0.38s**.
2. **Deterministic First, LLM Second:** Gemini models (`gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`, `gemini-embedding-001`) are scoped strictly to multimodal extraction, 768-dim Hybrid RAG embeddings, bilingual drafting, reply parsing, and brief narrative. Stock cover, BOM math, price deltas, liquidated damages, and portfolio KPIs execute deterministically in Python/SQL.
3. **Verbatim Grounding & Inline Proof:** Every finding stores `source_file`, `locator`, `erp_value`, `doc_value`, `verbatim_quote` (in original language), and `confidence`. Operators inspect original scans, PDFs, CSV/XLSX tables, DOCX memos, and archived attachments directly inside the UI.
4. **Zero Customer Hardcoding:** Part IDs, supplier names, contract clauses, currencies, languages, and ERP header aliases are inferred dynamically at runtime.

---

## Command Center UI

Built with **Next.js 15**, **React 19**, **TypeScript**, and **Tailwind CSS** in a light financial-grade design (`Plus Jakarta Sans` + `JetBrains Mono` tabular numerals), with a built-in `/api/*` + SSE `/api/events` reverse proxy (`BACKEND_INTERNAL_URL`) for single-URL deployment.

| View / Component | Description |
|---|---|
| **Inbox** (`PriorityQueue`, `CaseWorkbench`, `EvidenceViewer`, `DocumentLink`) | Clickable 4-card KPI strip; severity/impact-sorted case queue; ERP vs. ground-truth diff, ranked options, live bilingual thread with parsed commitments, editable draft & 1-click approval, archived `.xlsx`/`.pdf` document previewer, inline evidence viewer (images, PDFs, CSV/XLSX tables, DOCX), and audit log |
| **Agents** (`AgentTopologyView`) | Live agent pipeline topology, outbound dispatch & inbound reply animations, Autopilot queue eligibility/hold breakdown, and simulation cutoff status |
| **Brief** (`ExecutiveBriefView`) | Line-Down-First 1-page executive brief with Ask/Give negotiation cards, named validation owners, and deterministic recovery breakdown |
| **Policies** (`PolicyGuardrailsView`) | Live toggles for `auto_act` vs. `human_approve`, `threshold_eur` caps, and enablement across all 7 policies |
| **Global Modals & Stream** (`ClauseSearchModal`, `OnboardingModal`, SSE) | `⌘K` / `Ctrl+K` Hybrid FTS5 + vector clause search; zero-code plant/portal onboarding; real-time SSE updates (`sync_completed`, `email_sent`, `email_reply_received`, `policy_updated`, `evidence_reviewed`, `autopilot_toggled`) |

---

## Canonical Data Store & Hybrid RAG (`TaktDB`)

SQLite WAL database (`backend/data/takt.db`, `busy_timeout=5000`, foreign keys enforced) containing **22 tables** (21 relational/operational tables + 1 FTS5 Unicode virtual table):

| Domain | Tables |
|---|---|
| **Sync & Master Data** | `synced_files`, `suppliers`, `products`, `bom`, `components`, `supplier_components`, `contacts` |
| **ERP & Logistics** | `purchase_orders`, `goods_receipts`, `stock_batches`, `shipments`, `logistics_tracker` |
| **Extraction & Hybrid RAG** | `extracted_documents`, `contract_terms`, `doc_chunks`, `doc_chunks_fts` (`fts5` Unicode + 768-dim `numpy` cosine `hybrid_search()`) |
| **Cases, Comms & Governance** | `policies`, `cases`, `email_threads`, `case_reviews`, `case_documents`, `audit_log` |

---

## API Reference

All **24** FastAPI endpoints are mounted under `/api` (interactive OpenAPI docs at `http://localhost:8000/docs`):

| Method & Path | Purpose |
|---|---|
| `GET /api/health` | Service health, active DB path, and total case count |
| `GET /api/dashboard` | Canonical portfolio KPIs (`metrics.py`), agent scorecard, sync stats, stock cover table, recent audit |
| `GET /api/cases` | Filterable case inbox (`case_type`, `severity`, `status`, `supplier_id`) with queue eligibility metadata |
| `GET /api/cases/{case_id}` | Full case detail, supplier profile, email thread, archived documents, closure record, and audit log |
| `POST /api/cases/{case_id}/draft` | Generate a RAG-grounded, thread-aware, bilingual email draft |
| `POST /api/cases/{case_id}/approve` | Approve case (`send_email=true` sends via SMTP with verified attachments/proofs; `false` logs approval) |
| `POST /api/cases/{case_id}/status` | Update case status (`open`, `resolved`, `dismissed`, etc.) with mandatory resolution note support |
| `GET /api/case-documents` | List archived outbound case attachments with recipient metadata |
| `GET /api/case-documents/{document_id}` | Download or inline-view (`?inline=true`) an archived PDF/XLSX case document |
| `GET /api/case-documents/{document_id}/sheets` | JSON sheet preview for archived `.xlsx` schedules |
| `GET /api/agents/autopilot` | Current Autopilot state (`enabled`, `running`, `simulation_ends_at`) |
| `POST /api/agents/autopilot` | Enable/disable Autopilot and optionally set a timezone-aware simulation cutoff (`<= 6h`) |
| `POST /api/agents/run-autopilot` | Trigger an immediate Autopilot pass (`dry_run`, `limit`) |
| `POST /api/mail/poll` | Poll IMAP immediately, parse incoming replies, project `po_updates`, and re-run detectors |
| `POST /api/sync` | Run portal sync (`fetch_remote`, `skip_extract`), extract pending docs, and re-run detectors |
| `GET /api/brief` | Return cached or freshly synthesized (`?refresh=true`) 1-Page Executive Brief |
| `GET /api/policies` | List all 7 autonomy policies |
| `PATCH /api/policies/{policy_key}` | Update `autonomy_mode`, `threshold_eur`, or `enabled` with strict validation |
| `GET /api/search` | Hybrid FTS5 + 768-dim vector clause/document search (`q`, `supplier_id`, `top_k`) |
| `GET /api/files/raw` | Path-traversal-guarded raw file server for scans and PDFs |
| `GET /api/files/preview` | Structured inline preview for CSV/XLSX tables (with row highlight) and DOCX memos |
| `GET /api/onboard` | Read current plant/portal workspace configuration (`workspace_config.json`) |
| `POST /api/onboard` | Save new plant/portal credentials and optionally trigger immediate sync + detection |
| `GET /api/events` | Server-Sent Events (SSE) stream for live UI updates |

---

## Repository Layout

```text
.
├── backend/
│   ├── pyproject.toml                       # Python 3.11+ dependencies (FastAPI, httpx, openpyxl, pypdf, reportlab, numpy)
│   ├── app/
│   │   ├── sync/portal_sync.py              # SHA-256 incremental portal sync & schema-agnostic CSV/XLSX/DOCX/JSON loader
│   │   ├── extract/
│   │   │   ├── gemini_client.py             # Async Gemini REST client (multimodal inlineData, fallbacks, 768-dim embed)
│   │   │   └── doc_extractor.py             # Checksum-gated multimodal extraction & Hybrid RAG chunking
│   │   ├── store/
│   │   │   ├── db.py                        # TaktDB (22 SQLite tables, WAL, FTS5 + cosine hybrid_search, audit redaction)
│   │   │   ├── metrics.py                   # Canonical deterministic portfolio KPI math
│   │   │   └── events.py                    # Async EventBus for SSE broadcasts
│   │   ├── detect/
│   │   │   ├── detector.py                  # Zero-hardcoding 4-category / 18-type deterministic anomaly detectors
│   │   │   └── confirmations.py             # Verified OA PDF & receipt matching against portal inventory
│   │   ├── agents/
│   │   │   ├── action_agent.py              # Policy-governed bilingual email loop, Autopilot, IMAP parser & PO projection
│   │   │   ├── brief_agent.py               # Line-Down-First 1-Page Executive Brief with SWR cache
│   │   │   ├── documents.py                 # Formula-safe Excel schedule & ReportLab PDF brief/settlement generator
│   │   │   ├── followups.py                 # Local-time deadline extraction & reminder scheduling
│   │   │   ├── progress.py                  # Per-case closure record & next missing-evidence projection
│   │   │   ├── resolution.py                # Commercial follow-up questions, opt-out/no-resend & quote verification
│   │   │   └── reviews.py                   # Local parallel internal review checks
│   │   ├── comms/
│   │   │   ├── mail_client.py               # SMTP_SSL + IMAP4_SSL client with MIME threading & charset resilience
│   │   │   └── recipients.py                # Delivery-address salutation alignment & internal inbox scoping
│   │   └── api/
│   │       ├── main.py                      # FastAPI app, lifespan, background IMAP/Autopilot/Sync/Review loops
│   │       └── routes.py                    # 24 REST, file preview, onboarding, and SSE endpoints
│   └── tests/
│       ├── test_agent_controls.py           # Guardrail, cutoff, review clock, Excel/PDF archival & closure tests
│       ├── test_api_and_guardrails.py       # Policy cap, supplier isolation, metrics parity & API endpoint tests
│       ├── test_signature_guardrail.py      # Anti-impersonation signature stripping & zero-hardcode template tests
│       └── test_unseen_sync.py              # Unseen-sync, SAP schema, notice-window, ECN & sourcing-award tests
├── frontend/
│   ├── package.json                         # Next.js 15, React 19, Tailwind CSS, lucide-react
│   ├── next.config.mjs                      # `/api/*` rewrite proxy to BACKEND_INTERNAL_URL
│   └── src/
│       ├── app/
│       │   ├── api/events/route.ts          # Streaming SSE proxy route
│       │   ├── globals.css                  # Light financial-grade styling & animations
│       │   ├── layout.tsx                   # Plus Jakarta Sans & JetBrains Mono fonts
│       │   └── page.tsx                     # Takt Command Center shell & KPI strip
│       ├── components/
│       │   ├── TopBar.tsx                   # Navigation, workspace selector, live SSE pill, ⌘K, Autopilot toggle
│       │   ├── PriorityQueue.tsx            # Filterable, severity-sorted case list
│       │   ├── CaseWorkbench.tsx            # Diff view, options, live thread, commitments, draft composer & audit
│       │   ├── DocumentLink.tsx             # Archived .xlsx / .pdf case document preview modal
│       │   ├── EvidenceViewer.tsx           # Verbatim quotes + inline scan/PDF/table/DOCX previewer
│       │   ├── AgentTopologyView.tsx        # Pipeline topology, live mail animations & Autopilot queue monitor
│       │   ├── ExecutiveBriefView.tsx       # 1-Page Executive Brief view
│       │   ├── PolicyGuardrailsView.tsx     # Live policy autonomy & threshold editor
│       │   ├── ClauseSearchModal.tsx        # ⌘K Hybrid RAG search modal
│       │   └── OnboardingModal.tsx          # Zero-code plant/portal onboarding modal
│       └── lib/
│           ├── api.ts                       # Typed REST & SSE client
│           ├── format.ts                    # Currency, date, and label formatting helpers
│           └── types.ts                     # Shared TypeScript interfaces
├── scripts/
│   ├── run_pipeline.py                      # End-to-end CLI: sync -> extract -> detect
│   ├── discovery_mail.py                    # SMTP/IMAP connectivity & stakeholder discovery utility
│   └── generate_architecture_svg.py         # Deterministic SVG generator for docs/architecture.svg
├── docs/                                    # Architecture diagram, specs, insights & research docs
├── .env.example                             # Environment variable template
└── GEMINI.md                                # Agent engineering & zero-hardcoding guardrails
```

---

## Configuration & Environment Variables

### Core Credentials (`.env.example`)

Copy `.env.example` to `.env` and populate your credentials:

| Variable | Description | Default / Example |
|---|---|---|
| `PORTAL_BASE_URL` | Supplier Portal API base URL | `https://your-portal-host.example` |
| `PORTAL_TOKEN` | Bearer token for `GET /api/v1/files` | `your_portal_bearer_token` |
| `GEMINI_API_KEY` | Google Gemini Developer API key | `your_gemini_api_key` |
| `GEMINI_FAST_MODEL` | Fast extraction & reply-parsing model | `gemini-3.1-flash-lite` |
| `GEMINI_REASONING_MODEL` | Drafting & executive brief model | `gemini-3-flash-preview` |
| `GEMINI_FALLBACK_MODEL` | Automatic fallback model | `gemini-3.5-flash-lite` |
| `GEMINI_EMBED_MODEL` | Dense embedding model (`768`-dim) | `gemini-embedding-001` |
| `MAIL_ADDRESS` | Registered Portal Mail Sender address | `your-desk@example.com` |
| `MAIL_APP_PASSWORD` | SMTP/IMAP app password | `your_16_char_app_password` |
| `MAIL_SENDER_NAME` | Outbound display name | `Takt Supply Desk` |
| `SMTP_HOST` / `SMTP_PORT` | Outbound SMTP SSL server | `smtp.gmail.com` / `465` |
| `IMAP_HOST` / `IMAP_PORT` | Inbound IMAP SSL server | `imap.gmail.com` / `993` |

### Optional Runtime & Tuning Overrides

| Variable | Description | Default |
|---|---|---|
| `TAKT_DB_PATH` | Override SQLite database path | `backend/data/takt.db` |
| `TAKT_DATA_DIR` | Override local portal snapshot directory | `acme-data` |
| `AUTOPILOT_CONTINUOUS` | Enable background IMAP + Autopilot loop on API startup | `1` |
| `MAIL_POLL_INTERVAL_SECONDS` | Background IMAP/Autopilot interval (`0` disables) | `10` |
| `PORTAL_SYNC_INTERVAL_SECONDS` | Background remote portal sync interval (`0` disables) | `300` |
| `AUTOPILOT_SEND_DELAY_SECONDS` | Delay between outbound Autopilot emails | `2.5` |
| `SMTP_COOLDOWN_SECONDS` | Pause duration for outbound Autopilot on SMTP 4xx rate limits | `300` |
| `MAIL_INBOUND_FILTER` | Optional IMAP `FROM` filter | *(unset)* |
| `BACKEND_INTERNAL_URL` | Next.js rewrite & SSE proxy upstream FastAPI URL | `http://127.0.0.1:8000` |

---

## Quickstart & CLI

### Prerequisites

- Python `3.11+` and [`uv`](https://docs.astral.sh/uv/)
- Node.js `20+` and `npm`

### 1. Install Dependencies

```bash
cp .env.example .env

# Python backend
uv venv .venv
uv pip install --python .venv/bin/python -e ./backend

# Next.js frontend
cd frontend
npm install
npm run build
cd ..
```

### 2. Run the Ingestion & Detection Pipeline

```bash
# Local snapshot sync + extract pending docs + run all 18 detectors
.venv/bin/python scripts/run_pipeline.py

# Pull incremental changes from live Portal API first
.venv/bin/python scripts/run_pipeline.py --remote

# Fast deterministic re-detection only (~0.38s)
.venv/bin/python scripts/run_pipeline.py --skip-extract

# Force re-extraction of all documents
.venv/bin/python scripts/run_pipeline.py --reset-extract

# Verify SMTP/IMAP credentials (optional)
.venv/bin/python scripts/discovery_mail.py --verify
```

### 3. Start Backend & Frontend Servers

```bash
# Terminal 1 — FastAPI backend (port 8000)
.venv/bin/uvicorn backend.app.api.main:app --host 0.0.0.0 --port 8000

# Terminal 2 — Next.js 15 Command Center (port 3000)
cd frontend
npm run start
```

Open **`http://localhost:3000`** for the Command Center UI and **`http://localhost:8000/docs`** for FastAPI OpenAPI docs.

---

## Testing & Verification

```bash
# 1. Backend unit & integration test suite (63 tests across 4 files)
PYTHONPATH=. .venv/bin/python -m unittest discover -s backend/tests -v

# 2. Fast cached pipeline check
.venv/bin/python scripts/run_pipeline.py --skip-extract

# 3. Frontend TypeScript typecheck & production build
cd frontend && npx tsc --noEmit && npm run build

# 4. Live API smoke check (with uvicorn running)
curl -s http://localhost:8000/api/health
curl -s http://localhost:8000/api/dashboard | .venv/bin/python -m json.tool
```

---

## Unseen Portal Syncs & Zero-Code Onboarding

Takt runs continuously on new portal drops and brand-new manufacturing plants without code changes:

- **Incremental SHA-256 Sync:** Downloads only files whose remote checksum changed and resets `extraction_status = 'pending'` solely for modified documents.
- **Schema-Agnostic Ingestion:** Sniffs `;` / `,` / `\t` delimiters and UTF-8 BOM/Latin-1 encodings; maps German SAP (`EBELN`, `EBELP`, `LIFNR`, `MATNR`, `MENGE`, `NETPR`, `WAERS`, `GL`/`LO`) and English headers to canonical columns; normalizes mixed EU/US decimals (`80.000`, `3,3300`, `1,234.56`) and dates (`DD.MM.YYYY`, `MM/DD/YYYY`, ISO 8601); parses `.pdf`, `.docx`, `.xlsx`, `.csv`, `.json`, and scanned images.
- **State-Preserving Auto-Resolution:** Re-running detectors preserves active thread history (`agent_sent`, `reply_received`, `approved`, `resolved`, `dismissed`), replays verified `po_updates` onto fresh ERP reloads, and automatically resolves waiting non-commercial cases cleared by a newer ERP sync (`resolved_by_erp_sync`).
- **Zero-Code Onboarding:** Use **Connect Plant** (`OnboardingModal` / `POST /api/onboard`) to point Takt at a new `company_name`, `portal_url`, `portal_token`, and `mail_address` and trigger an immediate live sync over SSE.

---

## Documentation Index

- [GEMINI.md](GEMINI.md) — Engineering & zero-hardcoding operating rules
- [docs/architecture.svg](docs/architecture.svg) — 4-stage vector system diagram (generated by [scripts/generate_architecture_svg.py](scripts/generate_architecture_svg.py))
- [docs/CHALLENGE.md](docs/CHALLENGE.md) — Challenge constraints, personas, and judging pillars
- [docs/INSIGHTS.md](docs/INSIGHTS.md) — Verified pilot anomalies, contract clauses, interviews, and live email learnings
- [docs/AGENT_PERFORMANCE_REPORT.md](docs/AGENT_PERFORMANCE_REPORT.md) — Live system health & autonomous email KPI snapshot
- [docs/PITCH_EMAIL_DISCOVERIES.md](docs/PITCH_EMAIL_DISCOVERIES.md) — Executive pitch dossier & GTM thesis
- [docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md](docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md) — Competitive benchmark & literature references
- [docs/PLAN.md](docs/PLAN.md) — Milestone execution log
- [docs/openapi.json](docs/openapi.json) — Supplier Portal OpenAPI 3.1 specification
