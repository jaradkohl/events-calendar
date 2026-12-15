from __future__ import annotations

import json
from datetime import datetime

from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event


def _parse_time(value: str | None):
    if not value:
        return None
    value = value.strip().upper().replace(".", "")
    for fmt in ("%I:%M %p", "%I %p"):
        try:
            return datetime.strptime(value, fmt).time()
        except ValueError:
            continue
    return None


class PhotoCityExtractor:
    name = "photocity"

    def matches(self, ctx: ExtractContext) -> bool:
        host = (ctx.url or "").lower()
        return "photocitymusichall.com" in host

    def extract(self, ctx: ExtractContext) -> list[Event]:
        api = "https://photocitymusichall.com/api/events"
        fetched = ctx.fetcher.get(api, expect_json=True)
        if not fetched.ok or not fetched.text:
            return []
        try:
            data = json.loads(fetched.text)
        except ValueError:
            return []
        items = data if isinstance(data, list) else data.get("events") or []
        events: list[Event] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = clean(item.get("artist") or item.get("title") or "")
            date_raw = clean(item.get("date") or "")
            if not title or not date_raw:
                continue
            try:
                day = datetime.strptime(date_raw, "%Y-%m-%d").date()
            except ValueError:
                continue
            show_t = _parse_time(item.get("show")) or _parse_time(item.get("doors"))
            all_day = show_t is None
            start = datetime.combine(day, show_t or datetime.min.time(), tzinfo=ctx.tz)
            url = abs_url(ctx.url, item.get("ticketUrl") or item.get("rsvpUrl") or "") or ctx.url
            venue = clean(item.get("venue") or "")
            city = clean(item.get("city") or "")
            location = ", ".join([p for p in [venue, city] if p]) or None
            desc_parts = []
            for key in ("genre", "ageRestriction", "dateFull"):
                val = clean(item.get(key) or "")
                if val:
                    desc_parts.append(val)
            event = make_event(
                ctx,
                title=title,
                start=start,
                all_day=all_day,
                url=url,
                location=location,
                description=", ".join(desc_parts) if desc_parts else None,
                extractor=self.name,
            )
            if event:
                events.append(event)
        return events
