"""Reusable SMTP/IMAP email client for discovery and autonomous agent loops."""

from __future__ import annotations

import email
import imaplib
import os
import re
import smtplib
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.header import decode_header
from email.message import EmailMessage as StdEmailMessage
from email.utils import format_datetime, formataddr, make_msgid, parseaddr
from html import unescape
from pathlib import Path
from typing import Any


def load_env(env_path: str | Path | None = None) -> dict[str, str]:
    """Load key=value pairs from a .env file into os.environ (without overwriting existing vars)."""
    path = Path(env_path) if env_path else Path(__file__).resolve().parents[3] / ".env"
    loaded: dict[str, str] = {}
    if not path.exists():
        return loaded
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        loaded[key] = value
        os.environ.setdefault(key, value)
    return loaded


def _decode_mime_header(raw_value: str | None) -> str:
    if not raw_value:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(raw_value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts)


def _strip_html(html_text: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "", html_text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h\d)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _decode_bytes(payload: bytes, charset: str | None) -> str:
    enc = (charset or "utf-8").strip() or "utf-8"
    if enc.lower() in {"binary", "7bit", "8bit", "unknown-8bit", "x-unknown"}:
        enc = "utf-8"
    try:
        return payload.decode(enc, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _extract_attachments(msg: email.message.Message) -> list[tuple[str, bytes]]:
    """Bound incoming files before handing them to the case verifier. Never unpack forwarded mail."""
    files: list[tuple[str, bytes]] = []
    remaining = 12_000_000
    for part in msg.walk():
        if part.get_content_maintype() == "message":
            break
        name = part.get_filename() or ""
        if not name and part.get_content_disposition() == "attachment":
            name = {"application/pdf": "document.pdf",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "return.xlsx"}.get(
                        part.get_content_type(), "")
        if not name.lower().endswith((".pdf", ".xlsx")):
            continue
        data = part.get_payload(decode=True)
        if isinstance(data, bytes) and 0 < len(data) <= min(remaining, 6_000_000):
            files.append((name, data))
            remaining -= len(data)
            if len(files) >= 8:
                break
    return files


def _extract_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        plain_parts: list[str] = []
        html_parts: list[str] = []
        for part in msg.walk():
            disposition = (part.get("Content-Disposition") or "").lower()
            if "attachment" in disposition:
                continue
            ctype = part.get_content_type()
            if ctype not in ("text/plain", "text/html"):
                continue
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            decoded = _decode_bytes(payload, part.get_content_charset())
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
        if plain_parts:
            return "\n".join(plain_parts).strip()
        if html_parts:
            return _strip_html("\n".join(html_parts))
        return ""

    payload = msg.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    decoded = _decode_bytes(payload, msg.get_content_charset())
    if msg.get_content_type() == "text/html":
        return _strip_html(decoded)
    return decoded.strip()


@dataclass(slots=True)
class EmailMessage:
    """Normalized inbound or outbound email record."""

    uid: str
    message_id: str
    in_reply_to: str
    references: str
    from_raw: str
    from_email: str
    subject: str
    date: str
    body: str


class MailClient:
    """SMTP_SSL + IMAP4_SSL client configured via environment variables."""

    def __init__(
        self,
        address: str | None = None,
        app_password: str | None = None,
        sender_name: str | None = None,
        smtp_host: str | None = None,
        smtp_port: int | None = None,
        imap_host: str | None = None,
        imap_port: int | None = None,
    ) -> None:
        load_env()
        self.address = (address if address is not None else os.getenv("MAIL_ADDRESS", "")).strip()
        self.app_password = (
            app_password if app_password is not None else os.getenv("MAIL_APP_PASSWORD", "")
        ).replace(" ", "")
        self.sender_name = (
            sender_name if sender_name is not None else os.getenv("MAIL_SENDER_NAME", "")
        ).strip()
        self.smtp_host = smtp_host or os.getenv("SMTP_HOST") or "smtp.gmail.com"
        self.smtp_port = smtp_port or int(os.getenv("SMTP_PORT", "465"))
        self.imap_host = imap_host or os.getenv("IMAP_HOST") or "imap.gmail.com"
        self.imap_port = imap_port or int(os.getenv("IMAP_PORT", "993"))

    def _require_credentials(self) -> None:
        if not self.address:
            raise ValueError("MAIL_ADDRESS is empty. Set it in .env before connecting.")
        if not self.app_password:
            raise ValueError("MAIL_APP_PASSWORD is empty. Set it in .env before connecting.")

    @contextmanager
    def _smtp_session(self, context: ssl.SSLContext) -> Iterator[smtplib.SMTP]:
        """Open an authenticated-ready TLS SMTP session (implicit SSL on 465, STARTTLS otherwise)."""
        if self.smtp_port == 465:
            with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, context=context) as smtp:
                yield smtp
        else:
            with smtplib.SMTP(self.smtp_host, self.smtp_port) as smtp:
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
                yield smtp

    def verify_login(self) -> dict[str, Any]:
        """Test both SMTP and IMAP4_SSL authentication."""
        self._require_credentials()
        context = ssl.create_default_context()
        with self._smtp_session(context) as smtp:
            smtp.login(self.address, self.app_password)
        with imaplib.IMAP4_SSL(self.imap_host, self.imap_port, ssl_context=context) as imap:
            imap.login(self.address, self.app_password)
            imap.select("INBOX", readonly=True)
        return {
            "address": self.address,
            "smtp": f"{self.smtp_host}:{self.smtp_port} OK",
            "imap": f"{self.imap_host}:{self.imap_port} OK",
        }

    def send_email(
        self,
        to: str,
        subject: str,
        body: str,
        in_reply_to: str | None = None,
        references: str | None = None,
        attachments: tuple[tuple[str, bytes], ...] = (),
    ) -> dict[str, str]:
        """Send a threaded message with generated documents supplied as bytes."""
        self._require_credentials()
        domain = self.address.split("@", 1)[1] if "@" in self.address else "localhost"
        msg_id = make_msgid(domain=domain)
        now = datetime.now(timezone.utc).astimezone()

        msg = StdEmailMessage()
        msg["From"] = formataddr((self.sender_name, self.address)) if self.sender_name else self.address
        msg["To"] = to
        msg["Subject"] = subject
        msg["Date"] = format_datetime(now)
        msg["Message-ID"] = msg_id
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
        if references:
            msg["References"] = references
        elif in_reply_to:
            msg["References"] = in_reply_to
        msg.set_content(body)
        types = {
            ".pdf": (b"%PDF-", "pdf"),
            ".xlsx": (b"PK\x03\x04", "vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        }
        for filename, content in attachments:
            kind = types.get(Path(filename).suffix)
            if not kind or not re.fullmatch(r"[\w.-]+", filename) or not content.startswith(kind[0]):
                raise ValueError("Expected a generated PDF or Excel attachment.")
            msg.add_attachment(content, maintype="application", subtype=kind[1], filename=filename)

        context = ssl.create_default_context()
        with self._smtp_session(context) as smtp:
            smtp.login(self.address, self.app_password)
            smtp.send_message(msg)

        return {
            "message_id": msg_id,
            "to": to,
            "subject": subject,
            "sent_at": now.isoformat(),
        }

    @staticmethod
    def _parse_list_mailbox(raw_line: bytes | str) -> tuple[set[str], str] | None:
        """Parse an IMAP LIST response line into (lowercase flags, mailbox name)."""
        line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
        match = re.match(r'^\(([^)]*)\)\s+(?:"[^"]*"|NIL)\s+(.+)$', line.strip())
        if not match:
            return None
        flags = {tok.strip().lower() for tok in match.group(1).split() if tok.strip()}
        mailbox = match.group(2).strip()
        if len(mailbox) >= 2 and mailbox.startswith('"') and mailbox.endswith('"'):
            mailbox = mailbox[1:-1].replace('\\"', '"')
        if not mailbox:
            return None
        return flags, mailbox

    @classmethod
    def _discover_poll_folders(
        cls,
        imap: imaplib.IMAP4_SSL,
        include_junk: bool = True,
    ) -> list[str]:
        """Return INBOX plus any IMAP \\Junk / Spam folders, deduplicated case-insensitively."""
        folders: list[str] = ["INBOX"]
        seen = {"inbox"}
        if not include_junk:
            return folders
        status, boxes = imap.list()
        if status != "OK" or not boxes:
            return folders
        junk_names = {"spam", "junk", "spamverdacht", "junk email", "bulk mail", "[gmail]/spam"}
        for entry in boxes:
            if not isinstance(entry, (bytes, str)):
                continue
            parsed = cls._parse_list_mailbox(entry)
            if not parsed:
                continue
            flags, mailbox = parsed
            key = mailbox.lower()
            if key in seen or "\\noselect" in flags:
                continue
            leaf = key.rsplit("/", 1)[-1]
            if "\\junk" in flags or key in junk_names or leaf in {"spam", "junk", "spamverdacht"}:
                seen.add(key)
                folders.append(mailbox)
        return folders

    @staticmethod
    def _filter_unseen_uids(imap: imaplib.IMAP4_SSL, uids: list[bytes], skip_keys: set[str]) -> list[bytes]:
        """Batch-fetch Message-ID headers only and drop UIDs already known."""
        status, hdr_data = imap.uid(
            "fetch", b",".join(uids).decode("ascii"), "(UID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"
        )
        if status != "OK" or not hdr_data:
            return uids
        known: dict[bytes, str] = {}
        for item in hdr_data:
            if not isinstance(item, tuple) or len(item) < 2:
                continue
            m = re.search(rb"UID\s+(\d+)", item[0])
            if not m:
                continue
            parsed = email.message_from_bytes(item[1])
            known[m.group(1)] = (parsed.get("Message-ID") or "").strip().lower()
        # UIDs lacking a header (no Message-ID) are kept so they use the fallback key path.
        return [u for u in uids if not (known.get(u) and known[u] in skip_keys)]

    def fetch_messages(
        self,
        from_filter: str | None = None,
        limit: int = 50,
        include_junk: bool = True,
        skip_message_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch matching emails from INBOX (and Junk/Spam folders) over IMAP4_SSL, deduplicated.

        When ``skip_message_ids`` is given, only headers are fetched first and full bodies are
        downloaded exclusively for messages whose Message-ID is not in that set.
        """
        skip_keys = {s.strip().lower() for s in (skip_message_ids or set()) if s}
        self._require_credentials()
        context = ssl.create_default_context()
        results: list[dict[str, Any]] = []
        seen_message_ids: set[str] = set()
        seen_fallback_keys: set[tuple[str, str, str]] = set()
        criteria = f'(FROM "{from_filter}")' if from_filter else "ALL"

        with imaplib.IMAP4_SSL(self.imap_host, self.imap_port, ssl_context=context) as imap:
            imap.login(self.address, self.app_password)
            folders = self._discover_poll_folders(imap, include_junk=include_junk)
            for folder in folders:
                try:
                    s_status, _ = imap.select(f'"{folder}"', readonly=True)
                    if s_status != "OK":
                        s_status, _ = imap.select(folder, readonly=True)
                except imaplib.IMAP4.error:
                    continue
                if s_status != "OK":
                    continue

                status, data = imap.uid("search", criteria)
                if status != "OK" or not data or not data[0]:
                    continue

                uids = data[0].split()
                if limit > 0:
                    uids = uids[-limit:]

                if skip_keys and uids:
                    uids = self._filter_unseen_uids(imap, uids, skip_keys)

                for uid_bytes in uids:
                    uid_str = uid_bytes.decode("ascii", errors="replace")
                    f_status, msg_data = imap.uid("fetch", uid_bytes, "(RFC822)")
                    if f_status != "OK" or not msg_data:
                        continue
                    raw_bytes = next(
                        (item[1] for item in msg_data if isinstance(item, tuple) and len(item) >= 2),
                        None,
                    )
                    if not raw_bytes:
                        continue
                    parsed = email.message_from_bytes(raw_bytes)
                    from_raw = _decode_mime_header(parsed.get("From"))
                    _, from_addr = parseaddr(from_raw)
                    msg_id = (parsed.get("Message-ID") or "").strip()
                    from_email = from_addr.lower()
                    subject = _decode_mime_header(parsed.get("Subject"))
                    date_str = (parsed.get("Date") or "").strip()

                    if msg_id:
                        msg_id_key = msg_id.lower()
                        if msg_id_key in seen_message_ids or msg_id_key in skip_keys:
                            continue
                        seen_message_ids.add(msg_id_key)
                    else:
                        fb_key = (from_email, subject, date_str)
                        if fb_key in seen_fallback_keys:
                            continue
                        seen_fallback_keys.add(fb_key)

                    record = EmailMessage(
                        uid=uid_str,
                        message_id=msg_id,
                        in_reply_to=(parsed.get("In-Reply-To") or "").strip(),
                        references=(parsed.get("References") or "").strip(),
                        from_raw=from_raw,
                        from_email=from_email,
                        subject=subject,
                        date=date_str,
                        body=_extract_body(parsed),
                    )
                    results.append(
                        {
                            "uid": record.uid,
                            "folder": folder,
                            "message_id": record.message_id,
                            "in_reply_to": record.in_reply_to,
                            "references": record.references,
                            "from_raw": record.from_raw,
                            "from_email": record.from_email,
                            "subject": record.subject,
                            "date": record.date,
                            "body": record.body,
                            "attachments": _extract_attachments(parsed),
                        }
                    )
        if limit > 0 and len(results) > limit:
            results = results[-limit:]
        return results
