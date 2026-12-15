from __future__ import annotations

import re
from bs4 import BeautifulSoup
from .base import ExtractContext, abs_url, make_event
from .jsonld import JsonLdExtractor
from ..dates import parse_iso_range, find_time, parse_human_date, combine
from ..models import Event


class ShowpassExtractor:
    name = "showpass"

    def matches(self, ctx: ExtractContext) -> bool:
        host = (ctx.url or "").lower()
        text = ctx.html.lower()
        return "showpass" in host or "showpass" in text or bool(ctx.soup.select('[class*=showpass], [data-showpass]'))

    def extract(self, ctx: ExtractContext) -> list[Event]:
        events = JsonLdExtractor().extract(ctx)
        for ev in events:
            ev.extractor = self.name
        if events:
            return events
        # follow event links
        links = []
        seen=set()
        for a in ctx.soup.find_all('a', href=True):
            href = abs_url(ctx.url, a.get('href'))
            if not href or href in seen:
                continue
            if 'showpass.com' in href.lower() and ('/event' in href.lower() or '/e/' in href.lower()):
                seen.add(href); links.append(href)
        jsonld=JsonLdExtractor()
        for url in links:
            fetched = ctx.fetcher.get(url)
            if not fetched.ok or not fetched.text: continue
            soup=BeautifulSoup(fetched.text,'html.parser')
            sub=ExtractContext(url=fetched.url or url, html=fetched.text, soup=soup, source=ctx.source,
                               settings=ctx.settings, fetcher=ctx.fetcher, now=ctx.now,
                               window_start=ctx.window_start, window_end=ctx.window_end)
            found=jsonld.extract(sub)
            for ev in found: ev.extractor=self.name
            events.extend(found)
        return events
