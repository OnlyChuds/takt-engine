"""Resolve salutations from the delivery address, never from thread participants."""

from __future__ import annotations

import json
import re
from email.utils import parseaddr

from backend.app.store.db import TaktDB


def active_internal_inboxes(db: TaktDB) -> set[str] | None:
    """The customer can enable a subset of its directory for agent interviews."""
    row = db.conn.execute(
        "SELECT details_json FROM audit_log WHERE action='internal_inboxes_configured' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    return {email.strip().lower() for email in json.loads(row["details_json"])["emails"]}


def recipient_identity(db: TaktDB, address: str) -> tuple[str | None, bool]:
    """Return the directory name and whether this is an internal mailbox."""
    email = parseaddr(address or "")[1].strip().lower()
    if not email:
        return None, False
    rows = db.conn.execute(
        """SELECT name, 1 AS internal FROM contacts WHERE lower(trim(email))=?
           UNION ALL
           SELECT contact_name, 0 FROM suppliers WHERE lower(trim(contact_email))=?""",
        (email, email),
    ).fetchall()
    names = {str(r["name"]).strip() for r in rows if r["name"] and str(r["name"]).strip()}
    return (names.pop() if len(names) == 1 else None), any(r["internal"] for r in rows)


# Match only the salutation, not the rest of an inline sentence or quoted history.
_GREETING = re.compile(
    r"""^(?:\s*["']?\s*)(?:(?:dear|hello|hi|good (?:morning|afternoon|evening)|"""
    r"""sehr geehrte[rn]?|szanowny|szanowna)\b|尊敬的|亲爱的|안녕하세요(?:, *)?)"""
    r"""[^,，:：!\r\n]{0,90}(?:[,，:：!]|(?=\r?$))""",
    re.IGNORECASE | re.MULTILINE,
)


def align_greeting(body: str, name: str | None) -> str:
    """Use one exact directory identity, including when two people share a surname."""
    if not body:
        return body
    greeting = f"Dear {name}," if name else "Hello,"
    original = body.lstrip()
    match = _GREETING.match(original)
    if match:
        return greeting + original[match.end():]
    return body


def internal_review_body(name: str, case_id: str, summary: str, action: str) -> str:
    return (
        f"Dear {name},\n\n{summary}\n\n"
        f"Please review the proposed action and confirm how we should proceed:\n{action}\n\n"
        f"Regards,\nTakt Procurement Agent\n\n[Ref: {case_id}]"
    )
