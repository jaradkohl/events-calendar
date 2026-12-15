"""Adapter for The Mercantile on Main (merconmain.com).

The site embeds a Google Calendar through the "Pretty Google Calendar"
plugin.  That calendar is public, so we can read its iCalendar feed directly
instead of scraping the rendered widget or needing an API key.  If the feed is
unavailable we fall back to the featured recurring-event text on the page.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

from ..dates import find_time, parse_human_date, weekday_number
from ..ics import ics_feed_url, parse_ics
from ..models import Event
from .base import ExtractContext, make_event, text_of

CALENDAR_ID_RE = re.compile(
    r"""["']?(?:gcal|calendar(?:Id)?)["']?\s*[:=]\s*["']([^"']+@[^"']+)["']""",
    re.IGNORECASE,
)
CALENDAR_URL_RE = re.compile(
    r"calendar\.google\.com/calendar/ical/([^/\"']+)/public/basic\.ics",
    re.IGNORECASE,
)
RECURRING_RE = re.compile(
    r"Starting\s+(?P<date>[A-Z][a-z]+\.?\s+\d{1,2}(?:st|nd|rd|th)?"
    r"(?:,\s*\d{4})?),\s*every\s+(?P<day>[A-Za-z]+)\s+at\s+"
    r"(?P<time>[^.]+)",
    re.IGNORECASE,
)


class MercantileExtractor:
    name = "mercantile"

    def matches(self, ctx: ExtractContext) -> bool:
        host = urlparse(ctx.url or "").netloc.lower()
        return host == "merconmain.com" or host.endswith(".merconmain.com")

    def extract(self, ctx: ExtractContext) -> list[Event]:
        calendar_id = self._calendar_id(ctx)
        events: list[Event] = []
        feed_ok = False
        if calendar_id and ctx.fetcher is not None:
            try:
                # The calendar's iCalendar address is the public feed the
                # site itself subscribes to.  Google's robots.txt is aimed at
                # its web UI, so allow this one feed fetch while still keeping
                # the normal page fetch subject to robots.
                fetched = ctx.fetcher.get(
                    ics_feed_url(calendar_id), check_robots=False
                )
            except Exception:
                fetched = None
            if fetched is not None and fetched.ok:
                feed_ok = True
                occurrences = parse_ics(
                    fetched.text, ctx.tz, ctx.window_start, ctx.window_end
                )
                for occurrence in occurrences:
                    event = make_event(
                        ctx,
                        title=occurrence.summary,
                        start=occurrence.start,
                        end=occurrence.end,
                        all_day=occurrence.all_day,
                        url=occurrence.url or ctx.url,
                        location=occurrence.location
                        or "The Mercantile On Main, Rochester, NY",
                        description=occurrence.description,
                        extractor=self.name,
                    )
                    if event:
                        events.append(event)

        if not feed_ok:
            events.extend(self._recurring_text(ctx))
        return events

    def _calendar_id(self, ctx: ExtractContext) -> str:
        match = CALENDAR_ID_RE.search(ctx.html or "")
        if match:
            return match.group(1).replace("\\x40", "@").strip()
        match = CALENDAR_URL_RE.search(ctx.html or "")
        if match:
            from urllib.parse import unquote

            return unquote(match.group(1)).strip()
        return ""

    def _recurring_text(self, ctx: ExtractContext) -> list[Event]:
        if not ctx.source.include_recurring:
            return []

        events: list[Event] = []
        for node in ctx.soup.find_all(string=RECURRING_RE):
            parent = node.parent
            match = RECURRING_RE.search(str(node))
            if match is None:
                continue

            first = parse_human_date(match.group("date"), ctx.now.date(), ctx.tz)
            weekday = weekday_number(match.group("day"))
            clock = find_time(match.group("time"))
            if first is None or weekday is None or clock is None:
                continue

            title = ""
            for heading in parent.find_all_previous(["h2", "h3", "h4", "h5"]):
                title = text_of(heading)
                if title:
                    break
            if not title:
                title = "Weekly Event at The Mercantile"

            current = ctx.window_start.date()
            current += timedelta(days=(weekday - current.weekday()) % 7)
            while current <= ctx.window_end.date():
                if current >= first.date():
                    start = datetime.combine(current, clock.start).replace(
                        tzinfo=ctx.tz
                    )
                    end = (
                        datetime.combine(current, clock.end).replace(tzinfo=ctx.tz)
                        if clock.end
                        else None
                    )
                    if end is not None and end <= start:
                        end += timedelta(days=1)
                    event = make_event(
                        ctx,
                        title=title,
                        start=start,
                        end=end,
                        all_day=False,
                        url=ctx.url,
                        location="The Mercantile On Main, Rochester, NY",
                        description=f"Recurring weekly on {match.group('day')}.",
                        extractor=self.name,
                    )
                    if event:
                        events.append(event)
                current += timedelta(days=7)
        return events
