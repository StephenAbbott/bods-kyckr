"""Date parsing and normalization utilities for BODS output.

Two rules govern everything here, both from the BODS dates guidance
(https://standard.openownership.org/en/main/standard/modelling/dates-guidance.html):

1. **Never fabricate precision.** If the source says "March 2022", the output
   must not claim 1 March 2022 was the actual date. BODS date fields are
   constrained to ``YYYY-MM-DD``, so the value has to be rounded — but the
   rounding must be *recorded*, not silently applied.
2. **Round in the direction the standard prescribes.** Unknown day → first day
   of the month. Unknown month → first day of the year.

``normalize_date_with_precision`` is the primitive: it returns the ISO date
*and* the precision that was actually available, so callers can attach a BODS
``annotations`` entry (motivation ``transformation``) recording what the source
really said. ``normalize_date`` is the convenience wrapper for callers that
don't need the precision.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Optional, Tuple

from dateutil import parser as dateutil_parser

# Precision actually available in the source string: "day", "month" or "year".
Precision = str

# Two probe defaults differing in year, month and day. dateutil fills any
# component missing from the input from the ``default`` argument, so parsing
# the same string against both probes and diffing the results tells us exactly
# which components the string really contained. Without this, dateutil's
# default (today) silently invents a day-of-month: "November 2018" parsed on
# the 14th of a month becomes 2018-11-14, a date the source never asserted.
_PROBE_A = datetime(1904, 5, 6)
_PROBE_B = datetime(1908, 9, 10)

_ISO_DAY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_ISO_YEAR_RE = re.compile(r"^(\d{4})$")
_ISO_DATETIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T")
_SLASHED_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def normalize_date_with_precision(
    date_str: Optional[str],
) -> Optional[Tuple[str, Precision]]:
    """Normalize a date string to ISO 8601, reporting the precision available.

    Returns ``(iso_date, precision)`` where ``iso_date`` is always a full
    ``YYYY-MM-DD`` value suitable for a BODS date field, and ``precision`` is
    ``"day"``, ``"month"`` or ``"year"`` describing what the source actually
    supplied. Returns ``None`` if nothing usable could be parsed.

    Rounding follows the BODS dates guidance: unknown day → first of month,
    unknown month → first of year.

    >>> normalize_date_with_precision("2022-03-15")
    ('2022-03-15', 'day')
    >>> normalize_date_with_precision("2022-03")
    ('2022-03-01', 'month')
    >>> normalize_date_with_precision("March 2022")
    ('2022-03-01', 'month')
    >>> normalize_date_with_precision("2022")
    ('2022-01-01', 'year')
    """
    if date_str is None or not str(date_str).strip():
        return None

    date_str = str(date_str).strip()

    match = _ISO_DAY_RE.match(date_str)
    if match:
        return date_str, "day"

    match = _ISO_MONTH_RE.match(date_str)
    if match:
        year, month = match.groups()
        return "{}-{}-01".format(year, month), "month"

    match = _ISO_YEAR_RE.match(date_str)
    if match:
        return "{}-01-01".format(match.group(1)), "year"

    # ISO 8601 with a time component — take the date portion.
    match = _ISO_DATETIME_RE.match(date_str)
    if match:
        return match.group(1), "day"

    # Unambiguous DD/MM/YYYY.
    match = _SLASHED_RE.match(date_str)
    if match:
        day, month, year = match.groups()
        return "{}-{}-{}".format(year, month.zfill(2), day.zfill(2)), "day"

    # Free-text fallback. Parse twice against different defaults so that
    # components absent from the input are detected rather than invented.
    try:
        probe_a = dateutil_parser.parse(date_str, dayfirst=True, default=_PROBE_A)
        probe_b = dateutil_parser.parse(date_str, dayfirst=True, default=_PROBE_B)
    except (ValueError, TypeError, OverflowError):
        return None

    if probe_a.year != probe_b.year:
        # No year in the input at all — a bare day/month is not a usable date.
        return None

    year_val = probe_a.year

    if probe_a.month != probe_b.month:
        # Month absent (and therefore day too): round to the start of the year.
        return "{:04d}-01-01".format(year_val), "year"

    month_val = probe_a.month

    if probe_a.day != probe_b.day:
        # Day absent: round to the start of the month.
        return "{:04d}-{:02d}-01".format(year_val, month_val), "month"

    return (
        "{:04d}-{:02d}-{:02d}".format(year_val, month_val, probe_a.day),
        "day",
    )


def normalize_date(date_str: Optional[str]) -> Optional[str]:
    """Normalize a date string to a full ISO 8601 ``YYYY-MM-DD`` value.

    Partial dates are rounded per the BODS dates guidance. Use
    ``normalize_date_with_precision`` when the caller needs to record that
    rounding in an annotation.
    """
    result = normalize_date_with_precision(date_str)
    return result[0] if result else None


def normalize_datetime(dt_str: Optional[str]) -> Optional[str]:
    """Normalize a datetime string to ISO 8601 (``YYYY-MM-DDTHH:MM:SSZ``)."""
    if dt_str is None or not str(dt_str).strip():
        return None

    dt_str = str(dt_str).strip()

    try:
        parsed = dateutil_parser.parse(dt_str)
    except (ValueError, TypeError, OverflowError):
        return None

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc)
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def current_date_iso() -> str:
    """Return today's date in ISO format."""
    return date.today().isoformat()


def current_datetime_iso() -> str:
    """Return the current UTC datetime in ISO format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
