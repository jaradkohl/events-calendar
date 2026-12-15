"""Extractor for weekly schedules and human-written event listings.

This covers small-business pages (notably Wix sites) that publish a recurring
class timetable plus a handful of dated workshops, all as ordinary paragraphs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from ..dates import (
    MONTH_PATTERN,
    WEEKDAY_PATTERN,
    combine,
    find_time,
    infer_year,
    month_number,
    parse_month_day_set,
    weekday_number,
)
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event


DAY_LINE_RE = re.compile(
    rf"^(?P<day>{WEEKDAY_PATTERN})s?\b[\s,:\-–—]*(?P<rest>.*)$", re.IGNORECASE
)
SELECT_RE = re.compile(
    rf"^(?:select|selected)\s+(?P<day>{WEEKDAY_PATTERN})s?\s+(?P<rest>.*)$",
    re.IGNORECASE,
)
DATE_AT_START_RE = re.compile(
    rf"^(?P<prefix>"
    rf"(?:(?:{WEEKDAY_PATTERN})s?\s*,?\s+)?"
    rf"(?P<month>{MONTH_PATTERN})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"(?:\s*,?\s*(?P<year>\d{{4}}))?"
    rf"(?:\s*(?:-|–|—|to)\s*"
    rf"(?:(?:{WEEKDAY_PATTERN})s?\s*,?\s+)?"
    rf"(?P<month2>{MONTH_PATTERN})\s+(?P<day2>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"(?:\s*,?\s*(?P<year2>\d{{4}}))?"
    rf")?)"
    rf"(?P<rest>.*)$",
    re.IGNORECASE,
)
HAS_MONTH_DAY_RE = re.compile(rf"{MONTH_PATTERN}\s+\d{{1,2}}", re.IGNORECASE)
SERIES_DATE_RE = re.compile(
    rf"^(?P<month>{MONTH_PATTERN})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s*:\s*$",
    re.IGNORECASE,
)
# Date labels are sometimes embedded mid-paragraph, e.g.
# "December 10th: Glutes & Abs ... December 17th: Core & More".
INLINE_DATE_LABEL_RE = re.compile(
    rf"(?P<month>{MONTH_PATTERN})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s*:",
    re.IGNORECASE,
)


@dataclass
class Block:
    text: str
    links: list[str]


@dataclass
class DateLine:
    start: date
    end: date | None
    extra_days: list[int]
    rest: str


def _blocks(ctx: ExtractContext) -> list[Block]:
    blocks: list[Block] = []
    for node in ctx.soup.select("p, h1, h2, h3, h4, li"):
        if node.find_parent(["nav", "footer", "header", "aside"]):
            continue
        if node.name == "li" and node.find("p"):
            continue
        if node.name in {"p", "h1", "h2", "h3", "h4"} and node.find(
            ["p", "h1", "h2", "h3", "h4", "li"]
        ):
            continue
        text = clean(node.get_text(" ", strip=True))
        if not text:
            continue
        if blocks and blocks[-1].text == text:
            continue
        links = [abs_url(ctx.url, link.get("href")) for link in node.find_all("a", href=True)]
        blocks.append(Block(text, [link for link in links if link]))
    return blocks


def _first_link(blocks: list[Block], start: int, count: int) -> str:
    for block in blocks[start : start + count]:
        if block.links:
            return block.links[0]
    return ""


def _parse_date_line(text: str, reference: date) -> DateLine | None:
    match = DATE_AT_START_RE.match(text or "")
    if not match:
        return None
    month = month_number(match.group("month"))
    if not month:
        return None
    try:
        day = int(match.group("day"))
    except (TypeError, ValueError):
        return None

    year = match.group("year")
    try:
        start = date(int(year), month, day) if year else infer_year(month, day, reference)
    except ValueError:
        return None
    if not start:
        return None

    end = None
    if match.group("month2"):
        month2 = month_number(match.group("month2"))
        try:
            day2 = int(match.group("day2"))
        except (TypeError, ValueError):
            day2 = None
        if month2 and day2:
            year2 = match.group("year2")
            try:
                end = date(int(year2), month2, day2) if year2 else infer_year(
                    month2, day2, start, forward_bias_days=0
                )
            except ValueError:
                end = None
            if end and end < start:
                try:
                    end = end.replace(year=end.year + 1)
                except ValueError:
                    end = None

    rest = (match.group("rest") or "").strip()
    extra_days: list[int] = []
    for extra in re.finditer(
        r"(?:\band\b|&|,)\s+(\d{1,2})(?:st|nd|rd|th)?(?!\d)", rest, re.IGNORECASE
    ):
        value = int(extra.group(1))
        if 1 <= value <= 31 and value != day and value not in extra_days:
            extra_days.append(value)

    return DateLine(start=start, end=end, extra_days=extra_days, rest=rest)


def _find_title_before(blocks: list[Block], index: int, reference: date) -> str | None:
    for cursor in range(index - 1, max(index - 6, -1), -1):
        text = blocks[cursor].text
        if not text:
            continue
        if _parse_date_line(text, reference):
            continue
        if DAY_LINE_RE.match(text) and find_time(text):
            continue
        if SELECT_RE.match(text):
            continue
        if re.match(r"^(with|at|by|held at|featuring|hosted by)\b", text, re.IGNORECASE):
            continue
        if len(text) < 3:
            continue
        title = text.strip(" –—:-|")
        if cursor - 1 >= 0:
            previous = blocks[cursor - 1].text.strip()
            if (
                previous.endswith(":")
                and 3 <= len(previous) <= 100
                and not _parse_date_line(previous, reference)
                and not find_time(previous)
            ):
                title = f"{previous} {title}"
        return clean(title) or None
    return None


def _description_after(blocks: list[Block], index: int, reference: date) -> tuple[str, int]:
    parts: list[str] = []
    cursor = index + 1
    limit = min(index + 10, len(blocks))
    while cursor < limit:
        text = blocks[cursor].text
        if _parse_date_line(text, reference) or SERIES_DATE_RE.match(text):
            break
        if DAY_LINE_RE.match(text) and find_time(text):
            break
        if cursor + 1 < len(blocks) and _parse_date_line(blocks[cursor + 1].text, reference):
            break
        parts.append(text)
        cursor += 1
        if sum(len(part) for part in parts) > 900:
            break
    return " ".join(parts), cursor


def _clock_from_blocks(blocks: list[Block], index: int, rest: str, reference: date):
    clock = find_time(rest)
    if clock:
        return clock
    for cursor in range(index + 1, min(index + 3, len(blocks))):
        text = blocks[cursor].text
        if _parse_date_line(text, reference) or SERIES_DATE_RE.match(text):
            break
        clock = find_time(text)
        if clock:
            return clock
    return None


class ScheduleExtractor:
    name = "schedule"

    def matches(self, ctx: ExtractContext) -> bool:
        text = ctx.soup.get_text(" ", strip=True)
        return bool(
            re.search(
                r"\d{1,2}:\d{2}\s*(?:a\.?m\.?|p\.?m\.?)?\s*(?:-|–|—|to)\s*"
                r"\d{1,2}:\d{2}",
                text,
                re.IGNORECASE,
            )
        )

    def extract(self, ctx: ExtractContext) -> list[Event]:
        blocks = _blocks(ctx)
        if not blocks:
            return []
        reference = ctx.now.date()
        events: list[Event] = []
        events.extend(self._recurring_events(ctx, blocks, reference))
        events.extend(self._dated_events(ctx, blocks, reference))
        events.extend(self._series_events(ctx, blocks, reference))

        unique: dict[tuple[str, str], Event] = {}
        for event in events:
            unique.setdefault((event.title.lower(), event.start.isoformat()), event)
        return list(unique.values())

    def _recurring_events(
        self, ctx: ExtractContext, blocks: list[Block], reference: date
    ) -> list[Event]:
        if not ctx.source.include_recurring:
            return []

        events: list[Event] = []
        for index, block in enumerate(blocks):
            match = DAY_LINE_RE.match(block.text)
            if not match:
                continue
            rest = match.group("rest").strip()
            if HAS_MONTH_DAY_RE.search(rest):
                continue
            if re.search(r"\bselect(?:ed)?\b", block.text, re.IGNORECASE):
                continue
            clock = find_time(rest)
            if not clock:
                continue
            weekday = weekday_number(match.group("day"))
            if weekday is None:
                continue

            title = clean(
                (rest[: clock.start_index] + " " + rest[clock.end_index:]).strip(" –—:-|,;")
            )
            if not title and index + 1 < len(blocks):
                candidate = blocks[index + 1].text
                if (
                    not DAY_LINE_RE.match(candidate)
                    and not _parse_date_line(candidate, reference)
                    and not SERIES_DATE_RE.match(candidate)
                    and not find_time(candidate)
                    and len(candidate) >= 3
                ):
                    title = candidate
            if not title or len(title) > 160:
                continue

            exceptions: set[tuple[int, int]] = set()
            for cursor in range(index + 1, min(index + 6, len(blocks))):
                text = blocks[cursor].text
                if re.search(
                    r"will not be held|no class|not held|cancell?ed|no (?:morning|evening) class",
                    text,
                    re.IGNORECASE,
                ):
                    exceptions |= parse_month_day_set(text)
                if cursor > index + 1 and DAY_LINE_RE.match(text) and find_time(text):
                    break

            link = _first_link(blocks, index, 3)
            description = f"Recurring weekly on {['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'][weekday]}s."

            cursor_date = ctx.window_start.date()
            cursor_date += timedelta(days=(weekday - cursor_date.weekday()) % 7)
            while cursor_date <= ctx.window_end.date():
                if (cursor_date.month, cursor_date.day) not in exceptions:
                    start = combine(cursor_date, clock.start, ctx.tz)
                    end = combine(cursor_date, clock.end, ctx.tz) if clock.end else None
                    if end is not None and end <= start:
                        end += timedelta(days=1)
                    event = make_event(
                        ctx,
                        title=title,
                        start=start,
                        end=end,
                        all_day=False,
                        url=link,
                        description=description,
                        extractor=self.name,
                    )
                    if event:
                        events.append(event)
                cursor_date += timedelta(days=7)
        return events

    def _dated_events(
        self, ctx: ExtractContext, blocks: list[Block], reference: date
    ) -> list[Event]:
        events: list[Event] = []
        for index, block in enumerate(blocks):
            date_line = _parse_date_line(block.text, reference)
            if not date_line:
                continue
            if date_line.rest.startswith(":") and not find_time(date_line.rest):
                # A series label such as "December 3rd:" -- handled separately.
                continue

            clock = _clock_from_blocks(blocks, index, date_line.rest, reference)
            title = _find_title_before(blocks, index, reference)
            if not title:
                candidate = re.sub(r"^[\s|–—:,-]+", "", date_line.rest)
                candidate = re.split(r"[|–—]", candidate, maxsplit=1)[0].strip()
                if len(re.findall(r"[A-Za-z]", candidate)) >= 3:
                    title = candidate
            if not title:
                continue

            description, _ = _description_after(blocks, index, reference)
            link = _first_link(blocks, index, 3)
            dates = [date_line.start]
            for extra in date_line.extra_days:
                try:
                    extra_date = date_line.start.replace(day=extra)
                except ValueError:
                    continue
                if extra_date not in dates:
                    dates.append(extra_date)

            for event_date in dates:
                if clock:
                    start = combine(event_date, clock.start, ctx.tz)
                    all_day = False
                else:
                    start = datetime(
                        event_date.year, event_date.month, event_date.day, tzinfo=ctx.tz
                    )
                    all_day = True

                end = None
                if date_line.end:
                    if clock and clock.end:
                        end = combine(date_line.end, clock.end, ctx.tz)
                    else:
                        end = datetime(
                            date_line.end.year,
                            date_line.end.month,
                            date_line.end.day,
                            23,
                            59,
                            59,
                            tzinfo=ctx.tz,
                        )
                elif clock and clock.end:
                    end = combine(event_date, clock.end, ctx.tz)
                    if end <= start:
                        end += timedelta(days=1)

                event = make_event(
                    ctx,
                    title=title,
                    start=start,
                    end=end,
                    all_day=all_day,
                    url=link,
                    description=description,
                    extractor=self.name,
                )
                if event:
                    events.append(event)
        return events

    def _series_events(
        self, ctx: ExtractContext, blocks: list[Block], reference: date
    ) -> list[Event]:
        """Handle "Select Thursdays 5:45-6:30pm" followed by date labels."""
        events: list[Event] = []
        for index, block in enumerate(blocks):
            match = SELECT_RE.match(block.text)
            if not match:
                continue
            clock = find_time(match.group("rest"))
            if not clock:
                continue
            title = _find_title_before(blocks, index, reference)
            if not title:
                continue
            selected_weekday = weekday_number(match.group("day"))
            seen_dates: set[date] = set()

            for cursor in range(index + 1, min(index + 12, len(blocks))):
                text = blocks[cursor].text
                if SELECT_RE.match(text):
                    break

                candidates: list[re.Match] = []
                standalone = SERIES_DATE_RE.match(text)
                if standalone:
                    candidates.append(standalone)
                candidates.extend(INLINE_DATE_LABEL_RE.finditer(text))

                for date_match in candidates:
                    month = month_number(date_match.group("month"))
                    try:
                        day = int(date_match.group("day"))
                    except (TypeError, ValueError):
                        continue
                    if not month:
                        continue
                    event_date = infer_year(month, day, reference)
                    if not event_date or event_date in seen_dates:
                        continue
                    if (
                        selected_weekday is not None
                        and event_date.weekday() != selected_weekday
                    ):
                        continue
                    seen_dates.add(event_date)

                    description, _ = _description_after(blocks, cursor, reference)
                    start = combine(event_date, clock.start, ctx.tz)
                    end = combine(event_date, clock.end, ctx.tz) if clock.end else None
                    if end is not None and end <= start:
                        end += timedelta(days=1)
                    event = make_event(
                        ctx,
                        title=title,
                        start=start,
                        end=end,
                        all_day=False,
                        url=_first_link(blocks, cursor, 3),
                        description=description,
                        extractor=self.name,
                    )
                    if event:
                        events.append(event)
        return events
