"""Distinguish dated replies from commercial signing targets in inbound mail."""

import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime


_HISTORY = re.compile(r"(?im)^(?:\s*>|On .+ wrote:|[- ]+Original Message|Begin forwarded message:)")
_REPLY = re.compile(
    r"\b(?:we|I|our (?:finance |procurement )?team)(?:['’]ll| (?:will|shall))\s+"
    r"(?:reply|respond|report|revert|confirm|update|let you know|get back to you|"
    r"(?:send|share|provide|return|issue)\b[^.;!?\n]{0,90}?\b"
    r"(?:decision|reconciliation|results?|confirmation|status|report|update|details|"
    r"answers?|feedback|workbook|schedule|documents?|notice|records?|findings|plan))\b", re.I,
)


def _stamp(day: date, *, yearless: bool) -> str:
    month = rf"(?:{day:%B}|{day:%b})"
    year = rf"(?:,? {day.year})" + ("?" if yearless else "")
    return (rf"(?<!\w)(?:{day.isoformat()}|(?:{day.day} {month}|{month} {day.day})"
            rf"{year}(?!,? \d{{4}}))(?!\w)")


def _sent_day(raw: str | None) -> date | None:
    if raw:
        try:
            return datetime.fromisoformat(raw).date()
        except ValueError:
            try:
                return parsedate_to_datetime(raw).date()
            except (TypeError, ValueError, OverflowError):
                pass
    return None


def signing_target_only(body: str, due: str) -> bool:
    """Correct legacy extractions only when the date occurs solely as a signing target."""
    try:
        day = date.fromisoformat(due)
    except (TypeError, ValueError):
        return False
    original = _HISTORY.split(body, maxsplit=1)[0]
    mentions = list(re.finditer(_stamp(day, yearless=True), original, re.I))
    # Only repair unmistakable requests for signature, not a decision *about* renewal.
    return bool(mentions) and all(
        re.search(r"\b(?:want|need|would like|request)\s+(?:the |this |our )?"
                  r"(?:amendment|agreement|contract|renewal)(?: to be)? signed "
                  r"(?:well )?(?:by|before|on)\s*$", original[:match.start()], re.I)
        for match in mentions
    )


def response_date(value: object, quote: object, body: str, *, absent: bool,
                  sent_at: str | None = None) -> str | None:
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        return None
    original = _HISTORY.split(body, maxsplit=1)[0]
    if not isinstance(quote, str) or not quote.strip() or quote.strip() not in original:
        return None
    sent = _sent_day(sent_at)
    # Resolve yearless dates to the next occurrence, never to an arbitrary model-supplied year.
    yearless = bool(sent and day.year == sent.year + ((day.month, day.day) < (sent.month, sent.day)))
    deadline = rf"\b(?:by|before|on|until|no later than)\s+(?:noon (?:on )?|EOD )?{_stamp(day, yearless=yearless)}"
    if sent and day - sent in (timedelta(0), timedelta(days=1)):
        relative = "today" if day == sent else "tomorrow"
        deadline = rf"(?:{deadline}|\b(?:by\s+|until\s+)?{relative}\b)"
    for clause in re.split(r"[.;!?\n]|\s+(?:but|and then)\s+", quote.strip(), flags=re.I):
        if absent:
            promise = re.search(r"\b(?:out of (?:the )?office|away|back|return(?:ing)?)\b", clause, re.I)
        else:
            promise = _REPLY.search(clause)
        if not promise:
            continue
        tail = clause[promise.end():]
        # Don't attach the deadline of a second action (e.g. signing or shipping) to a reply.
        when = re.search(deadline, tail, re.I)
        if when and re.fullmatch(
            r"\s*(?:you\s*)?(?:(?:on|about|regarding|for)\s+(?:the |this |our )?"
            r"(?:renewal|amendment|contract|claim|reconciliation|review|order|shipment|case)\s*)?,?\s*",
            tail[:when.start()], re.I,
        ):
            return day.isoformat()
    return None
