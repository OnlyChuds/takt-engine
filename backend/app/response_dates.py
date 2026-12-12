"""Distinguish dated replies from commercial signing targets in inbound mail."""

import re
from datetime import date


def signing_target_only(body: str, due: str) -> bool:
    """Correct legacy extractions only when the date occurs solely as a signing target."""
    try:
        day = date.fromisoformat(due)
    except (TypeError, ValueError):
        return False
    month = day.strftime("%B")
    stamp = rf"\b(?:{day.isoformat()}|{day.day} {month}(?: {day.year})?|{month} {day.day}(?:,? {day.year})?)\b"
    mentions = list(re.finditer(stamp, body, re.I))
    return bool(mentions) and all(
        re.search(r"\b(?:signed|signing|signature|sign|renewal)\s+(?:well\s+)?(?:by|before|on)\s*$",
                  body[:match.start()], re.I) for match in mentions
    )


def response_date(value: object, quote: object, body: str, *, absent: bool) -> str | None:
    try:
        due = date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return None
    if absent:
        return due  # The absence handler uses this as the return date.
    if not isinstance(quote, str) or not quote.strip() or quote.strip() not in body:
        return None
    return None if signing_target_only(quote, due) or signing_target_only(body, due) else due
