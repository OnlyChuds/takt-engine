# Acme Pilot — Verified Data & Operational Insights

**Snapshot:** `2026-12-12` (`backend/data/takt.db`: `440` portal files, `913` PO lines, `887` GRs, `20` tables, `114` docs extracted with `0` errors, `278` RAG chunks, `32` cases [`29` active + `3` resolved], `106` live emails [`51` out / `55` in across 5 languages, `18` active threads]).  
**Related:** [README](../README.md) · [Pitch Dossier](PITCH_EMAIL_DISCOVERIES.md) · [Market & Research](MARKET_AND_IMPLEMENTATION_RESEARCH.md) · [Agent Report](AGENT_PERFORMANCE_REPORT.md) · [Plan](PLAN.md) · [Challenge](CHALLENGE.md)

---

## 1. Company, Products & Governance Baseline
- **Company (`company_profile.md`):** Acme Corporation GmbH (HQ Munich; plant `PLT-HAM` in Hamburg, 2 shifts Mon–Fri 06:00–22:00, Sat receiving).
- **Products (`acme/master/products.csv`, `weekly_plan_2026-W51.xlsx`):** `FG-ECP-12` (`9,000`/wk, Line L1, €19.80), `FG-ECP-48` (`24,000`/wk, Lines L2–L3, €26.40), `FG-ECP-HV` (`3,600`/wk, HV cell, €41.90). *Any single missing part stops its line.*
- **Approval & Quality Rules (`approval_policy_PP-07.pdf` + `v3.3`, `org_chart_procurement.pdf`):** PO limits: Buyer `<50k`, Category Lead `<500k`, Head of Procurement `<2M`, CPO `<5M`, CPO+CFO `≥5M`. Dock slots: Plant Manager (`Katrin Jansen` / deputy `Raj Patel`). Air freight: Category Lead `≤€200k`/mo, else CPO. Conditional supplier release: **90 days**; expired → `awaiting_approval`; `PP-07 v3.3` allows **Dr. Maren Vogt + Daniel Okafor** one **60-day retroactive extension** while **Category Lead Castings is vacant** (`Arjun Krishnan` starts `2026-12-14`).

## 2. Supplier Directory & Contract Ground Truth
| ID | Supplier | Country / Lang | Email (`@suppliers.juliansibbing.de`) | Contract & Verified Terms |
|---|---|---|---|---|
| `SUP-0010` | Hwaseong Electronics | KR / `ko` | `sy.kim.hwaseong-electronics@...` | `PC-0010-2022` (`SUP-0010_LTA_2022.pdf`): `FOB Busan`, `NET45`, `$9.80`/`$5.40`, LD `2%/wk` cap `10%` (`12m` window). **Expires `2026-12-31`; renewal amendment due `2026-12-15`.** |
| `SUP-0011` | Boise Semi | US / `en` | `m.ortiz.boise-semi@...` | `PC-0011-2023` (`SUP-0011_Sales_Agreement_2023.pdf`): `EXW Boise`, `NET30`, `60d` written price notice, no LD clause. |
| `SUP-0018` | Pune Diecast Works | IN / `en` | `rohan.d.pune-diecast@...` | `PC-0018-2026` (`SUP-0018_Framework_Supply_Agreement_2026.pdf`): `FOB Nhava Sheva`, `NET30`, calendar-year fixed (`1037 INR`), LD `0.5%/wk` cap `5%`, **conditional release `2026-08-01`**. |
| `SUP-0019` | Dongguan Precision Housings | CN / `zh` | `chen.jie.dg-precision@...` | `PC-0019-2018` (**scanned** `SUP-0019_Supply_Agreement_2018.pdf`): `FOB Yantian`, `NET30`, LD `0.5%/wk` cap `5%`, **§ 5.2: `90d` notice + written mutual agreement**, § 3.2 CNY notice due `30 Nov`. |
| `SUP-0028` | Karton Nowak | PL / `pl` | `a.nowak.karton-nowak@...` | `PC-0028-2021` (**scanned** `SUP-0028_Supply_Agreement_2021.pdf`): `DAP Hamburg`, `NET30`, LD `0.5%/wk` cap `5%`. § 3.2: rush printed labels/leaflets only (`≤50k` in `36h`, `+35%`). |
| `SUP-0029` | Guangzhou ProRotor | CN / `zh` | `lin.hui.prorotor@...` | `PC-0029-2023` (`SUP-0029_Framework_Supply_Agreement_2023.pdf`): `FOB Yantian`, `NET30`, **§ 5 calendar-year price lock**, LD `0.5%/wk` cap `5%`, § 8 Force Majeure includes rare-earth exports (`Jiangxi RareMag` `CMP-MAG-005`). Own codes (`PR-IM-0312`, `PR-RA-2207`, `RM-N42SH-S1804`). |

---

## 3. Reconciled Financial Impact Waterfall (Zero Double-Counting)
| Impact Layer | Verified Value | Canonical Composition |
|---|---|---|
| **Hard Cash + Stock Recovery (`recoverable_eur`)** | **`€820,116.54`** (`€820.1k`) | Strict `price_drift:*` **`€624,937.49`** (`SUP-0029` `€373,703.85` / `2,874,645 CNY`; `SUP-0019` `€200,637.32` / `1,543,364 CNY`; `SUP-0011` `€50,596.32` / `$54,996` strict 60d notice-window breach) + Net `ld_claim:*` **`€163,369.25`** (`SUP-0010` `€148,570.80` / `$161,490` across `40` lines; `SUP-0019` `€7,346.18` / `56,509 CNY` across `22` lines; `SUP-0029` `€6,265.74` / `48,198 CNY` across `14` lines; `SUP-0028` `€1,186.53` across `13` lines) + Scan/AQL stock **`€31,809.80`** (`scan_mismatch:5000413588` `€15,840.00` + `aql_stock:5000413585` `€15,969.80`) |
| **2027 Sourcing Arbitrage (`sourcing_savings_eur`)** | **`€308,830.56/yr`** (`€308.8k/yr`) | `4` `sourcing_award:*` dual-source optimization cases (`CMP-ECP-001/002/003/007`) |
| **Combined Year-1 Hard Value** | **`€1,128,947.10`** (`€1.13M`) | `€820,116.54` + `€308,830.56/yr` |
| **Boise Post-Window Audit + Gross Upside** | **`€461,666`** → **`€1,590,613`** (`€1.59M`) | `€512,262` gross Boise variance (`$560,892` across 139 lines) minus `€50,596.32` strict 60d notice breach (`2d`/`0d` on `Price_list_20250301/0701.xlsx`) |
| **Spend at Risk Governed (`spend_at_risk_eur`)** | **`€10,740,092.70`** | `SUP-0010` Hwaseong LTA (`€10,675,072.80/yr`) + `SUP-0018` Pune `4` blocked POs (`€65,019.90`); excludes `amendment_trap` double-count |

### Verified Operational & ERP Anomalies
1. **Hwaseong Cliff + Stealth Redline (`SUP-0010`):** `PC-0010-2022` § 12 renewal due `2026-12-15` (Tobias Brandt OOO until `2026-12-21`). `SUP-0010_LTA_Amendment_3_redline.pdf` drops LD `2%/10% → 0.5%/5%`, caps H1 2027 at `600k`, adds `FCA Incheon`, and slips in a **§ 4 blanket waiver** erasing `$161,490` (`€148,570.80`) across `40` lines.
2. **Unauthorized Price Hikes & Premature Notice:** `SUP-0019` applied two `+3%` 2026 hikes without 90d notice/agreement (`€200,637.32`) and sent `Price_adjustment_notice_2026-12-11.pdf` (`+6%`, 21d notice vs § 5.2 90d → earliest `2027-03-11`); `SUP-0029` hiked `+4%` mid-year despite § 5 lock (`€373,703.85`, excl. cancelled reversals); `SUP-0011` billed `$54,996` (`€50,596.32`) inside un-elapsed 60d notice windows and clashed `DDP Hamburg` (SAP) vs `EXW Boise` (§ 4.1 OAs).
3. **`10×` Phantom Receiving Scan (`GR 5000413588`, `CMP-ECP-011`):** `20261209_WZ-261208-286.jpg` shows `80.000` crossed out to **`8 000`**, yet SAP booked `80,000` (`EKPO-UEBTK` unlimited overdelivery) — `72,000` phantom pcs (`€15,840`).
4. **Failed-AQL Unrestricted Lot & Pune Deadlock (`SUP-0018`):** `inspection_report_5000413585.pdf` (`1,400` pcs `CMP-ECP-007`, `9/125` leaks, `€15,969.80`) sits unrestricted; Pune's release (`2026-08-01`) expired Oct 30 (`43d/60d` retroactive `PP-07 v3.3` window), blocking 4 POs (`4500318977/986/996`, `4500319002`, `€65,019.90`).
5. **Unordered Caps, Stale Tracker & Schema Split:** `SUP-0019` delivered `78,000` `DG-CAP-040` without PO (`GR 5000413509/3547/3579`); manual tracker (`17` sea rows) missed `30` ERP shipments and discharged port containers (`SHP-2026-04234` resolved, `SHP-2026-04243` `€350,392` active); `legacy_2024-2025H1.csv` uses `;` + German `EBELN`/`MENGE` + comma decimals vs `,`/EN/ISO.
6. **Notices, ECNs, Rare Earths & 2027 Award (`440` Files):** Karton Nowak Poznań shutdown `Dec 12–14` (`CMP-ECP-009` lifted `4.1d → 6.8d` cover after `20261212_WZ-261211-918.jpg`); ProRotor `Lead_time_notice_2026-12-12.pdf` (`CMP-ECP-004` `63d → 77d` from `2027-01-01`); `engineering_change_ECN-2026-118_119.pdf` (`CMP-ECP-003` `Rev. B→C`, `CMP-ECP-011` `Rev. A→B` effective `Dec 14`); `memo_2027_volume_round.docx` + `Quotation_2027_volumes.pdf`; `NEWS-2026-1212-05/06`.

---

## 4. Acme Team Discovery Interviews (`2026-12-11`, `acme-data/discovery_replies.json`)
- **Dr. Maren Vogt (Head of Procurement):** *"Line-down risk first. Give me one page with options and a recommendation."* · *"I pay negotiators to negotiate, not chase confirmations."* · *"Supplier chasers can run, money claims and price disputes need human sign-off."* Demands 1-page Ask/Give brief validated by Felix before CFO/Jonas Lindqvist review.
- **Felix Brunner (Senior Buyer):** *"Most of my week disappears into chasing confirmations and working out whether a date in a PDF actually matches the PO."* Freight invoices went to Finance, hiding Boise EXW/DDP; forbids machine-generated impersonation (*"Seo-yeon would call me within a minute"*) and duplicate data entry.
- **Raj Patel (Logistics Planner):** *"Yes, the carrier is right. The tracker is me on a Tuesday"* (`v38` still pending). Needs carrier ETA, terminal status, container #, free days, and dock slot together.
- **Nils Berger (IT & Systems Lead):** Zero SAP APIs (*"You get the portal, build on that"*); CSVs are nightly batch extracts; `EKPO-UEBTK` lets clerks click past MIGO warnings (*"Sudo, my cat, has better input controls"*); SAP changes require written plant/procurement requests.
- **Clara Weiss (Quality & Compliance):** *"95 days until the audit. Not that I'm counting."* Conditional expiries lack reminders (`Category Lead Castings` vacant, Daniel Okafor overloaded); **hard rule:** *"I will not accept a summary as evidence"* — must link raw document, exact quote/revision, comparison, and named human sign-off.

---

## 5. Live Multi-Turn Email Outcomes (`Waves 1–3` + Posture Lab: `106` Emails)
- **`SUP-0010` Hwaseong + Internal Chain:** Caught Tobias's Dec 21 OOO → escalated to Maren Vogt & Felix Brunner → rebutted Amendment 3 waiver with `40` late lines → **doubled new-term LD (`0.5% → 1%/wk`, `5%` cap)**, **escalated written goodwill credit `$0 → $30,000 → USD 60,000`**, confirmed **H1 `600k` MCB reservation**, and under dual-source squeeze (`EXP5`) unlocked **`80%+` tier (`$9.60/$5.29` vs `$9.80/$5.40`)**.
- **`SUP-0028` Karton Nowak + Nils Berger:** Resolved `PO 4500318981` (`PO 7K21M` road dispatch + `Dec 21` `70k` cartons); clarified § 3.2 rush excludes cartons; **confirmed `80,000 → 8,000` twice in Polish** (arming Nils's MIGO `102`/`101` + `UEBTK` fix); audited our LD schedule (`2` cancelled `po_line 52` reversals + 1 early delivery) and **accepted restated 13-line `€1,190.73` (`€1,186.53` net) settlement**; invoked § 6.2 requiring `Rev. B` artwork before Dec 14 cutover (`EXP6`).
- **`SUP-0019` Dongguan + Raj Patel:** Refuted denial of § 3.2/§ 7 via scanned `PC-0019-2018` quotes → **conceded § 5.2 `90d` lock (`2027-03-11`) across all 55 lines**; projected 5-PO / 10-line container schedule (`551,650` pcs) into `purchase_orders`; triggered `SHP-2026-04243` port pickup (`€350,392`); disclosed Finance invoicing `78k` unordered caps (`Dec 18`); scheduled **Dec 16 LD call**; under Harsh Should-Cost (`EXP2`), **withdrew `+6%` on `CMP-ECP-003` PPS, cut die-cast hikes `+6% → +4.5%`**, and revealed `Rev. C` active since Aug 7 (`87.06 CNY`).
- **`SUP-0029` ProRotor + Raj Patel:** Confirmed rare-earth magnets clear of export blocks; resolved `SHP-2026-04234` (`42k` rotors passed AQL `2/500`, cover `14.6d`); locked **`63d` pre-Dec-31 lead time**; aligned `14/14` LD lines (`48,198 CNY`) + `2,874,645 CNY` price claim for Dec 19 Finance review; under Collaborative Swap (`EXP3`), revealed missing `Rev. C` (`$18k` insert) and **conceded a `50/50` (`-$9,000`) tooling split** at `≥40%` share.
- **`SUP-0018` Pune + Clara & Maren:** Locked Dec 14 8D + Hamburg `100%` rework at Pune's cost; revealed `2026-09-14` PPAP submission; Clara pinpointed `PP-07 v3.3`'s `43d/60d` retroactive window + `§ 6` concession path for Maren + Daniel; quoted **`974.78 INR` (`~€10.72`) at `50%`** (`EXP4`), undercutting Dongguan (`87.06 CNY` = `~€11.32`).
- **`SUP-0011` Boise Semi:** Resolved `PO 4500318972` (`AWB 020-48113304`, `€90,500`); **aligned on updating SAP vendor master `DDP Hamburg → EXW Boise` (§ 4.1)**; isolated `$54,996` (`€50,596.32`) 60d notice-window breach with **Dec 17 audit deadline**; revealed `50%` tier (`$10.65/$5.95` EXW + `~6%` landed, `EXP1`).

---

## 6. Key Technical Learnings Encoded Live (`backend/`)
1. **Binary MIME & Multi-PO Projection (`mail_client.py`, `action_agent.py`):** `_decode_bytes()` handles `charset="binary"`; `po_updates[]` + `Sender Role` project 3–6 line confirmations safely, guarded by `AND supplier_id = ?` and in-batch `message_id` deduplication.
2. **Material-Scope & Reversal-Pair Precision (`detector.py`, `action_agent.py`):** Restricted rush-clause matching (labels ≠ cartons); `_filter_reversed_po_lines` strips `po_line + 50` reversals across `ld_claim`, `price_drift`, `contract_cliff`, and itemized schedules; notice-window schedules scope strictly to in-window lines.
3. **Contract Protection & Guardrails (`doc_extractor.py`, `action_agent.py`, `brief_agent.py`):** Redline amendments never overwrite active `contract_terms`; `AUTOPILOT_FULL_AUTO=0` enforces `autonomy_mode` + `threshold_eur` + `3`-turn limits; bilingual `_sanitize_impersonated_signature` blocks employee impersonation on draft & send; `brief_agent.py` computes financial subtotals deterministically (`compute_portfolio_metrics`) and excludes resolved cases.
