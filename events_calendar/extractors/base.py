from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..config import Settings, Source
from ..fetch import Fetcher
from ..models import Event


@dataclass
class ExtractContext:
    url: str
    html: str
    soup: BeautifulSoup
    source: Source
    settings: Settings
    fetcher: Fetcher
    now: datetime
    window_start: datetime
    window_end: datetime

    @property
    def tz(self):
        return self.source.timezone


class Extractor(Protocol):
    name: str

    def matches(self, ctx: ExtractContext) -> bool: ...

    def extract(self, ctx: ExtractContext) -> list[Event]: ...


def clean(text: str | None) -> str:
    if not text:
        return ""
    text = str(text)
    text = text.replace("\u200b", " ").replace("\ufeff", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def truncate(text: str, limit: int = 1000) -> str:
    text = clean(text)
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return (cut or text[: limit - 1]).rstrip(" ,;:") + "…"


def strip_html(value: str | None) -> str:
    if not value:
        return ""
    if "<" in value and ">" in value:
        return clean(BeautifulSoup(value, "html.parser").get_text(" ", strip=True))
    return clean(value)


def abs_url(base: str, href: str | None) -> str:
    if not href:
        return ""
    href = href.strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return ""
    try:
        resolved = urljoin(base, href)
    except ValueError:
        return ""
    if urlparse(resolved).scheme not in {"http", "https"}:
        return ""
    return resolved


def text_of(node) -> str:
    if node is None:
        return ""
    return clean(node.get_text(" ", strip=True))


def first(node, selector: str):
    return node.select_one(selector) if node is not None else None


def make_event(
    ctx: ExtractContext,
    *,
    title: str,
    start: datetime,
    end: datetime | None = None,
    all_day: bool = False,
    url: str = "",
    location: str | None = None,
    description: str | None = None,
    extractor: str = "",
) -> Event | None:
    title = clean(title)
    if not title or len(title) < 2:
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=ctx.tz)
    if end is not None and end.tzinfo is None:
        end = end.replace(tzinfo=ctx.tz)
    return Event(
        title=title,
        start=start,
        end=end,
        url=url or ctx.url,
        source_name=ctx.source.name,
        source_url=ctx.url,
        location=clean(location) or None,
        description=truncate(description) if description else None,
        all_day=all_day,
        extractor=extractor,
    )


def in_window(event: Event, start: datetime, end: datetime) -> bool:
    if event.end is not None:
        return event.end >= start and event.start <= end
    return start <= event.start <= end
