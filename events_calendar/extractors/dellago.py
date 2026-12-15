from __future__ import annotations

import re
from datetime import datetime

from bs4 import BeautifulSoup

from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event
from .jsonld import JsonLdExtractor

MONTHS = {
    'january':1,'february':2,'march':3,'april':4,'may':5,'june':6,
    'july':7,'august':8,'september':9,'october':10,'november':11,'december':12,
}

def _parse_date_time(text: str):
    # "Friday, February 19, 2027" and "8:00PM"
    m = re.search(r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s*(\d{4})', text, re.I)
    if not m:
        return None
    month = MONTHS[m.group(1).lower()]
    day = int(m.group(2))
    year = int(m.group(3))
    tm = re.search(r'\b(\d{1,2}:\d{2})\s*(AM|PM)\b', text, re.I)
    if tm:
        t = datetime.strptime(tm.group(1) + ' ' + tm.group(2).upper(), '%I:%M %p').time()
        return datetime(year, month, day, t.hour, t.minute)
    return datetime(year, month, day)


class DelLagoExtractor:
    name = "dellago"

    def matches(self, ctx: ExtractContext) -> bool:
        return "dellagoresort.com" in (ctx.url or "").lower()

    def extract(self, ctx: ExtractContext) -> list[Event]:
        # listing page has links to /events/...
        links: list[str] = []
        seen: set[str] = set()
        for a in ctx.soup.find_all('a', href=True):
            href = abs_url(ctx.url, a.get('href'))
            if not href or href in seen:
                continue
            if re.search(r'/events/[^/]+/?$', href) and 'dellagoresort.com' in href.lower():
                # skip category/listing pages
                if href.rstrip('/').endswith('/events'):
                    continue
                seen.add(href)
                links.append(href)
        events: list[Event] = []
        jsonld = JsonLdExtractor()
        for url in links:
            fetched = ctx.fetcher.get(url)
            if not fetched.ok or not fetched.text:
                continue
            soup = BeautifulSoup(fetched.text, 'html.parser')
            sub = ExtractContext(url=fetched.url or url, html=fetched.text, soup=soup, source=ctx.source,
                                 settings=ctx.settings, fetcher=ctx.fetcher, now=ctx.now,
                                 window_start=ctx.window_start, window_end=ctx.window_end)
            found = jsonld.extract(sub)
            for ev in found:
                ev.extractor = self.name
            if found:
                events.extend(found)
                continue
            # fallback from page text
            title_el = soup.find('h1') or soup.find('h2')
            title = clean(title_el.get_text(' ', strip=True) if title_el else '')
            if not title:
                continue
            text = soup.get_text('\n', strip=True)
            dt = _parse_date_time(text)
            if not dt:
                continue
            start = dt.replace(tzinfo=ctx.tz)
            ev = make_event(ctx, title=title, start=start, url=fetched.url or url, location='del Lago Resort & Casino, Waterloo, NY', extractor=self.name)
            if ev:
                events.append(ev)
        return events
