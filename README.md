# Takt

> **Keep the line on Takt. Keep every euro on contract.**

**Takt** is an **Autonomous Supply & Commercial Ground-Truth Engine** for discrete manufacturers. It continuously reconciles messy nightly ERP exports, handwritten dock receiving scans, carrier trackers, and multilingual supplier contracts/notices to prevent assembly line-stops and recover commercial leakage—without hardcoding customer part numbers, supplier IDs, or ERP column schemas.

---

## What Takt Does & Why

Industrial procurement teams operate across fractured realities: ERP tables lag behind physical dock receipts, scanned contracts hide penalty and price-lock clauses in multiple languages, and buyers lose days chasing Order Confirmations over email.

Takt closes the gap between **what the ERP thinks** and **what physical & contractual ground truth proves**:

1. **Line-Stop Prevention (`line_stop_risk`)** — Recomputes true days of stock cover from BOM demand, physical delivery-note corrections (e.g., handwritten quantity cross-outs), failed-AQL inspection lots, terminal discharge events, and supplier maintenance shutdown notices.
2. **Governance & Stock Integrity (`erp_governance`)** — Flags expired conditional supplier releases, failed-AQL batches booked into unrestricted stock, and unordered deliveries posted to consumables.
3. **Execution Gap Resolution (`execution_gap`)** — Detects missing Order Confirmations, slipped delivery dates on open POs, and stale logistics trackers lagging behind ERP/carrier status.
4. **Commercial Leakage Recovery (`commercial_leakage`)** — Audits every PO against scanned/digital contract terms to surface uncollected Liquidated Damages, unauthorized/mid-year price hikes, Incoterm mismatches, overdue supplier notices, and expiring LTAs.
5. **Autonomous Closed-Loop Action** — Drafts and sends policy-governed bilingual supplier chases and internal tickets over real SMTP/IMAP email, parses incoming supplier replies, projects confirmed delivery dates back into `purchase_orders`, and updates live risk state.

---

## System Architecture

![Takt System Architecture](docs/architecture.svg)

*Figure 1: Takt's 4-stage pipeline reconciles checksum-gated ERP and multimodal document updates in SQLite WAL + Hybrid RAG, runs deterministic ground-truth detectors (~0.38s), and executes policy-governed bilingual email loops that project confirmed supplier commitments back into canonical PO state.*

---

## Latency & Accuracy Principles

- **Extract-Once, Query-Fast:** Unstructured PDFs, handwritten receiving scans, XLSX schedules, and notices are extracted asynchronously once per file checksum via `extract_priority_documents` (`Semaphore(4)` concurrency). Subsequent pipeline re-runs skip unchanged documents (`extraction_status = 'done'`) and re-run deterministic reconciliation in **~0.38s**.
- **Deterministic First, LLM Second:** Gemini models (`gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`) are scoped to multimodal extraction, 768-dim embeddings (`gemini-embedding-001`), bilingual drafting, reply parsing, and brief synthesis. All stock cover math, BOM explosions, price deltas, and liquidated damages calculations execute deterministically in Python/SQL inside `backend/app/detect/detector.py`.
- **Clara-Grade Verbatim Evidence:** Every detected case persists structured `evidence_json` records containing `source_file`, `locator`, `erp_value`, `doc_value`, `verbatim_quote` (preserved in the original document language), and `confidence`. The UI renders original scans (`<img>` with zoom/lightbox) and contracts/reports (`<iframe>`) inline via the path-traversal-guarded `/api/files/raw` endpoint, alongside a full `audit_log`.
- **Policy-Driven Autonomy:** Seven configurable guardrails in the `policies` table (`routine_oa_chase`, `key_account_chase`, `price_dispute`, `ld_claim`, `rush_order`, `sap_correction`, `contract_renewal`) govern `auto_act` vs. `human_approve`, EUR thresholds, and enablement—editable live via `PATCH /api/policies/{policy_key}`.

---

## Repository Layout & Module Guide

```text
.
├── backend/
│   ├── pyproject.toml                  # Python 3.11+ package manifest (FastAPI, httpx, openpyxl, pypdf, numpy)
│   ├── data/
│   │   ├── takt.db                     # SQLite WAL database (generated/updated by pipeline & API)
│   │   └── brief_cache.json            # Cached 1-Page Executive Brief keyed by DB state
│   └── app/
│       ├── sync/portal_sync.py         # SHA-256 incremental portal sync + schema-agnostic CSV/XLSX loader
│       ├── extract/
│       │   ├── gemini_client.py        # Async Gemini REST client (multimodal inlineData, fallbacks, 768-dim embed)
│       │   └── doc_extractor.py        # Priority doc selector, structured prompts, receiving scan post-processing, RAG chunking
│       ├── store/
│       │   ├── db.py                   # TaktDB: 20 SQLite tables (19 canonical/ops + doc_chunks_fts) & hybrid_search()
│       │   └── events.py               # Async EventBus for real-time SSE notifications
│       ├── detect/detector.py          # Zero-hardcoding 4-category deterministic anomaly & risk detectors
│       ├── agents/
│       │   ├── action_agent.py         # Draft generation, 1-click approve/send, Autopilot chases, IMAP reply parser
│       │   └── brief_agent.py          # Line-down-first 1-page executive brief generator
│       ├── comms/mail_client.py        # SMTP_SSL + IMAP4_SSL client with MIME header threading
│       └── api/
│           ├── main.py                 # FastAPI app, CORS, TaktDB lifespan management
│           └── routes.py               # 18 REST, SSE (/api/events), onboarding, & raw file viewer endpoints
│   └── tests/
│       └── test_unseen_sync.py         # Offline unseen-sync, checksum-gating, & auto-resolve unit tests
├── frontend/
│   ├── package.json                    # Next.js 15, React 19, Tailwind CSS, lucide-react
│   └── src/
│       ├── app/
│       │   ├── globals.css             # Light financial-grade theme (#F8F9FA / #FFFFFF) & tabular numerals
│       │   ├── layout.tsx              # Root layout (Plus Jakarta Sans & JetBrains Mono)
│       │   └── page.tsx                # TaktCommandCenter shell, KPI strip, collapsible evidence, & SSE
│       ├── components/
│       │   ├── TopBar.tsx              # Slim 52px nav, workspace menu, Search (Cmd+K), & Run Autopilot CTA
│       │   ├── PriorityQueue.tsx       # Left-rail filterable case inbox sorted by severity & EUR impact
│       │   ├── CaseWorkbench.tsx       # ERP vs. ground-truth diff, ranked options, live email threads, draft approval
│       │   ├── EvidenceViewer.tsx      # Right-rail verbatim quotes + inline PDF/image lightbox viewer
│       │   ├── ExecutiveBriefView.tsx  # 1-Page Brief: line-down priorities, ERP vs. true cover table, recovery breakdown
│       │   ├── PolicyGuardrailsView.tsx# Live auto_act / human_approve & EUR threshold controls
│       │   ├── ClauseSearchModal.tsx   # Hybrid FTS5 + vector contract/clause search modal (Cmd/Ctrl+K)
│       │   └── OnboardingModal.tsx     # New plant/portal onboarding modal (/api/onboard)
│       └── lib/
│           ├── api.ts                  # Typed REST & SSE client for FastAPI backend
│           └── types.ts                # TypeScript contracts matching FastAPI responses
├── docs/
│   └── architecture.svg                # Publication-grade 4-stage vector system diagram
├── scripts/
│   ├── generate_architecture_svg.py    # Deterministic SVG generator + geometry critic
│   ├── run_pipeline.py                 # End-to-end CLI: sync -> extract -> detect
│   └── discovery_mail.py               # SMTP/IMAP verification & customer discovery mail utility
├── openapi.json                        # Supplier Portal API OpenAPI 3.1 specification
├── CHALLENGE.md                        # Hackathon scope & constraints
├── GEMINI.md                           # Engineering & zero-hardcoding guardrails
├── INSIGHTS.md                         # Verified pilot data anomalies & stakeholder interview notes
└── PLAN.md                             # Milestone execution log
```

---

## Quickstart & Commands

### 1. Environment Variables (`.env`)

Create `.env` in the repository root with the required portal, Gemini, and email credentials:

```env
# Supplier Portal API
PORTAL_BASE_URL=https://...
PORTAL_TOKEN=...

# Gemini API
GEMINI_API_KEY=...
# Optional model overrides (defaults shown):
GEMINI_FAST_MODEL=gemini-3.1-flash-lite
GEMINI_REASONING_MODEL=gemini-3-flash-preview
GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite
GEMINI_EMBED_MODEL=gemini-embedding-001

# Live Email Loop (SMTP_SSL / IMAP4_SSL)
MAIL_ADDRESS=...
MAIL_APP_PASSWORD=...
MAIL_SENDER_NAME=Takt Supply Desk
SMTP_HOST=smtp.gmail.com
SMTP_PORT=465
IMAP_HOST=imap.gmail.com
IMAP_PORT=993
```

### 2. Python Backend Setup (`uv`)

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ./backend
```

### 3. Frontend Setup (`npm`)

```bash
cd frontend
npm install
npm run build
cd ..
```

### 4. Run the Pipeline CLI

Run sync, multimodal extraction, and deterministic detection from the CLI:

```bash
# Cached local sync + extract pending docs + run 4-category detectors
.venv/bin/python scripts/run_pipeline.py

# Fetch incremental changes from the live Portal API first
.venv/bin/python scripts/run_pipeline.py --remote

# Fast deterministic re-detection (skip Gemini extraction; ~0.38s)
.venv/bin/python scripts/run_pipeline.py --skip-extract

# Force re-extraction of all documents
.venv/bin/python scripts/run_pipeline.py --reset-extract
```

Optional mail connectivity check:

```bash
.venv/bin/python scripts/discovery_mail.py --verify
```

### 5. Start Backend & Frontend Servers

Start the FastAPI backend on port `8000`:

```bash
.venv/bin/uvicorn backend.app.api.main:app --host 0.0.0.0 --port 8000
```

Start the Next.js 15 Command Center on port `3000`:

```bash
cd frontend
npm run start
```

Open `http://localhost:3000` (API docs available at `http://localhost:8000/docs`).

### 6. Verification Commands

```bash
# 1. Run unseen-data, checksum-gating, and auto-resolution unit tests
.venv/bin/python -m unittest discover -s backend/tests -v

# 2. Verify cached pipeline execution & case detection counts
.venv/bin/python scripts/run_pipeline.py --skip-extract

# 3. Verify backend health & dashboard endpoints (while uvicorn is running)
curl -s http://localhost:8000/api/health
curl -s http://localhost:8000/api/dashboard | .venv/bin/python -m json.tool

# 4. Verify frontend TypeScript types & production build
cd frontend && npx tsc --noEmit && npm run build
```

---

## Handling Unseen Portal Syncs & Onboarding New Plants

Takt is engineered to operate continuously on unseen portal drops and new manufacturing plants without code edits:

- **SHA-256 Checksum Gating (`portal_sync.py` & `doc_extractor.py`):**
  - `_download_remote_files` calls `GET /api/v1/files`, compares each remote `sha256` against local file hashes and `synced_files.sha256`, and downloads only new or modified files.
  - `_upsert_synced_files` resets `extraction_status = 'pending'` solely for files whose SHA-256 changed, so `extract_priority_documents` never re-pays LLM latency on unchanged documents.
- **Schema-Agnostic Tabular Ingestion (`portal_sync.py`):**
  - Automatically sniffs `;` vs. `,` delimiters and UTF-8/BOM/Latin-1 encodings.
  - Normalizes German SAP headers (`EBELN`, `EBELP`, `LIFNR`, `MATNR`, `MENGE`, `NETPR`, `WAERS`, `GL`/`LO` statuses) alongside English headers (`po_number`, `po_line`, `supplier_id`, `material_id`, `quantity`, `unit_price`) via `_norm_key` and column alias tuples.
  - Parses mixed US (`1,234.56`), European (`1.234,56` / `3,3300`), and date (`MM/DD/YYYY`, `DD.MM.YYYY`, ISO 8601) formats into canonical SQLite types.
- **Auto-Resolution & State Preservation on Sync (`detector.py`):**
  - When `run_detectors` persists refreshed findings (`_persist_cases`), active workflow states in `ACTIVE_PRESERVED_STATUSES` (`emailed`, `awaiting_reply`, `agent_sent`, `reply_received`, `approved`, `resolved`, `dismissed`) keep their status, email drafts, and inbound email evidence.
  - Sent/waiting cases (`agent_sent`, `awaiting_reply`, `emailed`) whose discrepancy disappears in a newer portal sync (e.g., the missing OA arrives or the PO is delivered) automatically transition to `resolved` with an audit entry (`resolved_by_erp_sync`); open cases whose discrepancy disappears are cleared from the active queue.
- **Zero-Code Plant Onboarding (`/api/onboard`):**
  - `GET /api/onboard` and `POST /api/onboard` (wired to `OnboardingModal.tsx` in the UI) let operators configure a new `company_name`, `portal_url`, `portal_token`, and `mail_address` into `workspace_config.json`, log a `workspace_onboarded` audit entry, and optionally trigger an immediate `sync_from_portal` + `run_detectors` run broadcast over SSE (`sync_completed`).
