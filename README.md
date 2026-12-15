# Events Calendar

A small Python tool that reads a list of public events pages and turns them into
one chronological list. It prints a terminal table and writes both JSON and a
self-contained static HTML page.

The extractor is intentionally heuristic: no API keys, no LLM calls, and no
headless browser. It understands structured event data where sites provide it,
and falls back to platform-specific and plain-text parsing for smaller sites
that publish their calendars as ordinary web pages.

## Quick start

Requires Python 3.11+.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m events_calendar
```

On macOS/Linux, activate with `source .venv/bin/activate`.

By default the command reads `config.yaml`, looks 120 days ahead, prints a
table, and writes `events.json` and `events.html`.

```text
python -m events_calendar [URL ...] [-c config.yaml]
```

## What it can read

Sources are checked in this order:

1. **schema.org JSON-LD** (`Event` objects) and **microdata**.
2. **Platform adapters**:
   - Squarespace event lists
   - Square Online / Weebly “Stories” blogs that publish a monthly calendar
   - Dryden Theatre at the George Eastman Museum
   - The Little Theatre (index cards plus film detail pages for real showtimes)
   - Avvino event listings on Tock
   - The Mercantile on Main (public Google Calendar iCalendar feed)
3. **Weekly schedule + dated-special text**, for pages that list recurring
   classes and one-off workshops as paragraphs.
4. **`<time>` heuristic**, as a last resort.

Each source can force a specific extractor if automatic detection gets it wrong.

## Configuration

`config.yaml`:

```yaml
# Settings shared by every source.
timezone: America/New_York
days_ahead: 120
past_days: 0
cache_ttl_minutes: 60
user_agent: "events-calendar/0.1 (+local calendar aggregator)"
respect_robots: true

output:
  json: events.json
  html: events.html

sources:
  - name: The Aligned Collective
    url: https://www.the-aligned-collective.com/events

  - name: AltBar Bottle Shop
    url: https://www.altbarroc.com/s/stories

  - name: Yoga Love of Honeoye Falls
    url: https://www.yogalovehf.com/classes
```

Per-source options:

```yaml
sources:
  - name: Another Site
    url: https://another.example/calendar
    timezone: America/Los_Angeles
    extractor: auto          # auto | jsonld | microdata | squarespace |
                             # square_online | eastman | little | tock |
                             # mercantile | schedule | heuristic
    include_recurring: true  # expand weekly schedules into individual dates
    enabled: true
```

You can also pass a plain text file of URLs instead of YAML:

```text
https://example.com/events
https://another.example/calendar
```

```powershell
python -m events_calendar -c urls.txt
```

## Command line

```text
--days N              Look N days ahead (default: 120)
--past-days N         Include events from the last N days
--since YYYY-MM-DD    Explicit start date
--until YYYY-MM-DD    Explicit end date
--json PATH           Write JSON here (default: events.json)
--html PATH           Write HTML here (default: events.html)
--no-json             Skip JSON output
--no-html             Skip HTML output
--details             Print descriptions under the terminal table
--no-recurring        Do not expand weekly classes
--extractor NAME      Force an extractor for all sources
--refresh             Re-download pages and update the cache
--no-cache            Do not read from the cache
--cache-dir PATH      Cache directory (default: .cache)
--ignore-robots       Skip robots.txt checks
--timezone TZ         Override the configured timezone
--quiet               Only print errors
--verbose             Print the window and source list
```

Examples:

```powershell
# Next 30 days only
python -m events_calendar --days 30

# A fixed range, with a custom HTML file
python -m events_calendar --since 2026-12-01 --until 2027-01-31 --html winter.html

# One-off URLs in addition to config.yaml
python -m events_calendar https://example.com/events

# Force the generic JSON-LD extractor for one run
python -m events_calendar --extractor jsonld
```

## Output

The terminal table is grouped by day and includes the time, event title,
location, and source. Titles in the terminal are clickable in most modern
terminals.

`events.json` contains the window, per-source status, and a flat chronological
event list:

```json
{
  "title": "Winter Market",
  "date": "2026-12-20",
  "start": "2026-12-20T18:00:00-05:00",
  "end": "2026-12-20T20:00:00-05:00",
  "all_day": false,
  "time": "6:00 PM – 8:00 PM",
  "url": "https://example.com/events/winter-market",
  "location": "Town Hall",
  "description": "Local vendors and warm drinks.",
  "source": "Example",
  "source_url": "https://example.com/events",
  "extractor": "jsonld",
  "uid": "…"
}
```

`events.html` is a standalone page with day sections and a client-side filter.
It needs no server and no external assets.

## Date handling

- Dates without a year use the closest sensible year: upcoming dates are
  preferred, so a December page listing “January 8” resolves to the next
  January. Very recent dates are kept in the current year so a posted monthly
  calendar still works.
- Bare times are inferred: 8–11 → AM, 12–7 → PM. Explicit AM/PM always wins.
- Time ranges accept `6:30-7:45pm`, `between 4:30 and 8:30pm`, `noon to 6pm`,
  and overnight ranges such as `11pm-1am`.
- Multi-day all-day events use schema.org’s exclusive end-date convention.

## Politeness and caching

- `robots.txt` is checked before fetching, and `Crawl-delay` is honoured.
- HTTP responses are cached under `.cache/http/` for `cache_ttl_minutes`.
- Sites that answer ordinary clients with a Cloudflare challenge (Eastman,
  The Little, Tock) are retried with a browser-like TLS fingerprint through
  `curl_cffi`. The request still identifies the tool in its user agent.
- The AltBar page loads its blog through the site’s own JSON endpoint; the
  adapter follows that same request rather than scraping JavaScript output.
- The Mercantile adapter reads the public iCalendar feed that the site embeds.
  Google’s `robots.txt` targets its web UI, so that one feed request is allowed
  explicitly while the normal page fetch still honours robots.
- Use `--refresh` to bypass and replace a cache entry, or `--no-cache` to skip
  reading it.

## Project layout

```text
events_calendar/
  cli.py              command line
  config.py           config.yaml loading
  dates.py            date/time parsing and formatting
  fetch.py            robots-aware cached HTTP client
  ics.py              small iCalendar reader for public feeds
  models.py           Event model, merge, dedupe helpers
  pipeline.py         extractor selection, filtering, sorting
  render.py           rich table, JSON, static HTML
  extractors/
    base.py
    jsonld.py
    microdata.py
    squarespace.py
    square_online.py
    eastman.py
    little.py
    tock.py
    mercantile.py
    schedule.py
    heuristic.py
```

## Development

```powershell
pip install -r requirements.txt pytest
.venv\Scripts\python.exe -m pytest
```

Tests cover date/time parsing, structured-data extractors, the Squarespace,
Square Online, Dryden, Little, Tock, and Mercantile adapters, recurring
schedules with exceptions, dated workshops, deduplication, and config loading.
They run entirely offline.

## Limitations

This is a practical scraper, not a universal event database. It will miss
events on sites that render everything client-side with no structured data,
and it can produce false positives on unusually formatted prose. A source can
always be pointed at a specific extractor, and the heuristics are deliberately
conservative about what counts as an event.

Some sites need special handling:

- **Instagram** profile pages serve only a bio and a few posts to logged-out
  clients, have no structured dates, and disallow automated collection in
  `robots.txt`. The three Instagram URLs in `config.yaml` are therefore marked
  `enabled: false`. Enabling them without an authorized data source will
  produce an error or no events, not a calendar.
- **Cloudflare/Pantheon** may intermittently challenge requests even with the
  browser-like fallback. Re-running later or using `--refresh` usually works.
- **The Little Theatre** follows each film’s detail page to read real
  showtimes. If a detail page is unavailable, that film falls back to an
  all-day entry based on the date in its index title.

Always check a site’s terms and `robots.txt` before running this against a new
source. The default user agent identifies the tool, and the cache prevents
repeated requests during normal use.
