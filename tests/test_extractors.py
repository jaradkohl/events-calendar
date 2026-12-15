from __future__ import annotations

import json
from datetime import datetime

from events_calendar.extractors.eastman import EastmanExtractor
from events_calendar.extractors.jsonld import JsonLdExtractor
from events_calendar.extractors.little import LittleExtractor
from events_calendar.extractors.mercantile import MercantileExtractor
from events_calendar.extractors.microdata import MicrodataExtractor
from events_calendar.extractors.schedule import ScheduleExtractor
from events_calendar.extractors.square_online import SquareOnlineExtractor
from events_calendar.extractors.squarespace import SquarespaceExtractor
from events_calendar.extractors.tock import TockExtractor
from events_calendar.ics import ics_feed_url

from conftest import FakeFetcher, TextFetcher, make_context


def test_jsonld_event():
    html = """
    <html><head><script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@type": "Event",
      "name": "Sound Bath",
      "startDate": "2026-12-20T18:00:00-05:00",
      "endDate": "2026-12-20T20:00:00-05:00",
      "url": "/events/sound-bath",
      "description": "<p>Relax and reset.</p>",
      "location": {
        "@type": "Place",
        "name": "The Studio",
        "address": {
          "streetAddress": "1 Main St",
          "addressLocality": "Rochester",
          "addressRegion": "NY"
        }
      }
    }
    </script></head><body></body></html>
    """
    ctx = make_context(html)
    events = JsonLdExtractor().extract(ctx)
    assert len(events) == 1
    event = events[0]
    assert event.title == "Sound Bath"
    assert event.start == datetime.fromisoformat("2026-12-20T18:00:00-05:00")
    assert event.end == datetime.fromisoformat("2026-12-20T20:00:00-05:00")
    assert event.url == "https://example.com/events/sound-bath"
    assert event.location == "The Studio, 1 Main St, Rochester, NY"
    assert event.description == "Relax and reset."


def test_jsonld_all_day_exclusive_end_date():
    html = """
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@type": "Event",
      "name": "Weekend Retreat",
      "startDate": "2026-12-12",
      "endDate": "2026-12-14"
    }
    </script>
    """
    events = JsonLdExtractor().extract(make_context(html))
    assert len(events) == 1
    event = events[0]
    assert event.all_day is True
    assert event.start.date().isoformat() == "2026-12-12"
    assert event.end is not None
    assert event.end.date().isoformat() == "2026-12-13"
    assert event.end.hour == 23


def test_microdata_event():
    html = """
    <div itemscope itemtype="https://schema.org/Event">
      <h2 itemprop="name">Community Class</h2>
      <time itemprop="startDate" datetime="2026-12-15T09:00:00-05:00"></time>
      <time itemprop="endDate" datetime="2026-12-15T10:00:00-05:00"></time>
      <a itemprop="url" href="/events/community-class">Details</a>
      <div itemprop="location" itemscope itemtype="https://schema.org/Place">
        <span itemprop="name">Town Hall</span>
      </div>
    </div>
    """
    ctx = make_context(html)
    events = MicrodataExtractor().extract(ctx)
    assert len(events) == 1
    event = events[0]
    assert event.title == "Community Class"
    assert event.start == datetime.fromisoformat("2026-12-15T09:00:00-05:00")
    assert event.url == "https://example.com/events/community-class"
    assert event.location == "Town Hall"


def test_squarespace_eventlist_event():
    html = """
    <article class="eventlist-event">
      <h1 class="eventlist-title">
        <a class="eventlist-title-link" href="/events/winter-market">Winter Market</a>
      </h1>
      <time class="event-date" datetime="2026-12-20"></time>
      <time class="event-time-localized-start">6:00 PM</time>
      <time class="event-time-localized-end">8:00 PM</time>
      <div class="eventlist-meta-address">1 Main St (map)</div>
      <div class="eventlist-excerpt">Local vendors and warm drinks.</div>
      <a class="eventlist-meta-export-google"
         href="https://calendar.google.com/calendar/render?dates=20261220T230000Z/20261221T010000Z">Google</a>
    </article>
    """
    ctx = make_context(html)
    events = SquarespaceExtractor().extract(ctx)
    assert len(events) == 1
    event = events[0]
    assert event.title == "Winter Market"
    assert event.start == datetime.fromisoformat("2026-12-20T18:00:00-05:00")
    assert event.end == datetime.fromisoformat("2026-12-20T20:00:00-05:00")
    assert event.url == "https://example.com/events/winter-market"
    assert event.location == "1 Main St"
    assert event.all_day is False


def test_square_online_quill_post():
    html = """
    <html><head><script>
    window.__BOOTSTRAP_STATE__ = {"siteData": {"site": {"id": "site-123"}}};
    // blogPostLinks
    </script></head><body></body></html>
    """
    payload = {
        "data": [
            {
                "slug": "december-calendar",
                "published_date": "2026-12-01T12:00:00Z",
                "content": {
                    "content": {
                        "quill": {
                            "ops": [
                                {
                                    "insert": (
                                        "Sunday, December 13 – Sunday Slowdown ☕\n"
                                        "Join us at 4:30pm for a cozy afternoon.\n"
                                    )
                                }
                            ]
                        }
                    }
                },
            }
        ]
    }
    ctx = make_context(html, fetcher=FakeFetcher(payload))
    events = SquareOnlineExtractor().extract(ctx)
    assert len(events) == 1
    event = events[0]
    assert event.title == "Sunday Slowdown ☕"
    assert event.start == datetime.fromisoformat("2026-12-13T16:30:00-05:00")
    assert event.url == "https://example.com/events/december-calendar"
    assert "cozy afternoon" in (event.description or "")


def test_schedule_recurring_dated_and_exceptions():
    html = """
    <html><body>
      <h2>Regular Class Schedule</h2>
      <p>Monday 9:45-11:00</p>
      <p>Slow Flow with Niki</p>

      <p>Thursday 3:30-4:45</p>
      <p>Vinyasa Flow with Niki</p>
      <p>(This class will not be held December 24th)</p>

      <h2>Special Offerings</h2>
      <p>Restorative Yoga</p>
      <p>Saturday, December 12th | 1:00-3:00</p>
      <p>An invitation to slow down.</p>

      <p>Weekend Retreat</p>
      <p>Friday, January 8th-Sunday, January 10th</p>
      <p>Two nights of rest.</p>
    </body></html>
    """
    ctx = make_context(html)
    events = ScheduleExtractor().extract(ctx)

    slow_flow = [e for e in events if e.title == "Slow Flow with Niki"]
    assert slow_flow and all(e.start.weekday() == 0 for e in slow_flow)
    assert slow_flow[0].start.time().isoformat() == "09:45:00"
    assert slow_flow[0].end.time().isoformat() == "11:00:00"

    thursday = [e for e in events if e.title == "Vinyasa Flow with Niki"]
    assert thursday
    assert all(e.start.weekday() == 3 for e in thursday)
    assert not any(e.start.date().isoformat() == "2026-12-24" for e in thursday)

    special = [e for e in events if e.title == "Restorative Yoga"]
    assert len(special) == 1
    assert special[0].start == datetime.fromisoformat("2026-12-12T13:00:00-05:00")
    assert special[0].end == datetime.fromisoformat("2026-12-12T15:00:00-05:00")

    retreat = [e for e in events if e.title == "Weekend Retreat"]
    assert len(retreat) == 1
    assert retreat[0].all_day is True
    assert retreat[0].start.date().isoformat() == "2027-01-08"
    assert retreat[0].end is not None
    assert retreat[0].end.date().isoformat() == "2027-01-10"


def test_schedule_inline_series_dates():
    html = """
    <html><body>
      <p>December Fitness Series with Michelle</p>
      <p>Select Thursdays 5:45-6:30pm</p>
      <p>December 3rd: Arms &amp; Abs</p>
      <p>December 10th: Glutes &amp; Abs. December 17th: Core &amp; More.</p>
    </body></html>
    """
    ctx = make_context(html)
    events = ScheduleExtractor().extract(ctx)
    series = [
        e
        for e in events
        if e.title == "December Fitness Series with Michelle"
        and ctx.window_start <= e.start <= ctx.window_end
    ]
    assert len(series) == 1
    assert series[0].start.date().isoformat() == "2026-12-17"
    assert series[0].start.time().isoformat() == "17:45:00"
    assert series[0].end.time().isoformat() == "18:30:00"


def test_eastman_dryden_card_uses_local_wall_clock():
    html = """
    <article class="node--type-event">
      <h3><a href="/event/film-screenings/matinee">Matinee</a></h3>
      <div class="field--name-title">Matinee: You've Got Mail</div>
      <time class="datetime" datetime="2026-12-12T14:00:00Z">
        Saturday, December 12, 2026, 2 p.m.
      </time>
    </article>
    """
    ctx = make_context(html, url="https://www.eastman.org/dryden-theatre")
    events = EastmanExtractor().extract(ctx)
    assert len(events) == 1
    event = events[0]
    assert event.title == "Matinee: You've Got Mail"
    assert event.start == datetime.fromisoformat("2026-12-12T14:00:00-05:00")
    assert event.all_day is False
    assert event.url == "https://www.eastman.org/event/film-screenings/matinee"


def test_little_index_falls_back_to_title_dates():
    html = """
    <article class="et_pb_post upcoming">
      <h2><a href="/fantasia/">Fantasia (35mm) – Dec. 12 &amp; 13</a></h2>
    </article>
    <article class="et_pb_post category-past-event">
      <h2><a href="/old-film/">Old Film – Dec. 1</a></h2>
    </article>
    """
    ctx = make_context(html, url="https://thelittle.org/events/")
    events = LittleExtractor().extract(ctx)
    assert {event.start.date().isoformat() for event in events} == {
        "2026-12-12",
        "2026-12-13",
    }
    assert all(event.title == "Fantasia (35mm)" for event in events)
    assert all(event.all_day is True for event in events)


def test_little_detail_page_showtimes():
    index = """
    <article class="et_pb_post">
      <h2><a href="https://thelittle.org/naza/">Naza</a></h2>
    </article>
    """
    detail = """
    <article class="et_pb_post">
      <h1>Naza</h1>
      <div class="et_pb_text_inner">
        <h3>Showtimes</h3>
        <h4>Friday, December 11</h4>
        <p><span>3:15pm <em>[Theatre 5]</em><br>7:00pm <em>[Theatre 1]</em></span></p>
        <h4>Saturday, December 12</h4>
        <p>11:30am <em>[Theatre 5]</em></p>
        <h3>Synopsis</h3>
        <p>Not a showtime.</p>
      </div>
    </article>
    """
    fetcher = TextFetcher({"https://thelittle.org/naza/": detail})
    ctx = make_context(index, url="https://thelittle.org/events/", fetcher=fetcher)
    events = LittleExtractor().extract(ctx)
    assert [event.start.isoformat() for event in events] == [
        "2026-12-11T15:15:00-05:00",
        "2026-12-11T19:00:00-05:00",
        "2026-12-12T11:30:00-05:00",
    ]
    assert all(event.title == "Naza" for event in events)
    assert "Theatre 5" in (events[0].description or "")


def test_little_full_showtime_header():
    index = """
    <article class="et_pb_post">
      <h2><a href="https://thelittle.org/fantasia/">Fantasia</a></h2>
    </article>
    """
    detail = """
    <article class="et_pb_post">
      <h1>Fantasia</h1>
      <h4>Saturday, December 12, 2026 | 3:00pm</h4>
      <p>Little Theatre 1 (240 East Ave.)</p>
      <h4>Sunday, December 13, 2026 | 7:00pm</h4>
    </article>
    """
    fetcher = TextFetcher({"https://thelittle.org/fantasia/": detail})
    ctx = make_context(index, url="https://thelittle.org/events/", fetcher=fetcher)
    events = LittleExtractor().extract(ctx)
    assert [event.start.isoformat() for event in events] == [
        "2026-12-12T15:00:00-05:00",
        "2026-12-13T19:00:00-05:00",
    ]


def test_tock_reservation_cards_skip_pickup():
    html = """
    <div class="Consumer-reservationInfo">
      <p class="Consumer-reservationEventLabel">Event</p>
      <h3 data-testid="experience-name">
        <a href="/avvino/event/629902/cooking-class">Cooking Class</a>
      </h3>
      <p class="css-rh3tm4"><span>Make paella.</span></p>
      <ul class="Consumer-reservationMetaList">
        <li>Thursday, Jan 14, 2027</li>
        <li>6:30 PM</li>
        <li>$48 per ticket (including fees)</li>
      </ul>
    </div>
    <div class="Consumer-reservationInfo">
      <p class="Consumer-reservationPickupLabel">Pickup</p>
      <h3 data-testid="experience-name">
        <a href="/avvino/experience/144559/avvino-to-go">Avvino To Go</a>
      </h3>
    </div>
    """
    ctx = make_context(html, url="https://www.exploretock.com/avvino")
    events = TockExtractor().extract(ctx)
    assert len(events) == 1
    event = events[0]
    assert event.title == "Cooking Class"
    assert event.start == datetime.fromisoformat("2027-01-14T18:30:00-05:00")
    assert event.url == (
        "https://www.exploretock.com/avvino/event/629902/cooking-class"
    )
    assert "$48" in (event.description or "")


def test_mercantile_reads_public_ical_feed():
    html = """
    <script>
      var settings = { gcal: "info@merconmain.com" };
    </script>
    """
    calendar = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
SUMMARY:Trivia Night
DTSTART;TZID=America/New_York:20261215T190000
DTEND;TZID=America/New_York:20261215T200000
RRULE:FREQ=WEEKLY;BYDAY=TU;UNTIL=20270106T045959Z
LOCATION:240 E Main St, Rochester, NY
END:VEVENT
END:VCALENDAR
"""
    fetcher = TextFetcher(
        {ics_feed_url("info@merconmain.com"): calendar},
        content_type="text/calendar",
    )
    ctx = make_context(
        html,
        url="https://merconmain.com/events-at-the-mercantile-on-main/",
        fetcher=fetcher,
    )
    events = MercantileExtractor().extract(ctx)
    assert [event.start.date().isoformat() for event in events] == [
        "2026-12-15",
        "2026-12-22",
        "2026-12-29",
        "2027-01-05",
    ]
    assert all(event.title == "Trivia Night" for event in events)
    assert events[0].start.time().isoformat() == "19:00:00"
    assert events[0].end.time().isoformat() == "20:00:00"


def test_mercantile_falls_back_to_featured_recurring_text():
    html = """
    <h4>TRIVIA NIGHTS hosted by game night rochester</h4>
    <div>
      Starting March 3rd, 2026, every Tuesday at 7pm – 8pm. Eat, drink, and
      use your random knowledge to win fun prizes!
    </div>
    """
    ctx = make_context(
        html,
        url="https://merconmain.com/events-at-the-mercantile-on-main/",
    )
    events = MercantileExtractor().extract(ctx)
    assert events
    assert all(event.start.weekday() == 1 for event in events)
    assert events[0].title == "TRIVIA NIGHTS hosted by game night rochester"
    assert events[0].start.time().isoformat() == "19:00:00"
    assert events[0].end.time().isoformat() == "20:00:00"

