from __future__ import annotations

import json
from html import escape

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .dates import format_time_range, human_date
from .pipeline import RunResult


def _short_source(name: str) -> str:
    """Keep the terminal table compact without hiding which site it is."""
    words = [word for word in (name or "").split() if word]
    if words and words[0].lower() == "the":
        words = words[1:]
    short = " ".join(words[:2]) or name or "?"
    return short if len(short) <= 19 else short[:18].rstrip() + "…"


def _table_date(value) -> str:
    return f"{value.strftime('%a, %b')} {value.day}, {value.year}"


def render_terminal(result: RunResult, console: Console | None = None, details: bool = False) -> None:
    console = console or Console()
    for source in result.errors:
        console.print(f"[red]![/red] [bold]{source.source.name}[/bold]: {source.error}")

    if not result.events:
        console.print(
            f"[yellow]No events found between {human_date(result.window_start)} "
            f"and {human_date(result.window_end)}.[/yellow]"
        )
        return

    table = Table(
        box=box.SIMPLE_HEAVY,
        expand=True,
        show_header=True,
        header_style="bold white",
        padding=(0, 1),
    )
    table.add_column("Date", style="cyan", no_wrap=True)
    table.add_column("Time", style="magenta", no_wrap=True)
    table.add_column("Event", style="bold", ratio=5)
    table.add_column("Location", style="green", ratio=2, no_wrap=True, overflow="ellipsis")
    table.add_column("Source", style="dim", width=19, no_wrap=True, overflow="ellipsis")

    current_date = None
    for event in result.events:
        date_label = _table_date(event.start)
        if date_label != current_date:
            if current_date is not None:
                table.add_section()
            date_cell = Text(date_label, style="bold cyan")
            current_date = date_label
        else:
            date_cell = Text("")

        title = Text(event.title)
        if event.url:
            title.stylize(f"link {event.url}")
        time_label = format_time_range(event.start, event.end, event.all_day)
        table.add_row(
            date_cell,
            Text(time_label, style="magenta"),
            title,
            event.location or "",
            _short_source(event.source_name),
        )

    console.print(table)

    if details:
        console.print()
        for event in result.events:
            console.print(f"[bold]{human_date(event.start)}[/bold] · {event.title}")
            if event.description:
                console.print(f"  [dim]{event.description}[/dim]")
            if event.url:
                console.print(f"  [blue]{event.url}[/blue]")
            console.print()

    console.print(
        f"[bold]{len(result.events)}[/bold] events · "
        f"[dim]{human_date(result.window_start)} – {human_date(result.window_end)}[/dim]"
    )
    for source in result.sources:
        if source.error:
            continue
        cache = " [dim](cached)[/dim]" if source.from_cache else ""
        console.print(
            f"  [dim]{source.source.name}:[/dim] {len(source.events)} events{cache}"
            + (f" [dim]({source.extractor})[/dim]" if source.extractor else "")
        )


def render_json(result: RunResult) -> str:
    payload = {
        "generated_at": result.generated_at.isoformat(),
        "window": {
            "start": result.window_start.isoformat(),
            "end": result.window_end.isoformat(),
        },
        "sources": [
            {
                "name": source.source.name,
                "url": source.source.url,
                "events": len(source.events),
                "extractor": source.extractor,
                "from_cache": source.from_cache,
                "error": source.error,
            }
            for source in result.sources
        ],
        "events": [event.to_dict() for event in result.events],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: #f6f7f9;
  --panel: #ffffff;
  --text: #1b1f24;
  --muted: #667085;
  --line: #e4e7ec;
  --accent: #2563eb;
  --accent-soft: #eff4ff;
  --badge: #eef2f6;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0f1115;
    --panel: #171a21;
    --text: #e6e8eb;
    --muted: #98a2b3;
    --line: #262b35;
    --accent: #8ab4ff;
    --accent-soft: #17213a;
    --badge: #232833;
  }}
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  line-height: 1.5;
}}
header {{
  position: sticky; top: 0; z-index: 2;
  backdrop-filter: blur(8px);
  background: color-mix(in srgb, var(--bg) 88%, transparent);
  border-bottom: 1px solid var(--line);
  padding: 18px 20px 14px;
}}
.wrap {{ max-width: 960px; margin: 0 auto; }}
h1 {{ margin: 0 0 4px; font-size: 1.55rem; letter-spacing: -0.02em; }}
.sub {{ color: var(--muted); font-size: 0.92rem; }}
.search {{ margin-top: 12px; width: 100%; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--line); background: var(--panel); color: var(--text); font: inherit; }}
.search:focus {{ outline: 2px solid var(--accent); outline-offset: 1px; }}
main {{ padding: 22px 20px 60px; }}
.day {{ margin: 0 0 28px; }}
.day h2 {{ font-size: 1.05rem; margin: 0 0 10px; padding-bottom: 6px; border-bottom: 1px solid var(--line); }}
.event {{ display: flex; gap: 14px; background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; margin: 0 0 10px; }}
.time {{ flex: 0 0 110px; color: var(--accent); font-weight: 700; font-size: 0.86rem; }}
.body {{ min-width: 0; }}
.body h3 {{ margin: 0 0 4px; font-size: 1.02rem; }}
.body h3 a {{ color: var(--text); text-decoration: none; }}
.body h3 a:hover {{ color: var(--accent); text-decoration: underline; }}
.meta {{ color: var(--muted); font-size: 0.83rem; margin: 0 0 6px; }}
.badge {{ display: inline-block; background: var(--badge); border-radius: 999px; padding: 1px 8px; font-size: 0.76rem; color: var(--muted); }}
.desc {{ margin: 0; color: var(--muted); font-size: 0.9rem; }}
.empty {{ background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 24px; color: var(--muted); }}
footer {{ color: var(--muted); font-size: 0.8rem; padding: 0 20px 40px; }}
footer ul {{ margin: 6px 0 0; padding-left: 18px; }}
.error {{ color: #b42318; }}
@media (max-width: 620px) {{
  .event {{ flex-direction: column; gap: 4px; }}
  .time {{ flex-basis: auto; }}
}}
</style>
</head>
<body>
<header>
  <div class="wrap">
    <h1>{heading}</h1>
    <div class="sub">{subheading}</div>
    <input class="search" id="search" type="search" placeholder="Filter events, locations, or sources…" autocomplete="off">
  </div>
</header>
<main class="wrap">
{body}
</main>
<footer class="wrap">
  Generated {generated} · {count} events from {source_count} source(s)
  {source_list}
</footer>
<script>
const search = document.getElementById('search');
if (search) {{
  search.addEventListener('input', () => {{
    const query = search.value.trim().toLowerCase();
    document.querySelectorAll('.day').forEach(day => {{
      let visible = 0;
      day.querySelectorAll('.event').forEach(card => {{
        const hit = !query || (card.dataset.search || '').includes(query);
        card.hidden = !hit;
        if (hit) visible++;
      }});
      day.hidden = visible === 0;
    }});
  }});
}}
</script>
</body>
</html>
"""


def _event_card(event) -> str:
    time_label = format_time_range(event.start, event.end, event.all_day)
    title = escape(event.title)
    if event.url:
        title = f'<a href="{escape(event.url, quote=True)}">{title}</a>'
    meta_parts = []
    if event.location:
        meta_parts.append(escape(event.location))
    meta_parts.append(f'<span class="badge">{escape(event.source_name)}</span>')
    meta = " · ".join(meta_parts)
    description = escape(event.description or "")
    search_blob = " ".join(
        filter(None, [event.title, event.location or "", event.source_name, event.description or ""])
    ).lower()
    return f"""      <article class="event" data-search="{escape(search_blob, quote=True)}">
        <div class="time">{escape(time_label)}</div>
        <div class="body">
          <h3>{title}</h3>
          <p class="meta">{meta}</p>
          {f'<p class="desc">{description}</p>' if description else ''}
        </div>
      </article>"""


def render_html(result: RunResult) -> str:
    groups: dict[str, list] = {}
    for event in result.events:
        groups.setdefault(human_date(event.start), []).append(event)

    sections: list[str] = []
    for date_label, events in groups.items():
        cards = "\n".join(_event_card(event) for event in events)
        sections.append(
            f'    <section class="day">\n      <h2>{escape(date_label)}</h2>\n{cards}\n    </section>'
        )

    if sections:
        body = "\n".join(sections)
    else:
        body = (
            '    <div class="empty">No events found in this date range. '
            "Try widening the date window or check the source URLs.</div>"
        )

    source_lines = []
    for source in result.sources:
        if source.error:
            source_lines.append(
                f'<li class="error">{escape(source.source.name)}: {escape(source.error)}</li>'
            )
        else:
            source_lines.append(
                f"<li>{escape(source.source.name)}: {len(source.events)} events"
                f" ({escape(source.extractor or 'no extractor')})</li>"
            )
    source_list = f"<ul>{''.join(source_lines)}</ul>" if source_lines else ""

    return _HTML_TEMPLATE.format(
        title="Events Calendar",
        heading="Events Calendar",
        subheading=(
            f"{escape(human_date(result.window_start))} – "
            f"{escape(human_date(result.window_end))}"
        ),
        body=body,
        generated=escape(result.generated_at.strftime("%Y-%m-%d %H:%M %Z").strip()),
        count=len(result.events),
        source_count=len([source for source in result.sources if not source.error]),
        source_list=source_list,
    )
