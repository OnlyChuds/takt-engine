# GEMINI.md — Repo Guide & Agent Operating Rules

Read this file and [docs/INSIGHTS.md](docs/INSIGHTS.md) before designing, coding, or making product decisions.

## 1. Context & Key Reference Files
- `docs/CHALLENGE.md` — Hackathon rules, constraints, portal API, Acme team personas, deliverables, and judging criteria.
- `docs/INSIGHTS.md` — Verified data anomalies, contract terms, financial bleed, and customer/supplier interview findings. **Keep this updated whenever new interview replies or data discoveries arrive.**
- `docs/PLAN.md` — Living milestone & implementation roadmap.
- `docs/openapi.json` — Raw OpenAPI 3.1 spec for the Acme Supplier Portal API.
- `acme-data/` — Local extracted snapshot of the portal data (`files_manifest.json` tracks SHA-256 checksums). **Treat `acme-data/` as read-only raw input; never edit files inside it.**

## 2. Hard Hackathon Constraints (Never Violate)
1. **Agents must do real work:** AI reads, decides, and acts (e.g., emails suppliers, reconciles multimodal docs, triggers approvals/updates). A static dashboard on top of a spreadsheet is not enough.
2. **Zero hardcoding to Acme:** Acme is Pilot Customer #1, not the product. Never hardcode Acme's part IDs, supplier names, column names, contract clauses, or anomalies into business logic. Everything must generalize to unseen live syncs and new manufacturers.
3. **Real product, no mockups:** Every demo metric, discrepancy, document citation, and email thread must run live on real customer data.
4. **Confidentiality & Secrets:** Never commit `.env`, `archive.zip`, or `acme-data/` (all gitignored). Never leak portal tokens or Acme data outside the team.
5. **Email sender rule:** Suppliers and Acme staff only reply to email addresses registered in Portal **Settings → Mail Senders**.

## 3. Target Repository Layout (Grow Into This Cleanly)
```text
.
├── GEMINI.md             # This agent operating guide
├── README.md             # Project overview, architecture & quickstart
├── .env.example          # Template for required credentials
├── .env                  # PORTAL_BASE_URL, PORTAL_TOKEN, LLM/email keys (gitignored)
├── acme-data/            # Immutable raw portal mirror (gitignored)
├── docs/                 # Architecture diagram, specs, insights, plans
│   ├── architecture.svg
│   ├── CHALLENGE.md
│   ├── INSIGHTS.md
│   ├── PLAN.md
│   └── openapi.json
├── backend/              # FastAPI API, sync worker, extraction, canonical DB, agents
│   ├── app/
│   │   ├── sync/         # Checksum-gated portal sync + schema mapper
│   │   ├── extract/      # Multimodal/multilingual PDF/image/XLSX structured extraction
│   │   ├── store/        # Canonical SQL tables + selective Hybrid RAG index
│   │   ├── detect/       # Deterministic reconciliation & risk/leakage detectors
│   │   ├── agents/       # Action agents (chasing, negotiation, governance, triage)
│   │   ├── comms/        # Outbound/inbound email loop + thread state tracking
│   │   └── api/          # REST + SSE endpoints for frontend
│   └── tests/            # Unit & integration tests
├── frontend/             # Next.js Action Inbox / Agent Command Center UI
└── scripts/              # Reusable CLI/dev utilities (sync, seed, inspect)
```

## 4. Architecture & Latency Principles
- **Extract-Once, Query-Fast:** Run checksum-gated ingestion and multimodal structured extraction *asynchronously on sync/event*, not on UI click. Store typed fields in canonical SQL; reserve Hybrid RAG (FTS + embeddings) for unstructured contract clauses, policies, and email threads.
- **Deterministic First, LLM Second:** Use SQL/Python for exact math (stock run-out, price deltas, liquidated damages, missing confirmations). Reserve fast models for extraction/parsing and reasoning models for complex decisions/negotiations.
- **Source Grounding Everywhere:** Every extracted record, flagged anomaly, and agent action must persist `source_file`, `locator` (page/row/field), `confidence`, and `trace` so the UI shows verifiable proof.
- **Policy-Driven Guardrails:** Autonomy thresholds (auto-act vs. 1-click human approval) must be stored as customer-configurable policy data, not hardcoded conditionals.

## 5. Portal API & Data Quirks to Remember
- Auth header: `Authorization: Bearer $PORTAL_TOKEN`.
- Incremental sync: poll `GET /api/v1/files` and compare `sha256` before downloading `GET /api/v1/files/{path}`.
- Files intentionally vary in delimiters (`;`, `,`), encodings (`utf-8-sig`), number formats (`3,3300`), date formats (`MM/DD/YYYY` vs ISO), languages (`en`, `de`, `pl`, `zh`, `ko`), and scan quality (handwritten corrections on delivery notes, scanned contracts).
- Timezone: `Europe/Berlin` (ISO 8601 with offset).

## 6. Agent Hygiene Rules
- Before editing code, inspect existing modules and keep responsibilities strictly separated (`sync`, `extract`, `store`, `detect`, `agents`, `comms`, `api`).
- Do not create throwaway scripts in the repo root; put reusable utilities in `scripts/`.
- Verify every backend change with tests or live endpoint checks against real `acme-data/` records.
