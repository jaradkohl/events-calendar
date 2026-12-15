from __future__ import annotations

import json
from datetime import datetime

from ..dates import parse_iso_range
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event
from .jsonld import JsonLdExtractor


class EventbriteExtractor:
    name = "eventbrite"

    def matches(self, ctx: ExtractContext) -> bool:
        host = (ctx.url or "").lower()
        return "eventbrite.com" in host

    def extract(self, ctx: ExtractContext) -> list[Event]:
        # Try JSON-LD first (some pages)
        events = JsonLdExtractor().extract(ctx)
        for ev in events:
            ev.extractor = self.name
        if events:
            return events

        # Organizer/profile pages embed upcoming events in __NEXT_DATA__
        for script in ctx.soup.find_all("script", id="__NEXT_DATA__"):
            raw = (script.string or script.get_text() or "").strip()
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            props = data.get("props", {}).get("pageProps", {})
            upcoming = props.get("upcomingEvents") or []
            if isinstance(upcoming, dict):
                upcoming = upcoming.get("events") or upcoming.get("data") or []
            for item in upcoming:
                if not isinstance(item, dict):
                    continue
                ev = self._from_next_item(ctx, item)
                if ev:
                    events.append(ev)
        return events

    def _from_next_item(self, ctx: ExtractContext, item: dict) -> Event | None:
        title = clean(item.get("name") or "")
        if not title:
            return None
        if item.get("is_cancelled"):
            return None
        start_date = clean(item.get("start_date") or "")
        start_time = clean(item.get("start_time") or "")
        end_date = clean(item.get("end_date") or start_date)
        end_time = clean(item.get("end_time") or "")
        tzname = clean(item.get("timezone") or "") or str(ctx.tz)
        # Use parse_iso_range by constructing ISO strings
        start = None
        end = None
        all_day = False
        if start_date:
            iso = start_date + ("T" + start_time if start_time else "")
            parsed = parse_iso_range(iso, ctx.tz)
            if parsed:
                start, end0, all_day = parsed
                if not start_time:
                    all_day = True
            else:
                try:
                    if start_time:
                        start = datetime.strptime(start_date + " " + start_time, "%Y-%m-%d %H:%M:%S")
                        start = start.replace(tzinfo=ctx.tz)
                    else:
                        start = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=ctx.tz)
                        all_day = True
                except ValueError:
                    return None
        if start is None:
            return None
        if end_date and end_time:
            try:
                end = datetime.strptime(end_date + " " + end_time, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ctx.tz)
            except ValueError:
                end = None
        url = abs_url(ctx.url, item.get("url") or "") or ctx.url
        venue = item.get("primaryVenue") or item.get("venue") or {}
        location = None
        if isinstance(venue, dict):
            name = clean(venue.get("name") or "")
            addr = venue.get("address") or {}
            city = clean((addr.get("city") if isinstance(addr, dict) else "") or "")
            region = clean((addr.get("region") if isinstance(addr, dict) else "") or "")
            parts = [p for p in [name, city, region] if p]
            location = ", ".join(parts) if parts else None
        summary = clean(item.get("summary") or "") or None
        return make_event(ctx, title=title, start=start, end=end, all_day=all_day, url=url, location=location, description=summary, extractor=self.name)
