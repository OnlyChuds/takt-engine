# Takt — Living Product & Execution Plan

**Brand:** **Takt** (`takt.supply`) — *"Keep the line on Takt. Keep every euro on contract."*  
**Related:** [README](../README.md) · [GEMINI](../GEMINI.md) · [Challenge](CHALLENGE.md) · [Insights](INSIGHTS.md) · [Pitch Dossier](PITCH_EMAIL_DISCOVERIES.md) · [Research](MARKET_AND_IMPLEMENTATION_RESEARCH.md) · [Agent Report](AGENT_PERFORMANCE_REPORT.md)

---

## Completed Milestones (`0 → 5`)

### Milestone 0 — Setup, Recon & Customer Discovery (`DONE`)
- Distilled constraints & personas in [CHALLENGE.md](CHALLENGE.md) and guardrails in [GEMINI.md](../GEMINI.md); saved [openapi.json](openapi.json).
- Pulled initial portal snapshot (`400` files) into read-only `acme-data/`, verified Gemini models (`gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`, `gemini-embedding-001`), built `mail_client.py` + `discovery_mail.py`, and interviewed all 5 Acme staff (`discovery_replies.json`).

### Milestone 1 — Ground-Truth Extraction & 4-Category Detector (`DONE`)
- Built `db.py` (SQLite WAL, 20 tables, FTS5 + 768-dim Hybrid RAG), `gemini_client.py` (async fallback), `portal_sync.py` (SHA-256 sync, German/EN SAP schemas, locale parsing), `doc_extractor.py` (scans, contracts, inspection PDFs, notices, OAs), and `detector.py` (deterministic 4-category reconciliation in **~0.38s** cached re-runs).

### Milestone 2 — Multilingual Email Agent, Brief & FastAPI (`DONE`)
- Built `action_agent.py` (bilingual `en/de/zh/ko/pl` drafting, SMTP/IMAP threading, live `po_updates[]` projection into `purchase_orders`, OOO/redirect escalation) and `brief_agent.py` (Line-Down-First 1-Page Executive Brief).
- Exposed FastAPI REST/SSE/raw file server (`main.py`, `routes.py`) and verified real live supplier concessions & auto-resolutions.

### Milestone 3 & 4 — Light-Mode Financial Command Center & Unseen-Sync Hardening (`DONE`)
- Shipped Next.js 15 + React 19 + Tailwind Option B UI (`#F8F9FA` / `#FFFFFF`, `Plus Jakarta Sans` + `JetBrains Mono`, `TopBar`, `PriorityQueue`, `CaseWorkbench`, `EvidenceViewer` lightbox + PDF iframe, `ExecutiveBriefView`, `PolicyGuardrailsView`, `AgentTopologyView`, `⌘K` Hybrid RAG search, `OnboardingModal`, stable SSE).
- Hardened unseen-sync resilience (`test_unseen_sync.py`), `resolved_by_erp_sync` auto-closure, and automated [architecture.svg](architecture.svg) generation (`scripts/generate_architecture_svg.py`).

### Milestone 5 — Wave 2/3 Scaling, Generic Detectors & Jury Bar-Breaker Hardening (`2026-12-12`, `DONE`)
- **Live Sync & Negotiations:** Scaled cleanly to **`440` portal files**, **`114` docs extracted (`0` errors)**, **`278` RAG chunks**, **`32` cases** (`29` active + `3` resolved), and **`106` live emails** (`51` out / `55` in, `18` active threads, `41` commitments, `21` PO updates) securing Hwaseong `$60,000` credit + `1%/wk` LD + `600k` MCBs, Karton Nowak `13`-line `€1,190.73` (`€1,186.53`) LD settlement, Dongguan § 5.2 + `+6%` PPS hike withdrawal + die-cast `+6% → +4.5%`, ProRotor `63d` lead time + `-$9,000` tooling split, and Boise `DDP → EXW` SAP alignment.
- **Generic ECN & Sourcing Arbitrage:** Added `amendment_trap`, `lead_time_shock`, `ecn_compliance`, `.docx` parsing, and `sourcing_award` (`€308,830.56/yr` across `4` parts), excluded cancelled ERP reversals across `ld_claim`/`price_drift`/`contract_cliff`, and scoped notice-window breaches cleanly.
- **Jury Bar-Breaker Fixes:**
  - Enforced `policies.autonomy_mode` (`AUTOPILOT_FULL_AUTO=0`), `threshold_eur`, `3`-turn caps, `supplier_id` PO-update isolation, and anti-impersonation sanitization (`test_signature_guardrail.py`).
  - Moved Gemini keys to `x-goog-api-key` headers, wired vector embeddings + Unicode `\w{2,}` FTS5 Hybrid RAG, added unseen CSV/XLSX header inference + US thousands parsing (`10,000`), and upgraded `/api/onboard` pre-flight validation + extraction.
  - Created `backend/app/store/metrics.py` ensuring **100% deterministic KPI parity** across `/api/dashboard`, `/api/brief`, and Python-overwritten brief breakdowns (`€820,116.54` recoverable, `€308,830.56/yr` sourcing, `€10,740,092.70` spend at risk, `4` active at-risk parts, `€970,808.32` active exposure).
  - Added `/api/files/preview` (**`21` API endpoints** total), eliminated UI 404s on `email:` evidence, promoted live threads above the fold, fixed `AgentTopologyView` port/feed alignment, and verified **`34/34` tests** + `npm run build` (`0` errors).

---

## Verification Baseline (`2026-12-12`)
```bash
.venv/bin/python -m unittest discover -s backend/tests -v   # 34/34 OK (0.89s)
.venv/bin/python scripts/run_pipeline.py --skip-extract     # 440 files, 114 docs, 278 chunks, 0.37s
cd frontend && npx tsc --noEmit && npm run build            # 0 errors
```
