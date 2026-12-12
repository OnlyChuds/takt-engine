# GEMINI.md — Repo Guide & Agent Operating Rules

Read this file and [docs/INSIGHTS.md](docs/INSIGHTS.md) before designing, coding, or making product decisions.

## 1. Context & Key Reference Files
- [README.md](README.md) — Architecture, Live Pilot Scorecard, API routes, quickstart, and docs index.
- [docs/CHALLENGE.md](docs/CHALLENGE.md) — Hackathon rules, constraints, portal API, Acme team personas, deliverables, and judging criteria.
- [docs/INSIGHTS.md](docs/INSIGHTS.md) — Verified data anomalies, contract terms, financial waterfall, stakeholder interviews, and live email learnings. **Keep updated as replies or portal drops arrive.**
- [docs/PITCH_EMAIL_DISCOVERIES.md](docs/PITCH_EMAIL_DISCOVERIES.md) — Executive pitch dossier, launch film beats, live concessions, and DACH Auto Tier-2/3 + PE GTM thesis.
- [docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md](docs/MARKET_AND_IMPLEMENTATION_RESEARCH.md) — Competitive benchmark (`Lio`, `Tacto`, `Didero`, `Pactum`, OEMs), open-source/hackathon builds, and academic ML/OR citations.
- [docs/AGENT_PERFORMANCE_REPORT.md](docs/AGENT_PERFORMANCE_REPORT.md) — Live system health, case breakdown, and autonomous email KPI snapshot.
- [docs/PLAN.md](docs/PLAN.md) — Completed Milestones 0–5 & iteration log.
- [docs/openapi.json](docs/openapi.json) — Raw OpenAPI 3.1 spec for the Supplier Portal API.
- `acme-data/` — Immutable local snapshot of portal data (`files_manifest.json` tracks SHA-256 checksums). **Never edit files inside it.**

## 2. Hard Hackathon Constraints (Never Violate)
1. **Agents must do real work:** AI reads, decides, and acts (emails suppliers, reconciles multimodal docs, triggers approvals/updates). A static dashboard is not enough.
2. **Zero hardcoding to Acme:** Acme is Pilot Customer #1, not the product. Never hardcode Acme part IDs, supplier names, column names, contract clauses, or anomalies into business logic or UI.
3. **Real product, no mockups:** Every metric, discrepancy, document citation, and SMTP/IMAP email thread must run live on real customer data.
4. **Confidentiality & Secrets:** Never commit `.env`, `archive.zip`, `acme-data/`, or `backend/data/` (all gitignored). Never leak portal tokens or Acme data outside the team.
5. **Email sender rule:** Suppliers and Acme staff only reply to addresses registered in Portal **Settings → Mail Senders**.

## 3. Repository Layout
```text
.
├── GEMINI.md             # Agent operating guide
├── README.md             # Project overview, scorecard, architecture & quickstart
├── .env.example / .env   # Template & local secrets (gitignored)
├── acme-data/            # Immutable raw portal mirror (gitignored)
├── docs/                 # architecture.svg, CHALLENGE.md, INSIGHTS.md, PITCH_EMAIL_DISCOVERIES.md, MARKET_AND_IMPLEMENTATION_RESEARCH.md, AGENT_PERFORMANCE_REPORT.md, PLAN.md, openapi.json
├── backend/              # FastAPI API, sync, extract, store/metrics, detect, agents, comms, tests (34/34)
├── frontend/             # Next.js 15 Action Inbox / Agent Command Center UI
└── scripts/              # Reusable CLI/dev utilities (run_pipeline.py, discovery_mail.py, generate_architecture_svg.py)
```

## 4. Architecture & Latency Principles
- **Extract-Once, Query-Fast:** Run checksum-gated ingestion and multimodal extraction *asynchronously on sync*, not on UI click. Persist typed fields in canonical SQL (`takt.db`); use Hybrid RAG (`FTS5` + 768-dim `gemini-embedding-001`) for unstructured contracts, policies, and threads.
- **Deterministic First, LLM Second:** Keep all stock cover, BOM, price-delta, liquidated-damage, and portfolio KPI math (`backend/app/store/metrics.py`, `detect/detector.py`) 100% deterministic in Python/SQL; scope Gemini to extraction, embeddings, bilingual drafting, reply parsing, and executive narrative.
- **Source Grounding Everywhere:** Persist `source_file`, `locator`, `verbatim_quote`, `confidence`, and `trace` on every extracted record, anomaly, and action.
- **Policy-Driven Guardrails:** Enforce `policies.autonomy_mode` (`auto_act` vs. `human_approve`), `threshold_eur` caps, turn limits, and anti-impersonation sanitization in code/data—never bypass in production.

## 5. Portal API & Data Quirks
- Auth: `Authorization: Bearer $PORTAL_TOKEN`; incremental sync via `GET /api/v1/files` (`sha256`) → `GET /api/v1/files/{path}`.
- Files vary across delimiters (`;`, `,`), encodings (`utf-8-sig`), number formats (`3,3300`, `10,000`, `80.000`), dates (`MM/DD/YYYY` vs ISO), languages (`en`, `de`, `pl`, `zh`, `ko`), handwritten scans, and `.docx`/`.xlsx`/`.pdf`/`.json` artifacts. Timezone: `Europe/Berlin`.

## 6. Agent Hygiene Rules
- Keep backend module boundaries strictly separated (`sync`, `extract`, `store`, `detect`, `agents`, `comms`, `api`).
- Never leave throwaway scripts in the repo root; put utilities in `scripts/`.
- Verify backend edits with `.venv/bin/python -m unittest discover -s backend/tests -v` and live endpoint checks.
