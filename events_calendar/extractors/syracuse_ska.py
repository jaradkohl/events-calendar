from __future__ import annotations

import re
from datetime import datetime

from ..dates import parse_human_date, find_time, combine
from ..models import Event
from .base import ExtractContext, clean, make_event, abs_url


class SyracuseSkaExtractor:
    name = "syracuseska"

    def matches(self, ctx: ExtractContext) -> bool:
        return "syracuseska.com" in (ctx.url or "").lower()

    def extract(self, ctx: ExtractContext) -> list[Event]:
        text = ctx.soup.get_text("\n", strip=True)
        lines = [l.strip() for l in text.split("\n") if l.strip()]
        events: list[Event] = []
        # find lines like "Saturday, December 18th --" or "Friday, January 22nd --"
        i = 0
        current_year = None
        while i < len(lines):
            line = lines[i]
            m_year = re.match(r"^(20\d{2})\b", line)
            if m_year:
                current_year = int(m_year.group(1))
            m = re.match(r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?\s*--\s*$", line, re.I)
            if m and current_year:
                month_name = m.group(1)
                day = int(m.group(2))
                # collect block until next date/year/footer
                j = i + 1
                block = []
                while j < len(lines):
                    l2 = lines[j]
                    if re.match(r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+[A-Za-z]+\s+\d{1,2}", l2, re.I):
                        break
                    if re.match(r"^20\d{2}\b", l2):
                        break
                    block.append(l2)
                    j += 1
                # parse block: first line is usually artist, last lines contain venue/time/price
                # find " at " venue line
                artist_parts = []
                venue = None
                city = None
                doors = None
                show = None
                ticket_url = None
                # look for ticket link near this block by scanning anchors
                # (fallback: page url)
                for k, b in enumerate(block):
                    if b.lower() == 'at':
                        # next line is venue
                        if k + 1 < len(block):
                            venue = block[k+1]
                        # city line like "in Syracuse NY. ..."
                        if k + 2 < len(block) and block[k+2].lower().startswith('in '):
                            city = block[k+2]
                        break
                    # artist line before 'at'
                    if not b.startswith('(') and not b.lower().startswith('in '):
                        artist_parts.append(b)
                    else:
                        # include parenthetical genre as description but not as title; keep first line mainly
                        if not artist_parts:
                            artist_parts.append(b)
                title = clean(" ".join(artist_parts[:2]))  # artist, maybe support
                # clean trailing commas
                title = re.sub(r",\s*$", "", title)
                # parse time from city line
                time_line = " ".join(block)
                tm = re.search(r"\b(?:show|doors)\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm))", time_line, re.I)
                clock = None
                if tm:
                    from ..dates import find_time as _ft
                    tr = _ft(tm.group(1))
                    if tr:
                        clock = tr.start
                if clock is None:
                    tr2 = find_time(time_line)
                    clock = tr2.start if tr2 else None
                try:
                    dt = datetime.strptime(f"{month_name} {day} {current_year}", "%B %d %Y")
                except ValueError:
                    i = j
                    continue
                if clock:
                    start = datetime(dt.year, dt.month, dt.day, clock.hour, clock.minute, tzinfo=ctx.tz)
                    all_day = False
                else:
                    start = datetime(dt.year, dt.month, dt.day, tzinfo=ctx.tz)
                    all_day = True
                loc_parts = [p for p in [venue, clean(city).replace('in ','',1).rstrip('.') if city else None] if p]
                location = ", ".join(loc_parts) if loc_parts else None
                # find link in anchors matching artist
                url = ctx.url
                for a in ctx.soup.find_all('a', href=True):
                    href = a.get('href') or ''
                    if 'ticketweb' in href.lower() or 'eventbrite' in href.lower() or 'dice.fm' in href.lower():
                        # heuristic: use first ticket link not yet used? keep simple
                        pass
                # find ticket link by proximity: look for anchor text in block
                for a in ctx.soup.find_all('a', href=True):
                    atxt = clean(a.get_text(' ', strip=True)).lower()
                    href = abs_url(ctx.url, a.get('href'))
                    if href and title.lower()[:20] and title.lower()[:20] in atxt.lower():
                        url = href
                        break
                if not url or url == ctx.url:
                    # pick any ticket link
                    for a in ctx.soup.find_all('a', href=True):
                        href = abs_url(ctx.url, a.get('href'))
                        if href and any(x in href.lower() for x in ['ticketweb.com/event','eventbrite.com/e','etix.com']):
                            # assign unused
                            url = href
                            break
                desc = clean(time_line)[:300] if time_line else None
                ev = make_event(ctx, title=title or 'Syracuse Ska show', start=start, all_day=all_day, url=url, location=location, description=desc, extractor=self.name)
                if ev:
                    events.append(ev)
                i = j
            else:
                i += 1
        # better ticket link association
        ticket_links = []
        for a in ctx.soup.find_all('a', href=True):
            href = abs_url(ctx.url, a.get('href'))
            if href and any(x in href.lower() for x in ['ticketweb.com','etix.com','eventbrite.com','dice.fm','axs.com']):
                txt = clean(a.get_text(' ', strip=True)).lower()
                ticket_links.append((txt, href))
        used=set()
        for ev in events:
            t = ev.title.lower()
            for txt, href in ticket_links:
                if href in used:
                    continue
                # match by some token
                words = [w for w in re.findall(r'[a-z0-9]+', t) if len(w) > 3]
                if words and any(w in txt for w in words[:2]):
                    ev.url = href
                    used.add(href)
                    break
        return events
