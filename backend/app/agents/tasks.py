"""Materialize independent obligations from the thread, keyed by the original request."""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from backend.app.comms.recipients import recipient_identity
from backend.app.store.db import TaktDB


def _topic_key(subject: str) -> str:
    cleaned = re.sub(r"^(?:re|fw|fwd)\s*:\s*", "", subject or "", flags=re.I).strip()
    return cleaned.split("|", 1)[0].strip().lower()


def refresh_tasks(db: TaktDB, case: sqlite3.Row | dict[str, Any]) -> None:
    """Replay after restart as well as on new mail. A handoff doesn't discharge another owner's work."""
    cid = case["case_id"]
    requests: dict[int, dict[str, Any]] = {}
    by_message: dict[str, int] = {}
    by_owner: dict[str, int] = {}
    for row in db.conn.execute("SELECT * FROM email_threads WHERE case_id=? ORDER BY id", (cid,)):
        if row["direction"] == "outbound":
            address = (row["to_email"] or "").lower()
            if not address:
                continue
            subject = row["subject"] or "Written response"
            owner = recipient_identity(db, address)[0] or address
            if row["message_id"]:
                by_message[row["message_id"]] = row["id"]
            prior = requests.get(by_owner.get(address, -1))
            replaces = bool(
                prior and prior["state"] == "waiting" and (
                    prior["deliverable"] == subject
                    or subject.lower().startswith("re:")
                    or _topic_key(prior["deliverable"]) == _topic_key(subject)
                    or re.search(
                        r"\b(?:supersede|superseded|replaces?|correct(?:ed|ion)?|complete|revised|updated)\b",
                        subject + " " + (row["body"] or "")[:300],
                        re.I,
                    )
                )
            )
            if replaces and prior:
                prior["state"] = "superseded"
            by_owner[address] = row["id"]
            requests[row["id"]] = {
                "owner": owner, "address": address, "deliverable": subject, "state": "waiting",
                "due": None, "evidence": None, "note": "Awaiting response.",
            }
            continue
        sender = (row["from_email"] or "").lower()
        key = by_message.get(row["in_reply_to"], by_owner.get(sender, -1))
        task = requests.get(key)
        if not task or task["address"] != sender:
            continue
        info = json.loads(row["parsed_update_json"] or "{}")
        if not isinstance(info, dict):
            continue
        if task["state"] in ("waiting", "superseded"):
            task.update(state="answered", evidence=row["id"], note="Reply received, not proof of closure.")
        body = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message)", row["body"] or "")[0]
        if task["deliverable"].startswith("Revision scope |") and re.search(
            r"\b(?:we will|we'll|shall)\b[^.!?]{0,360}\b(?:return|complete|fill|update)\b"
            r"[^.!?]{0,60}\b(?:workbook|spreadsheet)\b", body, re.I,
        ):
            task.update(state="promised", evidence=row["id"], due=info.get("response_due_date"),
                        note="Supplier promised the completed revision workbook. Reconcile against the sent lines.")
        elif task["deliverable"].startswith("Controlled release needed |"):
            task.update(state="blocked", evidence=row["id"],
                        note="Engineering must identify the controlled file, release record and approved transfer route.")
        elif task["deliverable"].startswith(("Volume RFQ |", "Tooling alternatives |", "Stock availability |")):
            task.update(state="review", evidence=row["id"], note="Verify quoted scope, price, lead time and capacity before acceptance.")
        elif info.get("response_due_date") and info.get("commitment_made"):
            task.update(state="promised", evidence=row["id"], due=info["response_due_date"],
                        note=info.get("commitment_quote") or info.get("summary_en") or "Written response pending.")
        elif info.get("redirect_to_role_or_person") and task["state"] != "promised":
            task.update(state="referred", evidence=row["id"],
                        note=f"Referred to {info['redirect_to_role_or_person']}. Verify the decision owner.")
        if task["state"] == "promised" and task["due"]:
            t_topic = _topic_key(task["deliverable"])
            is_re = task["deliverable"].lower().startswith("re:")
            for prev_id, prev in requests.items():
                if (prev_id < key and prev["state"] == "promised" and prev["address"] == sender
                        and prev["due"] == task["due"] and (is_re or _topic_key(prev["deliverable"]) == t_topic)):
                    prev["state"] = "superseded"
        for report in info.get("documents", []):
            origin = requests.get(report.get("request_id")) if report.get("request_id") else task
            if not origin or origin["address"] != sender:
                continue
            if report["state"] == "rejected":
                origin.update(state="exception", evidence=row["id"], note=report["note"])
            elif report["state"] in ("matched", "exception", "manual_match"):
                origin.update(state=report["state"], evidence=row["id"], note=report["note"])
            elif origin["state"] != "promised":
                origin.update(state="review", evidence=row["id"], note=report["note"])
    for key, task in requests.items():
        if task["state"] == "referred" and any(
            later > key and re.search(rf"\b{re.escape(other['owner'].split()[0])}\b", task["note"], re.I)
            for later, other in requests.items()
        ):
            task["state"] = "routed"
    db.conn.executemany(
        """INSERT OR REPLACE INTO case_tasks
           (case_id,request_id,owner,deliverable,state,due_date,evidence_id,note) VALUES(?,?,?,?,?,?,?,?)""",
        [(cid, key, t["owner"], t["deliverable"], t["state"], t["due"], t["evidence"], t["note"])
         for key, t in requests.items()],
    )


def pending_tasks(db: TaktDB, cid: str) -> list[dict[str, Any]]:
    return [dict(r) for r in db.conn.execute(
        """SELECT * FROM case_tasks WHERE case_id=? AND state NOT IN ('answered','superseded','routed')
           ORDER BY request_id DESC""", (cid,),
    )]
