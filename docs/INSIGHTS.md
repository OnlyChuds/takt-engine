# Acme Pilot — Verified Data & Operational Insights
**Snapshot date:** `2026-12-11` · **Source:** `acme-data/` (`400` files: `79` under `acme/`, `321` under `suppliers/`)

> Keep this file updated as Acme team interviews, supplier replies, and new portal syncs reveal new facts. Every claim must cite its source file/record.

---

## 1. Company & Supply Chain Baseline
- **Company:** Acme Corporation GmbH (HQ Munich; 1 assembly plant `PLT-HAM` in Hamburg, 2 shifts Mon–Fri 06:00–22:00, receiving also Sat).
- **Products (`acme/master/products.csv`, `acme/context/weekly_plan_2026-W51.xlsx`):**
  - `FG-ECP-12` (12V, 80W): `9,000`/wk (`1,800`/day), Line L1, std cost €19.80
  - `FG-ECP-48` (48V, 400W): `24,000`/wk (`4,800`/day), Lines L2–L3, std cost €26.40
  - `FG-ECP-HV` (400/800V, 1kW): `3,600`/wk (`720`/day), HV cell, std cost €41.90
  - *Rule:* Any single missing part stops the line that uses it (`company_profile.md`).
- **Governance (`acme/context/approval_policy_PP-07.pdf`, `org_chart_procurement.pdf`):**
  - PO approval limits (EUR): Buyer `<50k`, Category Lead `<500k`, Head of Procurement `<2M`, CPO `<5M`, CPO+CFO `≥5M`.
  - Receiving dock slot: released by Plant Manager (`Katrin Jansen`, deputy `Raj Patel`).
  - Unplanned air freight: Category Lead up to `€200k`/month/category; above requires CPO.
  - Conditional supplier release: **max 90 days**; expired → POs held in `awaiting_approval`; extendable once by max 90 days in writing jointly by **Category Lead + Supplier Quality Lead** (`Daniel Okafor`). Exceptions require **Head of Procurement** (`Dr. Maren Vogt`).
  - **Org gap:** **Category Lead Castings** left in summer 2026 — position is **vacant** (`TBD`).

## 2. Supplier Directory & Contract Terms
| ID | Supplier | Country / Lang | Email | Contract & Key Terms |
|---|---|---|---|---|
| `SUP-0010` | Hwaseong Electronics | KR / `ko` | `sy.kim.hwaseong-electronics@suppliers.juliansibbing.de` | `PC-0010-2022` (`SUP-0010_LTA_2022.pdf`): `FOB Busan`, `NET45`, fixed prices (`$9.80`/`$5.40`), LD `2%/wk` cap `10%` (12m claim window). **Expires `2026-12-31`; renewal amendment due `2026-12-15`.** |
| `SUP-0011` | Boise Semi | US / `en` | `m.ortiz.boise-semi@suppliers.juliansibbing.de` | `PC-0011-2023` (`SUP-0011_Sales_Agreement_2023.pdf`): `EXW Boise`, `NET30`, price revision with `60d` written notice, no LD clause. |
| `SUP-0018` | Pune Diecast Works | IN / `en` | `rohan.d.pune-diecast@suppliers.juliansibbing.de` | `PC-0018-2026` (`SUP-0018_Framework_Supply_Agreement_2026.pdf`): `FOB Nhava Sheva`, `NET30`, prices fixed for calendar year (`1037 INR`), LD `0.5%/wk` cap `5%`, **conditional release `2026-08-01`**. |
| `SUP-0019` | Dongguan Precision Housings | CN / `zh` | `chen.jie.dg-precision@suppliers.juliansibbing.de` | `PC-0019-2018` (**scanned** `SUP-0019_Supply_Agreement_2018.pdf`): `FOB Yantian`, `NET30`, LD `0.5%/wk` cap `5%`. **§ 5.2: price changes need `90d` notice + written mutual agreement.** § 3.2: CNY shutdown notice due `30 Nov`. |
| `SUP-0028` | Karton Nowak | PL / `pl` | `a.nowak.karton-nowak@suppliers.juliansibbing.de` | `PC-0028-2021` (**scanned** `SUP-0028_Supply_Agreement_2021.pdf`): `DAP Hamburg`, `NET30`, LD `0.5%/wk` cap `5%`. § 3.2: rush printed parts (labels/leaflets) up to `50k` in `36h` at `+35%`. |
| `SUP-0029` | Guangzhou ProRotor | CN / `zh` | `lin.hui.prorotor@suppliers.juliansibbing.de` | `PC-0029-2023` (`SUP-0029_Framework_Supply_Agreement_2023.pdf`): `FOB Yantian`, `NET30`, **§ 5 prices fixed for calendar year**, LD `0.5%/wk` cap `5%`. § 8 Force Majeure includes **rare-earth export restrictions** (Annex B sub-supplier: `Jiangxi RareMag Materials`, `CMP-MAG-005`). Uses own part codes (`PR-IM-0312`, `PR-RA-2207`, `RM-N42SH-S1804`). |

## 3. Verified Operational Fires & Anomalies

### Commercial & Contract Leakage
1. **Hwaseong LTA Renewal Cliff (`2026-12-15`):** Only 4 days left to sign renewal amendment (`PC-0010-2022` § 12) for 70% of MCB supply (`CMP-ECP-001`, `CMP-ECP-002`), or revert to list prices, `NET30`, and zero capacity reservation.
2. **Uncollected Liquidated Damages (last 12m):**
   - `SUP-0010` Hwaseong: `41` late PO lines (avg `+7.0d`, max `+18d`) → **`$164,332`** claimable under § 7.
   - `SUP-0019` Dongguan: `22` late lines → **`56,509 CNY`**.
   - `SUP-0029` ProRotor: `14` late lines → **`48,198 CNY`**.
   - `SUP-0028` Karton Nowak: `16` late lines → **`€1,401`**.
3. **Unapproved / Unchecked Price Increases (2025H2–2026 POs vs Annex A + New Dec 11 Notice):**
   - `SUP-0019` Dongguan: Two `+3%` notices (`2026-07-01`, `2026-08-24`, right after Castings Lead departed) applied immediately in SAP without 90d notice or written agreement → **`1,484,844 CNY`** over Annex A (later POs push total over Annex A to `1,543,364 CNY`). Plus **new portal drop (`Price_adjustment_notice_2026-12-11.pdf`)**: proposes another `+6%` across `CMP-ECP-003/005/006/007` effective `2027-01-01` (cutoff `2026-12-18`, only 21d notice vs. § 5.2's 90d + written mutual agreement; Chen Jie conceded earliest 90d expiry is `2027-03-11`).
   - `SUP-0029` ProRotor: Mid-year `+4%` notice (`2025-06-24`) despite § 5 calendar-year price lock → **`2,775,645 CNY`** over Annex A (`2,907,315 CNY` across 117 PO lines).
   - `SUP-0011` Boise Semi: Two hikes (`+4%` Mar 2025, `+3%` Jul 2025) → **`$560,892`** over Annex A across 139 lines. Contract § 3 permits 60d written notice; `Price_list_20250301.xlsx` and `Price_list_20250701.xlsx` took effect immediately (`2d` and `0d` before first PO charges), making POs inside each 60-day notice window strictly enforceable breaches while post-window variance remains pending notice-distribution audit.
4. **Incoterm Clash on Boise Semi (`SUP-0011`):** Every Boise PO in SAP states `DDP Hamburg`, while Boise's Order Acknowledgements (e.g., `OA26524344_4500318995.pdf`) explicitly reject DDP and bill freight, insurance, and duties on top (`EXW Boise`, § 4.1).
5. **Missing CNY Shutdown Notice (`SUP-0019`):** Required by `30 Nov` under § 3.2; absent from `notices/`.

### Data Corruption & Receiving vs. ERP Mismatches
6. **10x Phantom Stock Booking (`GR 5000413588`, `CMP-ECP-011`):** Polish delivery note `acme/receiving/PLT-HAM/20261209_WZ-261208-286.jpg` (PO `4500318976`) has printed `80.000` **hand-crossed out to `8 000`** (signed Meyer K.), yet SAP booked **`80,000`** (`over delivery accepted`). `72,000` of the `106,000` book stock is phantom — **confirmed twice in writing by Agnieszka Nowak**, who verified Karton Nowak physically shipped and invoiced `8,000` sets.
7. **Failed-AQL Lot Booked as Unrestricted Stock (`GR 5000413585`, `CMP-ECP-007`):** `inspection_report_5000413585.pdf` (`2026-12-08`, `SUP-0018`, `1,400` pcs) failed AQL (`9/125` pressure-test leaks). Still sits in `stock_snapshot.csv` as unrestricted stock (`8,600` total) because supplier is `active`.
8. **Unordered Mystery Deliveries (`DG-CAP-040`):** `SUP-0019` delivered `78,000` red *"Transport Cap for Pump Inlet"* (`GR 5000413509`, `5000413547`, `5000413579`, scan `20261202_SN-261029-991.jpg`) with no PO; receiving booked them to `'consumables'`.
9. **Intentional ERP Schema Split:** `purchase_orders_legacy_2024-2025H1.csv` uses `;` delimiter, SAP German headers (`EBELN`, `MENGE`, `NETPR`), comma decimals, and `MM/DD/YYYY` dates; `purchase_orders_2025H2-2026.csv` uses `,`, English headers, and ISO dates.

### Line-Stop, Governance & Logistics Risks
10. **Pune Diecast Governance Deadlock (`SUP-0018`):** Conditional release (`2026-08-01`) expired after 90 days (`~2026-10-30`). Three POs (`4500318977`, `4500318986`, `4500318996`) are stuck in `awaiting_approval`, and both release extension and AQL concession require the vacant Category Lead Castings.
11. **Karton Nowak Downtime + Low Carton Cover (`CMP-ECP-009`):** Polish notice `Zawiadomienie_przestoj_techniczny_2026-12.pdf` announces Poznań offset & corrugated carton line shutdown **`2026-12-12 14:00` – `2026-12-14 06:00`** (express offset cutoff `12.12 09:00`). `CMP-ECP-009` has only **`4.1` days cover** (`29,627` vs `36,600` safety stock). Formal OA `OA26614214_4500318981.pdf` subsequently arrived via live portal sync (`20,000` cartons arriving `2026-12-12` morning via Warta Trans) and Agnieszka confirmed `PO 4500318987` (`70,000` cartons) for `2026-12-21` — while clarifying **§ 3.2 rush-order applies only to printed labels/leaflets, NOT cartons**.
12. **Stale Logistics Tracker vs. ERP (`open_shipments.csv` vs `open_shipments_tracker_v37_FINAL_final2.xlsx`):** Tracker has only `17` sea rows vs `28` ERP shipments (missing all air/road + recent sea bookings) and still marks `SHP-2026-04234` (`42,000` `CMP-ECP-004` rotors — below safety stock) as `in transit / call terminal` despite ERP showing `arrived_port` (discharged CTA Hamburg `2026-12-10`).
13. **Missing Confirmations & Slipping Open POs:** `5` open POs (`4500318972`, `4500318973`, `4500318981`, `4500318997`) + `3` `awaiting_approval` Pune POs lack Order Confirmation PDFs; multiple open Dongguan/Hwaseong POs slipped `+9d` to `+25d` beyond requested date.
14. **Single-Source Rare-Earth Dependency:** `CMP-ECP-004` (100% `SUP-0029`, all 3 pumps) embeds `CMP-MAG-005` NdFeB magnets from `Jiangxi RareMag Materials`, carved out as Force Majeure in `PC-0029-2023` § 8. (`weekly_plan_2026-W51.xlsx` falsely flags `CMP-MAG-005` as `CHECK` because it isn't stocked separately.)

---

## 4. Acme Team Discovery Replies (`2026-12-11`, `acme-data/discovery_replies.json`)
- **Dr. Maren Vogt — Head of Procurement (`maren.vogt.acme@suppliers.juliansibbing.de`):**
  - **Priority #1 is line-down risk first**, then contract/price leakage (*"line-down risk first. give me one page with options and a recommendation, then we can talk leakage."*).
  - **Value proposition:** *"i pay negotiators to negotiate, not chase confirmations."*
  - **Autonomy boundary:** *"supplier chasers can run, money claims and price disputes need human sign-off."*
  - **Castings gap:** Acknowledges approvals are a mess while the Category Lead seat is open; defers workflow details to Felix.
- **Felix Brunner — Senior Buyer, Electronics (`felix.brunner.acme@suppliers.juliansibbing.de`):**
  - **Biggest time sink:** *"Most of my week disappears into chasing confirmations and working out whether a date in a PDF actually matches the PO."*
  - **Hwaseong & Boise reality:** Hwaseong knows delays earlier than they admit; Boise EXW vs. DDP mismatch has existed since vendor creation because **freight invoices go straight to Finance**, so *"nobody has joined the dots properly."* Hwaseong renewal status is with Tobias / in contract files.
  - **Trust & UX boundary:** Wants the agent to read confirmations, compare vs. PO, and **draft** follow-ups for review before sending to Seo-yeon or Megan (*"Seo-yeon would call me within a minute if a machine wrote something odd in my name"*). Zero duplicate data entry (*"must not make me type the same date into two places"*).
- **Raj Patel — Logistics Planner (`raj.patel.acme@suppliers.juliansibbing.de`):**
  - **Carrier vs. tracker:** *"Yes, the carrier is right."* Currently watching the ProRotor container (`SHP-2026-04234`) closely to pull it before free days become demurrage. Line-stop view & downtime cost sit with plant management (`Katrin Jansen`).
  - **Why the Excel tracker exists:** SAP only has POs/receipts (and ETAs only update when a buyer manually edits them); Raj needs **carrier ETA, terminal status, container number, cut-off, free days, and truck dock slot in one place**.
  - **How dock/port handoffs fail:** Late terminal release or customs clearance, missed carrier cut-offs, late trucks losing dock windows, or full receiving / mismatched paperwork triggering panic air freight.
- **Nils Berger — IT & Systems Lead (`nils.berger.acme@suppliers.juliansibbing.de`):**
  - **Receiving controls:** MIGO posts whatever the clerk enters; `EKPO-UEBTO` / `UEBTK` (unlimited overdelivery) is set on packaging, making warnings trivial to click through (*"Sudo, my cat, has better input controls when he wants breakfast"*).
  - **Stock types & lag:** Failed AQL was posted as `101` unrestricted rather than QM inspection stock; CSVs are **nightly job extracts** that lag postings/consumption/counts by up to a shift.
  - **Integration constraint:** **No SAP API or webhook** (*"You get the portal, build on that"*). Discrepancies should trigger **evidence-backed alerts to a named owner**; SAP corrections require a written request from the responsible procurement/plant owner.
- **Clara Weiss — Quality & Compliance Manager (`clara.weiss.acme@suppliers.juliansibbing.de`):**
  - **Audit clock:** *"95 days until the audit. Not that I'm counting."*
  - **Silent expiries & bottleneck:** Nobody noticed Pune's conditional release expired end of October; Pune's **PPAP file arrived in September** and is still sitting unreviewed because **Daniel Okafor is alone across 6 suppliers** (*"deserves a medal and a colleague"*).
  - **Governance deadlock:** Failed lot (`5000413585`) cannot be used without a `100%` pressure test + concession signed by Supplier Quality **and** Category Lead Castings — whose second signature does not exist.
  - **Expiry tracking gap:** Releases, certificates, and concessions live across her spreadsheet + supplier folders with **zero expiry reminders**.
  - **Hard AI evidence rule:** *"I will not accept a summary as evidence. A summary drops exactly the sentence an auditor asks about."* Must show **original document, exact source sentence or drawing revision, date, supplier, traceable comparison to the released requirement, and named human sign-off**.

## 5. Live Email Loop Interactions (`2026-12-11`, live in `backend/data/takt.db`)
- **Portal Contacts rule:** Suppliers treat incoming emails from registered senders as **Acme's procurement team**, and some write back in **two languages**.
- **`SUP-0019` Dongguan Precision Housings (`chen.jie.dg-precision@suppliers.juliansibbing.de`) — Case `overdue_notice:SUP-0019` (Autopilot bilingual `en + zh`):**
  - Chased on overdue § 3.2 CNY shutdown notice (`11d` past Nov 30).
  - **Supplier reply (`reply_received`):** Chen Jie pushed back in Chinese + English claiming *"Our record of Supply Agreement PC-0019-2018 does not include a section 3.2 on holiday shutdown or a section 7 on late-delivery penalties, so I need to check internally with our contract team"* and refused to confirm CNY dates. (Directly refuted by our extracted scanned contract `SUP-0019_Supply_Agreement_2018.pdf`!)
- **`SUP-0028` Karton Nowak (`a.nowak.karton-nowak@suppliers.juliansibbing.de`) — Case `missing_oa:SUP-0028:4500318981` (1-Click Approved bilingual `en + pl`):**
  - Chased on missing OA for PO `4500318981` (`20,000` `CMP-ECP-009` cartons) + Dec 12–14 Poznań shutdown impact.
  - **Supplier reply (`resolved`):** Agnieszka Nowak replied in **Polish** confirming PO `4500318981` already departed by truck under reference `PO 7K21M` for arrival `2026-12-12` at `PLT-HAM`, unaffected by the Dec 12–14 shutdown, and is checking with order handling for the formal OA. Parsed & resolved live by Takt.
- **`SUP-0010` / Internal Owner `Tobias Brandt` (`tobias.brandt.acme@suppliers.juliansibbing.de`) — Case `contract_cliff:SUP-0010`:**
  - Sent urgent escalation on Hwaseong Electronics LTA renewal (`PC-0010-2022`, €10,499,261/yr spend, § 12 renewal amendment deadline `2026-12-15` — `4d` remaining; expiry `2026-12-31`).
  - **Live OOO reply ingested (`2026-12-11T21:45:31+01:00`):** *"I am out of the office until 21 December 2026 with no access to email. Your message has not been forwarded."*
  - **Assessment:** Critical silent single-point-of-failure escalation cliff — Tobias returns **6 days after** the binding Dec 15 renewal deadline with zero forwarding. Immediate next move: escalate to **Dr. Maren Vogt** (`maren.vogt.acme@suppliers.juliansibbing.de`, Head of Procurement & Tobias's direct manager) and/or initiate direct renewal outreach with **Seo-yeon Kim** (`sy.kim.hwaseong-electronics@suppliers.juliansibbing.de`), leveraging the **€151,185 (`$164,332`)** claimable § 7 liquidated damages across 41 late lines.
- **Multi-Turn Live Email Campaign (`2026-12-11` 22:07–22:19 CET, 2 rounds across all 6 suppliers + Dr. Maren Vogt + Raj Patel, `40` total messages in `takt.db`):**
  - **`SUP-0010` / Dr. Maren Vogt (`contract_cliff:SUP-0010`, 2 rounds):** Refused to approve renewal or LD waivers over email (*"do not execute anything from an email or let an agent play chicken w/ a deadline"*). Demanded Felix validate the commercial details and requested a **1-page Ask/Give + recovery-plan brief** before waiving any LD (`€151,185`) or taking Amendment 3 to **Jonas Lindqvist**.
  - **`SUP-0010` Seo-yeon Kim (`missing_oa:SUP-0010:4500318973`, 2 rounds, `en + ko`):** Confirmed PO `4500318973` (`11,800` `CMP-ECP-002` → `2027-01-18`; `18,500` `CMP-ECP-001` → `2027-01-25`), PO `4500318945` (`2026-12-15`), PO `4500318959` (`2026-12-31`), and PO `4500318991` (`19,000` `2027-02-15` / `17,500` `2027-02-18`); Amendment 3 legal comments imminent before Dec 15. Pushed back on § 7 claiming revised dates were communicated/accepted by Acme and asked for the line list to bundle into renewal talks.
  - **`SUP-0011` Megan Ortiz (`missing_oa:SUP-0011:4500318972` & `price_drift:SUP-0011`, 2 rounds, `en`):** Confirmed PO `4500318972` (`9,000` `CMP-ECP-001`) moving via air freight **AWB `020-48113304`** (ORD `2026-12-12` → FRA `2026-12-14`) at `$10.93/unit` (`$98,370.00`). Held firm on **EXW Boise § 4.1** (SAP `DDP Hamburg` never accepted by Boise). When confronted with `Price_list_20250301.xlsx` / `20250701.xlsx` effective dates (`2d` and `0d` notice vs. § 3 `60d` written notice), referred notice distribution records to Boise's commercial files team.
  - **`SUP-0018` Rohan Deshmukh (`aql_stock:5000413585`, 2 rounds, `en`):** Acknowledged GR `5000413585` (`1,400` pcs `CMP-ECP-007` porosity), committed to **8D report + Hamburg subcontractor schedule by `2026-12-14`**, and offered **100% pressure test / impregnation near Hamburg (~1 week)**. Confirmed full PPAP was submitted `2026-09-14` and will coordinate with **Daniel Okafor** for written § 2.2 release to unblock the 4 held POs.
  - **`SUP-0019` Chen Jie (`overdue_notice:SUP-0019`, 2 rounds, `en + zh`):** After seeing verbatim scanned `PC-0019-2018` clauses, **conceded § 5.2** (90-day notice on `2026-12-11` `+6%` hike runs until `2027-03-11`; requires written agreement; existing orders keep confirmed prices). Provided PO delivery updates (`4500318932` `CMP-ECP-005` delivered `2026-12-08`, `CMP-ECP-006` `12-21`; `4500318937` `12-16`/`12-20`; `4500318941` `12-21`/`2027-01-04`; `4500318947`/`4500318951` Jan 2027), while escalating CNY shutdown dates to plant planning and 2026 price variance + § 7 LD (`56,509 CNY`) to finance/contract teams.
  - **`SUP-0028` Agnieszka Nowak (`line_stop:CMP-ECP-009`, 2 rounds, `en + pl`):** Confirmed `OA26614214` (`20,000` `CMP-ECP-009` arriving `2026-12-12`), `PO 4500318987` (`70,000` `CMP-ECP-009` confirmed `2026-12-21`, carton line resumes `2026-12-14 06:00`), and clarified **§ 3.2 rush-order applies to printed labels/leaflets only, not cartons**. Confirmed twice in writing that **only `8,000` sets of `CMP-ECP-011` were physically shipped and invoiced on PO `4500318976`** (`WZ-261208-286` `80.000` was a typo; checking invoice number with accounting for SAP correction).
  - **`SUP-0029` Lin Hui (`price_drift:SUP-0029`, 2 rounds, `en + zh`):** Confirmed `CMP-MAG-005` (`RM-N42SH-S1804`) from Jiangxi RareMag has **no governmental export restrictions**, and PO `4500318944` (`42,000` pcs) shipped `2026-11-04` FOB Yantian on Nordhav `NHSU4471921`. Maintained internal order price at `CNY 25.62` (`+4%` over Annex A `24.63`) and escalated the `117`-line § 5 variance (`2,907,315 CNY`) + § 7 LD (`48,198 CNY`) to Finance/commercial teams.
  - **Raj Patel (`tracker_stale:SHP-2026-04234`, 1 round, `en`):** Confirmed carrier/ERP is accurate (`v38` tracker lagging), booked truck for **Saturday `2026-12-12 07:30`**, notified Hamburg Receiving, and flagged customs/free-day cutoff with forwarder (`Nordhav`).

---

## 6. Product, Agent & Pitch Learnings Uncovered Live (`2026-12-11`)
1. **MIME Binary Charset Resilience (`mail_client.py`):** Real-world multipart IMAP messages contained parts with `charset="binary"`, causing `LookupError` until `_decode_bytes()` normalized binary/unknown charsets and skipped non-`text/plain`/`text/html` MIME parts.
2. **Multi-PO Line Date Projection & Sender Role Parsing (`action_agent.py`):** Counterparties frequently report confirmed/delivered dates for **3–6 different POs/materials in a single reply** (`SUP-0010`, `SUP-0019`), and internal colleagues (`Dr. Maren Vogt`, `Raj Patel`) reply on escalated cases. Extracted `po_updates[]` arrays and explicit `Sender Role` (`internal_stakeholder` vs `external_supplier`) prevent missed PO updates and mislabeling colleagues as suppliers.
3. **Contract Clause Material-Scope Precision (`detector.py`, `doc_extractor.py`):** `PC-0028-2021` § 3.2 rush-order covers *printed labels/leaflets*, not `CMP-ECP-009` cartons. Matching restricted scope nouns in `rush_order_clause` against component descriptions prevents recommending inapplicable contract remedies.
4. **Notice-Window Price Math & Premature Upcoming Notices (`detector.py`):** When a contract allows price increases with `N`-day written notice (`SUP-0011` `60d`), splitting strictly enforceable **in-window PO breaches** from **total Annex A variance** (and flagging premature upcoming notices like `SUP-0019`'s `2026-12-11` notice with 21d vs 90d notice) makes commercial claims legally airtight.
5. **No-Attachment Guardrail (`action_agent.py`, `detector.py`):** Plain-text SMTP outbound messages must never claim *"Please find attached..."* unless an attachment is actually sent; cite filenames and quote verbatim clauses inline instead.
6. **Cross-Party Internal Handoff & 1-Page Ask/Give Executive Brief (`brief_agent.py`, `ExecutiveBriefView.tsx`):** Dr. Maren Vogt's repeated refusal to approve renewals over email (*"get felix to validate the commercial detail, then send me one page with the supplier ask and our give"*) directly validates Takt's policy guardrails + 1-page Ask/Give executive brief with live thread context and named validation owners.
