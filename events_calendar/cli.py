from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rich.console import Console

from . import __version__
from .config import add_urls, load_config
from .fetch import Fetcher
from .pipeline import aggregate
from .render import render_html, render_json, render_terminal


def _date_arg(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="events-calendar",
        description="Aggregate events from event pages into one chronological list.",
    )
    parser.add_argument("urls", nargs="*", help="Event page URLs (in addition to config.yaml)")
    parser.add_argument("-c", "--config", type=Path, help="Path to config.yaml (default: ./config.yaml)")
    parser.add_argument("--days", type=int, help="How many days ahead to look (default: 120)")
    parser.add_argument("--past-days", type=int, help="Include events from the last N days")
    parser.add_argument("--since", type=_date_arg, help="Start date (YYYY-MM-DD)")
    parser.add_argument("--until", type=_date_arg, help="End date (YYYY-MM-DD)")
    parser.add_argument("--json", dest="json_path", type=Path, help="Write JSON to this path")
    parser.add_argument("--html", dest="html_path", type=Path, help="Write HTML to this path")
    parser.add_argument("--no-json", action="store_true", help="Do not write JSON")
    parser.add_argument("--no-html", action="store_true", help="Do not write HTML")
    parser.add_argument("--no-cache", action="store_true", help="Bypass the HTTP cache")
    parser.add_argument("--refresh", action="store_true", help="Re-download pages and update the cache")
    parser.add_argument("--cache-dir", type=Path, help="Cache directory (default: .cache)")
    parser.add_argument("--timezone", help="IANA timezone for naive dates (e.g. America/New_York)")
    parser.add_argument("--extractor", help="Force an extractor: jsonld, microdata, squarespace, square_online, eastman, little, tock, mercantile, schedule, heuristic")
    parser.add_argument("--no-recurring", action="store_true", help="Do not expand weekly schedules")
    parser.add_argument("--ignore-robots", action="store_true", help="Do not check robots.txt")
    parser.add_argument("--details", action="store_true", help="Print descriptions under the terminal table")
    parser.add_argument("--quiet", action="store_true", help="Only print errors")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print extra run information")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    console = Console()

    try:
        config = load_config(args.config)
    except (OSError, ValueError) as exc:
        console.print(f"[red]Could not load config:[/red] {exc}")
        return 2

    add_urls(config, args.urls)
    if not config.sources:
        console.print(
            "[red]No sources configured.[/red] Add URLs to config.yaml or pass them on the command line."
        )
        return 2

    if args.timezone:
        try:
            tz = ZoneInfo(args.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            console.print(f"[red]Unknown timezone:[/red] {args.timezone}")
            return 2
        config.settings.timezone = tz
        for source in config.sources:
            source.timezone = tz

    if args.days is not None:
        config.settings.days_ahead = max(0, args.days)
    if args.past_days is not None:
        config.settings.past_days = max(0, args.past_days)
    if args.cache_dir is not None:
        config.settings.cache_dir = args.cache_dir
    if args.ignore_robots:
        config.settings.respect_robots = False
    if args.extractor:
        for source in config.sources:
            source.extractor = args.extractor
    if args.no_recurring:
        for source in config.sources:
            source.include_recurring = False

    if args.since and args.until and args.until < args.since:
        console.print("[red]--until cannot be before --since.[/red]")
        return 2

    now = datetime.now(config.settings.timezone)
    fetcher = Fetcher(
        cache_dir=config.settings.cache_dir,
        ttl_seconds=config.settings.cache_ttl_minutes * 60,
        user_agent=config.settings.user_agent,
        timeout=config.settings.timeout_seconds,
        use_cache=not args.no_cache and not args.refresh,
        check_robots=config.settings.respect_robots,
    )

    if args.verbose:
        console.print(
            f"[dim]Window: {config.settings.days_ahead} days ahead, "
            f"{config.settings.past_days} days past · timezone {config.settings.timezone.key}[/dim]"
        )
        for source in config.sources:
            if source.enabled:
                console.print(
                    f"[dim]Source: {source.name} <{source.url}> "
                    f"[{source.extractor}] recurring={source.include_recurring}[/dim]"
                )

    try:
        result = aggregate(
            config.sources,
            config.settings,
            fetcher,
            now,
            since=args.since,
            until=args.until,
        )
    finally:
        fetcher.close()

    if args.quiet:
        for source in result.errors:
            print(f"{source.source.name}: {source.error}", file=sys.stderr)
    else:
        render_terminal(result, console, details=args.details)

    if not args.no_json:
        path = args.json_path or config.settings.output_json
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_json(result) + "\n", encoding="utf-8")
        if not args.quiet:
            console.print(f"[green]Wrote[/green] {path}")

    if not args.no_html:
        path = args.html_path or config.settings.output_html
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_html(result), encoding="utf-8")
        if not args.quiet:
            console.print(f"[green]Wrote[/green] {path}")

    if result.sources and all(source.error for source in result.sources):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
