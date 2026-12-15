from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from events_calendar.config import Settings, load_config, add_urls
from events_calendar.models import Event
from events_calendar.pipeline import compute_window, dedupe_events, sort_events

TZ = ZoneInfo("America/New_York")


def _event(title: str, start: datetime, **kwargs) -> Event:
    return Event(
        title=title,
        start=start,
        source_name="Example",
        source_url="https://example.com/events",
        **kwargs,
    )


def test_dedupe_merges_all_day_into_timed_event():
    all_day = _event(
        "Winter Market",
        datetime(2026, 12, 20, tzinfo=TZ),
        all_day=True,
        description="Local vendors and warm drinks.",
    )
    timed = _event(
        "Winter Market",
        datetime(2026, 12, 20, 18, 0, tzinfo=TZ),
        end=datetime(2026, 12, 20, 20, 0, tzinfo=TZ),
        location="Town Hall",
    )

    merged = dedupe_events([all_day, timed])
    assert len(merged) == 1
    event = merged[0]
    assert event.all_day is False
    assert event.start.hour == 18
    assert event.location == "Town Hall"
    assert event.description == "Local vendors and warm drinks."


def test_dedupe_keeps_distinct_times():
    morning = _event("Slow Flow", datetime(2026, 12, 14, 9, 45, tzinfo=TZ))
    evening = _event("Slow Flow", datetime(2026, 12, 14, 18, 0, tzinfo=TZ))
    merged = dedupe_events([morning, evening])
    assert len(merged) == 2


def test_sort_events_chronological_with_all_day_first():
    events = [
        _event("Evening", datetime(2026, 12, 14, 18, 0, tzinfo=TZ)),
        _event("All Day", datetime(2026, 12, 14, tzinfo=TZ), all_day=True),
        _event("Earlier", datetime(2026, 12, 13, 9, 0, tzinfo=TZ)),
    ]
    ordered = sort_events(events)
    assert [event.title for event in ordered] == ["Earlier", "All Day", "Evening"]


def test_compute_window_respects_explicit_dates():
    settings = Settings(timezone=TZ, days_ahead=10, past_days=5)
    now = datetime(2026, 12, 12, 9, 0, tzinfo=TZ)
    start, end = compute_window(settings, now, since=date(2026, 12, 1), until=date(2026, 12, 31))
    assert start == datetime(2026, 12, 1, 0, 0, tzinfo=TZ)
    assert end.date() == date(2026, 12, 31)
    assert end.hour == 23


def test_load_config_and_add_urls(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        """
timezone: America/Los_Angeles
days_ahead: 14
sources:
  - name: One
    url: https://example.com/events
  - https://example.org/calendar
""",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.settings.timezone.key == "America/Los_Angeles"
    assert config.settings.days_ahead == 14
    assert len(config.sources) == 2
    assert config.sources[0].name == "One"
    assert config.sources[1].name == "example.org"

    add_urls(config, ["https://example.com/events", "https://example.net/events"])
    assert len(config.sources) == 3
    assert config.sources[-1].url == "https://example.net/events"
