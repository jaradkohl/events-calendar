"""Small iCalendar (``.ics``) reader used by the Mercantile adapter.

Google Calendar publishes a public iCalendar feed for shared calendars.  It is
the same data the site's embedded calendar loads, but it needs no API key and
can be expanded on the server.  This module deliberately implements just the
parts event pages use: VEVENT, DTSTART/DTEND, RRULE, EXDATE, location,
description, and cancellation status.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from dateutil.rrule import rrulestr


@dataclass
class IcsOccurrence:
    summary: str
    start: datetime
    end: datetime | None
    all_day: bool
    location: str = ""
    description: str = ""
    url: str = ""
    uid: str = ""


@dataclass
class _RawEvent:
    summary: str
    start: datetime
    end: datetime | None
    all_day: bool
    location: str
    description: str
    url: str
    uid: str
    rrule: str
    exdates: set[date] = field(default_factory=set)
    recurrence_date: date | None = None


def _unfold(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    unfolded: list[str] = []
    for line in lines:
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    return unfolded


def _parse_property(line: str) -> tuple[str, dict[str, str], str] | None:
    if ":" not in line:
        return None
    left, value = line.split(":", 1)
    parts = left.split(";")
    name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for part in parts[1:]:
        if "=" in part:
            key, param_value = part.split("=", 1)
            params[key.strip().upper()] = param_value.strip()
    return name, params, value


def _unescape(value: str) -> str:
    value = value.replace("\\N", "\n").replace("\\n", "\n")
    value = value.replace("\\,", ",").replace("\\;", ";")
    return value.replace("\\\\", "\\")


def _plain(value: str) -> str:
    value = _unescape(value)
    if "<" in value and ">" in value:
        value = BeautifulSoup(value, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", value).strip()


def _first(props: dict[str, list[tuple[dict[str, str], str]]], name: str) -> str:
    values = props.get(name)
    if not values:
        return ""
    return values[0][1]


def _parse_datetime(
    value: str, params: dict[str, str], tz: ZoneInfo
) -> tuple[datetime, bool] | None:
    value = value.strip()
    if not value:
        return None
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        try:
            return datetime.strptime(value[:8], "%Y%m%d").replace(tzinfo=tz), True
        except ValueError:
            return None

    if value.endswith("Z"):
        try:
            parsed = datetime.strptime(value, "%Y%m%dT%H%M%SZ")
        except ValueError:
            return None
        return parsed.replace(tzinfo=timezone.utc).astimezone(tz), False

    local_tz = tz
    tzid = params.get("TZID")
    if tzid:
        try:
            local_tz = ZoneInfo(tzid)
        except Exception:
            local_tz = tz

    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M%S%z"):
        try:
            parsed = datetime.strptime(value, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=local_tz)
        return parsed.astimezone(tz), False
    return None


def _parse_duration(value: str) -> timedelta | None:
    match = re.fullmatch(
        r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip()
    )
    if not match:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)


def _sanitize_rrule(rule: str) -> str:
    """Make the UNTIL value palatable to dateutil's aware-datetime mode."""
    rule = re.sub(r"UNTIL=(\d{8})(?!T)", r"UNTIL=\1T235959Z", rule)
    rule = re.sub(r"UNTIL=(\d{8}T\d{6})(?!Z)", r"UNTIL=\1Z", rule)
    return rule


def _normalize_all_day_end(
    start: datetime, end: datetime | None
) -> datetime | None:
    if end is None:
        return None
    if end.date() > start.date():
        end -= timedelta(days=1)
    return end.replace(hour=23, minute=59, second=59, microsecond=0)


def _overlaps(
    start: datetime, end: datetime | None, window_start: datetime, window_end: datetime
) -> bool:
    if end is not None:
        return end >= window_start and start <= window_end
    return window_start <= start <= window_end


def _parse_raw_events(text: str, tz: ZoneInfo) -> list[_RawEvent]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in _unfold(text):
        upper = line.strip().upper()
        if upper == "BEGIN:VEVENT":
            current = []
        elif upper == "END:VEVENT":
            if current is not None:
                blocks.append(current)
            current = None
        elif current is not None:
            current.append(line)

    events: list[_RawEvent] = []
    for block in blocks:
        props: dict[str, list[tuple[dict[str, str], str]]] = {}
        for line in block:
            parsed = _parse_property(line)
            if parsed is None:
                continue
            name, params, value = parsed
            props.setdefault(name, []).append((params, value))

        if not props.get("DTSTART"):
            continue
        status = _plain(_first(props, "STATUS")).upper()
        if "CANCEL" in status:
            continue

        start_values = props["DTSTART"]
        start_parsed = _parse_datetime(start_values[0][1], start_values[0][0], tz)
        if start_parsed is None:
            continue
        start, all_day = start_parsed

        end: datetime | None = None
        if props.get("DTEND"):
            end_values = props["DTEND"]
            end_parsed = _parse_datetime(end_values[0][1], end_values[0][0], tz)
            if end_parsed is not None:
                end = end_parsed[0]
        elif props.get("DURATION"):
            duration = _parse_duration(_first(props, "DURATION"))
            if duration is not None:
                end = start + duration

        if all_day:
            end = _normalize_all_day_end(start, end)

        exdates: set[date] = set()
        for params, value in props.get("EXDATE", []):
            for part in value.split(","):
                parsed = _parse_datetime(part, params, tz)
                if parsed is not None:
                    exdates.add(parsed[0].date())

        recurrence_date: date | None = None
        if props.get("RECURRENCE-ID"):
            recur_values = props["RECURRENCE-ID"]
            parsed = _parse_datetime(
                recur_values[0][1], recur_values[0][0], tz
            )
            if parsed is not None:
                recurrence_date = parsed[0].date()

        raw = _RawEvent(
            summary=_plain(_first(props, "SUMMARY")),
            start=start,
            end=end,
            all_day=all_day,
            location=_plain(_first(props, "LOCATION")),
            description=_plain(_first(props, "DESCRIPTION")),
            url=_plain(_first(props, "URL")),
            uid=_plain(_first(props, "UID")),
            rrule=_plain(_first(props, "RRULE")),
            exdates=exdates,
            recurrence_date=recurrence_date,
        )
        if raw.summary:
            events.append(raw)
    return events


def parse_ics(
    text: str,
    tz: ZoneInfo,
    window_start: datetime,
    window_end: datetime,
) -> list[IcsOccurrence]:
    """Expand VEVENTs (including RRULEs) into occurrences inside the window."""
    raw_events = _parse_raw_events(text, tz)
    overrides: dict[str, set[date]] = {}
    for event in raw_events:
        if event.recurrence_date is not None and event.uid:
            overrides.setdefault(event.uid, set()).add(event.recurrence_date)

    occurrences: list[IcsOccurrence] = []
    seen: set[tuple[str, datetime]] = set()

    def add(event: _RawEvent, start: datetime, end: datetime | None) -> None:
        if not _overlaps(start, end, window_start, window_end):
            return
        key = (event.uid, start)
        if key in seen:
            return
        seen.add(key)
        occurrences.append(
            IcsOccurrence(
                summary=event.summary,
                start=start,
                end=end,
                all_day=event.all_day,
                location=event.location,
                description=event.description,
                url=event.url,
                uid=event.uid,
            )
        )

    for event in raw_events:
        if event.recurrence_date is not None:
            add(event, event.start, event.end)
            continue

        if not event.rrule:
            add(event, event.start, event.end)
            continue

        duration = event.end - event.start if event.end is not None else None
        try:
            rule = rrulestr(_sanitize_rrule(event.rrule), dtstart=event.start)
            starts = rule.between(window_start, window_end, inc=True)
        except Exception:
            starts = []
        if not starts and _overlaps(
            event.start, event.end, window_start, window_end
        ):
            starts = [event.start]

        skipped = overrides.get(event.uid, set())
        for occurrence in starts:
            if occurrence.date() in event.exdates:
                continue
            if occurrence.date() in skipped:
                continue
            end = occurrence + duration if duration is not None else None
            add(event, occurrence, end)

    occurrences.sort(key=lambda item: item.start)
    return occurrences


def ics_feed_url(calendar_id: str) -> str:
    from urllib.parse import quote

    return (
        "https://calendar.google.com/calendar/ical/"
        f"{quote(calendar_id, safe='')}/public/basic.ics"
    )


def html_to_text(value: str) -> str:
    """Expose the small cleanup helper used by the adapter/tests."""
    return html.unescape(_plain(value))
