"""Adapter for event listings hosted by Tock (exploretock.com)."""

from __future__ import annotations

from urllib.parse import urlparse

from ..dates import combine, find_time, parse_human_date
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event, text_of


class TockExtractor:
    name = "tock"

    def matches(self, ctx: ExtractContext) -> bool:
        host = urlparse(ctx.url or "").netloc.lower()
        return "exploretock.com" in host and bool(
            ctx.soup.select("div.Consumer-reservationInfo")
        )

    def extract(self, ctx: ExtractContext) -> list[Event]:
        events: list[Event] = []
        for block in ctx.soup.select("div.Consumer-reservationInfo"):
            label_node = block.select_one(
                ".Consumer-reservationEventLabel, .Consumer-reservationPickupLabel"
            )
            label = text_of(label_node).lower()
            if label and label != "event":
                # Pickup/takeout offerings are not calendar events.
                continue

            name_node = block.select_one("[data-testid='experience-name']")
            title = text_of(name_node)
            if not title:
                continue

            anchor = name_node.select_one("a[href]") if name_node else None
            if anchor is None:
                anchor = block.select_one("a.Consumer-reservationLink[href]")
            url = abs_url(ctx.url, anchor.get("href")) if anchor is not None else ""

            start = None
            all_day = True
            price = ""
            for item in block.select("ul.Consumer-reservationMetaList li"):
                text = text_of(item)
                if not text:
                    continue
                if "$" in text:
                    price = text
                    continue
                if start is None:
                    parsed = parse_human_date(text, ctx.now.date(), ctx.tz)
                    if parsed is not None:
                        clock = find_time(text)
                        if clock is not None:
                            start = combine(parsed.date(), clock.start, ctx.tz)
                            all_day = False
                        else:
                            start = parsed
                        continue
                if start is not None and not all_day:
                    continue
                clock = find_time(text)
                if clock is not None and start is not None:
                    start = combine(start.date(), clock.start, ctx.tz)
                    all_day = False

            if start is None:
                continue

            description_parts: list[str] = []
            summary = block.select_one(".css-rh3tm4 span, .css-rh3tm4")
            summary_text = text_of(summary)
            if summary_text:
                description_parts.append(summary_text)
            if price:
                description_parts.append(f"Tickets: {price}.")

            event = make_event(
                ctx,
                title=title,
                start=start,
                all_day=all_day,
                url=url,
                description=clean(" ".join(description_parts)) or None,
                extractor=self.name,
            )
            if event:
                events.append(event)
        return events
