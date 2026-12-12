# Takt

> **Keep the line on Takt. Keep every euro on contract.**

**Takt** is an **Autonomous Supply & Commercial Ground-Truth Engine** for discrete manufacturers. It reconciles messy nightly ERP exports, handwritten dock receiving scans, carrier trackers, and multilingual supplier contracts/notices in multiple languages—preventing assembly line-stops and recovering contractual leakage without hardcoding customer schemas or requiring SAP APIs.

---

## Live Pilot Scorecard (Verified Against `backend/data/takt.db`)

| Metric | Verified Live Figure | Breakdown / Notes |
|---|---|---|
| **Synced & Extracted Corpus** | **`440`** portal files · **`114`** docs (`0` errors) | `913` PO lines, `887` GRs, `20` SQLite tables, **`278`** Hybrid RAG chunks |
| **Cases & Line-Stop Risk** | **`32`** cases (`29` active + `3` resolved) | `13` `commercial_leakage`, `6` `erp_governance`, `7` `execution_gap`, `6` `line_stop_risk`; `4` distinct active at-risk parts (**`€970,808.32`** exposure) |
| **Autonomous Email Loop** | **`106`** live emails (`51` out / `55` in) | `5` languages (`en`, `de`, `zh`, `ko`, `pl`), **`18`** active threads, **`3`** resolved cases (`€238,785.60`), **`41`** commitments, **`21`** PO updates projected |
| **Hard Cash + Stock Recovery** | **`€820,116.54`** (`€820.1k`) | Strict `price_drift:*` **`€624,937.49`** (`SUP-0029` `€373,703.85`, `SUP-0019` `€200,637.32`, `SUP-0011` `€50,596.32` 60d breach) + Net `ld_claim:*` **`€163,369.25`** (`SUP-0010` `€148,570.80` / `$161,490` across `40` lines, `SUP-0019` `€7,346.18` / `22` lines, `SUP-0029` `€6,265.74` / `14` lines, `SUP-0028` `€1,186.53` / `13` lines) + ERP/AQL stock **`€31,809.80`** (`€15,840.00` + `€15,969.80`) |
| **2027 Sourcing Arbitrage** | **`€308,830.56/yr`** (`€308.8k/yr`) | `4` `sourcing_award:*` dual-source optimization cases (`CMP-ECP-001/002/003/007`) |
| **Combined Year-1 Value** | **`€1,128,947.10`** (`€1.13M`) | `€820,116.54` hard recovery + `€308,830.56/yr` sourcing savings (**`€1,590,613`** / **`€1.59M`** gross upside incl. **`€461,666`** Boise post-window audit) |
| **Spend at Risk Governed** | **`€10,740,092.70`** | `SUP-0010` Hwaseong LTA cliff (`€10,675,072.80/yr`) + `SUP-0018` Pune `4` blocked POs (`€65,019.90`; excludes `amendment_trap` double-count) |
| **Live Concessions Won** | **`$60,000`** credit + **`€1.19k`** LD + **`-$9k`** tooling | Hwaseong `$60k` goodwill + `1%/wk` (`5%` cap) LD + `600k` H1 MCBs; Karton Nowak `13`-line `€1,190.73` (`€1,186.53`) LD + `PO 4500318981` resolved; Dongguan § 5.2 + `+6%` PPS withdrawn + die-cast `+6% → +4.5%`; ProRotor `63d` pre-Dec-31 + `-$9k` tooling split; Boise `DDP → EXW` SAP alignment |
| **API & Test Verification** | **`21`** API routes · **`34/34`** tests passing | `test_unseen_sync.py`, `test_signature_guardrail.py`, `test_api_and_guardrails.py` |

---

## What Takt Does & System Architecture

![Takt System Architecture](docs/architecture.svg)

1. **Line-Stop Prevention (`line_stop_risk`)** — Recomputes true days of stock cover from BOM demand, handwritten delivery-note corrections, AQL failures, terminal discharges (`tracker_stale`), shutdown notices, and `lead_time_shock` expansions.
2. **ERP Governance & Stock Integrity (`erp_governance`)** — Surfaces expired conditional supplier releases (`PP-07` retroactive windows), failed-AQL unrestricted lots, unordered deliveries, and unconfirmed open-PO revision cutoffs (`ecn_compliance`).
3. **Execution Gap Resolution (`execution_gap`)** — Catches unconfirmed POs (`missing_oa`), schedule slips (`delivery_slip`), Incoterm mismatches (`incoterm_clash`), and lagging logistics trackers.
4. **Commercial Leakage Recovery (`commercial_leakage`)** — Audits non-reversed POs against scanned/digital contracts for liquidated damages (`ld_claim`), unauthorized/notice-window price hikes (`price_drift`), stealth redline waivers (`amendment_trap`), and dual-source allocation savings (`sourcing_award`).
5. **Closed-Loop Bilingual Action & Policy Guardrails** — Runs policy-governed (`autonomy_mode`, `threshold_eur`, turn-capped, non-impersonating) SMTP/IMAP loops across 5 languages, projects confirmed multi-PO schedules directly into `purchase_orders` (`supplier_id`-isolated), and powers a deterministic 1-Page Executive Brief.

### Core Engineering Principles
- **Extract-Once, Query-Fast:** Checksum-gated (`sha256`) Gemini multimodal extraction (`Semaphore(4)`) runs asynchronously on sync; deterministic re-detection runs in **~0.38s**.
- **Deterministic First, LLM Second:** Exact math and KPI parity (`backend/app/store/metrics.py`, `detect/detector.py`) stay in Python/SQL; Gemini handles native VLM extraction, 768-dim Hybrid RAG embeddings (`\w{2,}` Unicode FTS5 + cosine), bilingual drafting, reply parsing, and brief narrative.
- **Clara-Grade Proof & Unseen Generalization:** Every claim persists `source_file`, `locator`, `verbatim_quote`, and `confidence`, rendered inline via `/api/files/raw` (scans/PDFs) and `/api/files/preview` (`.csv`/`.xlsx`/`.docx`/`.json`). Unseen portals use header-based CSV/XLSX inference, mixed locale parsing (`3,3300` / `10,000` / `1.234,56`), German SAP aliases (`EBELN`/`MENGE`), and `/api/onboard` pre-flight validation + extraction.

---

## Documentation Index

| Document | Scope & Contents |
|---|---|
| [GEMINI.md](GEMINI.md) | Repo guardrails, zero-hardcoding rules, module boundaries, and Gemini model constraints |
| [docs/CHALLENGE.md](docs/CHALLENGE.md) | Hackathon rules, portal API spec, Acme personas, deliverables, and judging criteria |
| [docs/INSIGHTS.md](docs/INSIGHTS.md) | Verified Acme anomalies, contract baseline, stakeholder interviews, Wave 1–3 outcomes & technical learnings |
| [docs/PITCH_EMAIL_DISCOVERIES.md](docs/PITCH_EMAIL_DISCOVERIES.md) | Executive cheat sheet, negotiation arcs, Launch Film beats, DACH Tier-2/3 + PE wedge, and cited sources |
| [docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md](docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md) | Competitive benchmark (`Lio`, `Tacto`, `Didero`, `Pactum`, OEMs), hackathon/OSS repos, and academic ML/OR papers |
| [docs/AGENT_PERFORMANCE_REPORT.md](docs/AGENT_PERFORMANCE_REPORT.md) | Live `/api/dashboard` telemetry snapshot, email loop outcomes, and verification summary |
| [docs/PLAN.md](docs/PLAN.md) | Milestones 0–5 delivery tracker and architecture iteration log |
| [docs/openapi.json](docs/openapi.json) | Raw OpenAPI 3.1 specification for the Supplier Portal API |

---

## Repository Layout

```text
.
├── backend/
│   ├── pyproject.toml                  # Python 3.11+ package manifest
│   ├── data/                           # Local SQLite WAL DB (takt.db) & brief_cache.json (gitignored)
│   └── app/
│       ├── sync/portal_sync.py         # SHA-256 sync, German/EN SAP & header-inferred CSV/XLSX loader
│       ├── extract/                    # gemini_client.py (x-goog-api-key header, fallback) & doc_extractor.py
│       ├── store/                      # db.py (20 tables, Hybrid RAG), metrics.py (KPI parity), events.py (SSE)
│       ├── detect/detector.py          # Deterministic 4-category reconciliation & reversal filtering
│       ├── agents/                     # action_agent.py (policy/guardrail email loop) & brief_agent.py
│       ├── comms/mail_client.py        # SMTP_SSL + IMAP4_SSL MIME threading
│       └── api/                        # main.py & routes.py (21 REST, SSE, raw/preview, /api/onboard)
│   └── tests/                          # 34/34 tests: test_unseen_sync.py, test_signature_guardrail.py, test_api_and_guardrails.py
├── frontend/src/
│   ├── app/                            # Next.js 15 command center (page.tsx, layout.tsx, /api/events SSE proxy)
│   ├── components/                     # TopBar, PriorityQueue, CaseWorkbench, EvidenceViewer, AgentTopologyView, ExecutiveBriefView, PolicyGuardrailsView, ClauseSearchModal, OnboardingModal
│   └── lib/                            # api.ts, types.ts, format.ts
├── docs/                               # Specs, insights, pitch dossier, market/academic research, architecture.svg
└── scripts/                            # run_pipeline.py, discovery_mail.py, generate_architecture_svg.py
```

---

## Quickstart & Verification

```bash
# 1. Configure secrets & Python/Node toolchains
cp .env.example .env
uv venv .venv && uv pip install --python .venv/bin/python -e ./backend
cd frontend && npm install && npm run build && cd ..

# 2. Run pipeline (--remote for live portal sync, --skip-extract for ~0.38s cached re-run)
.venv/bin/python scripts/run_pipeline.py --skip-extract

# 3. Start backend (:8000) and frontend (:3000)
AUTOPILOT_CONTINUOUS=0 .venv/bin/uvicorn backend.app.api.main:app --host 0.0.0.0 --port 8000
cd frontend && npm run start -- -p 3000

# 4. Run full verification suite
.venv/bin/python -m unittest discover -s backend/tests -v   # 34/34 passing
cd frontend && npx tsc --noEmit && npm run build           # 0 errors
curl -s http://127.0.0.1:8000/api/health
```
