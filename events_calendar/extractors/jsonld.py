from __future__ import annotations

import json
import re
from datetime import timedelta

from ..dates import combine, find_time, parse_human_date, parse_iso_range
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event, strip_html


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return strip_html(value)
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("@value", "name", "text", "url", "@id"):
            if key in value:
                return _text(value[key])
        return ""
    if isinstance(value, list):
        for item in value:
            text = _text(item)
            if text:
                return text
    return ""


def _types(node: dict) -> list[str]:
    value = node.get("@type")
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value if isinstance(item, str)]
    return []


_EVENT_EXTRA_TYPES = {"festival", "hackathon"}


def _is_event_type(value: str) -> bool:
    key = re.split(r"[/:#]", value.strip().lower())[-1]
    return key == "event" or key.endswith("event") or key in _EVENT_EXTRA_TYPES


def _is_cancelled(node: dict) -> bool:
    status = _text(node.get("eventStatus")).lower()
    return "cancel" in status


def _format_address(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return ", ".join(filter(None, (_format_address(item) for item in value)))
    if isinstance(value, dict):
        parts = [
            _text(value.get("streetAddress")),
            _text(value.get("addressLocality")),
            _text(value.get("addressRegion")),
            _text(value.get("postalCode")),
        ]
        return ", ".join(part for part in parts if part)
    return ""


def _format_location(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value:
            text = _format_location(item)
            if text and text not in parts:
                parts.append(text)
        return ", ".join(parts)
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        type_value = " ".join(_types(value)).lower()
        name = _text(value.get("name"))
        if "virtual" in type_value or "online" in type_value:
            return name or "Online"
        address = _format_address(value.get("address"))
        if name and address and name.lower() not in address.lower():
            return f"{name}, {address}"
        return name or address or _text(value.get("url"))
    return ""


def _node_url(ctx: ExtractContext, node: dict) -> str:
    for key in ("url", "@id", "mainEntityOfPage"):
        value = node.get(key)
        text = _text(value)
        if not text:
            continue
        if text.startswith(("http://", "https://")):
            return text
        resolved = abs_url(ctx.url, text)
        if resolved:
            return resolved
    return ctx.url


class JsonLdExtractor:
    name = "jsonld"

    def matches(self, ctx: ExtractContext) -> bool:
        return any(
            "ld+json" in (script.get("type") or "").lower()
            for script in ctx.soup.find_all("script")
        )

    def extract(self, ctx: ExtractContext) -> list[Event]:
        events: list[Event] = []
        for script in ctx.soup.find_all("script"):
            if "ld+json" not in (script.get("type") or "").lower():
                continue
            raw = (script.string or script.get_text() or "").strip()
            if not raw:
                continue
            raw = re.sub(r"^\s*<!--|-->\s*$", "", raw).strip().rstrip(";")
            parsed_items = []
            try:
                parsed_items.append(json.loads(raw, strict=False))
            except ValueError:
                decoder = json.JSONDecoder(strict=False)
                i = 0
                while i < len(raw):
                    while i < len(raw) and raw[i].isspace():
                        i += 1
                    if i >= len(raw):
                        break
                    try:
                        obj, j = decoder.raw_decode(raw, i)
                    except ValueError:
                        break
                    parsed_items.append(obj)
                    i = j
                if not parsed_items:
                    continue
            for data in parsed_items:
              for node in _walk(data):
                if not isinstance(node, dict):
                    continue
                if not any(_is_event_type(value) for value in _types(node)):
                    continue
                event = self._event_from_node(ctx, node)
                if event:
                    events.append(event)
        return events

    def _event_from_node(self, ctx: ExtractContext, node: dict) -> Event | None:
        if _is_cancelled(node):
            return None
        title = _text(node.get("name")) or _text(node.get("headline"))
        if not title:
            return None

        start_raw = _text(node.get("startDate"))
        end_raw = _text(node.get("endDate"))
        parsed = parse_iso_range(start_raw, ctx.tz)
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
            # schema.org all-day endDate is exclusive: 2026-12-13 means the
            # event ends at the end of 2026-12-12.
            if end.date() > start.date():
                end -= timedelta(days=1)
            end = end.replace(hour=23, minute=59, second=59)

        return make_event(
            ctx,
            title=title,
            start=start,
            end=end,
            all_day=all_day,
            url=_node_url(ctx, node),
            location=_format_location(node.get("location")),
            description=_text(node.get("description")),
            extractor=self.name,
        )
