"""Extractor for Square Online / Weebly blog pages.

Many small businesses publish a monthly "calendar of events" as a blog post.
The listing page only contains links; the published CMS endpoint returns the
full post content as Quill deltas.  We turn dated headings such as
"Saturday, December 12 – Holiday Market" into events.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

from ..dates import (
    MONTH_PATTERN,
    WEEKDAY_PATTERN,
    combine,
    find_time,
    infer_year,
    month_number,
    parse_iso_single,
)
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event


BOOTSTRAP_RE = re.compile(r"window\.__BOOTSTRAP_STATE__\s*=\s*")
HEADING_RE = re.compile(
    rf"^(?:{WEEKDAY_PATTERN}\s*,?\s+)?"
    rf"(?P<month>{MONTH_PATTERN})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"(?:\s*(?:-|–|—|to)\s*(?:{WEEKDAY_PATTERN}\s*,?\s+)?"
    rf"(?P<month2>{MONTH_PATTERN})\s+(?P<day2>\d{{1,2}})(?:st|nd|rd|th)?)?"
    rf"\s*(?P<sep>[–—:|]|\s-\s)\s*(?P<title>.+)$",
    re.IGNORECASE,
)


@dataclass
class Block:
    text: str
    links: list[str]


def _load_bootstrap(html: str) -> dict | None:
    match = BOOTSTRAP_RE.search(html)
    if not match:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(html[match.end() :])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _quill_ops(content) -> list[dict]:
    ops: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("ops"), list):
                ops.extend(op for op in node["ops"] if isinstance(op, dict))
                return
            for key, value in node.items():
                if key != "ops":
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(content)
    return ops


def _quill_blocks(content) -> list[Block]:
    blocks: list[Block] = []
    text_parts: list[str] = []
    links: list[str] = []

    def flush() -> None:
        text = clean("".join(text_parts))
        if text:
            blocks.append(Block(text, list(dict.fromkeys(links))))
        text_parts.clear()
        links.clear()

    for op in _quill_ops(content):
        insert = op.get("insert")
        if not isinstance(insert, str):
            continue
        attributes = op.get("attributes") or {}
        link = attributes.get("link") if isinstance(attributes, dict) else None
        parts = insert.split("\n")
        for index, part in enumerate(parts):
            if part:
                text_parts.append(part)
                if link and link not in links:
                    links.append(link)
            if index < len(parts) - 1:
                flush()
    flush()
    return blocks


def _post_reference(post: dict, ctx: ExtractContext) -> datetime:
    for key in ("published_date", "created_at", "updated_at"):
        value = post.get(key)
        if not value:
            continue
        parsed = parse_iso_single(str(value), timezone.utc)
        if parsed:
            return parsed[0].astimezone(ctx.tz)
    return ctx.now


def _post_url(post: dict, ctx: ExtractContext) -> str:
    slug = clean(post.get("slug") or "")
    if not slug:
        return ctx.url
    parsed = urlparse(ctx.url)
    path = parsed.path or "/"
    if not path.endswith("/"):
        path += "/"
    base = f"{parsed.scheme}://{parsed.netloc}{path}"
    return urljoin(base, slug)


def _first_link(blocks: list[Block], base: str) -> str:
    for block in blocks:
        for href in block.links:
            resolved = abs_url(base, href)
            if resolved:
                return resolved
    return ""


class SquareOnlineExtractor:
    name = "square_online"

    def matches(self, ctx: ExtractContext) -> bool:
        return "__BOOTSTRAP_STATE__" in ctx.html and "blogPostLinks" in ctx.html

    def extract(self, ctx: ExtractContext) -> list[Event]:
        bootstrap = _load_bootstrap(ctx.html)
        if not bootstrap:
            return []
        site = (bootstrap.get("siteData") or {}).get("site") or {}
        site_id = clean(site.get("id") or "")
        if not site_id:
            return []

        parsed_url = urlparse(ctx.url)
        origin = f"{parsed_url.scheme}://{parsed_url.netloc}"
        api_url = f"{origin}/app/website/cms/api/v1/sites/{site_id}/blog/posts"
        response = ctx.fetcher.get(api_url, expect_json=True)
        if not response.ok:
            return []
        try:
            payload = json.loads(response.text, strict=False)
        except ValueError:
            return []

        posts = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(posts, list):
            return []

        events: list[Event] = []
        for post in posts:
            if not isinstance(post, dict):
                continue
            events.extend(self._events_from_post(ctx, post))

        unique: dict[tuple[str, str, str], Event] = {}
        for event in events:
            key = (event.title.lower(), event.start.isoformat(), event.url)
            unique.setdefault(key, event)
        return list(unique.values())

    def _events_from_post(self, ctx: ExtractContext, post: dict) -> list[Event]:
        blocks = _quill_blocks(post.get("content"))
        if not blocks:
            return []

        reference = _post_reference(post, ctx)
        post_url = _post_url(post, ctx)
        events: list[Event] = []
        index = 0

        while index < len(blocks):
            match = HEADING_RE.match(blocks[index].text)
            if not match:
                index += 1
                continue

            month = month_number(match.group("month"))
            day = int(match.group("day"))
            title = clean(match.group("title")).strip(" –—:-|")
            if not month or not title:
                index += 1
                continue
            # A line whose "title" is really just a clock range is a date/time
            # line, not an event heading (common on schedule pages).
            clock_only = find_time(title)
            if clock_only and clock_only.end_index >= len(title) - 1:
                index += 1
                continue

            start_date = infer_year(month, day, reference.date())
            if not start_date:
                index += 1
                continue

            end_date = None
            if match.group("month2"):
                month2 = month_number(match.group("month2"))
                day2 = int(match.group("day2"))
                if month2:
                    end_date = infer_year(month2, day2, start_date, forward_bias_days=0)
                    if end_date and end_date < start_date:
                        try:
                            end_date = end_date.replace(year=end_date.year + 1)
                        except ValueError:
                            end_date = None

            # Collect the body up to the next dated heading.
            body_blocks: list[Block] = []
            cursor = index + 1
            while cursor < len(blocks) and not HEADING_RE.match(blocks[cursor].text):
                body_blocks.append(blocks[cursor])
                cursor += 1

            heading_block = blocks[index]
            combined_text = " ".join([heading_block.text] + [b.text for b in body_blocks[:3]])
            clock = find_time(combined_text)

            all_day = clock is None
            start = combine(start_date, clock.start, ctx.tz) if clock else datetime(
                start_date.year, start_date.month, start_date.day, tzinfo=ctx.tz
            )

            end: datetime | None = None
            if end_date is not None:
                if clock and clock.end:
                    end = combine(end_date, clock.end, ctx.tz)
                else:
                    end = datetime(
                        end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=ctx.tz
                    )
            elif clock and clock.end:
                end = combine(start_date, clock.end, ctx.tz)
                if end <= start:
                    end += timedelta(days=1)

            link = _first_link([heading_block] + body_blocks, ctx.url)
            description = " ".join(block.text for block in body_blocks)

            event = make_event(
                ctx,
                title=title,
                start=start,
                end=end,
                all_day=all_day,
                url=link or post_url,
                description=description,
                extractor=self.name,
            )
            if event:
                events.append(event)
            index = cursor

        return events
