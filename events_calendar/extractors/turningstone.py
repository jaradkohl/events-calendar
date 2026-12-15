from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..dates import parse_iso_range
from ..models import Event
from .base import ExtractContext, abs_url, clean, make_event
from .jsonld import JsonLdExtractor


class TurningStoneExtractor:
    name = "turningstone"

    def matches(self, ctx: ExtractContext) -> bool:
        host = (ctx.url or "").lower()
        return "turningstone.com" in host and "/entertainment/event-calendar" in host

    def extract(self, ctx: ExtractContext) -> list[Event]:
        links: list[str] = []
        seen: set[str] = set()
        for a in ctx.soup.find_all("a", href=True):
            href = abs_url(ctx.url, a.get("href"))
            if not href or href in seen:
                continue
            if re.search(r"/entertainment/event-calendar/\d{4}-\d{2}-\d{2}/", href):
                seen.add(href)
                links.append(href)
        events: list[Event] = []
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
            if found:
                events.extend(found)
                continue
            # fallback: parse visible date/time
            title_el = soup.find("h1") or soup.find("h2")
            title = clean(title_el.get_text(" ", strip=True) if title_el else "")
            if not title:
                continue
            # look for ISO-ish or human date in text/meta
            date_text = ""
            for node in soup.select("time,[class*=date],[class*=time]"):
                txt = clean(node.get_text(" ", strip=True))
                if txt:
                    date_text += " " + txt
            # try json-ld-like startDate in page
            m = re.search(r'"startDate"\s*:\s*"([^"]+)"', fetched.text)
            start = None
            end = None
            all_day = False
            if m:
                parsed = parse_iso_range(m.group(1), ctx.tz)
                if parsed:
                    start, end, all_day = parsed
            if start is None:
                continue
            ev = make_event(ctx, title=title, start=start, end=end, all_day=all_day, url=fetched.url or url, extractor=self.name)
            if ev:
                events.append(ev)
        return events
