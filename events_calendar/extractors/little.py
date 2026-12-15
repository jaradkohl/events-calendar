"""Adapter for The Little Theatre (thelittle.org).

The events index lists each film with its dates in the card title, while the
film's detail page carries the actual screening times.  The adapter follows
those links so the calendar gets real showtimes instead of only all-day cards.
When fetching detail pages is not possible it falls back to the dates embedded
in the index titles.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Tag

from ..dates import (
    MONTH_PATTERN,
    WEEKDAY_PATTERN,
    combine,
    find_time,
    infer_year,
    month_number,
    parse_human_date,
)
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event, text_of

MAX_DETAIL_PAGES = 40

DATE_START_RE = re.compile(
    rf"^(?P<prefix>"
    rf"(?:(?:{WEEKDAY_PATTERN})s?\s*,?\s+)?"
    rf"(?P<month>{MONTH_PATTERN})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"(?:\s*,?\s*(?P<year>\d{{4}}))?"
    rf")",
    re.IGNORECASE,
)
DATE_ONLY_RE = re.compile(
    rf"^(?:(?:{WEEKDAY_PATTERN})s?\s*,?\s+)?"
    rf"{MONTH_PATTERN}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,?\s*\d{{4}})?"
    rf"(?:\s*(?:-|–|—|to|through)\s*"
    rf"(?:(?:{WEEKDAY_PATTERN})s?\s*,?\s+)?"
    rf"{MONTH_PATTERN}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?"
    rf"(?:\s*,?\s*\d{{4}})?)?$",
    re.IGNORECASE,
)
TIME_TOKEN_RE = re.compile(
    r"(?<![\d:])(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*"
    r"(?P<ap>a\.?m\.?|p\.?m\.?)(?![\w])",
    re.IGNORECASE,
)
THEATRE_RE = re.compile(r"\[([^\]]{1,40})\]", re.IGNORECASE)
SECTION_STOP_RE = re.compile(
    r"^(?:synopsis|trailer|community partner|about|related|share|leave a comment)",
    re.IGNORECASE,
)


def _clock(hour: int, minute: int, meridiem: str) -> time | None:
    if not 0 <= minute <= 59 or not 1 <= hour <= 12:
        return None
    value = hour % 12
    if meridiem.lower().startswith("p"):
        value += 12
    return time(value, minute)


def _times(text: str) -> list[tuple[time, str]]:
    """Return every clock time in *text* with a trailing theatre note."""
    found: list[tuple[time, str]] = []
    for match in TIME_TOKEN_RE.finditer(text or ""):
        value = _clock(
            int(match.group("h")), int(match.group("m") or 0), match.group("ap")
        )
        if value is None:
            continue
        tail = text[match.end() : match.end() + 60]
        note_match = THEATRE_RE.search(tail)
        note = note_match.group(1).strip() if note_match else ""
        found.append((value, note))
    return found


def _title_parts(title: str) -> tuple[str, str]:
    """Split a card title into ``(clean title, date suffix)``."""
    parts = re.split(r"\s+[–—-]\s+", title, maxsplit=1)
    if len(parts) == 2 and DATE_START_RE.search(parts[1]):
        return parts[0].strip(" –—-"), parts[1].strip()
    return title.strip(), ""


def _dates_in_suffix(suffix: str, reference: date) -> list[date]:
    match = DATE_START_RE.search(suffix or "")
    if not match:
        return []
    month = month_number(match.group("month"))
    if not month:
        return []
    try:
        day = int(match.group("day"))
    except (TypeError, ValueError):
        return []

    year_text = match.group("year")
    if year_text:
        try:
            first = date(int(year_text), month, day)
        except ValueError:
            return []
    else:
        first = infer_year(month, day, reference)
    if not first:
        return []

    dates = [first]
    rest = suffix[match.end() :]
    for extra in re.finditer(
        r"(?:\band\b|&|,)\s*(\d{1,2})(?:st|nd|rd|th)?(?!\d)", rest, re.IGNORECASE
    ):
        try:
            extra_day = int(extra.group(1))
            candidate = first.replace(day=extra_day)
        except ValueError:
            continue
        if 1 <= extra_day <= 31 and candidate not in dates:
            dates.append(candidate)

    # A second full "January 8" after a range separator is also common.
    for extra in DATE_START_RE.finditer(rest):
        extra_month = month_number(extra.group("month"))
        try:
            extra_day = int(extra.group("day"))
        except (TypeError, ValueError):
            continue
        if not extra_month:
            continue
        if extra.group("year"):
            try:
                candidate = date(int(extra.group("year")), extra_month, extra_day)
            except ValueError:
                continue
        else:
            candidate = infer_year(extra_month, extra_day, reference)
        if candidate and candidate not in dates:
            dates.append(candidate)
    return dates


class LittleExtractor:
    name = "little"

    def matches(self, ctx: ExtractContext) -> bool:
        host = urlparse(ctx.url or "").netloc.lower()
        return "thelittle.org" in host and bool(
            ctx.soup.select("article.et_pb_post")
        )

    def extract(self, ctx: ExtractContext) -> list[Event]:
        articles = [
            article
            for article in ctx.soup.select("article.et_pb_post")
            if not any("past-event" in cls for cls in (article.get("class") or []))
        ]
        if not articles:
            return []

        detail_events = self._from_details(ctx, articles)
        list_events = self._from_list(ctx, articles)
        if detail_events:
            # Keep the index's all-day entries only for films whose detail page
            # did not give us any showtimes.
            covered = {event.url for event in detail_events}
            supplements = [
                event for event in list_events if event.url not in covered
            ]
            return detail_events + supplements
        return list_events

    def _from_details(
        self, ctx: ExtractContext, articles: list[Tag]
    ) -> list[Event]:
        if ctx.fetcher is None:
            return []

        links: list[str] = []
        seen: set[str] = set()
        for article in articles:
            anchor = article.select_one("h2 a[href], h3 a[href], .entry-title a[href]")
            if anchor is None:
                continue
            link = abs_url(ctx.url, anchor.get("href"))
            if link and link not in seen:
                seen.add(link)
                links.append(link)

        events: list[Event] = []
        for link in links[:MAX_DETAIL_PAGES]:
            try:
                fetched = ctx.fetcher.get(link)
            except Exception:
                continue
            if not fetched.ok:
                continue
            detail_ctx = ExtractContext(
                url=fetched.url or link,
                html=fetched.text,
                soup=BeautifulSoup(fetched.text, "html.parser"),
                source=ctx.source,
                settings=ctx.settings,
                fetcher=ctx.fetcher,
                now=ctx.now,
                window_start=ctx.window_start,
                window_end=ctx.window_end,
            )
            events.extend(self._parse_detail(detail_ctx))
        return events

    def _parse_detail(self, ctx: ExtractContext) -> list[Event]:
        article = ctx.soup.select_one("article.et_pb_post") or ctx.soup.select_one(
            "article"
        )
        if article is None:
            return []

        title = text_of(article.select_one("h1"))
        if not title:
            meta = ctx.soup.select_one("meta[property='og:title']")
            title = clean(meta.get("content")) if meta is not None else ""
            title = re.split(r"\s+[|–—]\s+", title)[0].strip()
        if not title:
            return []

        events: list[Event] = []
        seen: set[tuple[datetime, str]] = set()

        def add(event_date: date, clock: time, note: str = "") -> None:
            start = combine(event_date, clock, ctx.tz)
            key = (start, title.lower())
            if key in seen:
                return
            seen.add(key)
            description = (
                f"Screening in the {note}." if note else "Film screening."
            )
            event = make_event(
                ctx,
                title=title,
                start=start,
                all_day=False,
                url=ctx.url,
                location="The Little Theatre, Rochester, NY",
                description=description,
                extractor=self.name,
            )
            if event:
                events.append(event)

        headers = article.find_all(["h3", "h4"])

        # Cards often repeat the full date and time as a heading, e.g.
        # "Saturday, December 12, 2026 | 3:00pm".
        for header in headers:
            text = text_of(header)
            if not text or text.lower().startswith("showtimes"):
                continue
            if not DATE_START_RE.match(text):
                continue
            clock = find_time(text)
            if clock is None:
                continue
            parsed = parse_human_date(text, ctx.now.date(), ctx.tz)
            if parsed is None:
                continue
            add(parsed.date(), clock.start)

        # Film cards with several showtimes use a "Showtimes" heading followed
        # by date headings and paragraphs of times.
        for header in headers:
            if text_of(header).lower() != "showtimes":
                continue
            current_date: date | None = None
            for sibling in header.next_siblings:
                if not isinstance(sibling, Tag):
                    continue
                if sibling.name in {"h1", "h2", "h3", "h4"}:
                    text = text_of(sibling)
                    if not text:
                        continue
                    if SECTION_STOP_RE.match(text):
                        break
                    if DATE_ONLY_RE.match(text):
                        parsed = parse_human_date(text, ctx.now.date(), ctx.tz)
                        current_date = parsed.date() if parsed else None
                        continue
                    if text.lower().startswith("limited run"):
                        continue
                    break
                if current_date is None:
                    continue
                if sibling.name not in {"p", "ul", "ol", "li", "div", "span", "h6"}:
                    continue
                text = text_of(sibling)
                for clock, note in _times(text):
                    add(current_date, clock, note)
            break

        return events

    def _from_list(self, ctx: ExtractContext, articles: list[Tag]) -> list[Event]:
        events: list[Event] = []
        for article in articles:
            anchor = article.select_one("h2 a[href], h3 a[href], .entry-title a[href]")
            raw_title = text_of(anchor) or text_of(
                article.select_one("h2, h3, .entry-title")
            )
            if not raw_title:
                continue
            title, suffix = _title_parts(raw_title)
            if not title or not suffix:
                continue
            link = abs_url(ctx.url, anchor.get("href")) if anchor is not None else ""
            for event_date in _dates_in_suffix(suffix, ctx.now.date()):
                event = make_event(
                    ctx,
                    title=title,
                    start=datetime(
                        event_date.year,
                        event_date.month,
                        event_date.day,
                        tzinfo=ctx.tz,
                    ),
                    all_day=True,
                    url=link,
                    location="The Little Theatre, Rochester, NY",
                    extractor=self.name,
                )
                if event:
                    events.append(event)
        return events
