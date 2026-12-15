from __future__ import annotations

import re
from datetime import timedelta

from ..dates import combine, find_time, parse_human_date, parse_iso_range
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event, text_of


def _itemprops(node) -> list[str]:
    value = node.get("itemprop")
    if isinstance(value, str):
        return value.split()
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def _is_event_node(node) -> bool:
    value = node.get("itemtype") or ""
    values = value if isinstance(value, list) else [value]
    for item in values:
        key = re.split(r"[/:#]", str(item).strip().lower())[-1]
        if key == "event" or key.endswith("event") or key in {"festival", "hackathon"}:
            return True
    return False


def _has_event_ancestor(node) -> bool:
    parent = node.parent
    while parent is not None:
        if getattr(parent, "get", None) and _is_event_node(parent):
            return True
        parent = parent.parent
    return False


def _prop(node, name: str):
    for candidate in node.find_all(attrs={"itemprop": True}):
        if name in _itemprops(candidate):
            return candidate
    return None


def _prop_value(node, name: str) -> str:
    candidate = _prop(node, name)
    if candidate is None:
        return ""
    for attr in ("content", "datetime", "href", "src"):
        value = candidate.get(attr)
        if value:
            return clean(value)
    return text_of(candidate)


class MicrodataExtractor:
    name = "microdata"

    def matches(self, ctx: ExtractContext) -> bool:
        return any(_is_event_node(node) for node in ctx.soup.select("[itemtype]"))

    def extract(self, ctx: ExtractContext) -> list[Event]:
        events: list[Event] = []
        for node in ctx.soup.select("[itemtype]"):
            if not _is_event_node(node) or _has_event_ancestor(node):
                continue
            event = self._event_from_node(ctx, node)
            if event:
                events.append(event)
        return events

    def _event_from_node(self, ctx: ExtractContext, node) -> Event | None:
        title = _prop_value(node, "name") or _prop_value(node, "headline")
        if not title:
            return None

        start_raw = _prop_value(node, "startDate")
        end_raw = _prop_value(node, "endDate")
        parsed = parse_iso_range(start_raw, ctx.tz) if start_raw else None
        if not parsed:
            start = parse_human_date(start_raw, ctx.now.date(), ctx.tz)
            if not start:
                return None
            clock = find_time(start_raw)
            all_day = clock is None
            if clock:
                start = combine(start.date(), clock.start, ctx.tz)
            end = None
            if end_raw:
                end_parsed = parse_iso_range(end_raw, ctx.tz)
                if end_parsed:
                    end = end_parsed[0]
            parsed = (start, end, all_day)

        start, end, all_day = parsed
        if end_raw:
            end_parsed = parse_iso_range(end_raw, ctx.tz)
            if end_parsed:
                end = end_parsed[0]
        if all_day and end is not None and end.hour == 0 and end.minute == 0:
            if end.date() > start.date():
                end -= timedelta(days=1)
            end = end.replace(hour=23, minute=59, second=59)

        url = _prop_value(node, "url")
        if url:
            url = abs_url(ctx.url, url)
        else:
            url = ctx.url

        location_node = _prop(node, "location")
        location = text_of(location_node) if location_node is not None else ""

        return make_event(
            ctx,
            title=title,
            start=start,
            end=end,
            all_day=all_day,
            url=url,
            location=location,
            description=_prop_value(node, "description"),
            extractor=self.name,
        )
