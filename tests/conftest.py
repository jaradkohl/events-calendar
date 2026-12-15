from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from bs4 import BeautifulSoup

from events_calendar.config import Settings, Source
from events_calendar.extractors.base import ExtractContext
from events_calendar.fetch import FetchResult

TZ = ZoneInfo("America/New_York")


@pytest.fixture
def settings() -> Settings:
    return Settings(timezone=TZ, days_ahead=30)


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 12, 12, 9, 0, tzinfo=TZ)


def make_context(
    html: str,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
    url: str = "https://example.com/events",
    fetcher=None,
    include_recurring: bool = True,
) -> ExtractContext:
    settings = settings or Settings(timezone=TZ, days_ahead=30)
    now = now or datetime(2026, 12, 12, 9, 0, tzinfo=TZ)
    source = Source(
        name="Example",
        url=url,
        timezone=TZ,
        include_recurring=include_recurring,
    )
    window_start = datetime.combine(now.date(), time.min, tzinfo=TZ)
    window_end = window_start + timedelta(days=settings.days_ahead)
    window_end = window_end.replace(hour=23, minute=59, second=59)
    return ExtractContext(
        url=url,
        html=html,
        soup=BeautifulSoup(html, "html.parser"),
        source=source,
        settings=settings,
        fetcher=fetcher,
        now=now,
        window_start=window_start,
        window_end=window_end,
    )


class FakeFetcher:
    def __init__(self, payload: dict):
        self.payload = payload

    def get(self, url: str, **kwargs) -> FetchResult:
        return FetchResult(
            url=url,
            text=json.dumps(self.payload),
            content_type="application/json",
            status=200,
        )


class TextFetcher:
    """Return local fixture text for known URLs (used for detail pages/ICS)."""

    def __init__(self, mapping: dict[str, str], content_type: str = "text/html"):
        self.mapping = mapping
        self.content_type = content_type

    def get(self, url: str, **kwargs) -> FetchResult:
        text = self.mapping.get(url)
        if text is None:
            for key, value in self.mapping.items():
                if key in url:
                    text = value
                    break
        if text is None:
            return FetchResult(url=url, error="not found")
        return FetchResult(
            url=url,
            text=text,
            content_type=self.content_type,
            status=200,
        )
