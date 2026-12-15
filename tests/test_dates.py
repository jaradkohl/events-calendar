from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from events_calendar.dates import (
    find_time,
    format_time_range,
    infer_year,
    parse_human_date,
    parse_iso_range,
)

TZ = ZoneInfo("America/New_York")


def test_find_time_ranges():
    cases = {
        "Monday 9:45-11:00": (time(9, 45), time(11, 0)),
        "Tuesday 6:30-7:45pm": (time(18, 30), time(19, 45)),
        "between 4:30 and 8:30pm": (time(16, 30), time(20, 30)),
        "1:00-3:00": (time(13, 0), time(15, 0)),
        "11:00pm-1:00am": (time(23, 0), time(1, 0)),
    }
    for text, expected in cases.items():
        found = find_time(text)
        assert found is not None, text
        assert (found.start, found.end) == expected, text


def test_find_time_noon_and_midnight():
    found = find_time("We are OPEN from noon to 6pm on Christmas Eve")
    assert found is not None
    assert found.start == time(12, 0)
    assert found.end == time(18, 0)

    found = find_time("Doors close at midnight")
    assert found is not None
    assert found.start == time(0, 0)


def test_find_time_single_and_bare():
    found = find_time("Join us at 7pm")
    assert found is not None and found.start == time(19, 0)

    found = find_time("Doors at 7")
    assert found is not None and found.start == time(19, 0)


def test_infer_year_prefers_upcoming_dates():
    reference = date(2026, 12, 12)
    assert infer_year(1, 8, reference) == date(2027, 1, 8)
    assert infer_year(12, 3, reference) == date(2026, 12, 3)


def test_parse_human_date():
    parsed = parse_human_date("Saturday, December 12th", date(2026, 12, 12), TZ)
    assert parsed == datetime(2026, 12, 12, tzinfo=TZ)

    parsed = parse_human_date("January 8", date(2026, 12, 12), TZ)
    assert parsed == datetime(2027, 1, 8, tzinfo=TZ)


def test_parse_iso_range_google_export_style():
    start, end, all_day = parse_iso_range(
        "2026-12-12T18:00:00-05:00/2026-12-12T20:00:00-05:00", TZ
    )
    assert start == datetime(2026, 12, 12, 18, 0, tzinfo=TZ)
    assert end == datetime(2026, 12, 12, 20, 0, tzinfo=TZ)
    assert all_day is False


def test_parse_iso_range_all_day_end_is_inclusive():
    start, end, all_day = parse_iso_range("2026-12-12/2026-12-13", TZ)
    assert all_day is True
    assert end is not None and end.hour == 23 and end.minute == 59


def test_format_time_range():
    start = datetime(2026, 12, 12, 18, 0, tzinfo=TZ)
    end = datetime(2026, 12, 12, 20, 30, tzinfo=TZ)
    assert format_time_range(start, end, False) == "6:00 PM – 8:30 PM"
    assert format_time_range(start, None, False) == "6:00 PM"
    assert format_time_range(start, end, True) == "All day"
