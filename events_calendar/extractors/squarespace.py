from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import unquote

from ..dates import combine, find_time, parse_iso_range, parse_iso_single
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event, text_of


def _google_dates(value: str, tz):
    """Parse ``20261212T230000Z/20261213T010000Z`` from a Google Calendar link."""
    value = unquote(value)
    parsed: list[datetime] = []
    for part in value.split("/"):
        part = part.strip()
        if not part:
            continue
        try:
            parsed.append(
                datetime.strptime(part, "%Y%m%dT%H%M%SZ")
                .replace(tzinfo=timezone.utc)
                .astimezone(tz)
            )
        except ValueError:
            return None
    if len(parsed) >= 2:
        return parsed[0], parsed[1]
    if len(parsed) == 1:
        return parsed[0], None
    return None


class SquarespaceExtractor:
    name = "squarespace"

    def matches(self, ctx: ExtractContext) -> bool:
        return bool(ctx.soup.select(".eventlist-event"))

    def extract(self, ctx: ExtractContext) -> list[Event]:
        articles = ctx.soup.select("article.eventlist-event")
        if not articles:
            articles = ctx.soup.select(".eventlist-event")

        events: list[Event] = []
        for article in articles:
            event = self._event_from_article(ctx, article)
            if event:
                events.append(event)
        return events

    def _event_from_article(self, ctx: ExtractContext, article) -> Event | None:
        title_link = article.select_one("a.eventlist-title-link")
        title = text_of(title_link) or text_of(article.select_one(".eventlist-title"))
        if not title:
            return None

        url = abs_url(ctx.url, title_link.get("href")) if title_link else ""
        if not url:
            detail_link = article.select_one("a[href]")
            url = abs_url(ctx.url, detail_link.get("href")) if detail_link else ""
        url = url or ctx.url

        date_el = article.select_one("time.event-date")
        date_raw = date_el.get("datetime") if date_el is not None else ""
        date_parsed = parse_iso_range(date_raw, ctx.tz) if date_raw else None

        start = None
        end = None
        all_day = True

        export_link = article.select_one("a.eventlist-meta-export-google")
        if export_link is not None:
            match = re.search(r"[?&]dates=([^&]+)", export_link.get("href", ""))
            if match:
                google = _google_dates(match.group(1), ctx.tz)
                if google:
                    start, end = google
                    all_day = False

        if start is None and date_parsed:
            base_date, _, base_all_day = date_parsed
            start_el = article.select_one("time.event-time-localized-start")
            end_el = article.select_one("time.event-time-localized-end")
            start_clock = find_time(text_of(start_el)) if start_el is not None else None
            end_clock = find_time(text_of(end_el)) if end_el is not None else None
            if start_clock:
                start = combine(base_date.date(), start_clock.start, ctx.tz)
                all_day = False
                if end_clock:
                    end = combine(base_date.date(), end_clock.start, ctx.tz)
                    if end <= start:
                        end = None
            else:
                start = base_date
                all_day = base_all_day

        if start is None:
            return None

        if all_day and end is not None and end.hour == 0 and end.minute == 0:
            end = end.replace(hour=23, minute=59, second=59)

        location = text_of(article.select_one(".eventlist-meta-address"))
        location = re.sub(r"\(map\)\s*$", "", location).strip(" ,")

        description = text_of(article.select_one(".eventlist-excerpt"))

        return make_event(
            ctx,
            title=title,
            start=start,
            end=end,
            all_day=all_day,
            url=url,
            location=location,
            description=description,
            extractor=self.name,
        )
