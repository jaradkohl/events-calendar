"""Date, time, and human-readable date parsing helpers.

The web is full of inconsistent date formats.  The functions here are
deliberately forgiving: they accept ISO-8601, schema.org dates, Google
Calendar export timestamps, and common English date/time phrases.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

try:  # python-dateutil is a dependency, but keep the fallback graceful.
    from dateutil import parser as _dateutil_parser
except Exception:  # pragma: no cover
    _dateutil_parser = None


WEEKDAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
WEEKDAY_INDEX = {name.lower(): i for i, name in enumerate(WEEKDAYS)}
WEEKDAY_INDEX.update({name[:3].lower(): i for i, name in enumerate(WEEKDAYS)})
WEEKDAY_INDEX.update({"tues": 1, "weds": 2, "thur": 3, "thurs": 3})

MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
MONTH_INDEX = {name.lower(): i for i, name in enumerate(MONTHS, start=1)}
MONTH_INDEX.update({name[:3].lower(): i for i, name in enumerate(MONTHS, start=1)})
MONTH_INDEX["sept"] = 9

WEEKDAY_PATTERN = (
    r"(?:Mon(?:day)?|Tue(?:sday|s)?|Wed(?:nesday)?|Thu(?:rsday|rs|r)?|"
    r"Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)"
)
MONTH_PATTERN = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember|t)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)"
)

_MONTH_DAY_RE = re.compile(
    rf"(?P<month>{MONTH_PATTERN})\.?\s+"
    rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"(?:\s*,?\s*(?P<year>\d{{4}}))?",
    re.IGNORECASE,
)

_TIME_TOKEN = (
    r"(?P<{p}h>\d{{1,2}})(?::(?P<{p}m>\d{{2}}))?"
    r"\s*(?P<{p}ap>a\.?m\.?|p\.?m\.?)?"
)
_RANGE_RE = re.compile(
    _TIME_TOKEN.format(p="a")
    + r"\s*(?:-|–|—|~|to|until|and)\s*"
    + _TIME_TOKEN.format(p="b"),
    re.IGNORECASE,
)
_SINGLE_MERIDIEM_RE = re.compile(
    r"(?<![\d:])(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*"
    r"(?P<ap>a\.?m\.?|p\.?m\.?)(?![\w])",
    re.IGNORECASE,
)
_AT_TIME_RE = re.compile(
    r"\b(?:at|from)\s+(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\b",
    re.IGNORECASE,
)
_WORD_TIME_RE = re.compile(r"\b(?P<word>noon|midnight)\b", re.IGNORECASE)


@dataclass
class TimeRange:
    """A time or time range found inside a line of text."""

    start: time
    end: time | None
    matched: str
    start_index: int
    end_index: int


def month_number(name: str) -> int | None:
    key = name.strip().rstrip(".").lower()
    return MONTH_INDEX.get(key) or MONTH_INDEX.get(key[:3])


def weekday_number(name: str) -> int | None:
    key = name.strip().rstrip(".").lower()
    return WEEKDAY_INDEX.get(key) or WEEKDAY_INDEX.get(key[:3])


def _infer_meridiem(hour: int) -> str:
    """Best guess for a bare hour (8-11 => AM, 12-7 => PM)."""
    if hour == 0 or hour == 12:
        return "pm" if hour == 12 else "am"
    if 8 <= hour <= 11:
        return "am"
    return "pm"


def _clock(hour: int, minute: int, meridiem: str | None) -> time | None:
    if not 0 <= minute <= 59:
        return None
    if meridiem:
        if not 0 <= hour <= 12:
            return None
        h = hour % 12
        if meridiem.lower().startswith("p"):
            h += 12
        return time(h, minute)
    if not 0 <= hour <= 23:
        return None
    return time(hour, minute)


def _meridiem_letter(value: str | None) -> str | None:
    if not value:
        return None
    value = value.lower().replace(".", "")
    if value.startswith("p"):
        return "pm"
    if value.startswith("a"):
        return "am"
    return None


def _parse_range_match(match: re.Match) -> TimeRange | None:
    ah, am = match.group("ah"), match.group("am")
    bh, bm = match.group("bh"), match.group("bm")
    aap = _meridiem_letter(match.group("aap"))
    bap = _meridiem_letter(match.group("bap"))

    # A range without any colon or am/pm marker is too ambiguous ("3-4").
    if not (am or bm or aap or bap):
        return None

    a_hour, b_hour = int(ah), int(bh)
    a_min = int(am or 0)
    b_min = int(bm or 0)

    if aap is None and bap is None:
        aap = _infer_meridiem(a_hour)
        bap = _infer_meridiem(b_hour)
    elif aap is None:
        # "6:30-7:45pm" -> both PM; "11:30-1:00pm" -> 11:30 AM, 1 PM
        if a_hour <= b_hour and b_hour <= 12:
            aap = bap
        else:
            aap = _infer_meridiem(a_hour)
    elif bap is None:
        # "10:00-11:30am" -> both AM
        if b_hour >= a_hour:
            bap = aap
        else:
            bap = _infer_meridiem(b_hour)

    start = _clock(a_hour, a_min, aap)
    end = _clock(b_hour, b_min, bap)
    if start is None or end is None:
        return None

    # A bare end hour that lands before the start probably means PM or the
    # next day.  Prefer the next reasonable time on the same day, but keep an
    # explicit AM/PM marker (e.g. "11:00pm-1:00am") so the caller can roll the
    # end into the next day.
    if end <= start and bap is None:
        bumped = _clock(b_hour + 12, b_min, None)
        if bumped is not None and end != bumped:
            end = bumped
    return TimeRange(start, end, match.group(0).strip(), match.start(), match.end())


def find_time_range(text: str) -> TimeRange | None:
    """Find the first clock range in *text* (e.g. ``6:30-7:45pm``)."""
    if not text:
        return None
    for match in _RANGE_RE.finditer(text):
        parsed = _parse_range_match(match)
        if parsed:
            return parsed
    return None


def find_time(text: str) -> TimeRange | None:
    """Find the first time or time range in *text*.

    Preference order: explicit range, explicit single time (``7pm``),
    then a bare time introduced by "at" (``at 7``).
    """
    if not text:
        return None
    ranged = find_time_range(text)
    if ranged:
        return ranged

    word_match = _WORD_TIME_RE.search(text)
    meridiem_match = _SINGLE_MERIDIEM_RE.search(text)
    if word_match and (meridiem_match is None or word_match.start() <= meridiem_match.start()):
        start = time(12, 0) if word_match.group("word").lower() == "noon" else time(0, 0)
        end = None
        end_index = word_match.end()
        tail = text[word_match.end() :]
        connector = re.match(r"\s*(?:to|until|through|-|–|—|and)\s+", tail, re.IGNORECASE)
        if connector:
            after = tail[connector.end() :]
            following = find_time_range(after) or _SINGLE_MERIDIEM_RE.search(after)
            if following:
                if isinstance(following, TimeRange):
                    end = following.end or following.start
                    end_index = word_match.end() + connector.end() + following.end_index
                else:
                    hour = int(following.group("h"))
                    minute = int(following.group("m") or 0)
                    end = _clock(hour, minute, _meridiem_letter(following.group("ap")))
                    end_index = word_match.end() + connector.end() + following.end()
        matched = text[word_match.start() : end_index].strip()
        return TimeRange(start, end, matched, word_match.start(), end_index)

    match = meridiem_match
    if match:
        hour = int(match.group("h"))
        minute = int(match.group("m") or 0)
        meridiem = _meridiem_letter(match.group("ap"))
        value = _clock(hour, minute, meridiem)
        if value:
            return TimeRange(value, None, match.group(0).strip(), match.start(), match.end())

    match = _AT_TIME_RE.search(text)
    if match:
        hour = int(match.group("h"))
        minute = int(match.group("m") or 0)
        if 0 <= hour <= 23:
            value = _clock(hour, minute, _infer_meridiem(hour))
            if value:
                return TimeRange(value, None, match.group(0).strip(), match.start(), match.end())
    return None


def parse_iso_single(value: str, tz: ZoneInfo) -> tuple[datetime, bool] | None:
    """Parse a single ISO-ish date/time.  Returns (datetime, all_day)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    date_only = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if date_only:
        year, month, day = (int(part) for part in date_only.groups())
        try:
            return datetime(year, month, day, tzinfo=tz), True
        except ValueError:
            return None

    normalized = text.replace("Z", "+00:00")
    # "+0000" -> "+00:00" for fromisoformat
    normalized = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", normalized)
    try:
        value_dt = datetime.fromisoformat(normalized)
    except ValueError:
        if _dateutil_parser is None:
            return None
        try:
            value_dt = _dateutil_parser.parse(text)
        except (ValueError, OverflowError):
            return None

    if value_dt.tzinfo is None:
        value_dt = value_dt.replace(tzinfo=tz)
    else:
        value_dt = value_dt.astimezone(tz)
    has_explicit_time = bool(re.search(r"[T ]\d{1,2}:\d{2}", text))
    return value_dt, not has_explicit_time


def parse_iso_range(value: str, tz: ZoneInfo) -> tuple[datetime, datetime | None, bool] | None:
    """Parse an ISO date, datetime, or range (``start/end``)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    if "/" in text:
        left, right = (part.strip() for part in text.split("/", 1))
        if left and right and re.match(r"^\d{4}-\d{2}-\d{2}", left) and re.match(
            r"^\d{4}-\d{2}-\d{2}", right
        ):
            first = parse_iso_single(left, tz)
            second = parse_iso_single(right, tz)
            if first and second:
                start, start_all_day = first
                end, end_all_day = second
                if start_all_day and end_all_day:
                    # schema.org uses an exclusive end date for all-day events.
                    end = end.replace(hour=23, minute=59, second=59)
                return start, end, start_all_day and end_all_day

    single = parse_iso_single(text, tz)
    if not single:
        return None
    start, all_day = single
    return start, None, all_day


def infer_year(month: int, day: int, reference: date, forward_bias_days: int = 45) -> date | None:
    """Pick the year that puts a month/day closest to *reference*.

    Dates up to ``forward_bias_days`` in the past are considered current;
    older dates are pushed to the next year so a December post listing
    "January 8" still resolves to the upcoming January.  The past allowance is
    generous enough to keep a monthly calendar's recent dates in the current
    year when it is published a few weeks late.
    """
    candidates: list[tuple[int, date]] = []
    for year in (reference.year - 1, reference.year, reference.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        delta = (candidate - reference).days
        score = abs(delta)
        if delta < -forward_bias_days:
            score += 366
        candidates.append((score, candidate))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])[1]


def parse_human_date(text: str, reference: date, tz: ZoneInfo) -> datetime | None:
    """Parse phrases like ``Saturday, December 12th`` or ``12/12/2026``."""
    if not text:
        return None

    # Only let dateutil near text that is actually ISO-shaped.  Otherwise it
    # happily guesses the current year for "January 8", which is wrong when a
    # December page is listing upcoming January dates.
    if re.match(r"^\d{4}-\d{2}-\d{2}(?:[T ].*)?$", text.strip()):
        iso = parse_iso_single(text, tz)
        if iso:
            return iso[0]

    match = _MONTH_DAY_RE.search(text)
    if match:
        month = month_number(match.group("month"))
        day = int(match.group("day"))
        year_text = match.group("year")
        if month:
            if year_text:
                try:
                    return datetime(int(year_text), month, day, tzinfo=tz)
                except ValueError:
                    return None
            inferred = infer_year(month, day, reference)
            if inferred:
                return datetime(inferred.year, inferred.month, inferred.day, tzinfo=tz)

    numeric = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", text)
    if numeric:
        month, day = int(numeric.group(1)), int(numeric.group(2))
        year_text = numeric.group(3)
        year = int(year_text) if year_text else None
        if year is not None and year < 100:
            year += 2000
        try:
            resolved = date(year, month, day) if year else infer_year(month, day, reference)
        except ValueError:
            resolved = None
        if resolved:
            return datetime(resolved.year, resolved.month, resolved.day, tzinfo=tz)

    return None


def parse_month_day_set(text: str) -> set[tuple[int, int]]:
    """Return all (month, day) pairs mentioned in *text* (used for exceptions)."""
    pairs: set[tuple[int, int]] = set()
    for match in _MONTH_DAY_RE.finditer(text or ""):
        month = month_number(match.group("month"))
        if month:
            try:
                pairs.add((month, int(match.group("day"))))
            except ValueError:
                continue
    return pairs


def combine(date_value: date, time_value: time, tz: ZoneInfo) -> datetime:
    return datetime.combine(date_value, time_value).replace(tzinfo=tz)


def format_clock(value: datetime) -> str:
    hour = value.hour % 12 or 12
    suffix = "AM" if value.hour < 12 else "PM"
    return f"{hour}:{value.minute:02d} {suffix}"


def format_time_range(start: datetime, end: datetime | None, all_day: bool) -> str:
    if all_day:
        return "All day"
    if not end:
        return format_clock(start)
    if end.date() == start.date():
        return f"{format_clock(start)} – {format_clock(end)}"
    return f"{format_clock(start)} – {format_clock(end)} (+{ (end.date() - start.date()).days }d)"


def human_date(value: datetime) -> str:
    return f"{value.strftime('%A, %B')} {value.day}, {value.year}"


def short_date(value: datetime) -> str:
    return f"{value.strftime('%a, %b')} {value.day}"


def date_only(value: datetime) -> date:
    return value.date()


def add_days(value: datetime, days: int) -> datetime:
    return value + timedelta(days=days)
