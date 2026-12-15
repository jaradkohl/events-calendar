from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime

from .dates import format_time_range


def normalize_title(title: str) -> str:
    """Lowercase, strip punctuation/emoji, and collapse whitespace."""
    title = re.sub(r"[^\w\s]", " ", title, flags=re.UNICODE)
    return re.sub(r"\s+", " ", title).strip().lower()


@dataclass
class Event:
    title: str
    start: datetime  # timezone-aware
    end: datetime | None = None
    url: str = ""
    source_name: str = ""
    source_url: str = ""
    location: str | None = None
    description: str | None = None
    all_day: bool = False
    extractor: str = ""
    uid: str = field(default="")

    def __post_init__(self) -> None:
        if self.start.tzinfo is None:
            raise ValueError("Event.start must be timezone-aware")
        self.title = self.title.strip()
        if not self.uid:
            raw = f"{self.source_url}|{self.title}|{self.start.isoformat()}|{self.url}"
            self.uid = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    @property
    def date_key(self) -> str:
        return self.start.date().isoformat()

    def dedupe_key(self) -> tuple[str, str, str]:
        time_key = "" if self.all_day else self.start.strftime("%H:%M")
        return (self.date_key, time_key, normalize_title(self.title))

    def same_day_title_key(self) -> tuple[str, str]:
        return (self.date_key, normalize_title(self.title))

    def richness(self) -> int:
        score = 0
        if self.description:
            score += min(len(self.description), 500)
        if self.location:
            score += 40
        if self.url and self.url != self.source_url:
            score += 20
        if not self.all_day:
            score += 10
        return score

    def merge(self, other: "Event") -> None:
        """Fold missing/less useful fields from *other* into this event."""
        if not self.description or (other.description and len(other.description) > len(self.description)):
            self.description = other.description or self.description
        if not self.location and other.location:
            self.location = other.location
        if (not self.url or self.url == self.source_url) and other.url and other.url != other.source_url:
            self.url = other.url
        if not self.extractor and other.extractor:
            self.extractor = other.extractor
        if self.end is None and other.end is not None:
            self.end = other.end

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "date": self.start.date().isoformat(),
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "all_day": self.all_day,
            "time": format_time_range(self.start, self.end, self.all_day),
            "url": self.url,
            "location": self.location,
            "description": self.description,
            "source": self.source_name,
            "source_url": self.source_url,
            "extractor": self.extractor,
            "uid": self.uid,
        }
