from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from events_calendar.config import Settings, Source
from events_calendar.extractors.base import ExtractContext
from events_calendar.extractors.eventbrite import EventbriteExtractor
from events_calendar.extractors.photocity import PhotoCityExtractor
from events_calendar.extractors.syracuse_ska import SyracuseSkaExtractor
from events_calendar.extractors.ticketweb import TicketwebExtractor


TZ = ZoneInfo("America/New_York")


def _ctx(html: str, url: str, name: str = "Test", fetcher=None):
    source = Source(name=name, url=url, timezone=TZ)
    settings = Settings(timezone=TZ)
    now = datetime(2026, 12, 14, 12, 0, tzinfo=TZ)
    return ExtractContext(
        url=url,
        html=html,
        soup=BeautifulSoup(html, "html.parser"),
        source=source,
        settings=settings,
        fetcher=fetcher,
        now=now,
        window_start=datetime(2026, 12, 14, tzinfo=TZ),
        window_end=datetime(2027, 3, 14, 23, 59, tzinfo=TZ),
    )


class FakeFetcher:
    def __init__(self, responses):
        self.responses = responses

    def get(self, url, **kwargs):
        return self.responses[url]


class FakeResponse:
    def __init__(self, url, text, ok=True, content_type="text/html"):
        self.url = url
        self.text = text
        self.ok = ok
        self.content_type = content_type
        self.error = None if ok else "fail"
        self.from_cache = False


def test_photocity_api():
    html = "<html><body>Photo City</body></html>"
    api = "https://photocitymusichall.com/api/events"
    payload = """[
      {"artist":"Band A","date":"2026-12-20","doors":"7:00 PM","show":"8:00 PM","ticketUrl":"https://example.com/tix","venue":"Photo City Music Hall","city":"Rochester","genre":"Rock","ageRestriction":"18+"},
      {"artist":"Old Band","date":"2025-01-01","doors":"7:00 PM","show":"8:00 PM","ticketUrl":"https://example.com/old"}
    ]"""
    fetcher = FakeFetcher({api: FakeResponse(api, payload, content_type="application/json")})
    ctx = _ctx(html, "https://photocitymusichall.com/events", fetcher=fetcher)
    ex = PhotoCityExtractor()
    assert ex.matches(ctx)
    events = ex.extract(ctx)
    assert len(events) == 2
    assert events[0].title == "Band A"
    assert events[0].start.hour == 20
    assert events[0].url == "https://example.com/tix"
    assert "Rock" in (events[0].description or "")


def test_eventbrite_next_data():
    html = r"""<html><head>
    <script id="__NEXT_DATA__" type="application/json">{
      "props":{"pageProps":{
        "upcomingEvents":[
          {"name":"Show One","start_date":"2026-12-18","start_time":"19:00:00","end_date":"2026-12-18","end_time":"22:00:00","timezone":"America/New_York","url":"https://www.eventbrite.com/e/show-one-tickets-1","is_cancelled":false,"summary":"Fun show","primaryVenue":{"name":"Water Street","address":{"city":"Rochester","region":"NY"}}}
        ]
      }}
    }</script></head><body></body></html>"""
    ctx = _ctx(html, "https://www.eventbrite.com/o/water-street-music-hall-27416025129")
    ex = EventbriteExtractor()
    assert ex.matches(ctx)
    events = ex.extract(ctx)
    assert len(events) == 1
    ev = events[0]
    assert ev.title == "Show One"
    assert ev.start.strftime("%Y-%m-%d %H:%M") == "2026-12-18 19:00"
    assert ev.end.strftime("%H:%M") == "22:00"
    assert "Water Street" in (ev.location or "")


def test_ticketweb_jsonld():
    html = r"""<html><head>
    <script type="application/ld+json">[
      {"@context":"http://schema.org","@type":"MusicEvent","name":"Test Gig","startDate":"2026-12-20T20:00:00-05:00","url":"https://www.ticketweb.com/event/test-gig-venue-tickets/1","location":{"@type":"Place","name":"Bug Jar","address":{"@type":"PostalAddress","addressLocality":"Rochester","addressRegion":"NY"}}}
    ]</script>
    </head><body></body></html>"""
    ctx = _ctx(html, "https://www.ticketweb.com/events/org/216803?pl=bugjar")
    ex = TicketwebExtractor()
    assert ex.matches(ctx)
    events = ex.extract(ctx)
    assert len(events) == 1
    assert events[0].title == "Test Gig"
    assert events[0].location and "Bug Jar" in events[0].location


def test_syracuse_ska():
    html = """
    <html><body>
    2026 Upstate NY Ska & Reggae Shows
    Saturday, December 18th --
    Pat Tato &amp; the Baked Potatoes
    (Syracuse NY reggae-rock),
    Part-Time Genius
    (Buffalo NY alt-ska-reggae-rock)
    at
    Funk 'n Waffles
    in Syracuse NY. 18+ w ID, $13.07 advance, doors 7pm, show 8pm.
    2027 Upstate NY Ska & Reggae Shows
    Friday, January 22nd --
    Tropidelic
    (Cleveland OH reggae-rock-hiphop)
    at
    Electric City
    in Buffalo NY. All Ages, $32.92 advance, doors 6:30pm, show 7:30pm.
    </body></html>
    """
    ctx = _ctx(html, "https://syracuseska.com/")
    ex = SyracuseSkaExtractor()
    assert ex.matches(ctx)
    events = ex.extract(ctx)
    assert len(events) == 2
    assert events[0].start.strftime("%Y-%m-%d") == "2026-12-18"
    assert "Pat Tato" in events[0].title
    assert "Funk 'n Waffles" in (events[0].location or "")
    assert events[1].start.strftime("%Y-%m-%d") == "2027-01-22"
