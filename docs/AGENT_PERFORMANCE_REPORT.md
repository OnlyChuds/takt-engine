# Takt Agent Performance Report

**Snapshot:** `2026-12-12 14:47 CET` · **Active Sender:** `xseby92@gmail.com`

## 1. Live System Health & Ingestion Status
- **Backend (`http://localhost:8000`):** `HTTP 200` (`23` cases), continuous `10s` IMAP (`INBOX` + `[Gmail]/Spam`) + Autopilot loop running with zero SMTP errors on Gmail.
- **Frontend (`http://localhost:3000`):** `HTTP 200`, debounced SSE updates live.
- **Extraction:** `408` files synced · **`87 / 87` priority docs extracted (`0` errors)** · `6` contracts · `233` RAG chunks.
- **Ingestion Check:** **Working properly** — `0` duplicate `message_id`s across `29` inbound replies; `10` new supplier replies on `xseby92@gmail.com` were actively ingested (`14:46:39`–`14:46:58`).

## 2. Agent Performance
| Metric | Value |
|---|---:|
| Total Cases / Exposure | `23` / **€16,437,026** (`0` `open` remaining) |
| Resolved Cases / Value | `3` / **€1,122,891** (`2` auto-resolved via reply) |
| Active Outreach Coverage | `22 / 23` cases contacted (`19` new sends via Gmail) |
| Email Loop Volume | `68` messages (`39` outbound, `29` inbound, `0` duplicates) |
| Reply Outcomes | `18 / 29` commitments (`20` cooperative, `8` pushback, `1` resolved) · **`31` PO updates projected** |

## 3. Case Breakdown (`23` Cases)
| Status | Count | Notes |
|---|---:|---|
| `resolved` | `3` | `delivery_slip:SUP-0019`, `missing_oa:SUP-0010:4500318973`, `missing_oa:SUP-0011:4500318972` |
| `reply_received` | `10` | Actively receiving/processing supplier & internal replies |
| `agent_sent` | `10` | Outbound dispatched (including internal Acme cases & `3`-turn capped threads) |
| `open` | `0` | **Zero unhandled open cases** |
