from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..models import Event
from .base import ExtractContext, abs_url, make_event
from .jsonld import JsonLdExtractor


class TicketwebExtractor:
    name = "ticketweb"

    def matches(self, ctx: ExtractContext) -> bool:
        host = (ctx.url or "").lower()
        return "ticketweb.com" in host

    def extract(self, ctx: ExtractContext) -> list[Event]:
        # Venue/org pages often include JSON-LD for listed events.
        events = JsonLdExtractor().extract(ctx)
        for ev in events:
            ev.extractor = self.name
        if events:
            return events

        # Fallback: follow event links and parse JSON-LD on detail pages.
        links: list[str] = []
        seen: set[str] = set()
        for a in ctx.soup.find_all("a", href=True):
            href = abs_url(ctx.url, a.get("href"))
            if not href or href in seen:
                continue
            if "/event/" in href.lower() and "ticketweb.com" in href.lower():
                seen.add(href)
                links.append(href)
        jsonld = JsonLdExtractor()
        for url in links:
            fetched = ctx.fetcher.get(url)
            if not fetched.ok or not fetched.text:
                continue
            soup = BeautifulSoup(fetched.text, "html.parser")
            sub = ExtractContext(
                url=fetched.url or url,
                html=fetched.text,
                soup=soup,
                source=ctx.source,
                settings=ctx.settings,
                fetcher=ctx.fetcher,
                now=ctx.now,
                window_start=ctx.window_start,
                window_end=ctx.window_end,
            )
            found = jsonld.extract(sub)
            for ev in found:
                ev.extractor = self.name
            events.extend(found)
        # de-dupe by url+title+start
        uniq = {}
        for ev in events:
            uniq[ev.dedupe_key()] = ev
        return list(uniq.values())
