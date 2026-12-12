# Takt — Living Product & Execution Plan
**Brand:** **Takt** (`takt.supply`) — *"Keep the line on Takt. Keep every euro on contract."*  
**Product:** Autonomous Supply & Commercial Ground-Truth Engine (zero hardcoding to Acme; drop-in over nightly ERP exports + supplier folders + real email).

---

## Milestone 0 — Setup, Recon & Customer Discovery (`DONE`)
- [x] `T0.1` Distilled challenge constraints, portal API, personas, and judging pillars in [CHALLENGE.md](CHALLENGE.md).
- [x] `T0.2` Pulled full portal snapshot (`400` files, `46.7 MB`) into `acme-data/`, saved [openapi.json](openapi.json), documented all 14 verified operational fires in [INSIGHTS.md](INSIGHTS.md).
- [x] `T0.3` Established repo rules & architecture guardrails in [GEMINI.md](../GEMINI.md).
- [x] `T0.4` Built reusable Gmail SMTP/IMAP client (`backend/app/comms/mail_client.py`) + discovery CLI (`scripts/discovery_mail.py`), interviewed all 5 Acme staff, and logged replies in [INSIGHTS.md](INSIGHTS.md).
- [x] `T0.5` Verified live Gemini API models on key (`gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite`, `gemini-embedding-001`) and installed `.venv` via `uv`.

---

## Milestone 1 — Ground-Truth Data, Multimodal Extraction & 4-Category Detector (`DONE`)
*Goal: Extract-Once, Query-Fast foundation on real `acme-data/` with zero hardcoding and <2s cached re-runs.*

- [x] `T1.1` **Canonical SQLite + Hybrid RAG Store & Async Gemini Client**
  - `backend/app/store/db.py`: SQLite WAL (`backend/data/takt.db`), canonical ERP/master/contract/policy/case/thread/audit tables, FTS5 + 768-dim `numpy` cosine `hybrid_search()`.
  - `backend/app/extract/gemini_client.py`: Async `httpx` client with `inlineData` PDF/image multimodal support, automatic `429`/`503`/timeout fallback, JSON parsing, and `gemini-embedding-001`.
- [x] `T1.2` **Checksum-Gated Portal Sync + Multimodal/Multilingual Extractor** *(Subagent A)*
  - `backend/app/sync/portal_sync.py`: SHA-256 incremental sync (`GET /api/v1/files` or local mirror), generic delimiter/encoding/decimal/date normalization, German/English column alias mapping.
  - `backend/app/extract/doc_extractor.py`: Checksum-gated Gemini extraction (`Semaphore(4)`) over contracts (text + scanned), policies, org chart, multilingual notices (PDF + XLSX), inspection reports, priority receiving scans (handling multi-line tables & European thousands dots `80.000` + handwritten cross-outs), and active order confirmations, plus 768-dim Hybrid RAG chunk indexing.
- [x] `T1.3` **Deterministic 4-Category Detector & Pipeline CLI** *(Subagent B)*
  - `backend/app/detect/detector.py`: Pure SQL/Python math (no hardcoded IDs/names) producing `line_stop_risk`, `execution_gap`, `commercial_leakage`, and `erp_governance` cases with Clara-grade verbatim evidence, ranked options, and policy keys.
  - `scripts/run_pipeline.py`: End-to-end CLI (`--remote`, `--skip-extract`, `--reset-extract`).
- [x] `T1.4` **Live Verification & Plan Review**
  - Initial Milestone 1 baseline verified against `acme-data/` (`400` files, `82` priority docs, `24` cases, **0.38s** cached re-run); subsequently scaled cleanly on Dec 12 portal syncs to **`440` portal files** (`913` PO lines, `887` GRs, `20` SQLite tables), **`114` priority docs extracted (`0` errors)**, **`278` Hybrid RAG chunks**, and **`32` precision cases** (`13` `commercial_leakage`, `6` `erp_governance`, `7` `execution_gap`, `6` `line_stop_risk`).

---

## Milestone 2 — Unified Multilingual Email-Loop Agent & FastAPI REST/SSE (`DONE`)
*Goal: Agents actually read, decide, send real emails to suppliers/owners, ingest replies, and update live risk state.*

- [x] `T2.1` **Policy-Governed Action Agent & Maren's 1-Page Executive Brief**
  - `backend/app/agents/action_agent.py`: Unified Email-Loop Agent reading `policies` (`auto_act` vs `human_approve`), generating bilingual/English drafts via `suppliers.preferred_language` + Hybrid RAG; sends real emails via `MailClient`; ingests IMAP replies (`In-Reply-To`/`References`/`[Ref:]`/PO/supplier fallback), projects confirmed dates into `purchase_orders`, and re-runs `run_detectors`.
  - `backend/app/agents/brief_agent.py`: Maren's 1-page decision brief (Line-Down First ranked options + recommendation, then hard `recoverable_eur` vs `spend_at_risk_eur`) with `brief_cache.json`.
- [x] `T2.2` **FastAPI REST + SSE + Evidence File Server**
  - `backend/app/api/main.py` & `backend/app/api/routes.py`: **21** routes covering `/api/health`, `/api/dashboard`, `/api/cases`, `/api/cases/{id}/draft|approve|status`, `/api/agents/run-autopilot`, `/api/mail/poll`, `/api/sync`, `/api/brief`, `/api/policies`, `/api/search`, `/api/files/raw` & `/api/files/preview` (traversal-guarded inline raw + `.csv`/`.xlsx`/`.docx`/`.json` previewer), `/api/onboard`, and `/api/events` (SSE via `EventBus` + `asyncio.Lock` write safety).
- [x] `T2.3` **Live E2E Email & API Verification + Supervisor Review**
  - Verified all FastAPI endpoints, `GET /api/brief`, `/api/files/raw`, and live supplier email loops:
    - **Autopilot (`overdue_notice:SUP-0019`):** Sent bilingual `en+zh` to Dongguan Precision; ingested Chen Jie's pushback denying § 3.2 & § 7 of scanned `PC-0019-2018` (`reply_received`).
    - **1-Click Approved (`missing_oa:SUP-0028:4500318981`):** Sent bilingual `en+pl` to Karton Nowak; ingested Agnieszka Nowak's Polish reply confirming dispatch (`PO 7K21M`, ETA `2026-12-12`, unaffected by Dec 12–14 shutdown → `resolved`).

---

## Milestone 3 — Takt High-Taste Next.js UI & Launch Film Readiness (`DONE`)
*Goal: Linear/industrial-precision 3-view UI + zero-mockup live footage for "The €1M Lie Inside SAP".*

- [x] `T3.1` **Next.js + Tailwind Scaffold & Design System (`frontend/`)**
  - Obsidian industrial-precision aesthetic (`#090B0F` / `#0F131A` / `JetBrains Mono` tabular numerals), typed API contract (`src/lib/types.ts`, `src/lib/api.ts`), live SSE hook (`GET /api/events`).
- [x] `T3.2` **View 1 & 2: Unified Action Inbox + Split-Screen Case Workbench** *(Subagent A)*
  - `PriorityQueue.tsx`, `CaseWorkbench.tsx` (SAP vs. Ground-Truth banner, ranked options, live bilingual email threads + parsed commitments, editable draft & 1-click approval, audit trail), and `EvidenceViewer.tsx` (Clara-grade verbatim quotes + inline zoomable scan lightbox & PDF iframe via `/api/files/raw`).
- [x] `T3.3` **View 3: Maren's 1-Page Executive Brief + Live Policy Toggles + Customer Onboarding** *(Subagent B)*
  - `TopBar.tsx`, `ExecutiveBriefView.tsx` (Line-Down First priorities + ERP vs. True Cover table), `PolicyGuardrailsView.tsx` (live `auto_act` ↔ `human_approve` toggles), `ClauseSearchModal.tsx` (`⌘K` Hybrid RAG), and `OnboardingModal.tsx` (generic plant onboarding).
- [x] `T3.4` **Full Live E2E Smoke Test & Supervisor Audit**
  - `npx tsc --noEmit` + `npm run build` passed (`0` errors, `127 kB` first load); Supervising Reviewer passed Zero-Hardcoding, Full-Stack Contract, and UX Integrity; FastAPI (`8000`) & Next.js (`3000`) live and returning HTTP 200.

---

## Milestone 4 — Architecture README, Option B Financial-Grade UI & Unseen-Sync Hardening (`DONE`)
*Goal: Publication-grade docs, calm Ramp/Mercury/Attio light-mode UX, and resilient handling of future unseen portal syncs.*

- [x] `T4.1` **Architecture README & Mermaid Diagram (`README.md`)**
  - Complete system architecture Mermaid diagram, module guide, latency architecture, setup/run commands, and unseen-data resilience guide.
- [x] `T4.2` **Option B UI Redesign (`frontend/src/`)**
  - Refactored to Ramp/Mercury/Attio light-mode precision (`#F8F9FA` canvas, `#FFFFFF` flat hairline surfaces, `Plus Jakarta Sans` + `JetBrains Mono`, slim 52px `TopBar` + `⋯` menu, collapsible `EvidenceViewer`, stable `useRef` SSE, `Extracted Commitment` thread cards, zero AI-slop/dark-mode leftovers). `npm run build` passed (`0` errors).
- [x] `T4.3` **Unseen-Data Edge-Case Hardening & Offline Test Suite (`backend/tests/test_unseen_sync.py`)**
  - Fixed non-`SUP-` / lowercase supplier folder parsing in `portal_sync.py`, blank `mode` / unknown currency handling in `detector.py`, non-dict extraction guard in `doc_extractor.py`, and added automatic `resolved_by_erp_sync` transitions for `agent_sent`/`awaiting_reply` cases cleared by newer ERP syncs. Expanded into a `34/34` passing suite (`test_unseen_sync.py`, `test_signature_guardrail.py`, `test_api_and_guardrails.py`).

---

## Milestone 5 — Jury Bar-Breaker & Autonomous Escalation Hardening (`2026-12-12 afternoon`, `DONE`)
*Goal: Reconcile Wave 2/3 live negotiations, generalize ECN & sourcing-award detectors, enforce strict policy/security guardrails, and lock zero-double-counting Executive Brief math.*

- [x] `T5.1` **Wave 2 & Wave 3 Live Negotiations (`106` Emails)**
  - Reached **`106` live emails** (`51` outbound, `55` inbound across 5 languages, `18` active threads, `3` resolved cases) across `440` synced portal files (`913` PO lines, `887` GRs, `114` extracted docs, `278` RAG chunks, `32` total cases: `29` active + `3` resolved).
  - Secured verified concessions: Hwaseong `$60,000` written goodwill credit (escalated `$0 → $30,000 → $60,000`) + doubled `1%/wk` LD + H1 `600k` MCB reservation; Karton Nowak 13-line `€1,190.73` (`€1,186.53`) LD settlement + `PO 4500318981` resolved; Dongguan § 5.2 concession + `+6%` PPS hike withdrawn + die-cast cut `+6% → +4.5%` + Dec 16 LD call; ProRotor `63d` pre-Dec-31 lead time + `50/50` (`-$9,000`) ECN Rev. C tooling split; Boise `DDP Hamburg → EXW Boise` SAP alignment.
- [x] `T5.2` **Generic ECN, Amendment Trap, Lead-Time Shock & Sourcing-Award Detectors**
  - Generalized `amendment_trap` (stealth LD/waiver redlines), `lead_time_shock` (supplier lead-time expansions), `ecn_compliance` (`.pdf` ECN cutoffs on open POs), and `sourcing_award` (`.docx` volume rules + multi-supplier quotes surfacing **`€308,830.56/yr`** dual-source savings across `4` cases) with zero Acme hardcoding.
  - Excluded `status='cancelled'` ERP reversal lines (`po_line + 50`) in `ld_claim` (`SUP-0010`: `40` lines / `$161,490`; `SUP-0028`: `13` lines / `€1,186.53`) and scoped notice-window `price_drift` strictly to un-elapsed breach lines (`SUP-0011`: `$54,996` / `€50,596.32` strict breach vs. `€461,666` post-window audit).
- [x] `T5.3` **Policy Enforcement, Guardrails & Inline Previews**
  - Enforced policy `autonomy_mode` (`auto_act` vs. `human_approve`) + `threshold_eur` gates across outbound workflows, plus anti-impersonation, signature, and prompt-injection guardrails (`test_signature_guardrail.py`).
  - Added `/api/files/preview` for inline `.csv`, `.xlsx`, `.docx`, and `.json` previews alongside `/api/files/raw` (**`21` API endpoints** total).
  - Locked deterministic Executive Brief waterfall math (zero double-counting): **`€820,116.54`** (`€820.1k`) hard recovery + **`€308,830.56/yr`** sourcing savings = **`€1,128,947.10`** (`€1.13M`) Year-1 value (`€1,590,613` gross commercial upside), **`€10,740,092.70`** spend at risk (`SUP-0010` + `SUP-0018`, excluding `amendment_trap` double-count), and **`€970,808.32`** active line-stop exposure (`4` distinct active at-risk parts).
  - Verified **`34/34`** tests passing (`test_unseen_sync.py`, `test_signature_guardrail.py`, `test_api_and_guardrails.py`).

---

## Iteration & Architecture Log
- *2026-12-11 (Milestone 0 → 1):* Verified `gemini-3-flash-preview` uses thinking tokens on short `maxOutputTokens` budgets, so `gemini_client.py` enforces `max_output_tokens >= 2048` and filters `thought` parts cleanly.
- *2026-12-11 (Milestone 1 → 2):*
  - Live testing on `acme-data/` uncovered two real-world scan quirks: European thousands dots (`80.000`, `15.300`, `68.687`) and multi-line delivery notes (`WZ-261010-209`, `WZ-261027-427`). Fixed via verbatim raw string extraction + `_parse_scan_qty` + per-line GR matching, eliminating 18 false positives and yielding 24 exact cases.
  - Note for `T2.1`: When polling IMAP (`suppliers.juliansibbing.de`), ignore already-logged discovery replies (`acme-data/discovery_replies.json` Message-IDs) and match supplier/owner replies strictly by `In-Reply-To` / `References` / case ID so agent state remains clean. Also serve raw files from `acme-data/` safely (path-traversal guarded) in `T2.2` so Clara's side-by-side Evidence Viewer displays original PDFs & delivery scans in the UI.
- *2026-12-11 (Milestone 2 → 3 — Supervisor Audit + Live Email Findings):*
  - **Supervisor fixes applied:** Split `recoverable_eur` (**€1,280,248.05** true hard recovery + phantom/AQL stock valuation) from `spend_at_risk_eur` (**€10,547,740.55** renewal cliff + blocked POs); aligned `active_threads` across `/api/dashboard` and `/api/brief`; replaced 3 hardcoded `source_file` strings in `detector.py` with live DB `source_file` values so zero `/api/files/raw` clicks 404; removed SAP-only `4500\d{6}` / `.acme@` / `"Dr. Maren Vogt"` hardcodes in `action_agent.py`; preserved LLM drafts on `open` cases; added `asyncio.Lock` on mutating endpoints; projected confirmed reply dates into `purchase_orders` + triggered `run_detectors`.
  - **Live supplier replies insight:** Dongguan (`SUP-0019`) denied § 3.2 & § 7 of scanned contract `PC-0019-2018` (`reply_received`), creating a killer demo moment in the UI where the Evidence Drawer shows the scanned contract + red company stamp refuting their claim; Karton Nowak (`SUP-0028`) replied in pure Polish confirming truck dispatch (`PO 7K21M`, ETA `2026-12-12`) and Takt resolved the case automatically.
  - **Milestone 3 UI contract:** Make sure the Evidence Drawer renders inline `<img>` for `.jpg`/`.png` scans and `<iframe src="/api/files/raw?path=...">` for `.pdf` contracts/reports so Clara's "never trust a summary" requirement shines visually!
- *2026-12-11 (Milestone 3 Complete — Final Supervisor Audit):*
  - Supervisor verified zero Acme hardcoding in `frontend/src/`, 100% API contract alignment across all FastAPI endpoints, and live rendering on `http://localhost:3000` (`HTTP 200`) + `http://localhost:8000`.
- *2026-12-12 (Milestone 5 Complete — Jury Bar-Breaker Reconciliation):*
  - Verified **`440`** portal files synced, **`114`** extracted docs (`0` errors), **`278`** Hybrid RAG chunks, **`32`** cases (`29` active + `3` resolved), **`106`** live emails (`51` outbound / `55` inbound across 5 languages, `18` active threads), **`21`** API endpoints (including `/api/files/preview`), and **`34/34`** unit/guardrail tests passing. Reconciled waterfall: **`€820,116.54`** hard recovery + **`€308,830.56/yr`** sourcing optimization = **`€1,128,947.10`** Year-1 value (`€1,590,613` gross upside), **`€10,740,092.70`** spend at risk, and **`€970,808.32`** active line-stop exposure.
- *2026-12-11 (Milestone 4 — Option B Redesign, Unseen-Sync Audit & Further-Out Plan):*
  - Verified live portal (`GET /api/v1/files`) still mirrors `400` files (`0` added/removed/changed since kickoff).
  - **What happens when upcoming unseen portal syncs land:** (1) `portal_sync.py` diffs SHA-256 checksums and downloads only new/changed files, replacing tabular tables cleanly without duplicates; (2) `doc_extractor.py` runs Gemini extraction ONLY on newly added/modified priority documents (`extraction_status='pending'`); (3) `detector.py` recalculates metrics while preserving `reply_received`/`approved`/`resolved`/`dismissed` threads and automatically transitioning stale `agent_sent` cases to `resolved` (`resolved_by_erp_sync`) if the ERP/OA discrepancy was fixed; (4) `EventBus` pushes `sync_completed` over SSE to refresh the Option B UI live.
  - **Further-out plan (until Saturday 23:59 freeze):** (a) Click `Sync Portal` periodically in the UI as scheduled portal updates arrive to validate new unseen events in real time; (b) optionally record 1–2 additional live supplier threads (e.g., Hwaseong renewal + LD leverage, Boise EXW/DDP clash) via 1-Click Approve; (c) capture live screen footage of the light-mode Ramp/Mercury UI + shoot *"The €1M Lie Inside SAP"* launch film.
