from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

DEFAULT_TIMEZONE = "America/New_York"
DEFAULT_DAYS_AHEAD = 90
DEFAULT_USER_AGENT = "events-calendar/0.1 (+local calendar aggregator)"


@dataclass
class Source:
    name: str
    url: str
    timezone: ZoneInfo
    extractor: str = "auto"
    include_recurring: bool = True
    enabled: bool = True


@dataclass
class Settings:
    timezone: ZoneInfo
    days_ahead: int = DEFAULT_DAYS_AHEAD
    past_days: int = 0
    cache_ttl_minutes: int = 60
    cache_dir: Path = Path(".cache")
    timeout_seconds: float = 30.0
    user_agent: str = DEFAULT_USER_AGENT
    respect_robots: bool = True
    output_json: Path = Path("events.json")
    output_html: Path = Path("events.html")


@dataclass
class Config:
    settings: Settings
    sources: list[Source] = field(default_factory=list)


def _zoneinfo(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _source_from_dict(item: dict, default_tz: ZoneInfo) -> Source | None:
    url = str(item.get("url") or "").strip()
    if not url:
        return None
    parsed = urlparse(url)
    name = str(item.get("name") or parsed.netloc or url).strip()
    return Source(
        name=name,
        url=url,
        timezone=_zoneinfo(str(item.get("timezone") or default_tz.key)),
        extractor=str(item.get("extractor") or "auto").strip().lower(),
        include_recurring=bool(item.get("include_recurring", True)),
        enabled=bool(item.get("enabled", True)),
    )


def load_config(path: Path | None = None) -> Config:
    """Load ``config.yaml`` (or a plain ``urls.txt``) into a Config."""
    if path is not None:
        path = Path(path)
        if path.suffix.lower() in {".txt", ""} and path.is_file():
            return _load_urls_file(path)
        if not path.is_file():
            raise FileNotFoundError(f"Config file not found: {path}")
        return _load_yaml(path)

    for candidate in (Path("config.yaml"), Path("config.yml")):
        if candidate.is_file():
            return _load_yaml(candidate)
    urls_file = Path("urls.txt")
    if urls_file.is_file():
        return _load_urls_file(urls_file)

    settings = Settings(timezone=ZoneInfo(DEFAULT_TIMEZONE))
    return Config(settings=settings, sources=[])


def _load_yaml(path: Path) -> Config:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must contain a YAML mapping")

    tz = _zoneinfo(str(raw.get("timezone") or DEFAULT_TIMEZONE))
    output = raw.get("output") or {}
    settings = Settings(
        timezone=tz,
        days_ahead=int(raw.get("days_ahead", DEFAULT_DAYS_AHEAD)),
        past_days=int(raw.get("past_days", 0)),
        cache_ttl_minutes=int(raw.get("cache_ttl_minutes", 60)),
        cache_dir=Path(raw.get("cache_dir", ".cache")),
        timeout_seconds=float(raw.get("timeout_seconds", 30)),
        user_agent=str(raw.get("user_agent") or DEFAULT_USER_AGENT),
        respect_robots=bool(raw.get("respect_robots", True)),
        output_json=Path(output.get("json", "events.json")),
        output_html=Path(output.get("html", "events.html")),
    )

    sources: list[Source] = []
    seen: set[str] = set()
    for item in raw.get("sources") or []:
        if isinstance(item, str):
            item = {"url": item}
        if not isinstance(item, dict):
            continue
        source = _source_from_dict(item, tz)
        if source and source.url not in seen:
            sources.append(source)
            seen.add(source.url)
    return Config(settings=settings, sources=sources)


def _load_urls_file(path: Path) -> Config:
    settings = Settings(timezone=ZoneInfo(DEFAULT_TIMEZONE))
    sources: list[Source] = []
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line in seen:
            continue
        seen.add(line)
        sources.append(
            Source(name=urlparse(line).netloc or line, url=line, timezone=settings.timezone)
        )
    return Config(settings=settings, sources=sources)


def add_urls(config: Config, urls: list[str]) -> None:
    seen = {source.url for source in config.sources}
    for url in urls:
        url = url.strip()
        if not url or url in seen:
            continue
        seen.add(url)
        config.sources.append(
            Source(name=urlparse(url).netloc or url, url=url, timezone=config.settings.timezone)
        )
