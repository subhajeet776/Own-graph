"""Rate-limited, cached, retry-aware HTTP client for OwnGraph ingestion."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import deque
from dataclasses import asdict, dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)


@dataclass
class HttpErrorRecord:
    """Structured record of an unsuccessful or retried HTTP request."""

    url: str
    context: str
    error_type: str
    status_code: int | None
    message: str
    attempt: int
    timestamp_utc: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def canonical_request_url(url: str, params: dict[str, Any] | None = None) -> str:
    """Build a deterministic URL string for caching and logging."""
    if not params:
        return url
    # Use requests' PreparedRequest so encoding matches actual HTTP requests.
    return requests.Request("GET", url, params=params).prepare().url or url


def parse_retry_after(header_val: str | None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date) into seconds."""
    if not header_val:
        return None
    val = header_val.strip()
    try:
        return max(float(val), 0.0)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(val)
        return max(dt.timestamp() - time.time(), 0.0)
    except (TypeError, ValueError):
        return None


class RateLimitedHttpClient:
    """HTTP client enforcing rolling-window rate limits, retries, and disk caching."""

    def __init__(
        self,
        raw_dir: Path,
        session: requests.Session | None = None,
        headers: dict[str, str] | None = None,
        max_requests_per_window: int = 45,
        window_seconds: float = 60.0,
        min_interval_seconds: float = 0.5,
        timeout: tuple[float, float] = (10.0, 30.0),
        max_retries: int = 3,
        use_cache: bool = True,
        offline_only: bool = False,
    ) -> None:
        if max_requests_per_window < 1:
            raise ValueError("max_requests_per_window must be >= 1")
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.cache_index_path = self.raw_dir / "cache_index.json"
        self.session = session or requests.Session()
        if headers:
            self.session.headers.update(headers)
        self.max_requests_per_window = max_requests_per_window
        self.window_seconds = window_seconds
        self.min_interval_seconds = min_interval_seconds
        self.timeout = timeout
        self.max_retries = max_retries
        self.use_cache = use_cache
        self.offline_only = offline_only

        self._timestamps: deque[float] = deque()
        self._last_request_monotonic: float | None = None
        self.requests_attempted = 0
        self.requests_succeeded = 0
        self.cache_hits = 0
        self.errors: list[HttpErrorRecord] = []
        self._cache_index: dict[str, dict[str, Any]] = self._load_cache_index()

    def _load_cache_index(self) -> dict[str, dict[str, Any]]:
        if self.cache_index_path.exists():
            try:
                return json.loads(self.cache_index_path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                return {}
        return {}

    def _save_cache_index(self) -> None:
        self.cache_index_path.write_text(
            json.dumps(self._cache_index, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def register_external_cache_entry(
        self,
        url: str,
        filename: str,
        retrieved_at_utc: str,
        context: str = "imported_cache",
    ) -> None:
        """Register an already-saved raw file in the cache index without overwriting it."""
        self._cache_index[url] = {
            "filename": filename,
            "url": url,
            "retrieved_at_utc": retrieved_at_utc,
            "context": context,
        }
        self._save_cache_index()

    def _pace_and_record_attempt(self) -> None:
        """Enforce rolling-window limit across ALL attempts including retries."""
        now = time.monotonic()
        if self._last_request_monotonic is not None and self.min_interval_seconds > 0:
            gap = now - self._last_request_monotonic
            if gap < self.min_interval_seconds:
                time.sleep(self.min_interval_seconds - gap)
                now = time.monotonic()

        while self._timestamps and (now - self._timestamps[0]) >= self.window_seconds:
            self._timestamps.popleft()

        if len(self._timestamps) >= self.max_requests_per_window:
            sleep_for = self.window_seconds - (now - self._timestamps[0]) + 0.05
            if sleep_for > 0:
                logger.info("Rate limit window full (%d/%d); sleeping %.2fs", len(self._timestamps), self.max_requests_per_window, sleep_for)
                time.sleep(sleep_for)
            now = time.monotonic()
            while self._timestamps and (now - self._timestamps[0]) >= self.window_seconds:
                self._timestamps.popleft()

        self._timestamps.append(now)
        self._last_request_monotonic = now
        self.requests_attempted += 1

    def _cache_filename(self, full_url: str, context: str) -> str:
        digest = hashlib.sha1(full_url.encode("utf-8")).hexdigest()[:12]
        safe_ctx = "".join(c if c.isalnum() or c in "-_" else "_" for c in context).strip("_")[:40] or "resp"
        return f"{safe_ctx}_{digest}.json"

    def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        context: str = "request",
    ) -> tuple[dict[str, Any] | None, str, str, str | None]:
        """Fetch JSON from cache or network with rate limiting and bounded retries.

        Returns ``(payload, resolved_url, retrieved_at_utc, raw_file_path_str)``.
        """
        full_url = canonical_request_url(url, params)

        if self.use_cache and full_url in self._cache_index:
            entry = self._cache_index[full_url]
            cached_file = self.raw_dir / entry["filename"]
            if cached_file.exists():
                self.cache_hits += 1
                logger.debug("Cache hit for %s (%s)", full_url, cached_file.name)
                payload = json.loads(cached_file.read_text(encoding="utf-8"))
                return payload, full_url, entry["retrieved_at_utc"], str(cached_file)

        if self.offline_only:
            ts = _utc_now_iso()
            self.errors.append(
                HttpErrorRecord(
                    url=full_url,
                    context=context,
                    error_type="OfflineCacheMiss",
                    status_code=None,
                    message="Offline mode active and URL not present in local cache.",
                    attempt=0,
                    timestamp_utc=ts,
                )
            )
            return None, full_url, ts, None

        for attempt in range(1, self.max_retries + 1):
            self._pace_and_record_attempt()
            retrieved_at = _utc_now_iso()
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                resolved_url = resp.url or full_url
                status = resp.status_code

                if status == 200:
                    try:
                        payload = resp.json()
                    except ValueError as exc:
                        self.errors.append(
                            HttpErrorRecord(resolved_url, context, "JSONDecodeError", status, str(exc), attempt, retrieved_at)
                        )
                        return None, resolved_url, retrieved_at, None

                    self.requests_succeeded += 1
                    fname = self._cache_filename(full_url, context)
                    raw_path = self.raw_dir / fname
                    raw_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    self._cache_index[full_url] = {
                        "filename": fname,
                        "url": resolved_url,
                        "retrieved_at_utc": retrieved_at,
                        "context": context,
                    }
                    self._save_cache_index()
                    return payload, resolved_url, retrieved_at, str(raw_path)

                if status == 404:
                    self.errors.append(
                        HttpErrorRecord(resolved_url, context, "HTTPNotFound", 404, "Resource not found", attempt, retrieved_at)
                    )
                    return None, resolved_url, retrieved_at, None

                if status == 429 or status >= 500:
                    retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                    wait_sec = retry_after if retry_after is not None else min(2.0 ** attempt, 30.0)
                    err_type = "HTTPRateLimit" if status == 429 else "HTTPServerError"
                    logger.warning("%s (%s) for %s; attempt %d/%d, wait=%.2fs", err_type, status, resolved_url, attempt, self.max_retries, wait_sec)
                    self.errors.append(
                        HttpErrorRecord(resolved_url, context, err_type, status, f"HTTP {status}; wait={wait_sec:.2f}s", attempt, retrieved_at)
                    )
                    if attempt < self.max_retries:
                        time.sleep(wait_sec)
                        continue
                    return None, resolved_url, retrieved_at, None

                self.errors.append(
                    HttpErrorRecord(resolved_url, context, "HTTPClientError", status, resp.text[:250], attempt, retrieved_at)
                )
                return None, resolved_url, retrieved_at, None

            except (requests.Timeout, requests.ConnectionError, requests.RequestException) as exc:
                logger.warning("Request exception on %s (attempt %d/%d): %s", full_url, attempt, self.max_retries, exc)
                self.errors.append(
                    HttpErrorRecord(full_url, context, type(exc).__name__, None, str(exc), attempt, retrieved_at)
                )
                if attempt < self.max_retries:
                    time.sleep(min(2.0 ** attempt, 15.0))
                    continue
                return None, full_url, retrieved_at, None

        return None, full_url, _utc_now_iso(), None
