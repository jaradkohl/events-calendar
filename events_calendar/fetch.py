from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

try:  # Optional: lets us reach sites behind Cloudflare's TLS fingerprinting.
    from curl_cffi import requests as curl_requests
except Exception:  # pragma: no cover - curl_cffi is an optional dependency
    curl_requests = None


_CHALLENGE_MARKERS = (
    "just a moment",
    "cf-chl",
    "attention required",
    "enable javascript and cookies",
    "checking your browser",
)


@dataclass
class FetchResult:
    url: str
    text: str = ""
    content_type: str = ""
    status: int = 0
    from_cache: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.text)


class Fetcher:
    """Polite HTTP client with a small on-disk cache."""

    def __init__(
        self,
        cache_dir: Path | str = ".cache",
        ttl_seconds: int = 3600,
        user_agent: str = "events-calendar/0.1",
        timeout: float = 30.0,
        use_cache: bool = True,
        check_robots: bool = True,
    ) -> None:
        self.cache_dir = Path(cache_dir) / "http"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = max(0, int(ttl_seconds))
        self.user_agent = user_agent
        self.timeout = timeout
        self.use_cache = use_cache
        self.check_robots = check_robots
        self.client = httpx.Client(
            follow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": user_agent},
        )
        self._browser = None
        self._robots: dict[str, RobotFileParser] = {}
        self._last_request: dict[str, float] = {}

    def __enter__(self) -> "Fetcher":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        self.client.close()
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None

    def _browser_session(self):
        if curl_requests is None:
            return None
        if self._browser is None:
            try:
                self._browser = curl_requests.Session(impersonate="chrome")
            except Exception:  # pragma: no cover - depends on the local build
                self._browser = None
        return self._browser

    def _browser_get(
        self, url: str, headers: dict[str, str], timeout: float
    ) -> FetchResult | None:
        """Retry a request with a browser-like TLS fingerprint.

        A handful of public sites answer ordinary HTTP clients with a
        Cloudflare challenge even though the page is meant to be readable.
        ``curl_cffi`` lets us pass that check without executing JavaScript or
        changing the user agent we identify ourselves with.
        """
        session = self._browser_session()
        if session is None:
            return None
        try:
            response = session.get(
                url, headers=headers, timeout=timeout, allow_redirects=True
            )
        except Exception:
            return None
        return FetchResult(
            url=str(response.url),
            text=response.text,
            content_type=response.headers.get("content-type", ""),
            status=response.status_code,
        )

    @staticmethod
    def _is_blocked(response: httpx.Response, *, expect_plain_text: bool = False) -> bool:
        if response.status_code in {401, 403, 429, 503}:
            return True
        text = (response.text or "")[:4000].lower()
        if any(marker in text for marker in _CHALLENGE_MARKERS):
            return True
        if expect_plain_text:
            content_type = (response.headers.get("content-type") or "").lower()
            stripped = (response.text or "").lstrip()
            if stripped.startswith("<") or (
                "text/html" in content_type and "text/plain" not in content_type
            ):
                return True
        return False

    def _get_once(
        self,
        url: str,
        headers: dict[str, str],
        timeout: float,
        *,
        expect_plain_text: bool = False,
    ) -> FetchResult | None:
        fallback: FetchResult | None = None
        try:
            response = self.client.get(url, headers=headers, timeout=timeout)
            if not self._is_blocked(response, expect_plain_text=expect_plain_text):
                return FetchResult(
                    url=str(response.url),
                    text=response.text,
                    content_type=response.headers.get("content-type", ""),
                    status=response.status_code,
                )
            fallback = FetchResult(
                url=str(response.url),
                text=response.text,
                content_type=response.headers.get("content-type", ""),
                status=response.status_code,
            )
        except httpx.HTTPError:
            pass

        browser = self._browser_get(url, headers, timeout)
        return browser or fallback

    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, url: str) -> FetchResult | None:
        if not self.use_cache or self.ttl_seconds <= 0:
            return None
        path = self._cache_path(url)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            fetched_at = float(payload.get("fetched_at", 0))
            if time.time() - fetched_at > self.ttl_seconds:
                return None
            return FetchResult(
                url=url,
                text=payload.get("text", ""),
                content_type=payload.get("content_type", ""),
                status=int(payload.get("status", 200)),
                from_cache=True,
            )
        except (OSError, ValueError, TypeError):
            return None

    def _write_cache(self, url: str, result: FetchResult) -> None:
        if not result.ok:
            return
        payload = {
            "url": url,
            "fetched_at": time.time(),
            "fetched_at_iso": datetime.now(timezone.utc).isoformat(),
            "content_type": result.content_type,
            "status": result.status,
            "text": result.text,
        }
        try:
            self._cache_path(url).write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    def _load_robots(self, origin: str) -> RobotFileParser:
        if origin in self._robots:
            return self._robots[origin]
        parser = RobotFileParser()
        parser.set_url(f"{origin}/robots.txt")
        response = self._get_once(
            f"{origin}/robots.txt",
            {"User-Agent": self.user_agent},
            min(self.timeout, 15),
            expect_plain_text=True,
        )
        if response is not None and response.status == 200:
            parser.parse(response.text.splitlines())
        else:
            parser.parse([])
        self._robots[origin] = parser
        return parser

    def _crawl_delay(self, parser: RobotFileParser) -> float:
        delay = parser.crawl_delay(self.user_agent)
        if delay is None:
            delay = parser.crawl_delay("*")
        try:
            return float(delay or 0)
        except (TypeError, ValueError):
            return 0.0

    def _wait_for_slot(self, origin: str, delay: float) -> None:
        last = self._last_request.get(origin)
        if last is not None and delay > 0:
            remaining = delay - (time.monotonic() - last)
            if remaining > 0:
                time.sleep(remaining)
        self._last_request[origin] = time.monotonic()

    def get(
        self,
        url: str,
        *,
        force: bool = False,
        expect_json: bool = False,
        check_robots: bool | None = None,
    ) -> FetchResult:
        if not force:
            cached = self._read_cache(url)
            if cached is not None:
                return cached

        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return FetchResult(url=url, error=f"Unsupported URL scheme: {parsed.scheme or '(none)'}")

        origin = f"{parsed.scheme}://{parsed.netloc}"
        delay = 0.0
        use_robots = self.check_robots if check_robots is None else check_robots
        if use_robots:
            parser = self._load_robots(origin)
            if not parser.can_fetch(self.user_agent, url):
                return FetchResult(url=url, error="Blocked by robots.txt")
            delay = self._crawl_delay(parser)

        self._wait_for_slot(origin, delay)

        if expect_json:
            accept = "application/json, text/plain, */*"
        else:
            accept = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        headers = {
            "User-Agent": self.user_agent,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
        }

        last_error: str | None = None
        for attempt in range(3):
            result = self._get_once(url, headers, self.timeout)
            if result is None:
                last_error = "request failed"
                time.sleep(1.0 * (attempt + 1))
                continue
            if result.status >= 400:
                last_error = f"HTTP {result.status}"
                if result.status < 500:
                    break
                time.sleep(1.0 * (attempt + 1))
                continue
            self._write_cache(url, result)
            return result

        return FetchResult(url=url, error=last_error or "request failed")
