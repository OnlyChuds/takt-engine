# Takt

> **Keep the line on Takt. Keep every euro on contract.**

**Takt** is an **Autonomous Supply & Commercial Ground-Truth Engine** for discrete manufacturers. It reconciles nightly ERP exports, handwritten dock receiving scans, carrier trackers, and multilingual contracts/notices, then runs policy-governed bilingual email loops that project verified commitments back into ERP state—without hardcoding customer parts, suppliers, or schemas.

[![Watch the Takt demo (3:50)](docs/takt-demo.jpg)](#video-demo)

---

## Quickstart

**Prerequisites:** Python `3.11+`, [`uv`](https://docs.astral.sh/uv/), and Node.js `20+`.

```bash
# 1. Configure credentials
cp .env.example .env

# 2. Install backend & frontend
uv venv .venv
uv pip install --python .venv/bin/python -e ./backend
cd frontend && npm install && npm run build && cd ..

# 3. Run sync -> extraction -> deterministic detection
.venv/bin/python scripts/run_pipeline.py                # local snapshot + pending docs
.venv/bin/python scripts/run_pipeline.py --remote       # pull incremental Portal API changes first
.venv/bin/python scripts/run_pipeline.py --skip-extract # fast deterministic re-run (~0.38s)

# 4. Start backend (port 8000) & frontend (port 3000)
.venv/bin/uvicorn backend.app.api.main:app --host 0.0.0.0 --port 8000
cd frontend && npm run start
```

Open **`http://localhost:3000`** for the Command Center UI and **`http://localhost:8000/docs`** for FastAPI Swagger docs.

**Verify everything:**

```bash
PYTHONPATH=. .venv/bin/python -m unittest discover -s backend/tests -v   # 63 tests
cd frontend && npx tsc --noEmit && npm run build                         # TypeScript & production build
.venv/bin/python scripts/discovery_mail.py --verify                      # Optional SMTP/IMAP check
```

---

## Video demo

https://github.com/user-attachments/assets/0cff2b9f-c323-4cfa-9513-f419e0cb8145

[Download the full-resolution demo](https://raw.githubusercontent.com/OnlyChuds/takt-engine/main/docs/takt-demo.mp4) (1080p MP4, 3:50)

---

## Architecture

![Takt System Architecture](docs/architecture.svg)

- **Extract-Once, Query-Fast:** [`portal_sync.py`](backend/app/sync/portal_sync.py) gates downloads and [`doc_extractor.py`](backend/app/extract/doc_extractor.py) extraction by SHA-256 checksum (`Semaphore(4)` concurrency). Cached deterministic re-runs execute in **~0.38s**.
- **Deterministic First, LLM Second:** Stock cover, BOM math, price deltas, liquidated damages, and portfolio KPIs run deterministically in [`detector.py`](backend/app/detect/detector.py) and [`metrics.py`](backend/app/store/metrics.py). Gemini (`gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`, `gemini-embedding-001`) handles multimodal extraction, Hybrid RAG embeddings, bilingual drafting, reply parsing, and brief narrative.
- **Verbatim Grounding:** Every case persists `source_file`, `locator`, `erp_value`, `doc_value`, `verbatim_quote` (in original language), and `confidence`, rendered inline in the UI alongside a full `audit_log`.
- **Unseen-Sync & Schema-Agnostic:** Sniffs `;` / `,` / `\t` delimiters and UTF-8/Latin-1 encodings; maps German SAP (`EBELN`, `MENGE`, `NETPR`, `WAERS`) and English headers; normalizes mixed EU/US numbers and dates; preserves active threads and automatically resolves cleared cases (`resolved_by_erp_sync`) across portal drops.

---

## Capabilities

### Deterministic Detection (`18` Case Types)

| Category | Case Prefixes | Coverage |
|---|---|---|
| **Line-Stop Risk** (`line_stop_risk`) | `line_stop:`, `tracker_stale:`, `lead_time_shock:` | True vs. ERP stock cover, lagging logistics trackers, lead-time expansions |
| **ERP Governance** (`erp_governance`) | `scan_mismatch:`, `aql_stock:`, `unordered_gr:`, `governance_block:`, `ecn_compliance:` | Handwritten scan vs. GR mismatches, failed-AQL unrestricted lots, unordered receipts, expired `PP-07` releases, unconfirmed ECN revisions |
| **Execution Gap** (`execution_gap`) | `missing_oa:`, `incoterm_clash:`, `delivery_slip:`, `overdue_notice:` | Missing order confirmations, `DDP` vs. `EXW` clashes, open PO slips, overdue shutdown notices |
| **Commercial Leakage** (`commercial_leakage`) | `contract_cliff:`, `amendment_trap:`, `price_notice:`, `price_drift:`, `ld_claim:`, `sourcing_award:` | Expiring LTAs, stealth redline waivers/cuts, premature/unauthorized price hikes, notice-window breaches, claimable LD (excluding cancelled reversals), dual-source savings |

### Autonomous Action & Guardrails

- **Background Loops ([`main.py`](backend/app/api/main.py)):** Continuously polls IMAP `INBOX` + Spam/Junk (default `10s`), runs eligible `auto_act` actions with SMTP cooldowns, syncs remote portal drops (`300s`), and runs a `15s` local evidence review loop ([`reviews.py`](backend/app/agents/reviews.py), [`progress.py`](backend/app/agents/progress.py)).
- **Closed-Loop PO Projection ([`action_agent.py`](backend/app/agents/action_agent.py), [`confirmations.py`](backend/app/detect/confirmations.py)):** Parses multilingual replies (`en`, `de`, `zh`, `ko`, `pl`), deduplicates `Message-ID`s, projects verified delivery dates onto exact `(supplier_id, po_number, po_line)` rows, and replays updates across re-syncs.
- **Safety & Governance ([`resolution.py`](backend/app/agents/resolution.py), [`followups.py`](backend/app/agents/followups.py), [`recipients.py`](backend/app/comms/recipients.py)):** Enforces 7 live-editable policies (`auto_act` vs. `human_approve`, `threshold_eur` caps), anti-impersonation signature stripping, pre-send OOO escalation, `do_not_contact` / `do_not_resend` holds, local-time deadline follow-ups, simulation cutoffs, and audit URL query redaction.
- **Verified Documents & Brief ([`documents.py`](backend/app/agents/documents.py), [`brief_agent.py`](backend/app/agents/brief_agent.py)):** Generates formula-safe `.xlsx` schedules and `.pdf` decision/settlement briefs archived in `case_documents`, plus a Line-Down-First 1-Page Executive Brief with shared dashboard KPI parity.

---

## Command Center UI

Next.js 15 + React 19 + Tailwind CSS with built-in `/api/*` and SSE `/api/events` reverse proxy (`BACKEND_INTERNAL_URL`):

- **Inbox:** Clickable 4-card KPI strip, severity-sorted queue, ERP vs. ground-truth diff, live bilingual threads & parsed commitments, draft composer, archived `.xlsx`/`.pdf` previewer, inline scan/PDF/CSV/XLSX/DOCX viewer, and audit log.
- **Agents:** Live agent pipeline topology, outbound/inbound email animations, queue eligibility & hold status, and Autopilot toggle.
- **Brief:** Line-Down-First 1-Page Executive Brief with Ask/Give cards, validation owners, and commercial recovery breakdown.
- **Policies:** Live `auto_act` / `human_approve`, `threshold_eur`, and enablement controls for all 7 policies.
- **Global:** `⌘K` Hybrid RAG clause search and zero-code **Connect Plant** onboarding modal.

---

## Data Store & API (`22` Tables · `24` Endpoints)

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

---

## Environment Variables

Core credentials live in `.env` (copy from [`.env.example`](.env.example)):

| Variable | Purpose | Default / Example |
|---|---|---|
| `PORTAL_BASE_URL`, `PORTAL_TOKEN` | Supplier Portal API URL & Bearer token | `https://your-portal-host.example` |
| `GEMINI_API_KEY` | Gemini Developer API key | *(required for extraction/drafting/brief)* |
| `GEMINI_FAST_MODEL`, `GEMINI_REASONING_MODEL`, `GEMINI_FALLBACK_MODEL`, `GEMINI_EMBED_MODEL` | Gemini model selection | `gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`, `gemini-embedding-001` |
| `MAIL_ADDRESS`, `MAIL_APP_PASSWORD`, `MAIL_SENDER_NAME` | Registered Portal Mail Sender & credentials | `Takt Supply Desk` |
| `SMTP_HOST` / `SMTP_PORT`, `IMAP_HOST` / `IMAP_PORT` | Outbound SMTP & inbound IMAP SSL endpoints | `smtp.gmail.com:465`, `imap.gmail.com:993` |
| `TAKT_DB_PATH`, `TAKT_DATA_DIR` | Override SQLite DB & local data directory | `backend/data/takt.db`, `acme-data` |
| `AUTOPILOT_CONTINUOUS`, `MAIL_POLL_INTERVAL_SECONDS`, `PORTAL_SYNC_INTERVAL_SECONDS` | Background Autopilot, IMAP (`0` disables), and portal sync (`0` disables) intervals | `1`, `10`, `300` |
| `AUTOPILOT_SEND_DELAY_SECONDS`, `SMTP_COOLDOWN_SECONDS`, `MAIL_INBOUND_FILTER` | Outbound throttle delay, 4xx cooldown, and optional IMAP `FROM` filter | `2.5`, `300`, *(unset)* |
| `BACKEND_INTERNAL_URL` | Upstream FastAPI URL for Next.js `/api/*` & SSE proxy | `http://127.0.0.1:8000` |

---

## Repository Layout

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

---

## Docs

- [GEMINI.md](GEMINI.md) — Engineering & zero-hardcoding guardrails
- [docs/architecture.svg](docs/architecture.svg) — System diagram
- [docs/CHALLENGE.md](docs/CHALLENGE.md) — Scope, personas & judging criteria
- [docs/INSIGHTS.md](docs/INSIGHTS.md) — Pilot anomalies, contracts & live email learnings
- [docs/AGENT_PERFORMANCE_REPORT.md](docs/AGENT_PERFORMANCE_REPORT.md) — Live system health & email KPIs
- [docs/PITCH_EMAIL_DISCOVERIES.md](docs/PITCH_EMAIL_DISCOVERIES.md) — Executive pitch dossier
- [docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md](docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md) — Competitive & research benchmark
- [docs/PLAN.md](docs/PLAN.md) — Milestone log
- [docs/openapi.json](docs/openapi.json) — Portal OpenAPI 3.1 spec
