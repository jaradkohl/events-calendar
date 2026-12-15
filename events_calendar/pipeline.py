from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from bs4 import BeautifulSoup

from .config import Settings, Source
from .extractors import (
    DelLagoExtractor,
    EastmanExtractor,
    EventbriteExtractor,
    ExtractContext,
    HeuristicExtractor,
    JsonLdExtractor,
    LittleExtractor,
    MercantileExtractor,
    MicrodataExtractor,
    PhotoCityExtractor,
    RHPExtractor,
    ScheduleExtractor,
    ShowpassExtractor,
    SquareOnlineExtractor,
    SquarespaceExtractor,
    SyracuseSkaExtractor,
    TicketwebExtractor,
    TockExtractor,
    TurningStoneExtractor,
)
from .extractors.base import in_window
from .fetch import Fetcher
from .models import Event


EXTRACTOR_TYPES = {
    "jsonld": JsonLdExtractor,
    "microdata": MicrodataExtractor,
    "squarespace": SquarespaceExtractor,
    "square_online": SquareOnlineExtractor,
    "eastman": EastmanExtractor,
    "little": LittleExtractor,
    "tock": TockExtractor,
    "mercantile": MercantileExtractor,
    "turningstone": TurningStoneExtractor,
    "dellago": DelLagoExtractor,
    "photocity": PhotoCityExtractor,
    "eventbrite": EventbriteExtractor,
    "ticketweb": TicketwebExtractor,
    "rhp": RHPExtractor,
    "showpass": ShowpassExtractor,
    "syracuseska": SyracuseSkaExtractor,
    "schedule": ScheduleExtractor,
    "heuristic": HeuristicExtractor,
}


@dataclass
class SourceResult:
    source: Source
    events: list[Event] = field(default_factory=list)
    error: str | None = None
    extractor: str = ""
    from_cache: bool = False


@dataclass
class RunResult:
    events: list[Event]
    sources: list[SourceResult]
    window_start: datetime
    window_end: datetime
    generated_at: datetime

    @property
    def errors(self) -> list[SourceResult]:
        return [source for source in self.sources if source.error]

    @property
    def event_count(self) -> int:
        return len(self.events)


def compute_window(
    settings: Settings,
    now: datetime,
    since: date | None = None,
    until: date | None = None,
) -> tuple[datetime, datetime]:
    tz = settings.timezone
    if since is not None:
        start = datetime.combine(since, time.min, tzinfo=tz)
    else:
        start = datetime.combine(now.date(), time.min, tzinfo=tz) - timedelta(
            days=max(0, settings.past_days)
        )
    if until is not None:
        end = datetime.combine(until, time.max, tzinfo=tz)
    else:
        end = datetime.combine(
            now.date() + timedelta(days=max(0, settings.days_ahead)), time.max, tzinfo=tz
        )
    if end < start:
        end = datetime.combine(start.date(), time.max, tzinfo=tz)
    return start, end


def dedupe_events(events: list[Event]) -> list[Event]:
    exact: dict[tuple[str, str, str], Event] = {}
    for event in events:
        key = event.dedupe_key()
        existing = exact.get(key)
        if existing is None:
            exact[key] = event
            continue
        if event.richness() > existing.richness():
            event.merge(existing)
            exact[key] = event
        else:
            existing.merge(event)

    timed: list[Event] = []
    all_day: dict[tuple[str, str], list[Event]] = {}
    for event in exact.values():
        if event.all_day:
            all_day.setdefault(event.same_day_title_key(), []).append(event)
        else:
            timed.append(event)

    for event in timed:
        for candidate in all_day.get(event.same_day_title_key(), []):
            event.merge(candidate)

    timed_keys = {event.same_day_title_key() for event in timed}
    for key, candidates in all_day.items():
        if key not in timed_keys:
            timed.extend(candidates)
    return timed


def _sort_key(event: Event):
    return (
        event.start.date(),
        0 if event.all_day else 1,
        event.start.time(),
        event.title.lower(),
    )


def sort_events(events: list[Event]) -> list[Event]:
    return sorted(events, key=_sort_key)


def run_extractors(ctx: ExtractContext) -> tuple[list[Event], list[str]]:
    forced = (ctx.source.extractor or "auto").strip().lower()
    if forced not in {"", "auto"}:
        extractor_cls = EXTRACTOR_TYPES.get(forced)
        if extractor_cls is None:
            raise ValueError(
                f"Unknown extractor '{forced}'. Choose from {', '.join(sorted(EXTRACTOR_TYPES))}."
            )
        extractor = extractor_cls()
        return extractor.extract(ctx), [extractor.name]

    events: list[Event] = []
    names: list[str] = []

    # Structured data first; platform adapters may add richer details.
    jsonld = JsonLdExtractor()
    if jsonld.matches(ctx):
        found = jsonld.extract(ctx)
        if found:
            events.extend(found)
            names.append(jsonld.name)

    microdata = MicrodataExtractor()
    if microdata.matches(ctx):
        found = microdata.extract(ctx)
        if found:
            events.extend(found)
            names.append(microdata.name)

    for extractor in (
        SquarespaceExtractor(),
        SquareOnlineExtractor(),
        EastmanExtractor(),
        LittleExtractor(),
        TockExtractor(),
        MercantileExtractor(),
        TurningStoneExtractor(),
        DelLagoExtractor(),
        PhotoCityExtractor(),
        EventbriteExtractor(),
        TicketwebExtractor(),
        RHPExtractor(),
        ShowpassExtractor(),
        SyracuseSkaExtractor(),
    ):
        if not extractor.matches(ctx):
            continue
        found = extractor.extract(ctx)
        if found:
            events.extend(found)
            names.append(extractor.name)

    # Recurring/human schedules are noisy, so only use them when the
    # structured and platform extractors found nothing.
    if not events:
        schedule = ScheduleExtractor()
        if schedule.matches(ctx):
            found = schedule.extract(ctx)
            if found:
                events.extend(found)
                names.append(schedule.name)

    if not events:
        heuristic = HeuristicExtractor()
        found = heuristic.extract(ctx)
        if found:
            events.extend(found)
            names.append(heuristic.name)

    return dedupe_events(events), names


def aggregate(
    sources: list[Source],
    settings: Settings,
    fetcher: Fetcher,
    now: datetime,
    since: date | None = None,
    until: date | None = None,
) -> RunResult:
    window_start, window_end = compute_window(settings, now, since, until)
    source_results: list[SourceResult] = []
    all_events: list[Event] = []

    for source in sources:
        if not source.enabled:
            continue
        result = SourceResult(source=source)
        source_results.append(result)
        try:
            fetched = fetcher.get(source.url)
            result.from_cache = fetched.from_cache
            if not fetched.ok:
                result.error = fetched.error or "empty response"
                continue

            soup = BeautifulSoup(fetched.text, "html.parser")
            source_now = now.astimezone(source.timezone)
            ctx = ExtractContext(
                url=fetched.url or source.url,
                html=fetched.text,
                soup=soup,
                source=source,
                settings=settings,
                fetcher=fetcher,
                now=source_now,
                window_start=window_start.astimezone(source.timezone),
                window_end=window_end.astimezone(source.timezone),
            )
            events, names = run_extractors(ctx)
            result.extractor = ", ".join(names)
            result.events = dedupe_events(
                [event for event in events if in_window(event, ctx.window_start, ctx.window_end)]
            )
            all_events.extend(result.events)
        except Exception as exc:  # keep one bad source from killing the run
            result.error = f"{type(exc).__name__}: {exc}"

    return RunResult(
        events=sort_events(dedupe_events(all_events)),
        sources=source_results,
        window_start=window_start,
        window_end=window_end,
        generated_at=now,
    )
