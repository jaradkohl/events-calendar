from __future__ import annotations

from bs4 import BeautifulSoup
from urllib.parse import urlparse

from ..models import Event
from .base import ExtractContext, abs_url
from .jsonld import JsonLdExtractor


class RHPExtractor:
    """Extractor for RHP Events / WordPress event sites used by Town Ballroom, ROC Events, etc."""

    name = "rhp"

    def matches(self, ctx: ExtractContext) -> bool:
        if ctx.soup.select(".rhpSingleEvent, .eventWrapper, [class*=rhp-event]"):
            return True
        return "/tm-event/" in ctx.html.lower() or "rhpevents" in ctx.html.lower()

    def extract(self, ctx: ExtractContext) -> list[Event]:
        links: list[str] = []
        seen: set[str] = set()
        for a in ctx.soup.find_all("a", href=True):
            href = abs_url(ctx.url, a.get("href"))
            if not href or href in seen:
                continue
            low = href.lower()
            if ("/event/" in low or "/tm-event/" in low) and self._same_site(ctx.url, href):
                if low.rstrip("/").endswith("/events"):
                    continue
                seen.add(href)
                links.append(href)
        events: list[Event] = []
        jsonld = JsonLdExtractor()
        for url in links:
            fetched = ctx.fetcher.get(url)
            if not fetched.ok or not fetched.text:
                continue
            soup = BeautifulSoup(fetched.text, "html.parser")
            sub = ExtractContext(url=fetched.url or url, html=fetched.text, soup=soup, source=ctx.source,
                                 settings=ctx.settings, fetcher=ctx.fetcher, now=ctx.now,
                                 window_start=ctx.window_start, window_end=ctx.window_end)
            found = jsonld.extract(sub)
            for ev in found:
                ev.extractor = self.name
            if not found:
                ev = self._parse_tm_event(sub)
                if ev:
                    found = [ev]
            events.extend(found)
        if not events:
            events.extend(self._parse_listing_tm_events(ctx))
        uniq = {}
        for ev in events:
            uniq[ev.dedupe_key()] = ev
        return list(uniq.values())

    def _same_site(self, base: str, url: str) -> bool:
        try:
            a, b = urlparse(base), urlparse(url)
            return (a.hostname or "") == (b.hostname or "")
        except Exception:
            return False


    def _parse_tm_event(self, ctx: ExtractContext):
        # Ticketmaster/RecRoom-style tm-event pages: title in h1/entry-title, date in text like "Tuesday Dec 15 @ 08:00 PM"
        import re
        from datetime import datetime, timedelta
        from .base import clean, make_event
        title_el = ctx.soup.select_one('h1, .event-title, .tm-event-title, .entry-title')
        title = clean(title_el.get_text(" ", strip=True) if title_el else "")
        if not title:
            # fallback: og:title
            og = ctx.soup.find('meta', attrs={'property': 'og:title'})
            title = clean(og.get('content') if og else '')
        if not title:
            return None
        # strip site suffix
        title = re.sub(r'\s*[|\-]\s*(Rec Room|Town Ballroom|Buffalo Iron Works).*$', '', title, flags=re.I).strip() or title
        text = clean(ctx.soup.get_text(" ", strip=True))
        start = self._parse_date_text(text, ctx.now)
        if not start:
            t = ctx.soup.find('time')
            if t and t.get('datetime'):
                from ..dates import parse_iso_range
                parsed = parse_iso_range(t.get('datetime'), ctx.tz)
                if parsed:
                    start, end, all_day = parsed
                    return make_event(ctx, title=title, start=start, end=end, all_day=all_day, url=ctx.url, extractor=self.name)
            return None
        loc = None
        loc_el = ctx.soup.select_one('[class*=venue], .location, .event-venue')
        if loc_el:
            loc = clean(loc_el.get_text(" ", strip=True)) or None
        return make_event(ctx, title=title, start=start, url=ctx.url, location=loc, extractor=self.name)

    def _parse_date_text(self, text: str, now):
        import re
        from datetime import datetime, timedelta
        m = re.search(r'\b(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\s+)?([A-Za-z]{3,9}\s+\d{1,2})(?:,?\s*(20\d{2}))?\s*(?:@|at)?\s*(\d{1,2}:\d{2}\s*[AP]M)', text, re.I)
        if not m:
            return None
        date_str = m.group(1) + (" " + m.group(2) if m.group(2) else "")
        year = int(m.group(2)) if m.group(2) else now.year
        dt = None
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                dt = datetime.strptime(date_str.strip() + ("" if m.group(2) else f" {year}"), fmt)
                break
            except ValueError:
                continue
        if not dt:
            return None
        if not m.group(2) and dt.replace(tzinfo=now.tzinfo) < now - timedelta(days=30):
            dt = dt.replace(year=dt.year + 1)
        tm = datetime.strptime(m.group(3).upper().replace(' ', ''), "%I:%M%p").time()
        return datetime(dt.year, dt.month, dt.day, tm.hour, tm.minute, tzinfo=now.tzinfo)

    def _parse_listing_tm_events(self, ctx: ExtractContext):
        # Rec Room style listing blocks: title link + ".artisteventstime" like "Tuesday Dec 15 @ 08:00 PM"
        import re
        from .base import clean, make_event, abs_url
        events = []
        # find blocks that contain a tm-event link and a time
        for a in ctx.soup.find_all('a', href=True):
            href = abs_url(ctx.url, a.get('href'))
            if not href or '/tm-event/' not in href.lower() or not self._same_site(ctx.url, href):
                continue
            parent = a.find_parent(['div', 'li', 'article'])
            if not parent:
                continue
            text = clean(parent.get_text(' ', strip=True))
            start = self._parse_date_text(text, ctx.now)
            if not start:
                continue
            title = clean(a.get_text(' ', strip=True))
            if not title or title.lower() in ('buy tickets', 'more info', 'tickets', 'sold out'):
                # look for better title in parent
                # try heading/link text
                for cand in parent.find_all(['h2','h3','h4','a']):
                    t = clean(cand.get_text(' ', strip=True))
                    if t and t.lower() not in ('buy tickets','more info','tickets','sold out') and len(t) > 3:
                        if cand.get('href') and '/tm-event/' in (cand.get('href') or ''):
                            title = t
                            href = abs_url(ctx.url, cand.get('href')) or href
                            break
            if not title or title.lower() in ('buy tickets', 'more info', 'tickets', 'sold out'):
                continue
            events.append(make_event(ctx, title=title, start=start, url=href, extractor=self.name))
        return events
