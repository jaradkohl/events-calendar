"""Last-resort extractor based on ``<time>`` elements and nearby headings."""

from __future__ import annotations

import re

from ..dates import (
    MONTH_PATTERN,
    WEEKDAY_PATTERN,
    combine,
    find_time,
    parse_human_date,
    parse_iso_range,
)
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event, text_of


_DATE_TEXT_RE = re.compile(
    rf"^(?:(?:{WEEKDAY_PATTERN})s?\s*,?\s*)?(?:{MONTH_PATTERN})\s+\d{{1,2}}",
    re.IGNORECASE,
)


def _looks_like_date(text: str) -> bool:
    return bool(_DATE_TEXT_RE.match(text.strip())) or bool(
        re.match(r"^\d{4}-\d{2}-\d{2}", text.strip())
    )


class HeuristicExtractor:
    name = "heuristic"

    def matches(self, ctx: ExtractContext) -> bool:
        return True

    def extract(self, ctx: ExtractContext) -> list[Event]:
        events: list[Event] = []
        for element in ctx.soup.find_all("time"):
            raw = element.get("datetime") or element.get("content") or ""
            parsed = parse_iso_range(raw, ctx.tz) if raw else None
            if not parsed:
                human = parse_human_date(
                    element.get_text(" ", strip=True) or raw, ctx.now.date(), ctx.tz
                )
                if not human:
                    continue
                parsed = (human, None, True)

            start, end, all_day = parsed

            if all_day:
                clock = find_time(element.get_text(" ", strip=True))
                if clock:
                    start = combine(start.date(), clock.start, ctx.tz)
                    all_day = False
                    if clock.end:
                        end = combine(start.date(), clock.end, ctx.tz)

            title = None
            container = element
            for _ in range(6):
                container = container.parent
                if container is None or container.name in {"body", "html", "[document]"}:
                    break
                heading = container.find(["h1", "h2", "h3", "h4"])
                if heading is not None:
                    candidate = clean(heading.get_text(" ", strip=True))
                    if (
                        candidate
                        and len(candidate) >= 3
                        and not _looks_like_date(candidate)
                        and not find_time(candidate)
                    ):
                        title = candidate
                        break

            if not title:
                previous = element.find_previous(["h1", "h2", "h3", "h4"])
                if previous is not None:
                    candidate = clean(previous.get_text(" ", strip=True))
                    if candidate and not _looks_like_date(candidate):
                        title = candidate

            if not title:
                link = element.find_parent("a", href=True)
                if link is not None:
                    candidate = clean(link.get_text(" ", strip=True))
                    if candidate and not _looks_like_date(candidate):
                        title = candidate

            if not title or len(title) > 180:
                continue

            link = element.find_parent("a", href=True)
            if link is None and container is not None:
                link = container.find("a", href=True)
            url = abs_url(ctx.url, link.get("href")) if link is not None else ""

            description = ""
            location = ""
            if container is not None:
                description = clean(container.get_text(" ", strip=True))
                if description.startswith(title):
                    description = description[len(title) :].strip(" -–—:|")
                location_node = container.select_one(
                    "[class*=location], [class*=venue], [class*=address], address"
                )
                if location_node is not None:
                    candidate = clean(location_node.get_text(" ", strip=True))
                    if candidate and candidate.lower() != title.lower():
                        location = candidate

            event = make_event(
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
            if event:
                events.append(event)

        unique: dict[tuple[str, str, str], Event] = {}
        for event in events:
            unique.setdefault(
                (event.title.lower(), event.start.isoformat(), event.url), event
            )
        return list(unique.values())
