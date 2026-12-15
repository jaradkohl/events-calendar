"""Adapter for the George Eastman Museum's Dryden Theatre film cards."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlparse

from ..dates import combine, find_time, parse_human_date
from ..models import Event
from .base import ExtractContext, abs_url, make_event, text_of


class EastmanExtractor:
    name = "eastman"

    def matches(self, ctx: ExtractContext) -> bool:
        host = urlparse(ctx.url or "").netloc.lower()
        return (host == "eastman.org" or host.endswith(".eastman.org")) and bool(
            ctx.soup.select("article.node--type-event")
        )

    def extract(self, ctx: ExtractContext) -> list[Event]:
        events: list[Event] = []
        for article in ctx.soup.select("article.node--type-event"):
            title_node = article.select_one(".field--name-title")
            title = text_of(title_node) or text_of(article.select_one("h3"))
            if not title:
                continue

            link = article.select_one("h3 a[href]") or article.select_one(
                "header a[href]"
            )
            url = abs_url(ctx.url, link.get("href")) if link is not None else ""

            time_node = article.select_one("time.datetime")
            raw = (time_node.get("datetime") if time_node is not None else "") or ""
            display = text_of(time_node) if time_node is not None else ""

            start = None
            all_day = True
            parsed_date = (
                parse_human_date(display, ctx.now.date(), ctx.tz) if display else None
            )
            if parsed_date is not None:
                clock = find_time(display)
                if clock is not None:
                    start = combine(parsed_date.date(), clock.start, ctx.tz)
                    all_day = False
                else:
                    start = parsed_date
            elif raw:
                # The site writes a local wall-clock time with a "Z" suffix.
                # Treat the value as theatre-local rather than converting UTC.
                try:
                    naive = datetime.fromisoformat(raw.replace("Z", ""))
                except ValueError:
                    naive = None
                if naive is not None:
                    start = naive.replace(tzinfo=ctx.tz)
                    all_day = False

            if start is None:
                continue

            event = make_event(
                ctx,
                title=title,
                start=start,
                all_day=all_day,
                url=url,
                location="Dryden Theatre, Rochester, NY",
                extractor=self.name,
            )
            if event:
                events.append(event)
        return events
