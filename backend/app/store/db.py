"""Canonical SQLite + FTS5/Vector Hybrid RAG store for Takt."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from backend.app.response_dates import signing_target_only

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "takt.db"

DEFAULT_POLICIES: list[tuple[str, str, str, str, float, int]] = [
    (
        "routine_oa_chase",
        "Routine Order Confirmation & ETA Chases",
        "Autonomously email suppliers for missing order confirmations, unconfirmed delivery slips, or overdue routine notices.",
        "auto_act",
        0.0,
        1,
    ),
    (
        "key_account_chase",
        "Key-Account / Sensitive Operational Drafts",
        "Operational follow-ups and escalations to strategic suppliers.",
        "auto_act",
        0.0,
        1,
    ),
    (
        "price_dispute",
        "Price Hike Pushbacks & Contract Disputes",
        "Formal commercial disputes challenging unauthorized or mid-year price increases against contract terms.",
        "auto_act",
        0.0,
        1,
    ),
    (
        "ld_claim",
        "Liquidated Damages & Penalty Claims",
        "Formal claims or invoice offset notices under contractual late-delivery penalty clauses.",
        "auto_act",
        0.0,
        1,
    ),
    (
        "rush_order",
        "Expedited / Rush Order & Air-Freight Commitments",
        "Cost-bearing rush production or air-freight bookings (e.g. surcharge clauses or unplanned freight spend).",
        "auto_act",
        0.0,
        1,
    ),
    (
        "sap_correction",
        "ERP / Quality Stock Correction Tickets",
        "Written correction requests to internal plant/procurement/IT owners for receiving or QM stock mismatches.",
        "auto_act",
        0.0,
        1,
    ),
    (
        "contract_renewal",
        "Contract Expiry & Renewal Escalations",
        "Urgent escalation briefs for expiring long-term agreements or conditional supplier releases.",
        "auto_act",
        0.0,
        1,
    ),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


_URL_QUERY = re.compile(r"""(https?://[^\s?'"]+)\?[^\s'"\\]+""", re.I)


def redact_url_queries(text: str) -> str:
    """Keep the operation and HTTP status, never credentials in query strings."""
    return _URL_QUERY.sub(r"\1", text)


class TaktDB:
    """Thread-safe SQLite WAL store with canonical procurement tables and Hybrid RAG."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        resolved = Path(db_path or os.getenv("TAKT_DB_PATH") or DEFAULT_DB_PATH)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = resolved
        self.conn = sqlite3.connect(str(resolved), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA busy_timeout=5000;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()
        self._seed_policies()
        with self.conn:
            # Repair old parsed metadata so queue, tasks and handoffs see the same deadline.
            for row in self.conn.execute(
                """SELECT id,body,json_extract(parsed_update_json,'$.response_due_date') AS due
                   FROM email_threads WHERE direction='inbound' AND json_valid(parsed_update_json)
                   AND json_type(parsed_update_json,'$.response_due_date')='text'
                   AND coalesce(json_extract(parsed_update_json,'$.sender_out_of_office'),0)=0"""
            ).fetchall():
                if signing_target_only(row["body"] or "", row["due"]):
                    self.conn.execute(
                        """UPDATE email_threads SET parsed_update_json=json_set(parsed_update_json,
                           '$.response_due_date',NULL) WHERE id=?""", (row["id"],),
                    )
            for row in self.conn.execute(
                "SELECT id, details_json FROM audit_log WHERE details_json LIKE '%http%?%'"
            ).fetchall():
                clean = redact_url_queries(row["details_json"])
                if clean != row["details_json"]:
                    self.conn.execute("UPDATE audit_log SET details_json=? WHERE id=?", (clean, row["id"]))

    def close(self) -> None:
        self.conn.close()

    def autopilot_settings(self) -> tuple[bool, datetime | None]:
        """Persist an absolute simulation cutoff so a restart cannot extend the run."""
        row = self.conn.execute(
            "SELECT details_json FROM audit_log WHERE action='autopilot_toggled' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        settings = json.loads(row["details_json"]) if row else {}
        raw = settings.get("simulation_ends_at")
        end = datetime.fromisoformat(raw) if raw else None
        enabled = settings.get("enabled") is not False and (end is None or datetime.now(timezone.utc) < end)
        return enabled, end

    def autopilot_paused(self) -> bool:
        return not self.autopilot_settings()[0]

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS synced_files (
                path TEXT PRIMARY KEY,
                sha256 TEXT NOT NULL,
                bytes INTEGER NOT NULL,
                file_role TEXT NOT NULL,
                supplier_id TEXT,
                extracted_at TEXT,
                extraction_status TEXT NOT NULL DEFAULT 'pending',
                extraction_json TEXT
            );

            CREATE TABLE IF NOT EXISTS suppliers (
                supplier_id TEXT PRIMARY KEY,
                name TEXT,
                legal_name TEXT,
                category TEXT,
                country TEXT,
                city TEXT,
                currency TEXT,
                payment_terms TEXT,
                incoterm TEXT,
                supplier_since TEXT,
                status TEXT,
                qualification_status TEXT,
                contact_name TEXT,
                contact_email TEXT,
                phone TEXT,
                preferred_language TEXT,
                notes TEXT,
                source_file TEXT
            );

            CREATE TABLE IF NOT EXISTS products (
                product_id TEXT PRIMARY KEY,
                name TEXT,
                plan_weekly_units REAL,
                assembly_line TEXT,
                std_cost_eur REAL,
                source_file TEXT
            );

            CREATE TABLE IF NOT EXISTS bom (
                parent_id TEXT NOT NULL,
                child_id TEXT NOT NULL,
                qty_per REAL NOT NULL,
                valid_from TEXT,
                valid_to TEXT,
                source_file TEXT,
                PRIMARY KEY (parent_id, child_id)
            );

            CREATE TABLE IF NOT EXISTS components (
                component_id TEXT PRIMARY KEY,
                description TEXT,
                category TEXT,
                uom TEXT,
                abc_class TEXT,
                critical TEXT,
                drawing_rev TEXT,
                source_file TEXT
            );

            CREATE TABLE IF NOT EXISTS supplier_components (
                supplier_id TEXT NOT NULL,
                component_id TEXT NOT NULL,
                description TEXT,
                share REAL,
                unit_price REAL,
                currency TEXT,
                lead_time_days INTEGER,
                moq INTEGER,
                is_primary TEXT,
                note TEXT,
                source_file TEXT,
                PRIMARY KEY (supplier_id, component_id)
            );

            CREATE TABLE IF NOT EXISTS purchase_orders (
                po_number TEXT NOT NULL,
                po_line TEXT NOT NULL,
                supplier_id TEXT,
                material_id TEXT,
                plant TEXT,
                quantity REAL,
                unit_price REAL,
                currency TEXT,
                order_date TEXT,
                requested_date TEXT,
                promised_date TEXT,
                actual_delivery_date TEXT,
                status TEXT,
                buyer TEXT,
                incoterm TEXT,
                note TEXT,
                source_file TEXT NOT NULL,
                source_row INTEGER NOT NULL,
                PRIMARY KEY (po_number, po_line, source_file)
            );

            CREATE TABLE IF NOT EXISTS goods_receipts (
                gr_number TEXT PRIMARY KEY,
                gr_date TEXT,
                po_number TEXT,
                po_line TEXT,
                supplier_id TEXT,
                material_id TEXT,
                plant TEXT,
                qty_ordered REAL,
                qty_received REAL,
                delivery_note TEXT,
                inspector TEXT,
                remark TEXT,
                source_file TEXT NOT NULL,
                source_row INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stock_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_date TEXT,
                site TEXT,
                material_id TEXT,
                batch TEXT,
                quantity REAL,
                uom TEXT,
                safety_stock REAL,
                days_of_cover REAL,
                last_count TEXT,
                source_file TEXT NOT NULL,
                source_row INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS shipments (
                shipment_id TEXT PRIMARY KEY,
                carrier_id TEXT,
                mode TEXT,
                reference TEXT,
                supplier_id TEXT,
                po_numbers TEXT,
                material_ids TEXT,
                route_id TEXT,
                origin TEXT,
                destination TEXT,
                dest_site TEXT,
                etd TEXT,
                eta TEXT,
                status TEXT,
                updated_at TEXT,
                note TEXT,
                source_file TEXT NOT NULL,
                source_row INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS logistics_tracker (
                shipment_id TEXT PRIMARY KEY,
                carrier TEXT,
                mode TEXT,
                container_ref TEXT,
                supplier_name TEXT,
                po_numbers TEXT,
                etd TEXT,
                eta TEXT,
                status TEXT,
                comment TEXT,
                source_file TEXT NOT NULL,
                source_row INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS contacts (
                email TEXT,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                department TEXT,
                site TEXT,
                note TEXT,
                source_file TEXT,
                PRIMARY KEY (name, role)
            );

            CREATE TABLE IF NOT EXISTS extracted_documents (
                source_file TEXT PRIMARY KEY,
                doc_type TEXT NOT NULL,
                supplier_id TEXT,
                po_number TEXT,
                delivery_note TEXT,
                gr_number TEXT,
                language TEXT,
                effective_date TEXT,
                expiry_date TEXT,
                renewal_deadline TEXT,
                extracted_json TEXT NOT NULL,
                verbatim_quotes_json TEXT NOT NULL,
                confidence REAL,
                model_used TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS contract_terms (
                supplier_id TEXT PRIMARY KEY,
                contract_no TEXT,
                effective_date TEXT,
                expiry_date TEXT,
                renewal_deadline TEXT,
                incoterm TEXT,
                payment_terms TEXT,
                price_change_rule TEXT,
                price_notice_days INTEGER,
                price_fixed_calendar_year INTEGER,
                price_requires_written_agreement INTEGER,
                ld_rate_per_week REAL,
                ld_cap REAL,
                ld_claim_window_months INTEGER,
                ack_days INTEGER,
                conditional_release_date TEXT,
                conditional_days_limit INTEGER,
                rush_order_clause TEXT,
                shutdown_notice_deadline TEXT,
                force_majeure_notes TEXT,
                annex_prices_json TEXT,
                part_xref_json TEXT,
                verbatim_clauses_json TEXT,
                source_file TEXT
            );

            CREATE TABLE IF NOT EXISTS doc_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_file TEXT NOT NULL,
                supplier_id TEXT,
                doc_type TEXT NOT NULL,
                locator TEXT,
                content TEXT NOT NULL,
                embedding BLOB
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunks_fts USING fts5(
                content,
                source_file,
                doc_type,
                content='doc_chunks',
                content_rowid='id'
            );

            CREATE TRIGGER IF NOT EXISTS doc_chunks_ai AFTER INSERT ON doc_chunks BEGIN
                INSERT INTO doc_chunks_fts(rowid, content, source_file, doc_type)
                VALUES (new.id, new.content, new.source_file, new.doc_type);
            END;

            CREATE TRIGGER IF NOT EXISTS doc_chunks_ad AFTER DELETE ON doc_chunks BEGIN
                INSERT INTO doc_chunks_fts(doc_chunks_fts, rowid, content, source_file, doc_type)
                VALUES ('delete', old.id, old.content, old.source_file, old.doc_type);
            END;

            CREATE TABLE IF NOT EXISTS policies (
                policy_key TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                description TEXT NOT NULL,
                autonomy_mode TEXT NOT NULL,
                threshold_eur REAL NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cases (
                case_id TEXT PRIMARY KEY,
                case_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                supplier_id TEXT,
                material_id TEXT,
                po_number TEXT,
                impact_eur REAL DEFAULT 0,
                impact_label TEXT,
                days_of_cover_erp REAL,
                days_of_cover_true REAL,
                owner_name TEXT,
                owner_email TEXT,
                recommended_action TEXT,
                options_json TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                autonomy_policy_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                draft_to TEXT,
                draft_subject TEXT,
                draft_body TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS email_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                direction TEXT NOT NULL,
                message_id TEXT,
                in_reply_to TEXT,
                from_email TEXT,
                to_email TEXT,
                subject TEXT,
                body TEXT,
                parsed_update_json TEXT,
                timestamp TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS case_reviews (
                case_id TEXT PRIMARY KEY,
                thread_id INTEGER NOT NULL,
                checked_at TEXT NOT NULL,
                next_check_at TEXT NOT NULL,
                finding TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS case_tasks (
                case_id TEXT NOT NULL,
                request_id INTEGER NOT NULL REFERENCES email_threads(id) ON DELETE CASCADE,
                owner TEXT NOT NULL,
                deliverable TEXT NOT NULL,
                state TEXT NOT NULL,
                due_date TEXT,
                evidence_id INTEGER REFERENCES email_threads(id) ON DELETE SET NULL,
                note TEXT NOT NULL,
                PRIMARY KEY(case_id,request_id)
            );

            CREATE TABLE IF NOT EXISTS case_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                thread_id INTEGER NOT NULL REFERENCES email_threads(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                filename TEXT NOT NULL,
                content BLOB NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(thread_id, kind, filename)
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                details_json TEXT,
                timestamp TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def _seed_policies(self) -> None:
        now = utc_now_iso()
        with self.conn:
            for key, label, desc, mode, thresh, enabled in DEFAULT_POLICIES:
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO policies
                    (policy_key, label, description, autonomy_mode, threshold_eur, enabled, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (key, label, desc, mode, thresh, enabled, now),
                )

    def clear_table(self, table: str) -> None:
        with self.conn:
            self.conn.execute(f"DELETE FROM {table}")

    def replace_doc_chunks(
        self,
        source_file: str,
        supplier_id: str | None,
        doc_type: str,
        chunks: list[dict[str, Any]],
    ) -> int:
        """Replace all RAG chunks for a source_file cleanly (FTS stays synced via triggers)."""
        with self.conn:
            self.conn.execute("DELETE FROM doc_chunks WHERE source_file = ?", (source_file,))
            inserted = 0
            for ch in chunks:
                content = (ch.get("content") or "").strip()
                if not content:
                    continue
                emb = ch.get("embedding")
                emb_blob = (
                    np.asarray(emb, dtype=np.float32).tobytes()
                    if emb is not None and len(emb) > 0
                    else None
                )
                self.conn.execute(
                    """
                    INSERT INTO doc_chunks (source_file, supplier_id, doc_type, locator, content, embedding)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (source_file, supplier_id, doc_type, ch.get("locator") or "", content, emb_blob),
                )
                inserted += 1
        return inserted

    def hybrid_search(
        self,
        query: str,
        query_embedding: list[float] | None = None,
        supplier_id: str | None = None,
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        """Combine FTS5 BM25 and vector cosine similarity over indexed document chunks."""
        scores: dict[int, float] = {}
        rows_by_id: dict[int, sqlite3.Row] = {}

        tokens = re.findall(r"\w{2,}", query, flags=re.UNICODE)
        if tokens:
            fts_query = " OR ".join(f'"{t}"' for t in tokens[:12])
            sql = """
                SELECT c.*, bm25(doc_chunks_fts) AS rank
                FROM doc_chunks_fts f
                JOIN doc_chunks c ON c.id = f.rowid
                WHERE doc_chunks_fts MATCH ?
            """
            params: list[Any] = [fts_query]
            if supplier_id:
                sql += " AND c.supplier_id = ?"
                params.append(supplier_id)
            sql += " ORDER BY rank LIMIT ?"
            params.append(top_k * 4)
            try:
                for idx, r in enumerate(self.conn.execute(sql, params).fetchall()):
                    rows_by_id[r["id"]] = r
                    scores[r["id"]] = scores.get(r["id"], 0.0) + 1.0 / (idx + 1.0)
            except sqlite3.OperationalError:
                pass

        if query_embedding:
            q_vec = np.asarray(query_embedding, dtype=np.float32)
            q_norm = float(np.linalg.norm(q_vec))
            if q_norm > 0:
                q_vec = q_vec / q_norm
                sql_vec = "SELECT * FROM doc_chunks WHERE embedding IS NOT NULL"
                v_params: list[Any] = []
                if supplier_id:
                    sql_vec += " AND supplier_id = ?"
                    v_params.append(supplier_id)
                cand_rows = self.conn.execute(sql_vec, v_params).fetchall()
                vec_scored: list[tuple[float, sqlite3.Row]] = []
                for r in cand_rows:
                    vec = np.frombuffer(r["embedding"], dtype=np.float32)
                    if vec.shape != q_vec.shape:
                        continue
                    v_norm = float(np.linalg.norm(vec))
                    if v_norm == 0:
                        continue
                    sim = float(np.dot(vec, q_vec) / v_norm)
                    vec_scored.append((sim, r))
                vec_scored.sort(key=lambda x: x[0], reverse=True)
                for idx, (sim, r) in enumerate(vec_scored[: top_k * 4]):
                    rows_by_id[r["id"]] = r
                    scores[r["id"]] = scores.get(r["id"], 0.0) + max(0.0, sim) + 1.0 / (idx + 2.0)

        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
        out: list[dict[str, Any]] = []
        for cid, sc in ranked:
            r = rows_by_id[cid]
            out.append(
                {
                    "id": r["id"],
                    "source_file": r["source_file"],
                    "supplier_id": r["supplier_id"],
                    "doc_type": r["doc_type"],
                    "locator": r["locator"],
                    "content": r["content"],
                    "score": round(sc, 4),
                }
            )
        return out

    def log_audit(self, case_id: str | None, actor: str, action: str, details: Any = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO audit_log (case_id, actor, action, details_json, timestamp) VALUES (?, ?, ?, ?, ?)",
                (case_id, actor, action, redact_url_queries(json.dumps(details or {}, ensure_ascii=False)), utc_now_iso()),
            )
