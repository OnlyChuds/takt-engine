"""Choose the next reminder from the last sent message, in its local time."""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone

SIMULATION_FOLLOWUP = timedelta(minutes=10)

_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_DATE = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}} {_MONTH}(?: \d{{4}})?|"
    rf"{_MONTH} \d{{1,2}}(?:,? \d{{4}})?|today|tomorrow)\b", re.I,
)
_CLOCK = re.compile(
    r"\b(?P<hour>[01]?\d|2[0-3])(?::(?P<minute>[0-5]\d)|(?=\s*[ap]m\b))"
    r"\s*(?P<ampm>[ap]m)?\s*(?P<zone>CEST|CET|UTC|GMT)?\b", re.I,
)
_DEADLINE = re.compile(
    r"\b(?:by|before|until|no later than|deadline(?: of| is|:)?|due on|"
    r"(?:follow up|check back|contact (?:me|us)|reply|respond) (?:on|at|after))\s+"
    r"([^.!?;\n]{1,85})", re.I,
)
_RELATIVE = re.compile(
    r"\b(?:within|(?:follow up|check back|respond|reply) in)\s+"
    r"(\d{1,4}|one|two|three|four|an?)\s+(minutes?|hours?|days?)\b", re.I,
)
_BUSINESS = re.compile(r"\b(?:EOD|COB|(?:end|close) of (?:business|day))\b", re.I)


def _deadline(fragment: str, sent: datetime) -> datetime | None:
    dates = list(_DATE.finditer(fragment))
    clock = _CLOCK.search(fragment)
    business = _BUSINESS.search(fragment)
    if not (dates or clock or business):
        return None
    zone = sent.tzinfo
    at = time.max
    if clock:
        hour = int(clock["hour"])
        if clock["ampm"]:
            hour = hour % 12 + (12 if clock["ampm"].lower() == "pm" else 0)
        at = time(hour, int(clock["minute"] or 0))
        if clock["zone"]:
            offset = {"CEST": 2, "CET": 1, "UTC": 0, "GMT": 0}[clock["zone"].upper()]
            zone = timezone(timedelta(hours=offset))
    elif business:
        at = time(17)
    day = sent.astimezone(zone).date()
    if dates:
        # Prefer an explicit date in phrases such as "today, 2026-12-14".
        raw = dates[-1].group().lower().replace(",", "")
        if raw == "tomorrow":
            day += timedelta(days=1)
        elif raw != "today":
            if " " in raw and not re.search(r"\d{4}$", raw):
                raw += f" {day.year}"
            for fmt in ("%Y-%m-%d", "%d %B %Y", "%B %d %Y", "%d %b %Y", "%b %d %Y"):
                try:
                    day = datetime.strptime(raw, fmt).date()
                    break
                except ValueError:
                    continue
            else:
                return None
    return datetime.combine(day, at, tzinfo=zone)


def next_followup_at(sent: datetime, body: str) -> datetime:
    """Ignore quoted history and incidental dates such as order and invoice dates."""
    text = re.split(r"(?im)^(?:>|On .+ wrote:|---+ Original Message|ERP schedule \(|\[Ref:)", body or "", maxsplit=1)[0]
    deadlines = []
    for match in _RELATIVE.finditer(text):
        number, unit = match.groups()
        words = {"one": 1, "two": 2, "three": 3, "four": 4, "a": 1, "an": 1}
        count = int(number) if number.isdigit() else words[number.lower()]
        if count:
            deadlines.append(sent + timedelta(**{unit.lower().rstrip("s") + "s": count}))
    for match in _DEADLINE.finditer(text):
        due = _deadline(match.group(1), sent)
        if due and due > sent:
            deadlines.append(due)
    return max(deadlines, default=sent + timedelta(hours=1))
