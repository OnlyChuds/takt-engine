# Takt — Verified Pitch, Email Discoveries & Competitive Dossier

**Snapshot (`2026-12-12`):** `5` Acme interviews (`discovery_replies.json`) + **`106` live SMTP/IMAP emails** (`51` out / `55` in across `5` languages, `18` active threads, `3` resolved = `€238.8k`, `41` commitments, `21` PO updates) · **`32` cases** across **`440` portal files** (`913` PO lines, `887` GRs, `114` docs extracted with `0` errors, `278` RAG chunks, `21` API endpoints, `34/34` tests).  
**Related:** [README](../README.md) · [Insights](INSIGHTS.md) · [Market & Academic Research](MARKET_AND_IMPLEMENTATION_RESEARCH.md) · [Agent Report](AGENT_PERFORMANCE_REPORT.md) · [Plan](PLAN.md) · [Challenge](CHALLENGE.md)

---

## 1. Executive Pitch Cheat Sheet (6 Verified Moments)

1. **`€10.68M/yr` Contract Cliff Rescued From an Out-of-Office Inbox (`2026-12-11 21:45 CET`)**
   - `PC-0010-2022` (Hwaseong Electronics, 70% of MCB supply, **`€10,675,072.80/yr`**; `€10,740,092.70` total spend governed with Pune) requires renewal by **`2026-12-15`**. Owner **Tobias Brandt** auto-replied *"OOO until Dec 21, no forwarding"*—returning 6 days late. Takt escalated within 22 minutes to **Dr. Maren Vogt** and **Felix Brunner**, generating a 1-page Ask/Give brief.
2. **Catching a `$161.5K` Redline Waiver Trap → `$60,000` Goodwill + Doubled Penalties (`2026-12-12`)**
   - `SUP-0010_LTA_Amendment_3_redline.pdf` cut future LD (`2%/10% → 0.5%/5%`), capped H1 at `600k`, and slipped in a § 4 waiver erasing **`$161,490` (`€148,570.80`)** across `40` non-reversed late lines. Takt pushed back in `en + ko` citing line-level PO evidence: **Seo-yeon Kim** doubled proposed LD (`0.5% → 1%/wk`), escalated written goodwill credit **`$0 → $30,000 → $60,000`**, confirmed `600k` H1 reservation, and under dual-source squeeze unlocked an `80%+` discount tier (`$9.60/$5.29`).
3. **Refuting Scanned 2018 Denial & Rolling Back Price Hikes (`SUP-0019` Dongguan)**
   - **Chen Jie** denied § 3.2/§ 7 existed in `PC-0019-2018`. Takt quoted verbatim clauses from the scanned PDF, won § 5.2 concession (`90d` lock until `2027-03-11` across `55` lines), and under Harsh Should-Cost pressure (`NEWS-2026-1212-05` `+4%` ADC12 + ProRotor benchmark) forced Dongguan to **withdraw `+6%` on `CMP-ECP-003` PPS impellers, cut die-cast hikes `+6% → +4.5%`**, and book a Dec 16 LD call.
4. **`10×` Phantom Stock (`80,000` vs. `8,000`) & Polish 13-Line LD Settlement (`SUP-0028` Karton Nowak)**
   - Vision OCR on `20261209_WZ-261208-286.jpg` caught `80.000` crossed out to `8 000` vs SAP's `80,000` (`EKPO-UEBTK` unlimited overdelivery; `72k` phantom units, `€15,840`). **Agnieszka Nowak** confirmed `8,000` twice in Polish, resolved `PO 4500318981` (`PO 7K21M`), **accepted the restated 13-line `€1,190.73` (`€1,186.53` net) LD settlement**, and IT Lead **Nils Berger** supplied the MIGO `102/101` + `UEBTK` removal steps.
5. **`€1.13M` Hard Year-1 Value (`€820.1k` Recovery + `€308.8k/yr` Sourcing Arbitrage) & `€1.59M` Gross Upside**
   - Deterministic SQL/Python math (zero double-counting) reconciles **`€820,116.54`** enforceable recovery (`€624,937.49` strict `price_drift` + `€163,369.25` net `ld_claim` across `89` lines + `€31,809.80` stock/AQL) + **`€308,830.56/yr`** 2027 sourcing savings (`4` parts) = **`€1,128,947.10`** Year-1 value, plus `€461,666` Boise audit (**`€1,590,613`** gross), ProRotor **`63d` lead time + `50/50` (`-$9,000`) tooling split**, and Boise **`DDP → EXW`** SAP alignment.
6. **Unblocking `€65k` Castings POs Before a 95-Day Audit Clock (`SUP-0018` Pune Diecast)**
   - Flagged `1,400` failed-AQL pcs (`GR 5000413585`, `€15,969.80`) sitting unrestricted + expired release blocking `4` POs (`€65,019.90`). Coordinated **Rohan Deshmukh** (Dec 14 8D + Hamburg `100%` rework), **Clara Weiss** (*"95 days until the audit"*), and **Dr. Maren Vogt** through `PP-07 v3.3`'s `60d` retroactive window (`43d/60d` elapsed) without waiting for the vacant Category Lead.

---

## 2. Customer Discovery Insights & Live Campaign Outcomes

### 5 Acme Staff Interviews (`2026-12-11`, `discovery_replies.json`)
| Stakeholder | Verbatim Anchor Quote | Product Architecture Dictated |
|---|---|---|
| **Dr. Maren Vogt** (Head of Proc.) | *"line-down risk first... i pay negotiators to negotiate, not chase confirmations... money claims need human sign-off."* | `line_stop_risk`-first ranking, `policies` (`auto_act` vs `human_approve` + `threshold_eur`), 1-Page Ask/Give Brief |
| **Felix Brunner** (Senior Buyer) | *"Most of my week disappears into chasing confirmations... Seo-yeon would call me within a minute if a machine wrote something odd in my name."* | Bilingual OA-to-PO comparison, `key_account_chase` review gate, anti-impersonation guardrail, live `po_updates[]` projection |
| **Raj Patel** (Logistics Planner) | *"Yes, the carrier is right. The tracker is me on a Tuesday."* | `tracker_stale:*` (`shipments` vs manual Excel), container/cargo/cover unified card (`SHP-2026-04243` `€350,392`) |
| **Nils Berger** (IT & Systems Lead) | *"There is no API or webhook... Sudo, my cat, has better input controls... corrections need a written request."* | Zero-API SHA-256 portal sync, `scan_mismatch` / `aql_stock` detectors, written `sap_correction` workflow |
| **Clara Weiss** (Quality Manager) | *"95 days until the audit... I will not accept a summary as evidence."* | Inline `source_file` + `locator` + original-language `verbatim_quote` + lightbox + `/api/files/preview` |

### Summary of Wave 1–3 & Posture Lab Concessions (`106` Emails, `5` Languages)
- **`SUP-0010` Hwaseong (`ko`):** `$60,000` written goodwill credit, `1%/wk` LD (`5%` cap), `600k` H1 MCBs, `80%+` discount tier (`$9.60/$5.29` via `EXP5`), full PO ETA schedule (`4500318945/46/59/73/91`).
- **`SUP-0028` Karton Nowak (`pl`):** `missing_oa:4500318981` auto-resolved (`€8,400`), `8,000` qty twice-confirmed, restated 13-line `€1,190.73` (`€1,186.53`) LD settlement accepted, § 6.2 `Rev. B` artwork gate caught (`EXP6`).
- **`SUP-0019` Dongguan (`zh`):** § 5.2 conceded (`2027-03-11`), `+6%` PPS hike withdrawn & die-cast cut `+6% → +4.5%` (`EXP2`), `551,650`-pc container schedule projected, Dec 16 LD call & Dec 18 unordered cap clearing set, `SHP-2026-04243` pickup triggered.
- **`SUP-0029` ProRotor (`zh`):** `SHP-2026-04234` resolved (`€139,885` → `14.6d` cover), `63d` pre-Dec-31 lead time locked, `14/14` LD lines aligned (`Dec 19`), `50/50` (`-$9,000`) ECN Rev. C tooling split (`EXP3`).
- **`SUP-0018` Pune (`en`):** Dec 14 8D + Hamburg rework, `PP-07 v3.3` `43d/60d` retroactive path aligned, `974.78 INR` (`~€10.72` @ `50%`) beats Dongguan (`87.06 CNY` = `~€11.32`) (`EXP4`).
- **`SUP-0011` Boise (`en`):** `PO 4500318972` resolved (`AWB 020-48113304`, `€90,500`), **`DDP → EXW` SAP alignment agreed**, `$54,996` (`€50,596.32`) 60d notice-window claim set for Dec 17 audit, `50%` EXW quote captured (`EXP1`).

---

## 3. Reconciled Impact Waterfall & Launch Film Beats ("The €1M Lie Inside SAP")

| Reconciled Portfolio Layer | Live Value | Exact Composition |
|---|---|---|
| **Hard Cash + Stock Recovery (`recoverable_eur`)** | **`€820,116.54`** (`€820.1k`) | Strict `price_drift` **`€624,937.49`** + Net `ld_claim` **`€163,369.25`** (`89` lines) + Scan/AQL **`€31,809.80`** |
| **2027 Sourcing Arbitrage (`sourcing_savings_eur`)** | **`€308,830.56/yr`** (`€308.8k/yr`) | `4` `sourcing_award:*` cases (`CMP-ECP-001/002/003/007`) → **`€1,128,947.10` (`€1.13M`) Year-1 value** |
| **Gross Upside + Spend Governed** | **`€1,590,613`** (`€1.59M`) / **`€10.74M`** | Adds `€461,666` Boise post-window audit; `€10,740,092.70` spend governed (`SUP-0010` + `SUP-0018`); `4` active line-stop parts (`€970,808.32`) |

1. **Beat 1 — What SAP Claims:** Quiet green spreadsheets (`147d` cover on `CMP-ECP-011`, `913` PO lines, `v37` Excel tracker). Nobody joins the dots.
2. **Beat 2 — Five Staff Interviews:** Nils (*"Sudo, my cat"*), Felix (Finance freight silos), Raj (*"tracker is me on a Tuesday"*), Clara (*"95 days until audit"*), Maren (*"line-down risk first"*).
3. **Beat 3 — Multimodal Exposé:** Zero-API sync of `440` files exposes `80.000 → 8 000` typo, `9/125` leaking AQL lots, and **`€1.13M` Year-1 value (`€1.59M` gross)**.
4. **Beat 4 — OOO Cliff & Polish Fix:** Agnieszka resolves carton shortage in Polish (`PO 7K21M`); Tobias's Dec 21 OOO triggers instant escalation of the `€10.68M/yr` cliff to Maren.
5. **Beat 5 — Ground-Truth Pushback Across 4 Countries:** Scanned PDF quotes force Dongguan § 5.2 concession; `Price_list` timestamps pin Boise's `$54,996` 60d breach; Polish invoice proof locks SAP fix.
6. **Beat 6 — Redline Trap, Posture Negotiation & `$60K` Turnaround:** Catching § 4 waiver + `PP-07 v3.3` + ECN/sourcing arbitrage (`€308.8k/yr`) turns a `0.5%` trap into **`$60,000` cash credit + `1%/wk` LD + `-$9k` tooling split + `+6%` PPS withdrawal**.
7. **Beat 7 — Close:** Real SQL/VLM ground truth + `106` live multilingual emails + policy-gated human approvals = **`€1.13M` Year-1 value (`€1.59M` gross)** and running assembly lines.

---

## 4. Winning Startup Business Model (`Option A + B + C Moat`)

> **One Sharp Pitch Thesis:** *"Over half (`54%`) of German industry still runs SAP ECC ahead of the Dec 31, 2027 cliff with zero clean APIs, stalling Ariba, Coupa, Celonis, and Lio for 6–18 months. **Takt** deploys in 48 hours over nightly CSVs and email for **DACH Auto Tier-2/3 plants (€30M–€250M)** at **`€48k–€72k/yr`** (or `€24k + 10%–12%` Year-1 cash recovery), scales across **PE industrial roll-ups (`€150k–€350k+ ACV`)**, and wins on **Physical-to-Contractual Ground Truth**."*

- **Consistent Unit Economics & Payback:** **`<30-day` payback on Year-1 cash recovery** (Hwaseong's **`$60,000`** live goodwill credit alone covers our `€48k–€60k` Year-1 SaaS license on Day 1); **`2–4 month` payback on pure recurring operational SaaS savings**; **`78%–82%` gross margin**.
- **Research & Competitive Validation (see [Market & Research](MARKET_AND_IMPLEMENTATION_RESEARCH.md)):**
  - **vs. Lio (\$30M a16z), Pactum (>\$100M), Tacto (>€55M), Didero (~\$37M):** Horizontal procurement agents orchestrate PR-to-PO/intake or portal RFQs over mature APIs. Takt owns the **Zero-IT factory floor & contractual ground-truth gap** (handwritten MIGO scans, AQL holds, ECN cutoffs, verbatim IATF audit trails).
  - **Academic Validation:** **`OG-Narrator`** (*ACL 2024*, `26.7% → 88.9%` deal rate) & **Neurosymbolic IE** (`arXiv:2512.09666`) prove our *Deterministic Math First, LLM Narration Second* pattern; **Fraunhofer IAIS** (`92.71%` VLM vs `64.03%` text) justifies native scan/PDF vision; **MIT/Harvard "Agent Bullwhip"** (`arXiv:2605.17036`) & **`NegotiationArena`** (`+20%` bluff swing) explain why enforced `threshold_eur`, turn caps, `should-cost` market feeds, and `human_approve` gates are mandatory.

### Secondary Verticals & GTM Comparison
| Segment / Motion | DACH / EU Footprint | Entry ACV / Payback | Strategic Role |
|---|---|---|---|
| **DACH Auto Tier-2/3** *(Lead Wedge)* | **2,500–3,000+** DACH / **3,000+** CLEPA (`$15k–$22k/min` OEM downtime, IATF 16949) | **€48k–€72k/yr** (`<30d` cash / `2–4 mo` SaaS) | Primary Wedge (48h Zero-IT Shadow ERP) |
| **PE Industrial Roll-Ups** | `70%–74%` buyouts add-on driven; multi-ERP (`SAP/proALPHA/abas/PSI`) | **€150k–€350k+ ACV** (`<2 wks`, `130%–150% NRR`) | Scale Multiplier (10–30 plants Week 1) |
| **MedTech & IVD (`ISO 13485`)** | **37k–38k** EU firms (`>30%` DACH; EU MDR €300k–€500k/product) | **€36k–€72k/yr** (`<3–6 mo`) | Vertical #2 (Clara's Rule audit lock-in) |
| **Precision Machinery & Aero/Def** | **9k–10k+** VDMA/Swissmem/FMTI + **3k–4k** ASD (`€800B` ReArm) | **€24k–€120k/yr** (`<3–6 mo`) | Long-tail TAM & high-ACV rare-earth wedge |

---

## 5. Sources Index
- **Pilot & Telemetry:** `acme-data/discovery_replies.json`, `backend/data/takt.db`, [INSIGHTS.md](INSIGHTS.md), [AGENT_PERFORMANCE_REPORT.md](AGENT_PERFORMANCE_REPORT.md), [PLAN.md](PLAN.md).
- **Market & Academic Proof:** [MARKET_AND_IMPLEMENTATION_RESEARCH.md](MARKET_AND_IMPLEMENTATION_RESEARCH.md) — DSAG (`54%` ECC), Siemens Senseye (`$15k–$22k/min`, `$2.3M/hr`), WorldCC (`9%–11%` leakage), APQC (`12%–20%` PO/invoice exceptions), Lio (`lio.ai`), Tacto (`tacto.ai`), Didero (`techcrunch.com`), Pactum (`pactum.com`), Prewave/Celonis/Coupa, plus `OG-Narrator`, Fraunhofer `arXiv:2509.04469`, MIT/Harvard `arXiv:2605.17036`, and Cambridge `arXiv:2601.09680`.
