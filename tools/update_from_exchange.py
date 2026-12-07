#!/usr/bin/env python3
"""
update_from_exchange.py — Production-grade exchange data updater
Phase 4: Automated data fetching with retry, caching, and validation

Features:
- Retry logic with exponential backoff
- Request caching
- Schema validation
- Transaction support with rollback
- Rate limiting
- Concurrent fetching
- Progress reporting
- Comprehensive error handling
- Delta updates
"""

import asyncio
import argparse
import csv
from email.policy import default
import hashlib
import json
import logging
import os
import pickle
from pydoc import html, text
import re
import shutil
import sys
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from functools import wraps
from pathlib import Path
from typing import (Any, Callable, Dict, List, Optional, Tuple)
from urllib.parse import urlparse
import urllib.robotparser as robotparser

from bs4 import BeautifulSoup

# Try imports with fallbacks
try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ImportError:
    HAS_PDFPLUMBER = False

# Path to the per-fetcher provenance manifest. Written by
# ExchangeFetcher._record_manifest on every fetch.
_FETCHER_MANIFEST_PATH = (
    Path(__file__).resolve().parent.parent / "fetcher_manifest.json"
)
# D6 (4e2.3): one writer at a time. update_all runs fetchers in threads and
# each successful fetch records itself here.
_FETCHER_MANIFEST_LOCK = threading.Lock()

try:
    import aiohttp
    HAS_AIOHTTP = True
except ImportError:
    HAS_AIOHTTP = False

try:
    from tqdm import tqdm
    HAS_TQDM = True
except ImportError:
    HAS_TQDM = False
    tqdm = None

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)


class FetchError(Exception):
    """Base exception for fetch errors"""
    pass


class ParseError(FetchError):
    """Raised when HTML parsing fails"""
    pass


class ValidationError(FetchError):
    """Raised when data validation fails"""
    pass


class RateLimitError(FetchError):
    """Raised when rate limit is exceeded"""
    pass


class SourceMissingError(FetchError):
    """The source is gone (HTTP 404/410, robots.txt), not flaky.

    A FetchError subclass, so existing `except FetchError` code still works,
    but it is never retried and live_fetcher_check reports it as FAIL.
    """
    pass


class FetchStatus(Enum):
    """Status of a fetch operation"""
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"
    UNCHANGED = "unchanged"
    BLOCKED_BY_REMOVAL = "blocked_by_removal"
    UPDATED = "updated"
    NEW_EXCHANGE = "new_exchange"
    VALIDATION_ERROR = "validation_error"
    RATE_LIMITED = "rate_limited"


@dataclass
class HolidayEntry:
    """A parsed holiday entry"""
    date: str
    name: str
    status: str = "closed"
    early_close_time: Optional[str] = None
    source_url: str = ""
    note: Optional[str] = None
    predicted: Optional[bool] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        result = {
            "date": self.date,
            "name": self.name,
            "status": self.status,
            "source_url": self.source_url
        }
        if self.early_close_time:
            result["early_close_time"] = self.early_close_time
        if self.note:
            result["note"] = self.note
        if self.predicted is not None:
            result["predicted"] = self.predicted
        return result



def merge_holiday_rows(rows: List["HolidayEntry"], mic: str) -> List["HolidayEntry"]:
    """Merge rows that a source lists more than once (4b3, XMAD).

    Identical rows (same date, status and early_close_time) become one; the
    first is kept. Two rows for one date that differ (a closure and an early
    close, or two early-close times) are a conflict: ParseError naming the
    date and both rows. A conflict is never resolved by picking one.
    """
    kept: Dict[str, HolidayEntry] = {}
    order: List[str] = []
    for row in rows:
        seen = kept.get(row.date)
        if seen is None:
            kept[row.date] = row
            order.append(row.date)
            continue
        if (seen.status, seen.early_close_time) != (row.status, row.early_close_time):
            raise ParseError(
                f"{mic}: conflicting rows for {row.date}: "
                f"{seen.status}{' ' + seen.early_close_time if seen.early_close_time else ''} ({seen.name}) "
                f"vs {row.status}{' ' + row.early_close_time if row.early_close_time else ''} ({row.name})")
    return [kept[d] for d in order]

@dataclass
class ExchangeData:
    """Complete exchange data structure"""
    code: str
    mic: str
    name: str
    timezone: str
    regular_open: str
    regular_close: str
    holidays: List[HolidayEntry] = field(default_factory=list)
    early_closes: List[HolidayEntry] = field(default_factory=list)
    source_urls: List[str] = field(default_factory=list)
    currency: str = "USD"
    country: str = ""
    city: str = ""
    
    def validate(self) -> List[str]:
        """Validate exchange data"""
        errors = []
        
        # Required fields
        if not self.code or len(self.code) != 4:
            errors.append(f"Invalid code: {self.code}")
        
        if not self.mic or len(self.mic) != 4:
            errors.append(f"Invalid MIC: {self.mic}")
        
        if not self.name:
            errors.append("Missing name")
        
        if not self.timezone:
            errors.append("Missing timezone")
        
        # Validate time format
        time_pattern = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')
        if not time_pattern.match(self.regular_open):
            errors.append(f"Invalid open time: {self.regular_open}")
        if not time_pattern.match(self.regular_close):
            errors.append(f"Invalid close time: {self.regular_close}")

        if not self.holidays:
            errors.append("No holidays found")

        # Validate holiday dates
        date_pattern = re.compile(r'^\d{4}-\d{2}-\d{2}$')
        seen_dates = set()
        for holiday in self.holidays:
            if not date_pattern.match(holiday.date):
                errors.append(f"Invalid date format: {holiday.date}")
            if holiday.date in seen_dates:
                errors.append(f"Duplicate holiday date: {holiday.date}")
            seen_dates.add(holiday.date)
        
        return errors


def retry(max_attempts: int = 3, delay: float = 2.0, backoff: float = 2.0,
          exceptions: Tuple = (Exception,)):
    """Retry decorator with exponential backoff"""
    def decorator(func: Callable):
        @wraps(func)
        def wrapper(*args, **kwargs):
            attempts = 0
            current_delay = delay
            while attempts < max_attempts:
                try:
                    return func(*args, **kwargs)
                except SourceMissingError:
                    raise  # gone, not flaky: retrying cannot help
                except exceptions as e:
                    attempts += 1
                    if attempts == max_attempts:
                        logger.error(f"All {max_attempts} attempts failed for {func.__name__}")
                        raise
                    logger.warning(
                        f"Attempt {attempts}/{max_attempts} failed for {func.__name__}: {e}. "
                        f"Retrying in {current_delay:.1f}s..."
                    )
                    time.sleep(current_delay)
                    current_delay *= backoff
            return None
        return wrapper
    return decorator


class CacheManager:
    """Manages caching of fetched data"""
    
    def __init__(self, cache_dir: Path, ttl_hours: int = 24):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_hours = ttl_hours
    
    def _get_cache_key(self, mic: str, url: str) -> str:
        """Generate cache key from MIC and URL"""
        return hashlib.sha256(f"{mic}:{url}".encode()).hexdigest()
    
    def _get_cache_file(self, mic: str, url: str) -> Path:
        """Get cache file path"""
        return self.cache_dir / f"{self._get_cache_key(mic, url)}.pkl"
    
    def get(self, mic: str, url: str) -> Optional[ExchangeData]:
        """Get cached data if not expired"""
        cache_file = self._get_cache_file(mic, url)
        if not cache_file.exists():
            return None
        
        # Check TTL
        file_age = time.time() - cache_file.stat().st_mtime
        if file_age > self.ttl_hours * 3600:
            cache_file.unlink()
            return None
        
        try:
            with open(cache_file, 'rb') as f:
                return pickle.load(f)
        except Exception:
            return None
    
    def set(self, mic: str, url: str, data: ExchangeData):
        """Cache data"""
        cache_file = self._get_cache_file(mic, url)
        with open(cache_file, 'wb') as f:
            pickle.dump(data, f)


class RateLimiter:
    """Rate limiter for HTTP requests"""
    
    def __init__(self, min_interval: float = 1.0):
        self.min_interval = min_interval
        self._last_request: Dict[str, float] = {}
    
    def wait_if_needed(self, key: str):
        """Wait if needed before making request"""
        if key in self._last_request:
            elapsed = time.time() - self._last_request[key]
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
    
    def mark_request(self, key: str):
        """Mark that a request was made"""
        self._last_request[key] = time.time()


class TransactionManager:
    """Manages backup and rollback of exchange data"""
    
    def __init__(self, registry_dir: Path):
        self.registry_dir = Path(registry_dir)
        self.backup_dir = self.registry_dir / ".backups"
        self.backup_dir.mkdir(exist_ok=True)
    
    def create_backup(self, mic: str) -> Optional[Path]:
        """Create backup of current exchange data"""
        source = self.registry_dir / "exchanges" / f"{mic.upper()}.json"
        if not source.exists():
            return None
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = self.backup_dir / f"{mic.upper()}_{timestamp}.json"
        shutil.copy2(source, backup)
        return backup
    
    def rollback(self, mic: str, backup_file: str):
        """Rollback to a backup"""
        source = self.backup_dir / backup_file
        target = self.registry_dir / "exchanges" / f"{mic.upper()}.json"
        if source.exists():
            shutil.copy2(source, target)
            logger.info(f"Rolled back {mic} to {backup_file}")
        else:
            logger.error(f"Backup file not found: {backup_file}")
    
    def list_backups(self, mic: str) -> List[str]:
        """List available backups for an exchange"""
        pattern = f"{mic.upper()}_*.json"
        backups = list(self.backup_dir.glob(pattern))
        return sorted([b.name for b in backups])


class ExchangeFetcher(ABC):
    """Abstract base class for exchange data fetchers"""

    # Class-level cache of parsed robots.txt files, keyed by origin
    # (scheme://netloc). Shared across all fetcher instances so we don't
    # refetch robots.txt on every single request. NOTE: this was previously
    # absent entirely -- the "Handle rate limits (respect robots.txt)"
    # requirement wasn't implemented by NYSEFetcher, so this fixes that gap
    # for every fetcher (including NYSE) rather than repeating the omission.
    _robots_cache: Dict[str, "robotparser.RobotFileParser"] = {}

    @staticmethod
    def _is_future(date_str: str) -> bool:
        """True if date_str (YYYY-MM-DD) is strictly after today.

        Used to gate `predicted`: an Islamic date that has already passed
        should not be marked tentative. Marking past dates `predicted`
        creates silent-correctness bugs (see commits 3fd7480..ee896e9).
        """
        from datetime import date as _date
        return date_str > _date.today().isoformat()

    # Freshness window for this fetcher's source, in days. Overridden
    # per subclass based on the source's real publication cadence.
    MAX_AGE_DAYS: int = 90

    def _record_manifest(self, content, status: str = "ok") -> None:
        """Record this fetch in fetcher_manifest.json.

        No-op when the manifest does not exist, when content is not
        bytes, or when FETCHER_MANIFEST_DISABLE is set (the autouse
        test fixture sets it).

        D6 (4e2.3): the read-modify-write runs under _FETCHER_MANIFEST_LOCK,
        and the new content goes to a unique temporary file in the
        manifest's directory, renamed over the manifest with os.replace.
        Before 4e2.3 every thread wrote the one file
        fetcher_manifest.json.tmp without a lock (PR #21's manifest was
        not valid JSON).
        """
        if os.environ.get("FETCHER_MANIFEST_DISABLE"):
            return
        if not isinstance(content, (bytes, bytearray)):
            return
        with _FETCHER_MANIFEST_LOCK:
            self._record_manifest_locked(bytes(content) if content else b"", status)

    def _record_manifest_locked(self, b: bytes, status: str) -> None:
        manifest_path = _FETCHER_MANIFEST_PATH
        if not manifest_path.exists():
            return
        try:
            manifest = json.loads(manifest_path.read_text())
        except (json.JSONDecodeError, OSError):
            return

        entry = {
            "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source_url": self.source_url,
            "sha256": hashlib.sha256(b).hexdigest() if b else None,
            "bytes": len(b),
            "max_age_days": self.MAX_AGE_DAYS,
            "status": status,
        }
        # v2.9.4: skip the write if the only change would be
        # `fetched_at`. The field records when the source's content
        # last changed, not when we last looked. Without this guard,
        # every dry-run dirties the tree and every release needs a
        # manual `git checkout -- fetcher_manifest.json` first.
        existing = manifest.get("fetches", {}).get(self.mic)
        if existing is not None:
            immutable_existing = {k: v for k, v in existing.items()
                                  if k != "fetched_at"}
            immutable_new = {k: v for k, v in entry.items()
                             if k != "fetched_at"}
            if immutable_existing == immutable_new:
                return

        manifest.setdefault("fetches", {})[self.mic] = entry
        fd, tmp_name = tempfile.mkstemp(dir=manifest_path.parent,
                                        prefix=".fetcher_manifest.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
            # mkstemp creates 0600; keep the manifest's own mode.
            os.chmod(tmp_name, manifest_path.stat().st_mode & 0o777)
            os.replace(tmp_name, manifest_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def __init__(
        self,
        mic: str,
        name: str,
        source_url: str,
        rate_limit: float = 1.0,
        parser_type: str = "html"
    ):
        self.mic = mic
        self.name = name
        self.source_url = source_url
        self.rate_limit = rate_limit
        self.parser_type = parser_type
        self.rate_limiter = RateLimiter(rate_limit)
        # v2.10.0: fetchers that set this to True route through a
        # headless Chromium session. Default False. ADR 0009 fetch
        # mode only.
        self.use_playwright: bool = False
    
    @abstractmethod
    def parse_html(self, html: str) -> List[HolidayEntry]:
        """Parse HTML content into a flat list of holiday entries.

        Fetchers that also produce early-close entries should override
        ``parse_calendar()`` instead, which returns both lists. This
        method remains abstract so every fetcher supplies its own parse
        logic; subclasses that override ``parse_calendar()`` must still
        provide a ``parse_html()`` that returns only the holidays.
        """
        pass

    def parse_calendar(self, html: str) -> Tuple[List[HolidayEntry], List[HolidayEntry]]:
        """Parse HTML into ``(holidays, early_closes)``.

        Default implementation wraps ``parse_html()`` and returns an
        empty early-close list. Fetchers that distinguish early closes
        override this method directly.
        """
        return self.parse_html(html), []
    
    @abstractmethod
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch and parse exchange data"""
        pass
    
    def _check_robots_allowed(self) -> bool:
        """
        Check whether self.source_url is allowed by the site's robots.txt.

        Fails OPEN (returns True) if robots.txt is missing, unreachable, or
        returns a non-200 status -- a missing robots.txt is not a disallow
        signal, and treating fetch errors as "disallowed" would make the
        fetcher brittle against transient network issues. Fails CLOSED only
        when robots.txt explicitly disallows the path.
        """
        import requests

        parsed = urlparse(self.source_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"

        rp = ExchangeFetcher._robots_cache.get(origin)
        if rp is None:
            rp = robotparser.RobotFileParser()
            try:
                resp = requests.get(f"{origin}/robots.txt", timeout=10)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                else:
                    rp.parse([])  # no robots.txt -> treat as allow-all
            except requests.exceptions.RequestException:
                rp.parse([])  # unreachable -> fail open
            ExchangeFetcher._robots_cache[origin] = rp

        return rp.can_fetch("ExchangeCalendarRegistry/1.0", self.source_url)

    def _make_request(self) -> Optional[str]:
        """Make HTTP request with rate limiting, honoring robots.txt.

        Dispatches on self.use_playwright: True routes through a
        headless Chromium session (ADR 0009 fetch mode), False uses
        the requests path below.
        """
        if self.use_playwright:
            return self._make_request_playwright(binary=False)
        import requests

        if not self._check_robots_allowed():
            logger.error(
                f"robots.txt disallows fetching {self.source_url} for {self.mic}"
            )
            return None

        self.rate_limiter.wait_if_needed(self.mic)
        
        try:
            response = requests.get(
                self.source_url,
                timeout=30,
                headers={
                    'User-Agent': 'Mozilla/5.0 (compatible; ExchangeCalendarRegistry/1.0)'
                }
            )
            response.raise_for_status()
            self.rate_limiter.mark_request(self.mic)
            self._record_manifest(response.content, status='ok')
            return response.text
        except requests.exceptions.Timeout:
            logger.error(f"Timeout fetching {self.mic}")
            return None
        except requests.exceptions.ConnectionError:
            logger.error(f"Connection error fetching {self.mic}")
            return None
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error fetching {self.mic}: {e}")
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"Request error fetching {self.mic}: {e}")
            return None

    def _make_binary_request(self) -> Optional[bytes]:
        """
        Like _make_request, but returns raw response bytes instead of
        response.text -- needed for binary sources like PDFs, where
        `.text`'s implicit charset decoding would corrupt the content.
        Shares the same robots.txt check and rate limiter as
        _make_request so binary fetchers get identical politeness behavior.

        Dispatches on self.use_playwright: True routes through a
        headless Chromium session (ADR 0009 fetch mode).
        """
        if self.use_playwright:
            return self._make_request_playwright(binary=True)
        import requests

        self._missing_reason = None
        if not self._check_robots_allowed():
            logger.error(
                f"robots.txt disallows fetching {self.source_url} for {self.mic}"
            )
            self._missing_reason = "robots.txt disallows fetching"
            return None

        self.rate_limiter.wait_if_needed(self.mic)

        try:
            response = requests.get(
                self.source_url,
                timeout=30,
                headers={
                    'User-Agent': 'Mozilla/5.0 (compatible; ExchangeCalendarRegistry/1.0)'
                }
            )
            response.raise_for_status()
            self.rate_limiter.mark_request(self.mic)
            self._record_manifest(response.content, status='ok')
            return response.content
        except requests.exceptions.Timeout:
            logger.error(f"Timeout fetching {self.mic}")
            return None
        except requests.exceptions.ConnectionError:
            logger.error(f"Connection error fetching {self.mic}")
            return None
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error fetching {self.mic}: {e}")
            status = getattr(e.response, "status_code", None)
            if status in (404, 410):
                self._missing_reason = f"HTTP {status}"
            
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"Request error fetching {self.mic}: {e}")
            return None
    
    def _source_missing_reason(self) -> Optional[str]:
        """Why the last _make_binary_request() found the source gone (HTTP
        404/410 or robots.txt), or None if it failed for another reason."""
        return getattr(self, "_missing_reason", None)

    def _make_request_playwright(self, binary: bool):
        """Headless-Chromium fetch, used only by fetchers with
        self.use_playwright = True. Same robots/rate-limit/manifest
        contract as the requests path; only the transport differs
        (ADR 0009 — fetch mode only)."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            logger.error(
                f"{self.mic}: use_playwright=True but Playwright not "
                f"installed: {e}"
            )
            return None

        if not self._check_robots_allowed():
            logger.error(
                f"robots.txt disallows fetching {self.source_url} for {self.mic}"
            )
            return None

        self.rate_limiter.wait_if_needed(self.mic)

        ua = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

        body = None
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    ctx = browser.new_context(user_agent=ua)
                    response = ctx.request.get(
                        self.source_url, timeout=30000,
                    )
                    if response.status >= 400:
                        logger.error(
                            f"{self.mic}: Playwright got HTTP "
                            f"{response.status}"
                        )
                        return None
                    body = response.body()
                finally:
                    browser.close()
        except Exception as e:
            logger.error(f"{self.mic}: Playwright fetch failed: {e}")
            return None

        self.rate_limiter.mark_request(self.mic)
        self._record_manifest(body, status="ok")

        if binary:
            return body
        return body.decode("utf-8", errors="replace")

    def _validate_url(self, url: str) -> bool:
        """Validate URL format"""
        try:
            result = urlparse(url)
            return all([result.scheme, result.netloc])
        except Exception:
            return False
    
    def __str__(self):
        return f"{self.mic} ({self.name})"
    
    def __repr__(self):
        return f"ExchangeFetcher(mic='{self.mic}', name='{self.name}')"


class PDFFetcher(ExchangeFetcher):
    """
    Base class for exchange calendars published only as PDF.

    Added 2026-08-27 after Tier 3 verification found PDF-only sources are
    the single most common blocker across all three tiers checked so far
    (XSWX, XJKT, XJSE, XIST, and XDFM's primary source). Rather than treat
    each one as a one-off, this base class provides shared PDF-to-text
    extraction so individual fetchers only need to implement text parsing,
    the same division of labor as the HTML fetchers' `parse_html`.

    IMPORTANT: this does NOT unblock every PDF source automatically.
    - A PDF must still be genuinely fetchable (not bot-walled) -- confirmed
      this round for XDFM and XIST, but XJSE's PDF is bot-blocked exactly
      like the rest of jse.co.za, so PDF support alone doesn't help there.
    - A PDF must be text-based, not a scanned image or a rendered visual
      grid with no embedded per-cell text -- XSWX's PDF is a visual
      calendar with no per-day text labels and remains unbuildable even
      with this class available.

    Subclasses implement `parse_html(text)` (name kept for interface
    consistency with the HTML-based fetchers, despite operating on
    PDF-extracted text here) and override `fetch()` to call
    `_make_binary_request()` + `_extract_pdf_text()` instead of
    `_make_request()`.
    """

    def _extract_pdf_text(self, pdf_bytes: bytes) -> str:
        """
        Extract all text from a PDF's bytes, page by page, joined with
        newlines. Returns '' (not None) on empty/unreadable content so
        callers can treat it the same way as an empty HTML/CSV string.
        """
        if not pdf_bytes:
            return ""
        if not HAS_PDFPLUMBER:
            raise ParseError(
                "pdfplumber not available -- required for PDF-based fetchers"
            )

        import io
        text_parts = []
        try:
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                for page in pdf.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text_parts.append(page_text)
        except Exception as e:  # noqa: BLE001 -- malformed/corrupt PDF is a
            # real possibility (wrong content-type, HTML error page served
            # instead of a PDF, etc); treat as empty rather than crash
            logger.warning(f"{self.mic}: failed to parse PDF content: {e}")
            return ""

        return "\n".join(text_parts)


class NYSEFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for NYSE holidays.

    SOURCE CHANGED 2026-08-27 (was nyse.com/markets/hours-calendars).
    The live CI health check (tools/live_fetcher_check.py) flagged this
    fetcher as failing. Investigation via web_fetch (not the sandboxed
    bash_tool, which has its own unrelated network allowlist that produced a
    misleading same-looking 403 initially -- see CHANGELOG for the
    correction) confirmed nyse.com itself returns "Site blocked the request
    (bot detection)" on both /markets/hours-calendars and
    /trade/hours-calendars, regardless of User-Agent. This is a WAF-level
    block (likely Akamai/Cloudflare bot management), not a header-string
    problem -- no User-Agent string fixes it with a plain `requests` call;
    that would require a real browser (Playwright/Selenium), which is a
    framework change out of scope here.

    FIX: NYSE Group's own Investor Relations press releases (ir.theice.com,
    a Q4 IR platform -- different infrastructure than the nyse.com WAF) post
    the same authoritative holiday calendar as a real static HTML table, and
    were NOT blocked when checked live. This fetcher now points there.

    SOURCE UPDATED AGAIN 2026-08-29: was pointed at the 2025-2027 press
    release (posted 2024-11-08); switched to the newer 2026-2028 release
    (posted 2025-12-23, at ir.theice.com/press/news-details/2025/...) found
    while verifying Tier 3 sources -- confirmed live via web_fetch, same
    table structure, no parser changes needed (its one "—*" cell, for a
    2028 New Year's Day that isn't observed because it falls on a Saturday,
    is already handled by the existing `date_str.startswith('—')` skip
    below). This was a real staleness gap that sat unfixed for two rounds
    after first being flagged; fixing it now rather than continuing to
    defer it.

    KNOWN LIMITATION: ir.theice.com posts a new press release covering a
    ~3-year window every year or so (this one covers 2026-2028) at a URL
    that isn't predictable in advance -- there's no stable "latest
    calendar" URL the way nyse.com's marketing page was intended to be.
    This source_url WILL go stale once 2028 passes and will need another
    manual update to whatever ICE's next press release URL is. That's a
    real, recurring tradeoff versus the old (permanently-current-looking,
    but actually unreachable) URL, and should be tracked as a standing
    maintenance item rather than assumed fixed after this update.
    """

    def __init__(self):
        super().__init__(
            mic="XNYS",
            name="New York Stock Exchange",
            source_url="https://ir.theice.com/press/news-details/2025/NYSE-Group-Announces-2026-2027-and-2028-Holiday-and-Early-Closings-Calendar/default.aspx",
            rate_limit=2.0
        )
    
    def parse_html(self, html: str) -> List[HolidayEntry]:
        """Parse NYSE holiday calendar HTML (transposed table format)"""
        if not HAS_BS4:
            raise ParseError("BeautifulSoup not available")
        
        soup = BeautifulSoup(html, 'html.parser')
        holidays = []
        
        # Find holiday table. Case-insensitive substring match on the first
        # header cell -- the original case-sensitive 'Holiday' in headers[0]
        # check would silently fail to find this exact table if the live
        # page renders the header as "HOLIDAY" (all-caps), which is what the
        # ir.theice.com press release appears to do. Also check td, not just
        # th, since not every CMS-rendered table necessarily uses <th> for
        # its header row.
        tables = soup.find_all('table')
        holiday_table = None
        
        for table in tables:
            rows = table.find_all('tr')
            if not rows:
                continue
            first_row_cells = rows[0].find_all(['th', 'td'])
            headers = [c.text.strip() for c in first_row_cells]
            if headers and 'holiday' in headers[0].lower():
                holiday_table = table
                logger.debug(f"Found NYSE holiday table with headers: {headers}")
                break
        
        if not holiday_table:
            logger.warning("Could not find NYSE holiday table")
            return holidays
        
        # Parse the transposed table
        rows = holiday_table.find_all('tr')
        if not rows:
            return holidays
        
        header_row = rows[0]
        year_headers = [c.text.strip() for c in header_row.find_all(['th', 'td'])]
        
        # Find year columns (skip Holiday column)
        year_columns = []
        for idx, header in enumerate(year_headers):
            if re.match(r'^\d{4}$', header):
                year_columns.append((idx, int(header)))
        
        logger.debug(f"Found year columns: {year_columns}")
        
        # Parse each holiday row
        for row in rows[1:]:
            cols = row.find_all(['td', 'th'])
            if len(cols) < 2:
                continue
            
            holiday_name = cols[0].text.strip()
            if not holiday_name:
                continue
            
            # Parse dates for each year
            for col_idx, year in year_columns:
                if col_idx >= len(cols):
                    continue
                
                date_str = cols[col_idx].text.strip()
                if not date_str or date_str.startswith('—'):
                    continue
                
                # Clean the date string (remove asterisks and notes)
                date_str = re.sub(r'[*†‡]', '', date_str).strip()
                
                # Parse the date (e.g., "Thursday, January 1")
                date_iso = self._parse_holiday_date(date_str, year)
                
                if date_iso:
                    holidays.append(HolidayEntry(
                        date=date_iso,
                        name=holiday_name,
                        status="closed",
                        source_url=self.source_url
                    ))
        
        # Sort holidays by date
        holidays.sort(key=lambda h: h.date)
        
        logger.info(f"Parsed {len(holidays)} holidays from NYSE")
        return holidays
    
    def _parse_holiday_date(self, date_str: str, year: int) -> Optional[str]:
        """Parse holiday date like 'Thursday, January 1' with known year"""
        if not date_str:
            return None
        
        # Remove weekday prefix (e.g., "Thursday, ")
        date_str = re.sub(r'^\w+,\s*', '', date_str.strip())
        
        # Remove parenthetical notes like "(observed)" or "(Juneteenth National Independence Day observed)"
        date_str = re.sub(r'\s*\([^)]*\)', '', date_str).strip()
        
        # Try different formats with the known year
        date_formats = [
            f'%B %d %Y',     # January 1 2025
            f'%b %d %Y',      # Jan 1 2025
        ]
        
        for fmt in date_formats:
            try:
                date_obj = datetime.strptime(f'{date_str} {year}', fmt)
                return date_obj.strftime('%Y-%m-%d')
            except ValueError:
                continue
        
        # Try without weekday removal
        try:
            date_obj = datetime.strptime(f'{date_str}, {year}', f'%B %d, %Y')
            return date_obj.strftime('%Y-%m-%d')
        except ValueError:
            pass
        
        logger.warning(f"Could not parse date: {date_str} (year: {year})")
        return None
    
    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch NYSE holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch NYSE page")
        
        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for NYSE")
        
        data = ExchangeData(
            code="XNYS",
            mic="XNYS",
            name=self.name,
            timezone="America/New_York",
            regular_open="09:30",
            regular_close="16:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="USD",
            country="United States",
            city="New York"
        )
        
        # Validate
        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")
        
        return data


class NASDAQFetcher(NYSEFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for NASDAQ (XNAS) holidays.

    NASDAQ does NOT have its own scrapable holiday source: nasdaq.com/trading-calendar
    renders its calendar client-side (verified 2026-08-26 via direct fetch — the raw
    HTML contains a blank day-number grid with no holiday markup, so a requests+BS4
    parser would silently return zero holidays rather than raising an error).

    NASDAQ and NYSE observe an IDENTICAL holiday calendar: both are US equity markets
    that follow the SIFMA-aligned exchange holiday schedule. This is a documented fact
    of the US equities market structure, not an assumption — there has been no
    NYSE/NASDAQ holiday divergence in modern history. So instead of scraping a page
    that doesn't expose its data, this fetcher reuses NYSEFetcher's parser against
    whatever source NYSEFetcher itself currently uses (kept in sync via
    NYSEFetcher.__init__ below, rather than a second hardcoded URL, precisely so this
    class can't silently drift out of sync the way it did when NYSEFetcher's URL
    changed from nyse.com to ir.theice.com on 2026-08-27) and republishes the result
    under the XNAS MIC. If NYSE and NASDAQ calendars ever diverge, this fetcher will
    need a real NASDAQ-specific source at that point — this is a deliberate,
    documented shortcut, not a hidden one.
    """

    def __init__(self):
        # Deliberately call ExchangeFetcher.__init__ (grandparent), not
        # NYSEFetcher.__init__, so mic/name are XNAS/NASDAQ from construction —
        # avoids a set-then-overwrite of self.mic that would confuse the
        # rate limiter's per-mic cache key. source_url is read from a fresh
        # NYSEFetcher instance rather than hardcoded, so this class can never
        # point at a different (possibly stale) URL than NYSEFetcher itself uses.
        ExchangeFetcher.__init__(
            self,
            mic="XNAS",
            name="NASDAQ",
            source_url=NYSEFetcher().source_url,
            rate_limit=2.0
        )

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch NASDAQ holiday calendar (mirrored from NYSE's published source)"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch NYSE page (NASDAQ mirror source)")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for NASDAQ (via NYSE mirror)")

        # Re-tag each holiday's source_url so downstream consumers can see the
        # data actually came from NYSE's page, not a NASDAQ-published source.
        mirrored_holidays = [
            HolidayEntry(
                date=h.date,
                name=h.name,
                status=h.status,
                early_close_time=h.early_close_time,
                source_url=self.source_url,
                note="Mirrored from NYSE holiday calendar (NASDAQ publishes no independent source)"
            )
            for h in holidays
        ]

        data = ExchangeData(
            code="XNAS",
            mic="XNAS",
            name=self.name,
            timezone="America/New_York",
            regular_open="09:30",
            regular_close="16:00",
            holidays=mirrored_holidays,
            source_urls=[self.source_url],
            currency="USD",
            country="United States",
            city="New York"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class LSEFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for London Stock Exchange (XLON) holidays.

    IMPORTANT DEVIATION FROM THE BRIEF: londonstockexchange.com does not
    publish its own scrapable holiday table (verified via search 2026-08-26 --
    no stable HTML holiday table found on that domain). LSE closures instead
    follow UK bank holidays (England & Wales), which the UK government
    publishes as a real, stable, structured JSON API rather than requiring
    HTML scraping at all: https://www.gov.uk/bank-holidays.json (verified live
    2026-08-26 -- returns clean JSON with "england-and-wales" -> "events").

    This is a documented approximation, not a verified 1:1 match: LSE's
    precise closure list has not been cross-checked against this feed
    holiday-by-holiday. Bank holidays are the standard, widely-used proxy for
    UK market closures, but if LSE ever closes for a day that is not a bank
    holiday (or trades on one), this fetcher will not catch that divergence.
    """

    def __init__(self):
        ExchangeFetcher.__init__(
            self,
            mic="XLON",
            name="London Stock Exchange",
            source_url="https://www.gov.uk/bank-holidays.json",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        """
        Despite the name (kept for interface consistency with the abstract
        base class), this parses the gov.uk bank-holidays JSON response, not
        HTML. LSE has no HTML source to parse.
        """
        if not html:
            return []

        try:
            data = json.loads(html)
        except (json.JSONDecodeError, TypeError):
            logger.warning("LSE: could not parse gov.uk response as JSON")
            return []

        events = data.get("england-and-wales", {}).get("events", [])
        if not events:
            return []

        holidays = []
        date_pattern = re.compile(r'^\d{4}-\d{2}-\d{2}$')
        for event in events:
            date_str = event.get("date", "")
            title = event.get("title", "")
            if not date_pattern.match(date_str) or not title:
                continue
            holidays.append(HolidayEntry(
                date=date_str,
                name=title,
                status="closed",
                source_url=self.source_url,
                note="UK bank holiday (England & Wales) -- used as proxy for LSE closure, not independently confirmed against an LSE-published source"
            ))
        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch LSE holiday calendar (via UK gov bank holidays proxy)"""
        raw = self._make_request()
        if not raw:
            raise FetchError("Failed to fetch gov.uk bank holidays JSON")

        holidays = self.parse_html(raw)
        if not holidays:
            raise ParseError("No holidays found for LSE (gov.uk bank holidays)")

        data = ExchangeData(
            code="XLON",
            mic="XLON",
            name=self.name,
            timezone="Europe/London",
            regular_open="08:00",
            regular_close="16:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="GBP",
            country="United Kingdom",
            city="London"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class XETRFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Deutsche Boerse Xetra (XETR) holidays.

    Verified live 2026-08-26: cashmarket.deutsche-boerse.com publishes a real
    server-rendered HTML table (not JS-rendered) with one row per holiday name
    and one column per year (2026-2032), each cell containing a weekday name
    and date such as "Thursday Jan 01, 2026".

    Parsing approach: rather than trying to infer meaning from cell styling
    (e.g. bold vs not, which may indicate "actual closure" vs "already a
    weekend" but can't be reliably distinguished from extracted text alone),
    this fetcher extracts every "Mon DD, YYYY"-shaped date it finds per row
    and independently computes the weekday from the parsed date, discarding
    Saturdays/Sundays. This is robust to markup details and directly
    satisfies the weekend-exclusion requirement without depending on
    assumptions about the page's CSS classes.
    """

    DATE_RE = re.compile(r'([A-Z][a-z]{2})\s+(\d{1,2}),\s+(\d{4})')

    def __init__(self):
        ExchangeFetcher.__init__(
            self,
            mic="XETR",
            name="Deutsche Boerse Xetra",
            source_url="https://www.cashmarket.deutsche-boerse.com/cash-en/trading/trading-calendar-and-trading-hours",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        tables = soup.find_all('table')
        if not tables:
            return []

        holidays = []
        for table in tables:
            rows = table.find_all('tr')
            if len(rows) < 2:
                continue

            for row in rows[1:]:  # skip header row
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue

                holiday_name = cells[0].get_text(strip=True)
                if not holiday_name:
                    continue

                for cell in cells[1:]:
                    cell_text = cell.get_text(separator=' ', strip=True)
                    match = self.DATE_RE.search(cell_text)
                    if not match:
                        continue

                    month_abbr, day, year = match.groups()
                    try:
                        date_obj = datetime.strptime(
                            f"{month_abbr} {day} {year}", "%b %d %Y"
                        )
                    except ValueError:
                        continue

                    if date_obj.weekday() >= 5:  # Sat=5, Sun=6 -- already a non-trading day
                        continue

                    holidays.append(HolidayEntry(
                        date=date_obj.strftime('%Y-%m-%d'),
                        name=holiday_name,
                        status="closed",
                        source_url=self.source_url
                    ))

        # De-duplicate (same holiday can legitimately appear in more than one
        # table on the page, e.g. an archive table and a current table)
        seen = set()
        deduped = []
        for h in holidays:
            key = (h.date, h.name)
            if key not in seen:
                seen.add(key)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Xetra holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch Deutsche Boerse Xetra page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XETR")

        data = ExchangeData(
            code="XETR",
            mic="XETR",
            name=self.name,
            timezone="Europe/Berlin",
            regular_open="09:00",
            regular_close="17:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="EUR",
            country="Germany",
            city="Frankfurt"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class ASXFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Australian Securities Exchange (XASX) holidays.

    Verified live 2026-08-26: asx.com.au publishes a real server-rendered
    HTML table with columns: Public Holiday | Dates for <year> | Trading Day
    | Settlement (CHESS) | Settlement (Derivatives) | Business Day. The
    "Trading Day" column value is either "CLOSED" (full closure -> holiday)
    or "CLOSE EARLY" (early close -> early_close).

    FIXED (live health check regression): the page now publishes TWO
    tables on one page ("2026 trading calendar" and "2027 trading
    calendar"), each with its own "DATES FOR <year>" / "Dates for <year>"
    header (different capitalization between the two, both matched via
    re.IGNORECASE). The year is no longer extracted once globally from the
    whole page and reused for every table -- that was the actual bug: a
    single `YEAR_HEADER_RE.search(page_text)` picked up only the first
    table's year (2026) and applied it to BOTH tables' rows, so the 2027
    table's New Year's Day / Australia Day / Christmas Day / Boxing Day
    rows (which share month/day with their 2026 counterparts) were
    silently mis-dated as 2026, producing exact duplicate HolidayEntry
    dates that ExchangeData.validate() correctly rejected. Fixed by
    extracting the year from EACH table's own header text independently,
    so multi-year pages are handled correctly (and, as a bonus, both years'
    data now come through instead of just one).

    Also added defensive de-duplication (merge same-date entries, combining
    names if they differ) as a safety net per project policy of not
    weakening ExchangeData.validate()'s duplicate-date check for one
    fetcher -- see ColomboFetcher (XCOL) for the precedent. With the root
    cause fixed above this shouldn't currently trigger, but protects
    against a future page change reintroducing overlapping tables.
    """

    YEAR_HEADER_RE = re.compile(r'DATES FOR (\d{4})', re.IGNORECASE)
    # ASX's date column format is "Thursday 1 January" -- day BEFORE month name
    ROW_DATE_RE = re.compile(
        r'\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\b',
        re.IGNORECASE
    )

    def __init__(self):
        ExchangeFetcher.__init__(
            self,
            mic="XASX",
            name="Australian Securities Exchange",
            source_url="https://www.asx.com.au/markets/market-resources/trading-hours-calendar/cash-market-trading-hours/trading-calendar",
            rate_limit=2.0
        )

    @staticmethod
    def _merge_duplicates(entries: List[HolidayEntry]) -> List[HolidayEntry]:
        """Merge entries sharing the same date, combining names if they
        differ. Defensive safety net -- see class docstring."""
        by_date: Dict[str, HolidayEntry] = {}
        for e in entries:
            if e.date in by_date:
                existing = by_date[e.date]
                if e.name != existing.name:
                    combined_name = f"{existing.name} / {e.name}"
                else:
                    combined_name = existing.name
                by_date[e.date] = HolidayEntry(
                    date=e.date,
                    name=combined_name,
                    status=existing.status,
                    source_url=existing.source_url
                )
            else:
                by_date[e.date] = e
        return list(by_date.values())

    def parse_html(self, html: str) -> List[HolidayEntry]:
        """Return only the holidays; the tuple-returning variant is ``parse_calendar()``."""
        return self.parse_calendar(html)[0]

    def parse_calendar(self, html: str) -> Tuple[List[HolidayEntry], List[HolidayEntry]]:
        """Returns (holidays, early_closes) since ASX's table distinguishes them"""
        if not html:
            return [], []

        soup = BeautifulSoup(html, 'html.parser')
        tables = soup.find_all('table')
        holidays, early_closes = [], []

        for table in tables:
            header_text = table.get_text(" ", strip=True)
            if 'TRADING DAY' not in header_text.upper():
                continue  # not a calendar table

            # Year is extracted PER TABLE, not once globally for the whole
            # page -- the page can (and now does) contain more than one
            # year's table, and reusing a single page-wide year across all
            # of them is exactly what caused the duplicate-date bug.
            year_match = self.YEAR_HEADER_RE.search(header_text)
            if not year_match:
                continue
            year = year_match.group(1)

            rows = table.find_all('tr')
            for row in rows[1:]:
                cells = row.find_all(['td', 'th'])
                if len(cells) < 3:
                    continue

                name = cells[0].get_text(strip=True)
                date_text = cells[1].get_text(" ", strip=True)
                trading_status = cells[2].get_text(strip=True).upper()

                date_match = self.ROW_DATE_RE.search(date_text)
                if not name or not date_match:
                    continue

                try:
                    date_obj = datetime.strptime(
                        f"{date_match.group(2)} {date_match.group(1)} {year}",
                        "%B %d %Y"
                    )
                except ValueError:
                    continue

                iso_date = date_obj.strftime('%Y-%m-%d')

                if 'CLOSE EARLY' in trading_status:
                    early_closes.append(HolidayEntry(
                        date=iso_date, name=name, status="early_close",
                        source_url=self.source_url
                    ))
                elif 'CLOSED' in trading_status:
                    if date_obj.weekday() < 5:  # only record if not already a weekend
                        holidays.append(HolidayEntry(
                            date=iso_date, name=name, status="closed",
                            source_url=self.source_url
                        ))

        return self._merge_duplicates(holidays), self._merge_duplicates(early_closes)

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch ASX holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch ASX page")

        holidays, early_closes = self.parse_calendar(html)
        if not holidays:
            raise ParseError("No holidays found for XASX")

        data = ExchangeData(
            code="XASX",
            mic="XASX",
            name=self.name,
            timezone="Australia/Sydney",
            regular_open="10:00",
            regular_close="16:00",
            holidays=holidays,
            early_closes=early_closes,
            source_urls=[self.source_url],
            currency="AUD",
            country="Australia",
            city="Sydney"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class EuronextFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Shared fetcher for Euronext markets (XPAR Paris, XAMS Amsterdam, etc).

    Verified live 2026-08-26 (Tier 1) and re-verified 2026-08-31 (Tier 4):
    euronext.com/en/trading/trading-hours-holidays publishes a real
    server-rendered HTML table with one row per calendar event and one
    column per Euronext venue (Amsterdam, Brussels, Dublin, Lisbon, Milan,
    Oslo, Paris). This single fetcher is parameterized by which column to
    read, matching the brief's request for "one shared fetcher class with
    different MIC".

    EXTENDED 2026-08-31 to cover XDUB (Dublin), XBRU (Brussels), XLIS
    (Lisbon), and XOSL (Oslo) -- all four are columns in this SAME table
    that was already verified for XPAR/XAMS in Tier 1, discovered while
    checking Tier 4's Euronext-family exchanges. Notably, XOSL (Oslo Bors)
    was originally assumed in the Tier 4 brief to need a separate "Nasdaq
    Nordic" fetcher -- that assumption was wrong. Euronext acquired Oslo
    Bors in 2019, and its holiday data has been sitting in this same table
    the whole time. Oslo's currency is NOK, not EUR, despite being part of
    the Euronext group -- confirmed via a separate check, not assumed from
    the other five markets' EUR pattern.

    BUG FIXED 2026-08-31: this fetcher previously only checked for the
    literal substring 'closed' in a cell, silently treating "Half Trading
    Day" cells (Dec 24 / Dec 31 for most markets, plus a Wednesday-before-
    Easter half day for Oslo specifically) as ordinary non-holidays. This
    meant XPAR and XAMS (built in Tier 1) had been missing their early-close
    entries since they were first shipped. Now populates `early_closes`
    (via `status="early_close"`) for cells containing "half trading day",
    in addition to `holidays` for cells containing "closed".

    KNOWN LIMITATION (documented, not silently handled): some rows describe
    multi-day ranges (e.g. "Monday 5 and Tuesday 6 January 2026") rather than
    a single date. This fetcher only extracts rows with an unambiguous single
    date; multi-day-range rows are skipped and logged, not guessed at. Given
    that Euronext's multi-day rows in the observed table were all "Full
    Trading Day" (not closures) for every market, skipping them does not
    currently drop any actual holiday -- but this should be re-verified if
    the page's layout changes.
    """

    ROW_DATE_RE = re.compile(
        r'^\s*\w+\s+(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})',
        re.IGNORECASE
    )
    NAME_RE = re.compile(r'\(([^)]+)\)')

    # Which market column maps to which MIC
    MARKET_COLUMN = {
        "XPAR": "Paris",
        "XAMS": "Amsterdam",
        "XDUB": "Dublin",
        "XBRU": "Brussels",
        "XLIS": "Lisbon",
        "XOSL": "Oslo",
        "XATH": "Athens",

    }
    TIMEZONE = {
        "XPAR": "Europe/Paris",
        "XAMS": "Europe/Amsterdam",
        "XDUB": "Europe/Dublin",
        "XBRU": "Europe/Brussels",
        "XLIS": "Europe/Lisbon",
        "XOSL": "Europe/Oslo",
        "XATH": "Europe/Athens",
    }
    CURRENCY = {
        "XPAR": "EUR", "XAMS": "EUR", "XDUB": "EUR", "XBRU": "EUR",
        "XLIS": "EUR", "XOSL": "NOK",  # Oslo: NOK, not EUR -- verified separately
        "XATH": "EUR",
    }
    COUNTRY = {
        "XPAR": "France", "XAMS": "Netherlands", "XDUB": "Ireland",
        "XBRU": "Belgium", "XLIS": "Portugal", "XOSL": "Norway",
        "XATH": "Greece", 
    }
    CITY = {
        "XPAR": "Paris", "XAMS": "Amsterdam", "XDUB": "Dublin",
        "XBRU": "Brussels", "XLIS": "Lisbon", "XOSL": "Oslo",
        "XATH": "Athens",
    }
    # Oslo's regular hours differ from the other Euronext markets (confirmed
    # via a separate check, not assumed): continuous trading ends 16:20 CET,
    # closing auction concludes ~16:30. Others use the 09:00-17:30 default.
    REGULAR_OPEN = {mic: "09:00" for mic in MARKET_COLUMN}
    REGULAR_CLOSE = {mic: "17:30" for mic in MARKET_COLUMN}
    REGULAR_CLOSE["XOSL"] = "16:30"

    def __init__(self, mic: str, name: str, source_url: Optional[str] = None):
        if mic not in self.MARKET_COLUMN:
            raise ValueError(f"EuronextFetcher does not support MIC {mic}")
        ExchangeFetcher.__init__(
            self,
            mic=mic,
            name=name,
            source_url=source_url or "https://www.euronext.com/en/trading/trading-hours-holidays",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        """Return only the holidays; the tuple-returning variant is ``parse_calendar()``."""
        return self.parse_calendar(html)[0]

    def parse_calendar(self, html: str) -> Tuple[List[HolidayEntry], List[HolidayEntry]]:
        """Returns (holidays, early_closes) -- see bug-fix note in class docstring"""
        if not html:
            return [], []

        soup = BeautifulSoup(html, 'html.parser')
        tables = soup.find_all('table')
        if not tables:
            return [], []

        column_name = self.MARKET_COLUMN[self.mic]
        holidays, early_closes = [], []
        skipped_multi_day = 0

        for table in tables:
            header_cells = table.find('tr')
            if not header_cells:
                continue
            headers = [c.get_text(strip=True) for c in header_cells.find_all(['th', 'td'])]
            if column_name not in headers:
                continue  # not a Euronext holiday-by-market table
            col_idx = headers.index(column_name)

            rows = table.find_all('tr')[1:]
            for row in rows:
                cells = row.find_all(['td', 'th'])
                if len(cells) <= col_idx:
                    continue

                row_label = cells[0].get_text(" ", strip=True)
                date_match = self.ROW_DATE_RE.match(row_label)
                if not date_match:
                    skipped_multi_day += 1
                    continue  # multi-day range row -- documented limitation

                day, month_name, year = date_match.groups()
                try:
                    date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                except ValueError:
                    continue

                status_text = cells[col_idx].get_text(" ", strip=True).lower()
                name_match = self.NAME_RE.search(row_label)
                holiday_name = name_match.group(1) if name_match else row_label

                if 'half trading day' in status_text:
                    early_closes.append(HolidayEntry(
                        date=date_obj.strftime('%Y-%m-%d'),
                        name=holiday_name,
                        status="early_close",
                        source_url=self.source_url
                    ))
                elif 'closed' in status_text:
                    holidays.append(HolidayEntry(
                        date=date_obj.strftime('%Y-%m-%d'),
                        name=holiday_name,
                        status="closed",
                        source_url=self.source_url
                    ))
                # else: "Full Trading Day" / "*No TAH" -- this venue trades
                # normally that day, nothing to record

        if skipped_multi_day:
            logger.warning(
                f"{self.mic}: skipped {skipped_multi_day} multi-day-range row(s) "
                f"that could not be parsed as a single date"
            )

        return holidays, early_closes

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Euronext holiday calendar for this fetcher's market"""
        html = self._make_request()
        if not html:
            raise FetchError(f"Failed to fetch Euronext page for {self.mic}")

        holidays, early_closes = self.parse_calendar(html)
        if not holidays:
            raise ParseError(f"No holidays found for {self.mic}")

        data = ExchangeData(
            code=self.mic,
            mic=self.mic,
            name=self.name,
            timezone=self.TIMEZONE[self.mic],
            regular_open=self.REGULAR_OPEN[self.mic],
            regular_close=self.REGULAR_CLOSE[self.mic],
            holidays=holidays,
            early_closes=early_closes,
            source_urls=[self.source_url],
            currency=self.CURRENCY[self.mic],
            country=self.COUNTRY[self.mic],
            city=self.CITY[self.mic]
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class EuronextParisFetcher(EuronextFetcher):
    def __init__(self):
        super().__init__(mic="XPAR", name="Euronext Paris")


class EuronextAmsterdamFetcher(EuronextFetcher):
    def __init__(self):
        super().__init__(mic="XAMS", name="Euronext Amsterdam")


class EuronextDublinFetcher(EuronextFetcher):
    def __init__(self):
        super().__init__(mic="XDUB", name="Euronext Dublin")


class EuronextBrusselsFetcher(EuronextFetcher):
    def __init__(self):
        super().__init__(mic="XBRU", name="Euronext Brussels")


class EuronextLisbonFetcher(EuronextFetcher):
    def __init__(self):
        super().__init__(mic="XLIS", name="Euronext Lisbon")


class EuronextOsloFetcher(EuronextFetcher):
    def __init__(self):
        super().__init__(mic="XOSL", name="Euronext Oslo (Oslo Bors)")


class TokyoFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Tokyo Stock Exchange / JPX (XTKS) holidays.

    Verified live 2026-08-26: jpx.co.jp/english/corporate/about-jpx/calendar
    publishes a real server-rendered HTML table in ENGLISH (not requiring
    Japanese-character date parsing, contrary to the brief's assumption --
    the English-language page uses "Jan. 1 (Thu.)" style dates), organized
    under "## 2026" / "## 2027" year headings with one row per holiday.

    Date format handled: "Mon. D (Weekday.)" e.g. "Jan. 1 (Thu.)",
    "Feb. 11 (Wed.)", "Sep. 22 (Tue.)". The year is taken from the nearest
    preceding heading, not from the row itself.
    """

    YEAR_HEADING_RE = re.compile(r'^(20\d{2})$')
    ROW_DATE_RE = re.compile(
        r'([A-Z][a-z]{2})\.?\s+(\d{1,2})\s*\(\w+\.?\)'
    )

    def __init__(self):
        ExchangeFetcher.__init__(
            self,
            mic="XTKS",
            name="Tokyo Stock Exchange",
            source_url="https://www.jpx.co.jp/english/corporate/about-jpx/calendar/index.html",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        # Walk headings and tables in document order, tracking the most
        # recently seen year heading so each table's rows can be dated.
        current_year = None
        for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'table']):
            if element.name in ('h1', 'h2', 'h3', 'h4'):
                text = element.get_text(strip=True)
                year_match = self.YEAR_HEADING_RE.match(text)
                if year_match:
                    current_year = int(year_match.group(1))
                continue

            # element is a table
            if current_year is None:
                continue

            for row in element.find_all('tr'):
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue

                date_cell = cells[0].get_text(" ", strip=True)
                name_cell = cells[1].get_text(" ", strip=True)

                date_match = self.ROW_DATE_RE.search(date_cell)
                if not date_match or not name_cell:
                    continue

                month_abbr, day = date_match.groups()
                try:
                    date_obj = datetime.strptime(
                        f"{month_abbr} {day} {current_year}", "%b %d %Y"
                    )
                except ValueError:
                    continue

                # Strip trailing footnote markers like "observed1" -> "observed"
                clean_name = re.sub(r'(\D)\d+$', r'\1', name_cell).strip()

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=clean_name,
                    status="closed",
                    source_url=self.source_url
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Tokyo Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch JPX page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XTKS")

        data = ExchangeData(
            code="XTKS",
            mic="XTKS",
            name=self.name,
            timezone="Asia/Tokyo",
            regular_open="09:00",
            regular_close="15:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="JPY",
            country="Japan",
            city="Tokyo"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class SSEFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Shanghai Stock Exchange (XSHG) holidays.

    Verified live 2026-08-26: english.sse.com.cn/start/trading/schedule/ is
    real, static, server-rendered, English-language HTML, UTF-8, not
    geo-blocked, not JS-rendered. This is genuinely harder to parse than the
    Tier 1 fetchers built earlier, though: instead of one row per holiday
    date, each row describes a closure as a natural-language date RANGE
    (e.g. "January 28 (Tuesday) - February 4 (Tuesday), plus January 26
    (Sunday) and February 8 (Saturday)"). The "plus <weekend dates>" clause
    describes weekend days already inside/adjacent to the closure window and
    is deliberately ignored -- weekends are already non-trading days, so
    they don't need to appear in the `holidays` list.

    KNOWN LIMITATION: as of the verification date, this page only publishes
    2024 and 2025 schedules -- 2026 Golden Week dates were not yet posted.
    This fetcher parses whatever year sections actually exist on the page
    (it does not hardcode a year), so it will pick up 2026+ data
    automatically once SSE publishes it, but a `fetch()` run today will only
    return 2024/2025 holidays. Downstream consumers should not assume this
    fetcher has current-year coverage without checking the returned dates.
    """

    YEAR_HEADING_RE = re.compile(r'^(20\d{2})$')
    # e.g. "January 28 (Tuesday)" or "January 1, 2025 (Wednesday)"
    DATE_RE = re.compile(
        r'([A-Z][a-z]+)\s+(\d{1,2})(?:,\s*\d{4})?\s*\((\w+)\)'
    )

    def __init__(self):
        ExchangeFetcher.__init__(
            self,
            mic="XSHG",
            name="Shanghai Stock Exchange",
            source_url="https://english.sse.com.cn/start/trading/schedule/",
            rate_limit=3.0  # slower rate limit: be extra conservative on this domain
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []
        current_year = None

        for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'table']):
            if element.name in ('h1', 'h2', 'h3', 'h4'):
                text = element.get_text(strip=True)
                year_match = self.YEAR_HEADING_RE.match(text)
                if year_match:
                    current_year = int(year_match.group(1))
                continue

            if current_year is None:
                continue

            for row in element.find_all('tr'):
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue

                holiday_name = cells[0].get_text(" ", strip=True)
                date_text = cells[1].get_text(" ", strip=True)
                if not holiday_name or not date_text:
                    continue

                # Ignore the "plus <weekend dates>" clause entirely -- those
                # are supplementary weekend closures, not new weekday holidays
                main_part = date_text.split(', plus')[0].split(' plus ')[0]

                matches = self.DATE_RE.findall(main_part)
                if not matches:
                    continue

                try:
                    start = datetime.strptime(
                        f"{matches[0][0]} {matches[0][1]} {current_year}", "%B %d %Y"
                    )
                except ValueError:
                    continue

                if len(matches) >= 2:
                    try:
                        end = datetime.strptime(
                            f"{matches[1][0]} {matches[1][1]} {current_year}", "%B %d %Y"
                        )
                    except ValueError:
                        end = start
                else:
                    end = start

                if end < start:
                    # range likely crosses a year boundary (e.g. Dec -> Jan);
                    # not handled -- skip rather than guess
                    logger.warning(
                        f"XSHG: skipping '{holiday_name}' -- date range appears "
                        f"to cross a year boundary, which this parser doesn't handle"
                    )
                    continue

                day = start
                while day <= end:
                    if day.weekday() < 5:  # only weekdays -- weekends are already closed
                        holidays.append(HolidayEntry(
                            date=day.strftime('%Y-%m-%d'),
                            name=holiday_name,
                            status="closed",
                            source_url=self.source_url,
                            note="Parsed from a natural-language date range, not a per-day table -- verify against source for edge cases"
                        ))
                    day += timedelta(days=1)

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Shanghai Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch SSE page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XSHG")

        data = ExchangeData(
            code="XSHG",
            mic="XSHG",
            name=self.name,
            timezone="Asia/Shanghai",
            regular_open="09:30",
            regular_close="15:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="CNY",
            country="China",
            city="Shanghai"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class SZSEFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Shenzhen Stock Exchange (XSHE) holidays.

    Verified live 2026-08-26: szse.cn/English/services/trading/calendar/ is
    real, static, server-rendered, English-language HTML, not geo-blocked.

    Format is numbered prose paragraphs, not a table: "1. New Year: The
    market will close on January 1st (Wednesday) and resume trading on
    January 2nd (Thursday)." The closure end date is computed as one day
    before the stated "resume trading" date, which is more reliable than
    trying to parse the optional "to <date>" clause since the two are
    logically redundant and "resume - 1 day" needs no ordinal-suffix
    normalization on a second date.

    KNOWN LIMITATION: like XSHG, this page's year coverage may lag the
    current year -- verify the returned dates' years before relying on them
    for the current trading year.

    FIXED (live health check regression, root cause confirmed via
    web_fetch against the live page): this fetcher was returning "No
    holidays found." The heading text is literally
    "Stock Market Holiday Schedule (202<strong>6</strong>)" in the live
    HTML -- the exchange's own bold-formatting splits the year's digits
    across separate inline tags inconsistently ("202" and "6" in separate
    `<strong>` elements). The parser previously extracted page text via
    `soup.get_text("\n", strip=True)`, which inserts a literal newline at
    EVERY tag boundary -- turning "2026" into "202\n6" in the extracted
    text, which `YEAR_HEADING_RE` (requiring 4 consecutive digits) could
    never match, so the function returned `[]` before ever reaching the
    entry-parsing loop. This is a real site-side markup inconsistency, not
    a one-off; there's no guarantee which specific digit boundary gets
    split in a future page revision. Fixed by anchoring on the stable
    "Stock Market Holiday Schedule" text, taking a small window after it,
    and stripping ALL non-digit characters before matching a 4-digit
    "20XX" year -- this is robust to whitespace/newlines being injected
    anywhere within the year digits, not just the specific split observed
    this time.

    A second, independent formatting quirk was also found and fixed while
    verifying: the live "Dragon Boat Festival" entry reads
    "close on June19th (Friday)" -- zero whitespace between the month name
    and day number, unlike every other entry on the page. The date-matching
    regex previously required at least one whitespace character (`\\s+`)
    between month and day; changed to `\\s*` (zero or more) so both spaced
    and unspaced entries match without needing to special-case this one row.
    """

    ENTRY_RE = re.compile(
        r'(\d+)\.\s*([^:]+):\s*The market will close (?:on|from)\s+'
        r'([A-Z][a-z]+)\s*(\d{1,2})\s*(?:st|nd|rd|th)?\s*\(\w+\)'
        r'(?:\s*to\s*[A-Z][a-z]+\s*\d{1,2}(?:st|nd|rd|th)?\s*\(\w+\))?'
        r'.*?resume trading on\s+([A-Z][a-z]+)\s*(\d{1,2})\s*(?:st|nd|rd|th)?',
        re.DOTALL
    )

    def __init__(self):
        ExchangeFetcher.__init__(
            self,
            mic="XSHE",
            name="Shenzhen Stock Exchange",
            source_url="https://www.szse.cn/English/services/trading/calendar/index.html",
            rate_limit=3.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        text = soup.get_text(' ', strip=True)
        text = text.replace('\xa0', ' ')
        text = re.sub(r'\s+', ' ', text)

        # Year comes from the heading "Stock Market Holiday Schedule (2026)"
        # which spans multiple tags: "(202", "6", ")". Extract from joined text.
        year_match = re.search(
                r'Stock Market Holiday Schedule\s*\(\s*(\d)\s*(\d)\s*(\d)\s*(\d)\s*\)',
                text,
            )
        if not year_match:
            return []  # not the calendar page; caller's empty-fetch guard handles it
        year = int(''.join(year_match.groups()))

        MONTHS = {
            'January': 1, 'February': 2, 'March': 3, 'April': 4,
            'May': 5, 'June': 6, 'July': 7, 'August': 8,
            'September': 9, 'October': 10, 'November': 11, 'December': 12,
        }

        # One numbered item per holiday, terminated by the next "N." or end-of-text.
        ITEM_RE = re.compile(
            r'(\d+)\.\s*([A-Z][^:]{1,80}?)\s*:\s*'
            r'The market will close\s+'
            r'(.+?)'
            r'(?=\s*\d+\.|$)',
            re.DOTALL,
        )

        # "from Month Dth (Weekday) [to Month Dth (Weekday)]" or "on Month Dth (Weekday)"
        # NOTE: \s* (not \s+) between month name and day -- the live page
        # has at least one entry ("June19th") with zero whitespace between
        # month and day, which \s+ cannot match and silently falls through
        # to the resume date instead.
        DATE_RE = re.compile(
            r'(?:from\s+|on\s+)?'
            r'([A-Z][a-z]+)\s*(\d{1,2})\s*(?:st|nd|rd|th)?'
            r'(?:\s*\(\s*[A-Za-z]+\s*\))?'
            r'(?:\s+to\s+'
            r'([A-Z][a-z]+)\s*(\d{1,2})\s*(?:st|nd|rd|th)?'
            r'(?:\s*\(\s*[A-Za-z]+\s*\))?'
            r')?'
        )

        holidays: List[HolidayEntry] = []
        seen: set = set()

        for m in ITEM_RE.finditer(text):
            name = m.group(2).strip().rstrip('.')
            dates_blob = m.group(3)
            dm = DATE_RE.search(dates_blob)
            if not dm:
                continue
            sm, sd, em, ed = dm.groups()
            if sm not in MONTHS:
                continue
            try:
                start = datetime(year, MONTHS[sm], int(sd))
                end = datetime(year, MONTHS[em], int(ed)) if (em and ed) else start
            except (ValueError, KeyError):
                continue
            if end < start:
                continue

            cur = start
            while cur <= end:
                if cur.weekday() < 5:  # skip weekends; page says "* The market will close on weekends"
                    iso = cur.strftime('%Y-%m-%d')
                    if iso not in seen:
                        seen.add(iso)
                        holidays.append(HolidayEntry(
                            date=iso,
                            name=name,
                            status="closed",
                            source_url=self.source_url,
                        ))
                cur += timedelta(days=1)

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Shenzhen Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch SZSE page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XSHE")

        data = ExchangeData(
            code="XSHE",
            mic="XSHE",
            name=self.name,
            timezone="Asia/Shanghai",
            regular_open="09:30",
            regular_close="15:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="CNY",
            country="China",
            city="Shenzhen"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class ViennaFetcher(PDFFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Vienna Stock Exchange (XWBO) holidays.

    Verified live 2026-08-31: wienerborse.at publishes a real, clean,
    single-page PDF with a predictable 2-column-per-row layout -- NOT
    scrambled like XIST's multi-table, multi-column document. Fetched and
    manually verified the extraction order matches the visual layout.

    CRITICAL SEMANTIC TRAP, confirmed by reading the actual PDF content:
    the left column is "Stock exchange holidays" (real closures); the RIGHT
    column is "Additional holiday trading days" -- days the exchange stays
    OPEN despite being Austrian public holidays (Epiphany, Ascension Day,
    Whit Monday, Corpus Christi, Immaculate Conception). This is the
    opposite of what "holiday" might suggest. This parser only keeps the
    FIRST date/name pair per line (left column); any additional pairs on
    the same line (right column) are discarded, not treated as closures.

    KNOWN LIMITATION: single year only (2026), PDF URL is year-specific,
    same annual-update pattern as XDFM/XBUD.
    """

    LINE_ENTRY_RE = re.compile(
        r'([A-Z][a-z]),\s*(\d{1,2})\s+([A-Za-z]+)\s+(.+?)(?=\s+[A-Z][a-z],\s*\d{1,2}\s+[A-Za-z]+|$)'
    )
    # Only these month names are valid -- guards against accidentally
    # matching part of a holiday name as a "month"
    MONTHS = {"January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December"}

    def __init__(self):
        super().__init__(
            mic="XWBO",
            name="Vienna Stock Exchange",
            source_url="https://www.wienerborse.at/uploads/u/cms/files/trading/stock-exchange-holidays-2026-en.pdf",
            rate_limit=2.0
        )

    def parse_html(self, text: str) -> List[HolidayEntry]:
        """Parses PDF-extracted text (see PDFFetcher). Keeps only the
        left-column ("Stock exchange holidays") entry per line."""
        if not text:
            return []

        # Find the year this schedule covers, from the page's own heading
        year_match = re.search(r'Vienna Stock Exchange\s+(\d{4})', text)
        if not year_match:
            return []
        year = int(year_match.group(1))

        holidays = []
        for line in text.splitlines():
            line = line.strip()
            if not line or 'holiday' in line.lower()[:30]:
                # skip section header lines like "Stock exchange holidays..."
                if line.lower().startswith(('stock exchange holidays', 'additional holiday')):
                    continue

            matches = list(self.LINE_ENTRY_RE.finditer(line))
            if not matches:
                continue

            # Only the FIRST match per line (left column = real closures)
            first = matches[0]
            _, day, month_name, name = first.groups()
            if month_name not in self.MONTHS:
                continue

            try:
                date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
            except ValueError:
                continue

            holidays.append(HolidayEntry(
                date=date_obj.strftime('%Y-%m-%d'),
                name=name.strip(),
                status="closed",
                source_url=self.source_url,
                note="Parsed from a 2-column PDF -- only the 'Stock exchange holidays' (real closure) column is used; the 'Additional holiday trading days' column (exchange stays OPEN) is deliberately discarded"
            ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Vienna Stock Exchange holiday calendar"""
        pdf_bytes = self._make_binary_request()
        if not pdf_bytes:
            raise FetchError("Failed to fetch Vienna Stock Exchange PDF")

        text = self._extract_pdf_text(pdf_bytes)
        holidays = self.parse_html(text)
        if not holidays:
            raise ParseError("No holidays found for XWBO")

        data = ExchangeData(
            code="XWBO",
            mic="XWBO",
            name=self.name,
            timezone="Europe/Vienna",
            regular_open="09:00",
            regular_close="17:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="EUR",
            country="Austria",
            city="Vienna"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class WarsawFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Warsaw Stock Exchange (XWAR) holidays.

    Verified live 2026-08-31: gpw.pl/session-details is real, static HTML
    with per-year tables (2025, 2026, 2027 all present at verification
    time). Format is "Weekday | Day Month" per row, grouped under a "##
    YYYY" heading -- no holiday names given, same generic-label situation
    as XMAD and HKEX.

    FIXED (live health check regression, root cause confirmed via
    web_fetch against the live page): the "2027" section's table has an
    extra trailing row reading "Thursday 1 January" -- but 1 January 2027
    is actually a FRIDAY (the 2027 section's own first row, correctly,
    reads "Friday 1 January"). Checked directly: 1 January falls on a
    Thursday in 2026, not 2027 or 2028. This trailing row appears to be a
    template artifact on GPW's side (possibly a leftover "next year
    preview" fragment), not a real second holiday. Since the fetcher
    previously assigned every row within a year-section to that section's
    year unconditionally, this produced a real 2026 date ("2026-01-01",
    already correctly captured from the "2026" section) ALSO re-emitted as
    "2027-01-01" (the wrong year for a Thursday-Jan-1 row), which is a
    corrupted date, not merely a duplicate -- reusing the ASX-style "just
    deduplicate" fix alone would have kept the row under the wrong year
    instead of dropping the wrong data. Fixed by validating each row's own
    weekday against its assigned section year (day-of-week computed from
    the parsed date); rows that don't match are skipped and logged rather
    than guessed at, since there's no reliable way to know what year a
    mismatched row was actually meant for.

    Also added defensive de-duplication (merge same-date entries) as a
    safety net per project policy of not weakening
    ExchangeData.validate()'s duplicate-date check for one fetcher -- see
    ASXFetcher (XASX) and ColomboFetcher (XCOL) for precedent. With the
    root-cause weekday validation above this shouldn't currently trigger,
    but protects against a future page change reintroducing genuine
    same-date duplicates from separate, both-correct sections (e.g. if a
    real holiday is ever listed identically in two adjacent year tables).
    """

    YEAR_HEADING_RE = re.compile(r'^(20\d{2})$')
    MONTHS = ["January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"]

    def __init__(self):
        super().__init__(
            mic="XWAR",
            name="Warsaw Stock Exchange",
            source_url="https://www.gpw.pl/session-details",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []
        current_year = None
        skipped_mismatches = 0

        for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'table']):
            if element.name in ('h1', 'h2', 'h3', 'h4'):
                text = element.get_text(strip=True)
                year_match = self.YEAR_HEADING_RE.match(text)
                if year_match:
                    current_year = int(year_match.group(1))
                continue

            if current_year is None:
                continue

            for row in element.find_all('tr'):
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue

                weekday_text = cells[0].get_text(strip=True)
                date_text = cells[1].get_text(strip=True)
                if not date_text:
                    continue

                parts = date_text.split()
                if len(parts) != 2 or parts[1] not in self.MONTHS:
                    continue
                day, month_name = parts

                try:
                    date_obj = datetime.strptime(f"{month_name} {day} {current_year}", "%B %d %Y")
                except ValueError:
                    continue

                # Validate this row's own weekday against the year it was
                # found under. A mismatch means the row doesn't actually
                # belong to this section's year (confirmed root cause: a
                # stray "Thursday 1 January" row inside the "2027" section
                # that is really 2026's New Year's Day) -- skip rather than
                # guess which year it was meant for.
                if weekday_text and date_obj.strftime('%A') != weekday_text:
                    skipped_mismatches += 1
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name="Warsaw Stock Exchange Holiday",
                    status="closed",
                    source_url=self.source_url,
                    note="Source page gives no holiday name -- generic label used"
                ))

        if skipped_mismatches:
            logger.warning(
                f"XWAR: skipped {skipped_mismatches} row(s) whose stated weekday "
                f"didn't match their section's year -- likely a page template artifact"
            )

        # Defensive de-duplication safety net -- see class docstring.
        seen = set()
        deduped = []
        for h in holidays:
            if h.date not in seen:
                seen.add(h.date)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Warsaw Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch GPW page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XWAR")

        data = ExchangeData(
            code="XWAR",
            mic="XWAR",
            name=self.name,
            timezone="Europe/Warsaw",
            regular_open="09:00",
            regular_close="17:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="PLN",
            country="Poland",
            city="Warsaw"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class PragueFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Prague Stock Exchange (XPRA) holidays.

    Verified live 2026-08-31: pse.cz/en/trading/trading-information/
    trading-calendar is real, static HTML -- the cleanest source found in
    this round. Real holiday names, multi-year (2025 and 2026 both present
    at verification time), format "D. Mon YYYY HolidayName" per entry
    grouped under a "#### YYYY Non-business days:" heading.
    """

    YEAR_HEADING_RE = re.compile(r'(20\d{2})\s+Non-business days')
    ENTRY_RE = re.compile(
        r'(\d{1,2})\.\s*([A-Z][a-z]{2})\s*\n?\s*(\d{4})\s*\n?\s*(.+)'
    )

    def __init__(self):
        super().__init__(
            mic="XPRA",
            name="Prague Stock Exchange",
            source_url="https://www.pse.cz/en/trading/trading-information/trading-calendar",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        page_text = soup.get_text("\n", strip=True)

        holidays = []
        # Split into per-year sections using the "#### YYYY Non-business
        # days:" markers, then find "D. Mon\nYYYY\nName" entries within
        # each section.
        year_sections = re.split(r'(\d{4})\s+Non-business days:', page_text)
        # re.split with a capturing group interleaves: [pre, year1, section1, year2, section2, ...]
        for i in range(1, len(year_sections), 2):
            year = int(year_sections[i])
            section = year_sections[i + 1] if i + 1 < len(year_sections) else ""
            # Stop at the "Download" section which follows the last year
            section = section.split('#### Download')[0]

            for match in self.ENTRY_RE.finditer(section):
                day, month_abbr, entry_year, name = match.groups()
                if int(entry_year) != year:
                    continue  # sanity check -- entry's own year should match section
                try:
                    date_obj = datetime.strptime(f"{month_abbr} {day} {year}", "%b %d %Y")
                except ValueError:
                    continue

                clean_name = name.strip().split('\n')[0].strip()
                if not clean_name:
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=clean_name,
                    status="closed",
                    source_url=self.source_url
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Prague Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch PSE page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XPRA")

        data = ExchangeData(
            code="XPRA",
            mic="XPRA",
            name=self.name,
            timezone="Europe/Prague",
            regular_open="09:00",
            regular_close="16:20",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="CZK",
            country="Czech Republic",
            city="Prague"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class BudapestFetcher(PDFFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Budapest Stock Exchange (XBUD) holidays.

    Verified live 2026-08-31: bse.hu publishes an annual holiday resolution
    as a real, clean, single-column PDF (Resolution No. 380/2025). Format:
    "D Month Weekday HolidayName" per line, under a "YYYY" heading.

    NOTE: the resolution also lists specific Saturdays "declared business
    days in Hungary" that are nonetheless non-trading days for the
    exchange. These are deliberately NOT parsed as separate entries --
    they fall on Saturdays, already covered by weekend_days, so adding them
    explicitly would be redundant (and parsing free-form "10 January, 8
    August, 12 December" text reliably is not worth the risk for entries
    that don't add new information).

    KNOWN LIMITATION: single year only (2026), PDF URL is year-specific,
    same annual-update pattern as XDFM/XWBO.
    """

    ENTRY_RE = re.compile(
        r'(\d{1,2})\s+([A-Z][a-z]+)\s+([A-Z][a-z]+)\s+(.+)'
    )
    MONTHS = {"January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December"}

    def __init__(self):
        super().__init__(
            mic="XBUD",
            name="Budapest Stock Exchange",
            source_url="https://www.bse.hu/pfile/file?path=/site/Angol/Documents/Products_And_Services/trading-information/trading-holidays-2026",
            rate_limit=2.0
        )

    def parse_html(self, text: str) -> List[HolidayEntry]:
        """Parses PDF-extracted text (see PDFFetcher)."""
        if not text:
            return []

        year_match = re.search(r'shall be trading holidays in (\d{4})', text)
        if not year_match:
            return []
        year = int(year_match.group(1))

        holidays = []
        for line in text.splitlines():
            line = line.strip()
            match = self.ENTRY_RE.match(line)
            if not match:
                continue

            day, month_name, weekday_word, name = match.groups()
            if month_name not in self.MONTHS:
                continue

            try:
                date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
            except ValueError:
                continue

            holidays.append(HolidayEntry(
                date=date_obj.strftime('%Y-%m-%d'),
                name=name.strip(),
                status="closed",
                source_url=self.source_url
            ))

        # v2.9.3 appended Monday substitutes for weekend state holidays,
        # on the belief that Hungarian labour law grants them. It does not
        # (v2.23.13): the Labour Code gives no substitute day for a holiday
        # on a weekend, and BSE's resolution is the complete list of its
        # trading holidays. _observed_substitutes now returns nothing.
        holidays.extend(self._observed_substitutes(year))

        return holidays


    # Hungarian state holidays that fall on a weekend are not moved:
    # the Labour Code gives no substitute day, and BSE's resolution lists
    # every trading holiday (v2.23.13; 14 March 2025, 16 March 2026 and
    # 28 December 2026 are trading days). Empty on purpose, kept so the
    # method and its tests keep their v2.9.3 names.
    _WEEKEND_SUBSTITUTES: List[tuple] = []

    def _observed_substitutes(self, year: int) -> List[HolidayEntry]:
        """No substitutes: Hungarian law gives none for a weekend holiday
        and BSE's resolution already enumerates every closed day."""
        out: List[HolidayEntry] = []
        for month, day, name in self._WEEKEND_SUBSTITUTES:
            try:
                d = datetime(year, month, day)
            except ValueError:
                continue
            if d.weekday() < 5:
                continue
            offset = 2 if d.weekday() == 5 else 1  # Sat->Mon, Sun->Mon
            monday = d + timedelta(days=offset)
            out.append(HolidayEntry(
                date=monday.strftime("%Y-%m-%d"),
                name=name,
                status="closed",
                source_url=self.source_url,
            ))
        return out

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Budapest Stock Exchange holiday calendar"""
        pdf_bytes = self._make_binary_request()
        if not pdf_bytes:
            raise FetchError("Failed to fetch Budapest Stock Exchange PDF")

        text = self._extract_pdf_text(pdf_bytes)
        holidays = self.parse_html(text)
        if not holidays:
            raise ParseError("No holidays found for XBUD")

        data = ExchangeData(
            code="XBUD",
            mic="XBUD",
            name=self.name,
            timezone="Europe/Budapest",
            regular_open="09:00",
            regular_close="17:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="HUF",
            country="Hungary",
            city="Budapest"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class NasdaqNordicFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Shared fetcher for Nasdaq Nordic markets (XSTO Stockholm, XHEL Helsinki,
    XCSE Copenhagen, XICE Iceland).

    Verified live 2026-08-31: nasdaq.com/european-market-activity/
    trading-hours is real, static, server-rendered HTML (Drupal-based) with
    an "Exchange Holiday Schedule" table per year (2024, 2025, 2026 all
    present at verification time), one row per market, listing "Closed"
    dates and "Half trading days" dates as semicolon-separated "Mon D, YYYY"
    lists directly in the cell text -- no per-row-per-date table structure
    needed, unlike most other fetchers in this codebase.

    NOTE: this same page also lists a "Norway" row with its own holiday
    data. Deliberately NOT used for XOSL here -- Oslo is already covered by
    EuronextOsloFetcher (built in Tier 4, sourced from euronext.com). Using
    two different sources for the same MIC risks silent disagreement between
    them; keeping one source of truth per MIC. If this Nordic page's Norway
    data and Euronext's Oslo data ever need cross-checking, that's a
    deliberate follow-up, not something this fetcher does automatically.

    Uses the "Equity/Equity derivatives" column, not "Fixed Income" --
    consistent with every other equities-focused fetcher in this registry.
    """

    MARKET_ROW = {
        "XSTO": "Stockholm",
        "XHEL": "Helsinki",
        "XCSE": "Copenhagen",
        "XICE": "Iceland",
    }
    TIMEZONE = {
        "XSTO": "Europe/Stockholm",
        "XHEL": "Europe/Helsinki",
        "XCSE": "Europe/Copenhagen",
        "XICE": "Atlantic/Reykjavik",
    }
    CURRENCY = {"XSTO": "SEK", "XHEL": "EUR", "XCSE": "DKK", "XICE": "ISK"}
    COUNTRY = {"XSTO": "Sweden", "XHEL": "Finland", "XCSE": "Denmark", "XICE": "Iceland"}
    CITY = {"XSTO": "Stockholm", "XHEL": "Helsinki", "XCSE": "Copenhagen", "XICE": "Reykjavik"}
    REGULAR_OPEN = {"XSTO": "09:00", "XHEL": "10:00", "XCSE": "09:00", "XICE": "09:30"}
    REGULAR_CLOSE = {"XSTO": "17:30", "XHEL": "18:30", "XCSE": "17:00", "XICE": "15:30"}

    YEAR_HEADING_RE = re.compile(r'Exchange Holiday Schedule\s+(\d{4})')
    DATE_RE = re.compile(r'([A-Z][a-z]{2})\s+(\d{1,2}),\s+(\d{4})')

    def __init__(self, mic: str, name: str):
        if mic not in self.MARKET_ROW:
            raise ValueError(f"NasdaqNordicFetcher does not support MIC {mic}")
        ExchangeFetcher.__init__(
            self,
            mic=mic,
            name=name,
            source_url="https://www.nasdaq.com/european-market-activity/trading-hours",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        """Return only the holidays; the tuple-returning variant is ``parse_calendar()``."""
        return self.parse_calendar(html)[0]

    def parse_calendar(self, html: str) -> Tuple[List[HolidayEntry], List[HolidayEntry]]:
        """Returns (holidays, early_closes)"""
        if not html:
            return [], []

        soup = BeautifulSoup(html, 'html.parser')
        market_name = self.MARKET_ROW[self.mic]
        holidays, early_closes = [], []

        # Walk headings and tables in document order, tracking the current
        # year section, same pattern used elsewhere in this codebase.
        current_year = None
        for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'table']):
            if element.name in ('h1', 'h2', 'h3', 'h4'):
                text = element.get_text(strip=True)
                year_match = self.YEAR_HEADING_RE.search(text)
                if year_match:
                    current_year = int(year_match.group(1))
                continue

            if current_year is None:
                continue

            rows = element.find_all('tr')
            for row in rows:
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue
                row_label = cells[0].get_text(strip=True)
                if row_label != market_name:
                    continue

                # Second cell = "Equity/Equity derivatives" column
                cell_text = cells[1].get_text(" ", strip=True)

                # Split into "Closed" section and "Half trading days" section
                half_day_split = re.split(r'Half trading days?:', cell_text)
                closed_text = half_day_split[0]
                half_day_text = half_day_split[1] if len(half_day_split) > 1 else ""

                for month_abbr, day, year in self.DATE_RE.findall(closed_text):
                    try:
                        date_obj = datetime.strptime(f"{month_abbr} {day} {year}", "%b %d %Y")
                    except ValueError:
                        continue
                    holidays.append(HolidayEntry(
                        date=date_obj.strftime('%Y-%m-%d'),
                        name=f"{market_name} Exchange Holiday",
                        status="closed",
                        source_url=self.source_url,
                        note="Source gives a combined closure-date list per market, not individually named holidays"
                    ))

                for month_abbr, day, year in self.DATE_RE.findall(half_day_text):
                    try:
                        date_obj = datetime.strptime(f"{month_abbr} {day} {year}", "%b %d %Y")
                    except ValueError:
                        continue
                    early_closes.append(HolidayEntry(
                        date=date_obj.strftime('%Y-%m-%d'),
                        name=f"{market_name} Half Trading Day",
                        status="early_close",
                        source_url=self.source_url
                    ))

        # De-duplicate (the market row can legitimately appear in more than
        # one table on the page)
        def dedupe(entries):
            seen = set()
            out = []
            for e in entries:
                key = (e.date, e.status)
                if key not in seen:
                    seen.add(key)
                    out.append(e)
            return out

        return dedupe(holidays), dedupe(early_closes)

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Nasdaq Nordic holiday calendar for this fetcher's market"""
        html = self._make_request()
        if not html:
            raise FetchError(f"Failed to fetch Nasdaq Nordic page for {self.mic}")

        holidays, early_closes = self.parse_calendar(html)
        if not holidays:
            raise ParseError(f"No holidays found for {self.mic}")

        data = ExchangeData(
            code=self.mic,
            mic=self.mic,
            name=self.name,
            timezone=self.TIMEZONE[self.mic],
            regular_open=self.REGULAR_OPEN[self.mic],
            regular_close=self.REGULAR_CLOSE[self.mic],
            holidays=holidays,
            early_closes=early_closes,
            source_urls=[self.source_url],
            currency=self.CURRENCY[self.mic],
            country=self.COUNTRY[self.mic],
            city=self.CITY[self.mic]
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class StockholmFetcher(NasdaqNordicFetcher):
    def __init__(self):
        super().__init__(mic="XSTO", name="Nasdaq Stockholm")


class HelsinkiFetcher(NasdaqNordicFetcher):
    def __init__(self):
        super().__init__(mic="XHEL", name="Nasdaq Helsinki")


class CopenhagenFetcher(NasdaqNordicFetcher):
    def __init__(self):
        super().__init__(mic="XCSE", name="Nasdaq Copenhagen")


class IcelandFetcher(NasdaqNordicFetcher):
    def __init__(self):
        super().__init__(mic="XICE", name="Nasdaq Iceland")


class NasdaqBalticFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Shared fetcher for Nasdaq Baltic markets (XTAL Tallinn, XRIS Riga,
    XLIT Vilnius).

    Verified live 2026-08-31: nasdaqbaltic.com/statistics/en/calendar?holidays=1
    is real, static, server-rendered HTML with a single "Trading holidays"
    table covering all three Baltic markets, one row per event: "Period |
    Event | Market". The Market column contains space-separated short codes
    (TLN/RIG/VLN) indicating which market(s) close that day -- a market can
    appear alone (market-specific holiday) or with others (shared holiday).

    Format quirk confirmed in the real data: at least one row has TWO dates
    in the Period cell on one line ("24.12.2026   25.12.2026") for a single
    event -- both dates apply to that row's markets. Handled by extracting
    ALL DD.MM.YYYY dates found in the period cell, not just the first.

    No holiday names given -- only "Trading holiday" as a generic event
    type -- so entries are labeled generically, same situation as XMAD/XWAR.
    """

    MARKET_CODE = {"XTAL": "TLN", "XRIS": "RIG", "XLIT": "VLN"}
    TIMEZONE = {"XTAL": "Europe/Tallinn", "XRIS": "Europe/Riga", "XLIT": "Europe/Vilnius"}
    CURRENCY = {"XTAL": "EUR", "XRIS": "EUR", "XLIT": "EUR"}
    COUNTRY = {"XTAL": "Estonia", "XRIS": "Latvia", "XLIT": "Lithuania"}
    CITY = {"XTAL": "Tallinn", "XRIS": "Riga", "XLIT": "Vilnius"}

    DATE_RE = re.compile(r'(\d{2})\.(\d{2})\.(\d{4})')

    def __init__(self, mic: str, name: str):
        if mic not in self.MARKET_CODE:
            raise ValueError(f"NasdaqBalticFetcher does not support MIC {mic}")
        ExchangeFetcher.__init__(
            self,
            mic=mic,
            name=name,
            source_url="https://nasdaqbaltic.com/statistics/en/calendar?holidays=1",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        market_code = self.MARKET_CODE[self.mic]
        holidays = []

        tables = soup.find_all('table')
        for table in tables:
            header_row = table.find('tr')
            if not header_row:
                continue
            headers = [c.get_text(strip=True) for c in header_row.find_all(['th', 'td'])]
            if 'Market' not in headers or 'Period' not in headers:
                continue  # not the holidays table

            for row in table.find_all('tr')[1:]:
                cells = row.find_all(['td', 'th'])
                if len(cells) < 3:
                    continue

                period_text = cells[0].get_text(" ", strip=True)
                market_text = cells[-2].get_text(strip=True) if len(cells) >= 4 else cells[2].get_text(strip=True)

                markets = market_text.split()
                if market_code not in markets:
                    continue  # this holiday doesn't apply to our market

                for day, month, year in self.DATE_RE.findall(period_text):
                    try:
                        date_obj = datetime.strptime(f"{day}.{month}.{year}", "%d.%m.%Y")
                    except ValueError:
                        continue
                    holidays.append(HolidayEntry(
                        date=date_obj.strftime('%Y-%m-%d'),
                        name=f"{self.name} Trading Holiday",
                        status="closed",
                        source_url=self.source_url,
                        note="Source gives no specific holiday name, only 'Trading holiday' as a generic event type"
                    ))

        # De-duplicate
        seen = set()
        deduped = []
        for h in holidays:
            if h.date not in seen:
                seen.add(h.date)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Nasdaq Baltic holiday calendar for this fetcher's market"""
        html = self._make_request()
        if not html:
            raise FetchError(f"Failed to fetch Nasdaq Baltic page for {self.mic}")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError(f"No holidays found for {self.mic}")

        data = ExchangeData(
            code=self.mic,
            mic=self.mic,
            name=self.name,
            timezone=self.TIMEZONE[self.mic],
            regular_open="10:00",
            regular_close="16:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency=self.CURRENCY[self.mic],
            country=self.COUNTRY[self.mic],
            city=self.CITY[self.mic]
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class TallinnFetcher(NasdaqBalticFetcher):
    def __init__(self):
        super().__init__(mic="XTAL", name="Nasdaq Tallinn")


class RigaFetcher(NasdaqBalticFetcher):
    def __init__(self):
        super().__init__(mic="XRIS", name="Nasdaq Riga")


class VilniusFetcher(NasdaqBalticFetcher):
    def __init__(self):
        super().__init__(mic="XLIT", name="Nasdaq Vilnius")


class HKEXFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Hong Kong Exchanges and Clearing (XHKG) holidays.

    UNBLOCKED 2026-08-27. Previously blocked (see BLOCKED.md) because
    hkex.com.hk/News/HKEX-Calendar is a JS-rendered widget with no data in
    the raw HTML. Further investigation found a DIFFERENT, real, static,
    CSV-published source on the same domain: HKEX's own "Trading Hour,
    Trading and Settlement Calendar" page for Stock Connect links directly
    to CSV files, e.g.
    hkex.com.hk/-/media/.../Trading-Hour,-Trading-and-Settlement-Calendar/2026-Calendar_csv_e.csv
    -- verified live 2026-08-27, fetchable, real CSV content, not
    JS-rendered, not bot-walled the way the marketing calendar page is.

    IMPORTANT: this CSV is the *Stock Connect* trading calendar, which
    covers Hong Kong, Shanghai & Shenzhen, and Northbound/Southbound trading
    status all in one file -- Stock Connect can be "Closed" on a day when
    Hong Kong itself is actually open (e.g. when only the mainland side is
    on holiday). This fetcher deliberately reads ONLY the "Hong Kong" column
    (marked "Holiday" or "Half Day"), not the Stock Connect / mainland
    columns, so it reflects HKEX's own local market status rather than
    Stock Connect's combined trading-window status. Getting this column
    selection wrong would silently produce a mainland-flavored calendar
    mislabeled as XHKG's own.

    KNOWN LIMITATION: like the NYSE/SSE/SZSE sources, this CSV's URL is
    year-specific and not permanently stable (compare the 2025 and 2026
    files, which follow a "{year}-Calendar_csv_e.csv" naming convention that
    isn't guaranteed to hold in future years). fetch() tries the current
    year first, then the next year, since HKEX has historically published
    the following year's calendar in December -- but this fetcher will need
    a source_url update once naming drifts or a year fails to resolve via
    that pattern.

    FIXED (live health check regression): the live check reported 404 on
    both the 2026 and 2027 CSV URLs. Investigated via web_fetch (a real
    browser-like fetch, not the `requests` library this fetcher normally
    uses) against the exact same URL and confirmed the 2026 CSV is real,
    unchanged, still has the "Hong Kong" column, and returns real 2026 data
    -- the source page itself (last updated 22 Dec 2025) also confirms only
    2025 and 2026 CSVs currently exist, which is expected (2027 not
    published yet) and already handled gracefully by trying both years and
    only failing if BOTH come back empty. This means the URL pattern and
    column name are NOT the problem. The most likely explanation, given
    this project's own prior experience with NYSE's WAF blocking plain
    `requests` traffic while browser-like fetches succeeded: HKEX's CDN is
    very likely blocking or mis-serving requests based on the base class's
    generic, self-identifying User-Agent string
    ("ExchangeCalendarRegistry/1.0"), which is an easy bot-detection
    signature. This fetcher now overrides `_make_request` with a more
    realistic, full browser-like header set (Accept, Accept-Language,
    Referer pointing at the actual calendar page) scoped to HKEXFetcher
    only -- NOT a change to the shared base class, since that would affect
    every other fetcher without each one being individually re-verified.
    IMPORTANT CAVEAT, stated plainly: this could not be verified end-to-end
    from this environment, since the sandbox used for verification cannot
    make live `requests` calls to hkex.com.hk at all (network egress
    restriction unrelated to HKEX itself) -- this is a defensible, best-
    effort mitigation based on the confirmed-working URL/data and this
    project's established bot-detection pattern, not a confirmed fix. If
    the live check still fails after this change, the CDN block is likely
    stronger than a header fix can address (e.g. TLS fingerprinting or
    IP-based blocking), and this exchange should be escalated toward
    BLOCKED rather than re-patched again.
    """

    BASE_PAGE_TEMPLATE = (
        "https://www.hkex.com.hk/-/media/HKEX-Market/Mutual-Market/Stock-Connect/"
        "Reference-Materials/Trading-Hour,-Trading-and-Settlement-Calendar/"
        "{year}-Calendar_csv_e.csv"
    )
    REFERER = (
        "https://www.hkex.com.hk/Mutual-Market/Stock-Connect/Reference-Materials/"
        "Trading-Hour,-Trading-and-Settlement-Calendar?sc_lang=en"
    )

    def __init__(self):
        current_year = datetime.now().year
        # Default source_url used for _make_request/robots.txt purposes;
        # fetch() overrides this per-attempt when trying multiple years.
        super().__init__(
            mic="XHKG",
            name="Hong Kong Exchanges and Clearing",
            source_url=self.BASE_PAGE_TEMPLATE.format(year=current_year),
            rate_limit=2.0
        )

    def _make_request(self) -> Optional[str]:
        """
        Override of the base class's _make_request with a fuller,
        browser-like header set -- see the "FIXED" note in the class
        docstring for why. Still goes through the same robots.txt check and
        rate limiter as the base implementation, just with different
        headers on the actual GET.
        """
        import requests

        if not self._check_robots_allowed():
            logger.error(
                f"robots.txt disallows fetching {self.source_url} for {self.mic}"
            )
            return None

        self.rate_limiter.wait_if_needed(self.mic)

        try:
            response = requests.get(
                self.source_url,
                timeout=30,
                headers={
                    'User-Agent': (
                        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                        '(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36'
                    ),
                    'Accept': 'text/csv,text/plain,*/*',
                    'Accept-Language': 'en-US,en;q=0.9',
                    'Referer': self.REFERER,
                }
            )
            response.raise_for_status()
            self.rate_limiter.mark_request(self.mic)
            self._record_manifest(response.content, status='ok')
            return response.text
        except requests.exceptions.Timeout:
            logger.error(f"Timeout fetching {self.mic}")
            return None
        except requests.exceptions.ConnectionError:
            logger.error(f"Connection error fetching {self.mic}")
            return None
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error fetching {self.mic}: {e}")
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"Request error fetching {self.mic}: {e}")
            return None

    def parse_html(self, csv_text: str) -> List[HolidayEntry]:
        """
        Despite the name (kept for interface consistency with the abstract
        base class), this parses CSV text, not HTML -- HKEX publishes this
        source as a CSV, not a table on a page.
        """
        if not csv_text:
            return []

        # Strip a UTF-8 BOM if present (the live file has one)
        csv_text = csv_text.lstrip("\ufeff")

        reader = csv.DictReader(csv_text.splitlines())
        if reader.fieldnames is None or "Hong Kong" not in reader.fieldnames:
            logger.warning("HKEX CSV: 'Hong Kong' column not found -- format may have changed")
            return []

        holidays = []
        for row in reader:
            date_str = (row.get("Date") or "").strip()
            hk_status = (row.get("Hong Kong") or "").strip()
            if not date_str or not hk_status:
                continue

            if not re.match(r'^\d{4}-\d{2}-\d{2}$', date_str):
                continue

            if hk_status.lower() == "holiday":
                holidays.append(HolidayEntry(
                    date=date_str,
                    name="Hong Kong Public Holiday",
                    status="closed",
                    source_url=self.source_url,
                    note="From the 'Hong Kong' column of HKEX's Stock Connect trading calendar CSV, not the Stock Connect/mainland columns -- reflects HKEX's own local closure, not combined Stock Connect trading status. Specific holiday name not provided by this source."
                ))
            elif hk_status.lower() == "half day":
                holidays.append(HolidayEntry(
                    date=date_str,
                    name="Hong Kong Half Trading Day",
                    status="early_close",
                    source_url=self.source_url,
                    note="From the 'Hong Kong' column of HKEX's Stock Connect trading calendar CSV -- reflects HKEX's own local status."
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """
        Fetch HKEX holiday calendar. Tries the current year's CSV first,
        then next year's, since HKEX has historically published next year's
        file in December of the prior year (the 2026 file was already live
        when checked in August 2026).
        """
        current_year = datetime.now().year
        all_holidays = []
        tried_urls = []

        for year in (current_year, current_year + 1):
            url = self.BASE_PAGE_TEMPLATE.format(year=year)
            self.source_url = url
            tried_urls.append(url)
            csv_text = self._make_request()
            if not csv_text:
                continue
            year_holidays = self.parse_html(csv_text)
            all_holidays.extend(year_holidays)

        if not all_holidays:
            raise FetchError(f"Failed to fetch HKEX calendar from any of: {tried_urls}")

        # Restore the base source_url (current year) for the ExchangeData
        # record and de-duplicate in case both fetches overlapped
        self.source_url = self.BASE_PAGE_TEMPLATE.format(year=current_year)
        seen = set()
        deduped = []
        for h in all_holidays:
            if h.date not in seen:
                seen.add(h.date)
                deduped.append(h)

        data = ExchangeData(
            code="XHKG",
            mic="XHKG",
            name=self.name,
            timezone="Asia/Hong_Kong",
            regular_open="09:30",
            regular_close="16:00",
            holidays=deduped,
            source_urls=list(dict.fromkeys(tried_urls)),
            currency="HKD",
            country="Hong Kong",
            city="Hong Kong"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class TSXFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Toronto Stock Exchange (XTSE) holidays.

    Verified live 2026-08-27: tsx.com/en/trading/calendars-and-trading-hours/calendar
    is real, static, server-rendered HTML -- an accordion of year sections,
    each containing a "Canadian Holidays" list (real TSX closures) and a
    separate "U.S. Holidays" list (settlement-schedule notices for
    USD-denominated issues, NOT actual TSX trading closures). Only the
    "Canadian Holidays" list is parsed; the "U.S. Holidays" heading and its
    items are deliberately skipped.

    Format per item: "Holiday Name - Weekday, Month Day, Year", e.g.
    "New Year's Day - Thursday, January 1, 2026". Early closes are marked
    with a trailing "*" (e.g. "Christmas Eve - Thursday, December 24, 2026*"),
    footnoted elsewhere on the page as "Closing at 1:00 PM (TSX/TSXV)".
    The date string already includes the year, so no separate year-heading
    lookup is needed -- and the page covers multiple years (2025 and 2026
    both present at verification time), unlike XMAD's single-year page.
    """

    ITEM_RE = re.compile(
        r'^(.+?)\s*-\s*\w+,\s*([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})(\*?)\s*$'
    )

    def __init__(self):
        super().__init__(
            mic="XTSE",
            name="Toronto Stock Exchange",
            source_url="https://www.tsx.com/en/trading/calendars-and-trading-hours/calendar",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        # Walk headings and list items in document order, tracking whether
        # we're currently inside a "Canadian Holidays" section (parse) or a
        # "U.S. Holidays" section (skip) or neither.
        in_canadian_section = False
        for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'li']):
            if element.name in ('h1', 'h2', 'h3', 'h4'):
                heading_text = element.get_text(strip=True)
                if 'canadian holiday' in heading_text.lower():
                    in_canadian_section = True
                elif 'u.s. holiday' in heading_text.lower() or 'us holiday' in heading_text.lower():
                    in_canadian_section = False
                # Any other heading (e.g. a new year's "20XX Stock Market
                # Holidays" outer heading) doesn't change section state on
                # its own; the next explicit Canadian/U.S. subheading will.
                continue

            if not in_canadian_section:
                continue

            item_text = element.get_text(" ", strip=True)
            match = self.ITEM_RE.match(item_text)
            if not match:
                continue

            name, month_name, day, year, star = match.groups()
            try:
                date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
            except ValueError:
                continue

            if star:
                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name.strip(),
                    status="early_close",
                    source_url=self.source_url,
                    note="Early close (see TSX page for exact closing time by venue)"
                ))
            else:
                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name.strip(),
                    status="closed",
                    source_url=self.source_url
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch TSX holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch TSX page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XTSE")

        data = ExchangeData(
            code="XTSE",
            mic="XTSE",
            name=self.name,
            timezone="America/Toronto",
            regular_open="09:30",
            regular_close="16:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="CAD",
            country="Canada",
            city="Toronto"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class BMEMadridFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for BME/Bolsa de Madrid (XMAD) holidays.

    Verified live 2026-08-27: bolsasymercados.es/en/bme-exchange/trading/
    trading-calendar.html is real, static, server-rendered HTML.

    TWO DOCUMENTED LIMITATIONS, by design of the source page itself (not
    fixable by better parsing):

    1. NO HOLIDAY NAMES GIVEN. The page lists only ordinal-day/weekday pairs
       ("1st of January", "Thursday") with zero holiday names attached --
       unlike every other Tier 1/2 fetcher in this codebase. Rather than
       guess ("1st of January" is almost certainly New Year's Day, but this
       fetcher does not assume that), entries are labeled generically
       ("BME Non-Trading Day" / "BME Early Trading Close"), matching the
       precedent set by HKEXFetcher for its unnamed CSV source.

    2. ONLY THE YEARS BME HAS SET. Until November 2026 the page said "BME...
       has set the trading calendar for 2026" and listed that year only. On
       2026-11-29 (4e2.1) it said "has set the trading calendar." with no
       year, followed by "2026 Trading Calendar" and "2027 Trading Calendar"
       headings. There is no multi-year table like NYSE, XETR, or the Saudi
       Exchange page; next year's dates appear only once BME publishes them.
       The class keeps `current_year_only = True` (no code reads it; the
       docs in docs/FETCHERS.md describe it).

    Full closures and early closes are distinguished by page position: dates
    listed before the "will trade until 14:00" sentence are full closures;
    dates listed after it (24 and 31 December, at verification time) are
    early closes. This is inferred from prose structure, not a marked field,
    so it depends on that sentence continuing to appear before the
    early-close dates in future page revisions.
    """

    current_year_only = True

    # Where a block's year is stated on the page, in its visible text only:
    # the pre-2026-11-29 sentence "has set the trading calendar for YYYY", or
    # the section heading "YYYY Trading Calendar" (an <h3> on its own line
    # since 2026-11-29, 4e2.1). Never the URL, the fetch date or arithmetic.
    YEAR_RE = re.compile(r'trading calendar for\s+(\d{4})'
                         r'|^(\d{4})\s+Trading Calendar$', re.MULTILINE)
    DATE_RE = re.compile(
        r'(\d{1,2})(?:st|nd|rd|th)\s+of\s+([A-Z][a-z]+)'
        r'(?:\s+(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b)?')
    EARLY_CLOSE_MARKER_RE = re.compile(r'trade until\s+(\d{1,2}:\d{2})', re.IGNORECASE)
    WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

    def __init__(self):
        super().__init__(
            mic="XMAD",
            name="BME (Bolsa de Madrid)",
            source_url="https://www.bolsasymercados.es/en/bme-exchange/trading/trading-calendar.html",
            rate_limit=2.0
        )

    @staticmethod
    def _is_hidden(tag) -> bool:
        """An element the page hides from readers: the class token `hidden`
        (BME's AEM containers), the `hidden` attribute, aria-hidden="true",
        or an inline display:none. Class tokens that merely contain the word
        (cmp-accordion__panel--hidden, a collapsed FAQ panel a reader can
        open) are not hidden content."""
        if not getattr(tag, "attrs", None):
            return False
        if "hidden" in (tag.get("class") or []):
            return True
        if tag.has_attr("hidden") or (tag.get("aria-hidden") or "").lower() == "true":
            return True
        return bool(re.search(r"display\s*:\s*none", tag.get("style") or "", re.I))

    def _parse_block(self, text: str, year: int) -> List[HolidayEntry]:
        """One "has set the trading calendar for YYYY" block: closures
        before its "will trade until HH:MM" sentence, early closes after it.
        Each date's stated weekday must fall on that date in YEAR; a block
        whose weekdays contradict its year is the page contradicting itself,
        and raises ParseError naming the dates (and the year they fit)."""
        marker = self.EARLY_CLOSE_MARKER_RE.search(text)
        split_pos = marker.start() if marker else len(text)
        early_time = marker.group(1).zfill(5) if marker else None
        rows: List[HolidayEntry] = []
        wrong: List[tuple] = []
        for match in self.DATE_RE.finditer(text):
            day, month_name, weekday = match.groups()
            try:
                date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
            except ValueError:
                continue
            if weekday and self.WEEKDAYS[date_obj.weekday()] != weekday:
                wrong.append((int(day), month_name, weekday))
            is_early_close = match.start() > split_pos
            rows.append(HolidayEntry(
                date=date_obj.strftime('%Y-%m-%d'),
                name="BME Early Trading Close" if is_early_close else "BME Non-Trading Day",
                status="early_close" if is_early_close else "closed",
                early_close_time=early_time if is_early_close else None,
                source_url=self.source_url,
                note="Source page gives no holiday name for this date -- generic label used"
            ))
        if wrong:
            fits = [y for y in range(year - 2, year + 3)
                    if all(self.WEEKDAYS[datetime.strptime(f"{m} {d} {y}", "%B %d %Y").weekday()] == w
                           for d, m, w in wrong)]
            listed = ", ".join(f"{d} {m} ({w})" for d, m, w in wrong)
            raise ParseError(
                f"XMAD: a block says 'trading calendar for {year}' but its weekdays do not fall in {year}: "
                f"{listed}" + (f"; they fit {', '.join(map(str, fits))}" if fits else "")
                + ". The page contradicts itself; no row is taken from it.")
        return rows

    def parse_html(self, html: str) -> List[HolidayEntry]:
        """Each statement of a year in the visible text (YEAR_RE: the sentence
        "has set the trading calendar for YYYY" or a "YYYY Trading Calendar"
        heading) opens a block parsed with that year and its own early-close
        sentence (4b3: the page carried two blocks, and dates from the second
        were read with the first block's year and split at its marker, so
        2026-01-01 appeared as both a closure and an early close). Rows listed
        in more than one block are merged by merge_holiday_rows (identical:
        one; differing: ParseError). A page that lists dates but states no
        year raises ParseError: the year is never guessed (4e2.1)."""
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        # 4b4: read only what the page shows. BME's markup (2026-11-22) holds
        # a second calendar block inside <div id="container-a8cccbd951"
        # class="cmp-container hidden ...">, also saying "trading calendar for
        # 2026" but with 2027 weekdays: a draft readers never see (the
        # maintainer's print shows one block). Hidden elements are dropped
        # before the blocks are read; the weekday guard stays for what remains.
        for el in soup.find_all(self._is_hidden):
            el.decompose()
        page_text = soup.get_text("\n", strip=True)

        starts = list(self.YEAR_RE.finditer(page_text))
        if not starts:
            # 4e2.1: BME dropped "for YYYY" from its sentence on 2026-11-29.
            # Dates with no stated year are refused, not read with a guess.
            if self.DATE_RE.search(page_text):
                raise ParseError(
                    "XMAD: the page lists dates but states no year (neither "
                    "'trading calendar for YYYY' nor a 'YYYY Trading Calendar' "
                    "heading in its visible text); no row is taken from it.")
            return []
        rows: List[HolidayEntry] = []
        for i, m in enumerate(starts):
            end = starts[i + 1].start() if i + 1 < len(starts) else len(page_text)
            rows += self._parse_block(page_text[m.start():end], int(m.group(1) or m.group(2)))
        return merge_holiday_rows(rows, "XMAD")

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch BME/Bolsa de Madrid holiday calendar (current year only)"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch BME Madrid page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XMAD")

        data = ExchangeData(
            code="XMAD",
            mic="XMAD",
            name=self.name,
            timezone="Europe/Madrid",
            regular_open="09:00",
            regular_close="17:35",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="EUR",
            country="Spain",
            city="Madrid"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class SaudiExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Saudi Exchange / Tadawul (XSAU) holidays.

    Verified live 2026-08-27: saudiexchange.sa/.../saudi-exchange-holiday-calendar
    is real, static, server-rendered HTML -- a single table spanning
    2020-2029, far richer than any other Tier 2 source checked. Columns are
    "Date" ("DD/MM/YYYY - DD/MM/YYYY" range, or "DD/MM/YYYY -" for a
    single day) and "Title" (prose description).

    THREE THINGS THIS PARSER DOES DELIBERATELY, EACH VERIFIED AGAINST THE
    REAL TABLE CONTENT (not assumed):

    1. FILTERS OUT NON-HOLIDAY ROWS. The same table mixes in unrelated
       "Listing of <Company>" IPO announcement rows (verified present in the
       live data, e.g. "Listing of ALBILAD Saudi Sovereign Sukuk ETF"). Only
       rows whose title contains "founding day", "national day", or "eid al"
       are treated as holidays -- an allowlist, not a blacklist, so an
       unanticipated future row type is excluded by default rather than
       silently included.

    2. WEEKEND EXCLUSION USES FRIDAY/SATURDAY, not the Sat/Sun default used
       elsewhere in this codebase -- Saudi Arabia's exchange weekend is
       Friday-Saturday. Only weekdays (Sun-Thu) within a holiday's date
       range are recorded as explicit holiday entries.

    3. PREDICTED FLAG is set based on the holiday TYPE and whether the date
       is in the future relative to when fetch() runs (datetime.now()), not
       hardcoded:
       - Founding Day / National Day are fixed Gregorian dates -- never
         moon-sighting-dependent -- so predicted=False always.
       - Eid Al Fiter / Eid Al Adha are Hijri (lunar) dates. Umm al-Qura
         pre-calculates them years in advance, but Saudi Arabia's actual
         moon-sighting committee can still shift the observed date by a day
         close to the event. So: predicted=True if the date is still in the
         future when fetch() runs, predicted=False once it's in the past
         (by then, if the exchange's own calendar still lists it, it
         reflects what actually happened, not an estimate).

    KNOWN DATA-QUALITY ISSUE IN THE SOURCE ITSELF (not a parsing bug): at
    least one row's Date-column range is internally inverted relative to its
    own Title prose (the 2021 Eid Al Adha row's Date column reads
    "22/07/2021 - 15/07/2021" -- end before start -- while its Title says
    the holiday ran 15/7 to 25/7). Rows where the Date column's end predates
    its start are skipped and logged, not silently "fixed" by guessing which
    of the two conflicting values is correct.

    FIXED (live health check regression): the live check reported 403
    Forbidden. Investigated via web_fetch (a real browser-like fetch, not
    the `requests` library this fetcher normally uses) against the exact
    same URL and confirmed the page is real, unchanged, still has the same
    table structure, and now extends through 2029 with the same real data
    (verified: still filters correctly, still has the inverted-date-range
    row, still has the IPO "Listing of..." rows to exclude). This means the
    page itself is NOT blocking legitimate browser-like access -- only
    `requests` traffic using the base class's generic, self-identifying
    User-Agent ("ExchangeCalendarRegistry/1.0"), matching this project's
    established pattern from the NYSE and HKEX bot-detection fixes. This
    fetcher now overrides `_make_request` with a realistic browser-like
    header set, scoped to SaudiExchangeFetcher only -- not a change to the
    shared base class. IMPORTANT CAVEAT, stated plainly: this could not be
    verified end-to-end from this environment, since the sandbox used for
    verification cannot make live `requests` calls to saudiexchange.sa at
    all (network egress restriction unrelated to this specific site) --
    this is a defensible, best-effort mitigation based on the confirmed-
    working page content and this project's established bot-detection
    pattern, not a confirmed fix. If the live check still fails with 403
    after this change, the block is likely stronger than a header fix can
    address, and this exchange should be escalated toward BLOCKED rather
    than re-patched again.
    """

    DATE_RANGE_RE = re.compile(
        r'(\d{2})/(\d{2})/(\d{4})\s*-\s*(?:(\d{2})/(\d{2})/(\d{4}))?'
    )
    HOLIDAY_TITLE_RE = re.compile(
        r'founding day|national day|eid al', re.IGNORECASE
    )
    LUNAR_TITLE_RE = re.compile(r'eid al', re.IGNORECASE)
    REFERER = (
        "https://www.saudiexchange.sa/wps/portal/saudiexchange/about-saudi-exchange/"
        "exchange-media-centre?locale=en"
    )

    def __init__(self):
        super().__init__(
            mic="XSAU",
            name="Saudi Exchange (Tadawul)",
            source_url="https://www.saudiexchange.sa/wps/portal/saudiexchange/about-saudi-exchange/exchange-media-centre/saudi-exchange-holiday-calendar",
            rate_limit=2.0
        )

    def _make_request(self) -> Optional[str]:
        """
        Override of the base class's _make_request with a fuller,
        browser-like header set -- see the "FIXED" note in the class
        docstring for why. Still goes through the same robots.txt check and
        rate limiter as the base implementation, just with different
        headers on the actual GET.
        """
        import requests

        if not self._check_robots_allowed():
            logger.error(
                f"robots.txt disallows fetching {self.source_url} for {self.mic}"
            )
            return None

        self.rate_limiter.wait_if_needed(self.mic)

        try:
            response = requests.get(
                self.source_url,
                timeout=30,
                headers={
                    'User-Agent': (
                        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                        '(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36'
                    ),
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.9',
                    'Referer': self.REFERER,
                }
            )
            response.raise_for_status()
            self.rate_limiter.mark_request(self.mic)
            self._record_manifest(response.content, status='ok')
            return response.text
        except requests.exceptions.Timeout:
            logger.error(f"Timeout fetching {self.mic}")
            return None
        except requests.exceptions.ConnectionError:
            logger.error(f"Connection error fetching {self.mic}")
            return None
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error fetching {self.mic}: {e}")
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"Request error fetching {self.mic}: {e}")
            return None

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        tables = soup.find_all('table')
        if not tables:
            return []

        now = datetime.now()
        holidays = []

        for table in tables:
            rows = table.find_all('tr')
            for row in rows:
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue

                date_text = cells[0].get_text(" ", strip=True)
                title_text = cells[1].get_text(" ", strip=True)

                if not title_text or not self.HOLIDAY_TITLE_RE.search(title_text):
                    continue  # not a holiday row (e.g. a "Listing of ..." row)

                date_match = self.DATE_RANGE_RE.search(date_text)
                if not date_match:
                    continue

                sd, sm, sy, ed, em, ey = date_match.groups()
                try:
                    start = datetime.strptime(f"{sd}/{sm}/{sy}", "%d/%m/%Y")
                except ValueError:
                    continue

                if ed and em and ey:
                    try:
                        end = datetime.strptime(f"{ed}/{em}/{ey}", "%d/%m/%Y")
                    except ValueError:
                        end = start
                else:
                    end = start

                if end < start:
                    logger.warning(
                        f"XSAU: skipping '{title_text[:60]}' -- Date column's "
                        f"end ({end.strftime('%Y-%m-%d')}) precedes its start "
                        f"({start.strftime('%Y-%m-%d')}); source data inconsistency, not guessing"
                    )
                    continue

                is_lunar = bool(self.LUNAR_TITLE_RE.search(title_text))
                predicted = is_lunar and (start > now) if is_lunar else False

                # Clean up the title (source titles are often duplicated
                # prose, e.g. "National Day of Saudi Arabia National Day of
                # Saudi Arabia is on..." -- collapse to first sentence)
                clean_name = title_text.split(' is on ')[0].split(' Trading will')[0].strip()
                clean_name = re.sub(r'\s+', ' ', clean_name)
                # If the title repeats itself verbatim, keep only the first half
                half = len(clean_name) // 2
                if half > 5 and clean_name[:half].strip() == clean_name[half:].strip():
                    clean_name = clean_name[:half].strip()

                day = start
                while day <= end:
                    if day.weekday() not in (4, 5):  # Fri=4, Sat=5 -- Saudi weekend
                        holidays.append(HolidayEntry(
                            date=day.strftime('%Y-%m-%d'),
                            name=clean_name,
                            status="closed",
                            source_url=self.source_url,
                            predicted=predicted
                        ))
                    day += timedelta(days=1)

        # De-duplicate (date, name) pairs -- the source table has some
        # repeated rows across its history
        seen = set()
        deduped = []
        for h in holidays:
            key = (h.date, h.name)
            if key not in seen:
                seen.add(key)
                deduped.append(h)

        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Saudi Exchange (Tadawul) holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch Saudi Exchange page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XSAU")

        data = ExchangeData(
            code="XSAU",
            mic="XSAU",
            name=self.name,
            timezone="Asia/Riyadh",
            regular_open="10:00",
            regular_close="15:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="SAR",
            country="Saudi Arabia",
            city="Riyadh"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class XDFMFetcher(PDFFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Dubai Financial Market (XDFM) holidays.

    Verified live 2026-08-27: dfm.ae publishes an annual holiday circular as
    a real, text-based PDF (not a scanned image or visual grid) at
    assets.dfm.ae -- fetched and confirmed clean, extractable text with a
    simple numbered-row structure: "N DD-Mon-YYYY Weekday DESCRIPTION",
    trailing "*" marking Islamic holidays as tentative/subject to
    moon-sighting confirmation.

    First fetcher in this codebase to use PDFFetcher, added specifically
    because XDFM's data is real but PDF-only.

    Sets `predicted=True` for entries carrying the trailing "*" (Islamic
    holidays not yet confirmed by moon sighting), `predicted=False` for
    fixed-date entries (New Year's Day, National Day) -- same logic as
    SaudiExchangeFetcher, but here the source itself flags which entries
    are tentative rather than requiring inference from holiday type + date.

    KNOWN LIMITATION: like NYSE/HKEX/SSE/SZSE, this PDF's URL is
    circular-specific and year-specific (DFM issues a new circular, at an
    unpredictable URL, each December for the following year) -- this will
    need a manual update once 2026 passes and DFM issues the 2027 circular.

    Weekend: Sat/Sun (UAE moved to this from Fri/Sat in January 2022 --
    confirmed by DFM's own circular text: "the official weekend holiday on
    Saturday and Sunday").
    """

    ROW_RE = re.compile(
        r'^\d+\s+(\d{2})-(\w{3})-(\d{4})\s+\w+\s+(.+?)(\*)?\s*$'
    )

    def __init__(self):
        super().__init__(
            mic="XDFM",
            name="Dubai Financial Market",
            source_url="https://assets.dfm.ae/docs/default-source/circulars/circular-12-2025-trading-and-settlementholidays-for-the-calendar-year-2026-for-securities-market-excluding-derivatives-contracts-english.pdf?sfvrsn=cffc8981_0",
            rate_limit=2.0
        )

    def parse_html(self, text: str) -> List[HolidayEntry]:
        """
        Despite the name (kept for interface consistency), this parses
        PDF-extracted text, not HTML -- see PDFFetcher.
        """
        if not text:
            return []

        holidays = []
        for line in text.splitlines():
            line = line.strip()
            match = self.ROW_RE.match(line)
            if not match:
                continue

            day, month_abbr, year, description, star = match.groups()
            try:
                date_obj = datetime.strptime(f"{day} {month_abbr} {year}", "%d %b %Y")
            except ValueError:
                continue

            name = description.strip().rstrip('*').strip()
            # Title-case cleanup: source is in ALL CAPS ("NEW YEAR'S DAY").
            # str.title() mishandles both apostrophes ("Year'S") and
            # acronyms ("Uae" instead of "UAE"), so: title-case first, fix
            # the apostrophe pattern, then restore known acronyms explicitly
            # rather than trying to detect them heuristically.
            name = name.title()
            name = re.sub(r"'S\b", "'s", name)
            for acronym in ("Uae", "Haj"):
                name = re.sub(rf'\b{acronym}\b', acronym.upper(), name)

            holidays.append(HolidayEntry(
                date=date_obj.strftime('%Y-%m-%d'),
                name=name,
                status="closed",
                source_url=self.source_url,
                predicted=bool(star) and self._is_future(date_obj.strftime('%Y-%m-%d'))
            ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch DFM holiday calendar from its annual PDF circular"""
        pdf_bytes = self._make_binary_request()
        if not pdf_bytes:
            raise FetchError("Failed to fetch DFM circular PDF")

        text = self._extract_pdf_text(pdf_bytes)
        holidays = self.parse_html(text)
        if not holidays:
            raise ParseError("No holidays found for XDFM")

        data = ExchangeData(
            code="XDFM",
            mic="XDFM",
            name=self.name,
            timezone="Asia/Dubai",
            regular_open="10:00",
            regular_close="14:45",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="AED",
            country="United Arab Emirates",
            city="Dubai"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class BoursaKuwaitFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Boursa Kuwait (XKUW) holidays.

    Verified live 2026-08-27: boursakuwait.com.kw/en/securities/trading/
    market-holidays/ is real, static HTML -- the site is Gatsby-generated
    (statically built), so the holiday table is present in the raw HTML
    response, not populated client-side.

    Format: a Month/Date/Vacation table. Date cells are day-of-month only
    or a "D-D" range within that month, no year -- year comes from the
    section heading ("## Kuwait Public Holidays 2026"). Combined events
    like "National Day - Liberation Day" share a single date range.

    KNOWN LIMITATION: only the current year was visible at verification
    time (no confirmed multi-year table like NYSE/XETR/XSAU) -- treated as
    single-year-only pending confirmation otherwise, similar to XMAD.
    """

    current_year_only = True

    YEAR_RE = re.compile(r'Kuwait Public Holidays\s+(\d{4})')
    MONTHS = ["January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"]

    def __init__(self):
        super().__init__(
            mic="XKUW",
            name="Boursa Kuwait",
            source_url="https://www.boursakuwait.com.kw/en/securities/trading/market-holidays/",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        page_text = soup.get_text("\n", strip=True)

        year_match = self.YEAR_RE.search(page_text)
        if not year_match:
            return []
        year = int(year_match.group(1))

        holidays = []
        tables = soup.find_all('table')
        for table in tables:
            rows = table.find_all('tr')
            for row in rows[1:]:  # skip header
                cells = row.find_all(['td', 'th'])
                if len(cells) < 3:
                    continue

                month_name = cells[0].get_text(strip=True)
                date_text = cells[1].get_text(strip=True)
                vacation = cells[2].get_text(strip=True)

                if month_name not in self.MONTHS or not date_text or date_text == '-':
                    continue
                if not vacation or vacation == '-':
                    continue

                day_match = re.match(r'(\d{1,2})\s*-?\s*(\d{1,2})?', date_text)
                if not day_match:
                    continue
                start_day = int(day_match.group(1))
                end_day = int(day_match.group(2)) if day_match.group(2) else start_day

                try:
                    start = datetime.strptime(f"{month_name} {start_day} {year}", "%B %d %Y")
                    end = datetime.strptime(f"{month_name} {end_day} {year}", "%B %d %Y")
                except ValueError:
                    continue

                day = start
                while day <= end:
                    if day.weekday() not in (4, 5):  # Fri/Sat weekend
                        holidays.append(HolidayEntry(
                            date=day.strftime('%Y-%m-%d'),
                            name=vacation,
                            status="closed",
                            source_url=self.source_url
                        ))
                    day += timedelta(days=1)

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Boursa Kuwait holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch Boursa Kuwait page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XKUW")

        data = ExchangeData(
            code="XKUW",
            mic="XKUW",
            name=self.name,
            timezone="Asia/Kuwait",
            regular_open="09:00",
            regular_close="13:10",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="KWD",
            country="Kuwait",
            city="Kuwait City"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class MOEXFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Moscow Exchange (XMOS) holidays.

    Verified live 2026-08-27: moex.com/n94207 is a real, static, accessible
    English-language news page -- explicitly NOT sanctions-blocked, contrary
    to the brief's initial concern. The real challenge is source fragility,
    not accessibility.

    Format: prose, not a table. "On 1-4 January, 7 January, 23 February,
    8 March, 1 May, 9 May, 12 June, 4 November and 31 December 2026, public
    holidays in Russia, all Moscow Exchange markets will be closed." A
    separate sentence lists dates where the market is unusually OPEN
    (make-up weekend sessions) -- those are deliberately NOT parsed as
    holidays, since the market trades on them.

    KNOWN LIMITATION, more severe than most other fetchers in this codebase:
    the source URL is a year-specific news-post ID (n94207) with NO
    predictable naming pattern for future years (unlike HKEX's
    "{year}-Calendar_csv_e.csv" or even NYSE's roughly-annual IR press
    releases) -- next year's schedule will be a different, undiscoverable
    node number requiring a fresh web search each year. This fetcher is
    documented as the most fragile source in the registry; consider it a
    higher-maintenance-burden inclusion, not a "set and forget" one.
    """

    DATE_LIST_RE = re.compile(
        r'all Moscow Exchange markets will be closed'
    )
    FRAGMENT_RE = re.compile(
        r'(\d{1,2})(?:-(\d{1,2}))?\s+(January|February|March|April|May|June|'
        r'July|August|September|October|November|December)(?:\s+(\d{4}))?'
    )

    def __init__(self):
        super().__init__(
            mic="XMOS",
            name="Moscow Exchange",
            source_url="https://www.moex.com/n94207",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        page_text = soup.get_text(" ", strip=True)

        # Find the sentence containing the closure list, ending at its
        # period, so we don't accidentally sweep in dates from the
        # following "will be open" sentence.
        closed_match = re.search(
            r'On ([^.]+?), public holidays in Russia, all Moscow Exchange markets will be closed\.',
            page_text
        )
        if not closed_match:
            return []

        fragment_text = closed_match.group(1)
        fragments = self.FRAGMENT_RE.findall(fragment_text)
        if not fragments:
            return []

        # The year only appears on the last fragment; apply it to all.
        year = None
        for _, _, _, y in fragments:
            if y:
                year = int(y)
        if year is None:
            return []

        holidays = []
        for start_day, end_day, month_name, _ in fragments:
            start = int(start_day)
            end = int(end_day) if end_day else start
            try:
                start_date = datetime.strptime(f"{month_name} {start} {year}", "%B %d %Y")
                end_date = datetime.strptime(f"{month_name} {end} {year}", "%B %d %Y")
            except ValueError:
                continue

            day = start_date
            while day <= end_date:
                holidays.append(HolidayEntry(
                    date=day.strftime('%Y-%m-%d'),
                    name="Russian Public Holiday",
                    status="closed",
                    source_url=self.source_url,
                    note="Source gives no per-day holiday name, only a combined closure-date list"
                ))
                day += timedelta(days=1)

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Moscow Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch MOEX page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XMOS")

        data = ExchangeData(
            code="XMOS",
            mic="XMOS",
            name=self.name,
            timezone="Europe/Moscow",
            regular_open="10:00",
            regular_close="18:40",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="RUB",
            country="Russia",
            city="Moscow"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class BMVMexicoFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Bolsa Mexicana de Valores (XMEX) holidays.

    Verified live 2026-09-04: bmv.com.mx/en/bmv-group/holiday-schedule is
    real, static, server-rendered HTML -- a clean two-column table
    ("Holidays" | "2026") with real holiday names and "Month Day" dates (no
    year in the cell; year comes from the column header). Simplest Tier 6
    source found -- comparable to XPRA's simplicity in Tier 4.

    KNOWN LIMITATION: only the current year's column was visible at
    verification time -- no confirmed multi-year table like NYSE/XETR/XSAU.
    Marked `current_year_only = True`, same pattern as XMAD/XWAR/XKUW.
    """

    current_year_only = True

    YEAR_HEADER_RE = re.compile(r'^(20\d{2})$')
    MONTHS = ["January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"]

    def __init__(self):
        super().__init__(
            mic="XMEX",
            name="Bolsa Mexicana de Valores",
            source_url="https://www.bmv.com.mx/en/bmv-group/holiday-schedule",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        tables = soup.find_all('table')
        for table in tables:
            rows = table.find_all('tr')
            if not rows:
                continue

            header_cells = rows[0].find_all(['th', 'td'])
            headers = [c.get_text(strip=True) for c in header_cells]
            year = None
            year_col = None
            for idx, h in enumerate(headers):
                m = self.YEAR_HEADER_RE.match(h)
                if m:
                    year = int(m.group(1))
                    year_col = idx
                    break
            if year is None:
                continue

            for row in rows[1:]:
                cells = row.find_all(['td', 'th'])
                if len(cells) <= year_col:
                    continue

                name = cells[0].get_text(strip=True)
                date_text = cells[year_col].get_text(strip=True)
                parts = date_text.split()
                if len(parts) != 2 or parts[0] not in self.MONTHS:
                    continue
                month_name, day = parts

                try:
                    date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                except ValueError:
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name,
                    status="closed",
                    source_url=self.source_url
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Bolsa Mexicana de Valores holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch BMV page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XMEX")

        data = ExchangeData(
            code="XMEX",
            mic="XMEX",
            name=self.name,
            timezone="America/Mexico_City",
            regular_open="08:30",
            regular_close="15:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="MXN",
            country="Mexico",
            city="Mexico City"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class BymaArgentinaFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Bolsas y Mercados Argentinos (XBUE) holidays.

    Verified live 2026-09-04: byma.com.ar/mercado/calendario-bursatil is
    real, static (Webflow-generated) HTML -- a clean three-column table
    ("Fecha" | "Dia" | "Motivo") with a footnote-reference system that
    determines closure status:
      1. Feriado Nacional Inamovible (fixed national holiday) -- CLOSED
      2. Feriado Nacional Trasladable (movable national holiday) -- CLOSED
      3. "Jornada sin Liquidacion | Jornada con Negociacion" (no settlement,
         but TRADING CONTINUES) -- NOT a closure, deliberately excluded
      4. "Jornada sin Negociacion ni Liquidacion" (no trading, no
         settlement) -- CLOSED

    Getting reference (3) wrong would silently add several non-closure days
    to the holiday list (BYMA's 2026 page lists 5 category-3 rows: Carnaval
    eve bridge days, Dia del Bancario, Nochebuena) -- these are bank/local
    observances where the market still trades.

    Date format is Spanish ("16 de Febrero"); month names are parsed via a
    Spanish-to-English lookup rather than relying on locale-dependent
    strptime parsing, since this environment's C locale may not have
    Spanish month names available.

    FIXED (live health check regression, root cause confirmed via
    web_fetch against the live page): this fetcher was returning "No
    holidays found". Confirmed the page is Webflow-generated
    (`meta-generator: Webflow`); Webflow's CMS Collection Lists commonly
    render as CSS-grid `<div>` markup rather than semantic `<table>`/`<tr>`/
    `<td>` elements, and the live page's calendar data now appears in the
    fetched content as a flat, linearized "Fecha / Dia / Motivo" sequence
    with no table structure recoverable via `soup.find_all('table')` --
    which is exactly the assumption the original parser depended on, and
    exactly why it silently found zero rows to iterate. Rather than
    special-case Webflow's specific div/grid class names (fragile, and
    unverifiable from this environment without the raw HTML), the parser
    now works directly off the page's linearized text (`soup.get_text()`),
    matching sequential (date, weekday, motivo) triplets by pattern. This
    is structure-agnostic -- it doesn't care whether the underlying markup
    is a table, a div grid, or something else, only that the three pieces
    of information appear in that order in the rendered text, which is a
    much more stable assumption for a page like this than any specific tag
    structure. The year is also now read per-entry (from either an
    explicit "de YYYY" suffix, as the 31 December row has, or a
    page-wide fallback) rather than via a fragile page-wide-only lookup.
    """

    SPANISH_MONTHS = {
        "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
        "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10,
        "noviembre": 11, "diciembre": 12,
    }
    WEEKDAYS_ES = r'Lunes|Martes|Mi[ée]rcoles|Jueves|Viernes|S[áa]bado|Domingo'
    # Matches a (date, weekday, motivo) triplet appearing as three
    # consecutive lines in the page's linearized text -- deliberately not
    # tied to any specific HTML tag structure. Motivo is captured up to the
    # end of its line (observed: always a single line per entry).
    ENTRY_RE = re.compile(
        r'(\d{1,2}\s+de\s+\w+(?:\s+de\s+(\d{4}))?)\s*\n\s*'
        r'(?:' + WEEKDAYS_ES + r')\s*\n\s*'
        r'([^\n]+)',
        re.IGNORECASE
    )
    DATE_RE = re.compile(r'(\d{1,2})\s+de\s+(\w+)', re.IGNORECASE)
    REF_RE = re.compile(r'\((\d)\)\s*$')
    CLOSURE_REFS = {"1", "2", "4"}  # ref 3 = trading continues, excluded

    def __init__(self):
        super().__init__(
            mic="XBUE",
            name="Bolsas y Mercados Argentinos",
            source_url="https://www.byma.com.ar/mercado/calendario-bursatil",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        page_text = soup.get_text("\n", strip=True)

        # Only search the calendar section, from "Motivo" (the header)
        # onward, up to "Referencias" (the footnote key) -- avoids matching
        # unrelated date-like text elsewhere on the page (nav items, other
        # calendars, etc).
        start_idx = page_text.find("Motivo")
        end_idx = page_text.find("Referencias")
        if start_idx == -1:
            return []
        section = page_text[start_idx:end_idx if end_idx != -1 else None]

        default_year_match = re.search(r'\b(20\d{2})\b', page_text)
        default_year = int(default_year_match.group(1)) if default_year_match else None

        holidays = []
        for match in self.ENTRY_RE.finditer(section):
            date_text, year_in_date, motivo_text = match.groups()

            date_match = self.DATE_RE.search(date_text)
            if not date_match:
                continue
            day, month_name_es = date_match.groups()
            month_num = self.SPANISH_MONTHS.get(month_name_es.lower())
            if not month_num:
                continue
            year = int(year_in_date) if year_in_date else default_year
            if year is None:
                continue

            ref_match = self.REF_RE.search(motivo_text)
            if not ref_match or ref_match.group(1) not in self.CLOSURE_REFS:
                continue  # no reference marker, or reference 3 (trading continues)

            name = self.REF_RE.sub('', motivo_text).strip()
            if not name:
                continue

            try:
                date_obj = datetime(year, month_num, int(day))
            except ValueError:
                continue

            holidays.append(HolidayEntry(
                date=date_obj.strftime('%Y-%m-%d'),
                name=name,
                status="closed",
                source_url=self.source_url
            ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch BYMA (Buenos Aires) holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch BYMA page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XBUE")

        data = ExchangeData(
            code="XBUE",
            mic="XBUE",
            name=self.name,
            timezone="America/Argentina/Buenos_Aires",
            regular_open="11:00",
            regular_close="17:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="ARS",
            country="Argentina",
            city="Buenos Aires"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class B3BrazilFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for B3 - Brasil Bolsa Balcao (XBSP) holidays.

    Verified live 2026-09-04: b3.com.br's trading-calendar/holidays page is
    real, static, server-rendered HTML -- an accordion of year sections
    (2021-2026 all present at verification time), each with per-month
    tables. The most complex source built so far in this registry.

    CRITICAL FILTERING LOGIC, verified against real row content:
    Rows mix real B3/Brazil closures with US-holiday settlement-only
    notices in the SAME table, distinguished by a flag icon per row:
      - Brazilian flag icon (pt_BR.gif) + description containing "There
        will be no trading on the equity...markets" -> REAL CLOSURE
      - US flag icon (icon-eua.png) ALONE, description saying "B3
        Clearinghouse will register, clear and settle all trades" ->
        NOT a closure (normal trading continues, only settlement timing
        shifts for NY-linked instruments) -- EXCLUDED
      - Rows with BOTH flags (e.g. Christmas Day, which is a holiday in
        both countries) -> REAL CLOSURE (Brazilian flag alone is sufficient)
      - Special-hours rows (e.g. Ash Wednesday, "Trading and registration
        will open at 1:00 p.m.") -> NOT a full closure, EXCLUDED (delayed
        open, not covered by this registry's closed/early_close semantics
        for a start-of-day event)
      - Pure settlement-lag footnote rows ("B3 Foreign Exchange
        Clearinghouse: T+2/T+1...") with no weekday name in the Evento
        column -> EXCLUDED, not holidays at all

    The filtering rule implemented: a row is a real closure if and only if
    its description contains the phrase "no trading on the equity" AND its
    icon column does not consist ONLY of the US flag with no Brazilian flag
    -- i.e., Brazilian-flag presence (or absence of any icon, which also
    occurs for a few purely-domestic rows) combined with explicit "no
    trading" language is the signal, not the icon alone.

    FIXED (live health check regression, root cause confirmed via
    web_fetch against the live page): this fetcher was returning "No
    holidays found" for every request. The actual bug was NOT in the
    filtering logic described above -- it was in how month sections are
    tracked. The live page's month labels ("January", "February", etc.)
    are anchor links inside the accordion navigation
    (`<a href="#panel10a">January</a>`), not heading tags. The parser only
    ever walked `h1`-`h4` + `table` elements to update `current_month`, so
    `current_month` never got set, and every row was silently skipped by
    the `current_year is None or current_month is None` guard -- for
    every year, every month, unconditionally. Fixed by also walking `a`
    tags whose `href` starts with "#panel" (this page's specific accordion
    pattern) and whose text matches a month name.
    """

    YEAR_HEADING_RE = re.compile(r'Market Calendar\s+(20\d{2})')
    ROW_DATE_RE = re.compile(r'^(\d{1,2})$')
    NO_TRADING_RE = re.compile(r'no trading on the equity', re.IGNORECASE)
    US_ONLY_RE = re.compile(
        r'clearinghouse will (?:register, clear and settle all trades|proceed with the registration, clearing and settlement of all trades)',
        re.IGNORECASE
    )
    MONTH_HEADING_RE = re.compile(
        r'^(January|February|March|April|May|June|July|August|September|October|November|December)$'
    )

    def __init__(self):
        super().__init__(
            mic="XBSP",
            name="B3 - Brasil Bolsa Balcao",
            source_url="https://b3.com.br/en_us/solutions/platforms/puma-trading-system/for-members-and-traders/trading-calendar/holidays/",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []
        current_year = None
        current_month = None

        for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'a', 'table']):
            if element.name in ('h1', 'h2', 'h3', 'h4'):
                text = element.get_text(strip=True)
                year_match = self.YEAR_HEADING_RE.search(text)
                if year_match:
                    current_year = int(year_match.group(1))
                continue

            if element.name == 'a':
                # Month section labels are accordion nav links, not
                # headings -- e.g. <a href="#panel10a">January</a>. Only
                # treat as a month marker if both the href pattern and the
                # exact text match, to avoid false positives from
                # unrelated links elsewhere on the page.
                href = element.get('href', '')
                if not href.startswith('#panel'):
                    continue
                text = element.get_text(strip=True)
                if self.MONTH_HEADING_RE.match(text):
                    current_month = text
                continue

            if current_year is None or current_month is None:
                continue

            for row in element.find_all('tr'):
                cells = row.find_all(['td', 'th'])
                if len(cells) < 3:
                    continue

                day_text = cells[0].get_text(strip=True)
                day_match = self.ROW_DATE_RE.match(day_text)
                if not day_match:
                    continue

                description = cells[-1].get_text(" ", strip=True)
                if self.US_ONLY_RE.search(description):
                    continue  # settlement-only notice, not a real closure
                if not self.NO_TRADING_RE.search(description):
                    continue  # not an explicit full-closure description

                event_name = cells[1].get_text(" ", strip=True)

                try:
                    date_obj = datetime.strptime(
                        f"{current_month} {day_text} {current_year}", "%B %d %Y"
                    )
                except ValueError:
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=event_name,
                    status="closed",
                    source_url=self.source_url
                ))

        # De-duplicate (year sections can repeat rows across re-renders)
        seen = set()
        deduped = []
        for h in holidays:
            key = (h.date, h.name)
            if key not in seen:
                seen.add(key)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch B3 (Brazil) holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch B3 page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XBSP")

        data = ExchangeData(
            code="XBSP",
            mic="XBSP",
            name=self.name,
            timezone="America/Sao_Paulo",
            regular_open="10:00",
            regular_close="17:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="BRL",
            country="Brazil",
            city="Sao Paulo"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class HOSEVietnamFetcher(PDFFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Ho Chi Minh Stock Exchange (XSTC) holidays.

    Verified live 2026-09-06: staticfile.hsx.vn hosts HOSE's own English-
    language annual holiday notice as a real, clean, text-extractable PDF.
    Format is prose date ranges per event ("From Weekday, Month Day, Year
    to the end of Weekday, Month Day, Year" or a single date for one-day
    events), grouped under an "Event" label.

    IMPORTANT NUANCE, confirmed from the actual document text: the notice
    mentions "rescheduled" compensating workdays falling on a Saturday
    (Vietnam's government sometimes moves a weekday's work obligation to a
    weekend to extend a holiday block), but the same document's closing
    bullets explicitly state "HOSE will not implement trading" on those
    same Saturdays. In practice this means the make-up-workday policy
    applies to banks/civil offices, not the exchange -- so this fetcher
    parses the given closure date ranges directly and does NOT attempt to
    add or remove days based on the "rescheduled to Saturday" parenthetical,
    since the closing bullets confirm HOSE simply doesn't trade on those
    Saturdays anyway (already covered by weekend exclusion).

    KNOWN LIMITATION: annual notice, unpredictable URL pattern (a numbered
    upload path), same maintenance pattern as XDFM/XBUD/XWBO.
    """

    EVENT_RE = re.compile(
        r'([A-Z][a-zA-Z\' ]+?)\s+(?:From\s+)?\w+,\s*([A-Z][a-z]+)\s+(\d{1,2})[a-z]{0,2},?\s*(\d{4})'
        r'(?:\s*(?:to the end of|and)\s+\w+,\s*([A-Z][a-z]+)\s+(\d{1,2})[a-z]{0,2},?\s*(\d{4}))?'
    )
    PAREN_RE = re.compile(r'\([^)]*\)')
    BULLET_RE = re.compile(r'-\s*HOSE will not implement trading[^\n]*\n?')

    def __init__(self):
        super().__init__(
            mic="XSTC",
            name="Ho Chi Minh Stock Exchange",
            source_url="https://staticfile.hsx.vn/Uploads/UploadDocuments/2428610/20251209%20-%20HOSE%20-%20Notice%20of%20trading%20holiday%20schedule%20for%202026%20-%20PV.pdf",
            rate_limit=2.0
        )

    def parse_html(self, text: str) -> List[HolidayEntry]:
        """Parses PDF-extracted text (see PDFFetcher)."""
        if not text:
            return []

        # Strip parenthetical asides (lunar-calendar cross-references,
        # rescheduling notes) and the closing "HOSE will not implement
        # trading on Saturday..." bullets FIRST, so they can't be
        # misread as event names or corrupt date-range matching. Applied
        # repeatedly since the source has NESTED parentheses (e.g. "(...
        # (lunar calendar))"), which a single non-greedy pass leaves a
        # stray closing ")" behind from.
        cleaned = text
        for _ in range(3):  # nesting depth observed in practice is at most 2
            cleaned = self.PAREN_RE.sub('', cleaned)
        cleaned = cleaned.replace(')', '').replace('(', '')
        cleaned = self.BULLET_RE.sub('', cleaned)
        # Collapse newlines to spaces so an event name and its date(s)
        # match regardless of how the PDF happened to wrap that line.
        cleaned = re.sub(r'\s+', ' ', cleaned)

        holidays = []
        for match in self.EVENT_RE.finditer(cleaned):
            name, sm, sd, sy, em, ed, ey = match.groups()
            name = name.strip().rstrip(':').strip()
            if not name or len(name) < 3:
                continue

            try:
                start = datetime.strptime(f"{sm} {sd} {sy}", "%B %d %Y")
            except ValueError:
                continue

            if em and ed and ey:
                try:
                    end = datetime.strptime(f"{em} {ed} {ey}", "%B %d %Y")
                except ValueError:
                    end = start
            else:
                end = start

            if end < start:
                continue

            day = start
            while day <= end:
                if day.weekday() < 5:  # Sat/Sun weekend
                    holidays.append(HolidayEntry(
                        date=day.strftime('%Y-%m-%d'),
                        name=name,
                        status="closed",
                        source_url=self.source_url
                    ))
                day += timedelta(days=1)

        # De-duplicate (date, name) -- "Liberation Day and Labor Day" style
        # combined events can otherwise appear twice from overlapping matches
        seen = set()
        deduped = []
        for h in holidays:
            key = (h.date, h.name)
            if key not in seen:
                seen.add(key)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch HOSE (Ho Chi Minh) holiday calendar"""
        pdf_bytes = self._make_binary_request()
        if not pdf_bytes:
            raise FetchError("Failed to fetch HOSE PDF")

        text = self._extract_pdf_text(pdf_bytes)
        holidays = self.parse_html(text)
        if not holidays:
            raise ParseError("No holidays found for XSTC")

        data = ExchangeData(
            code="XSTC",
            mic="XSTC",
            name=self.name,
            timezone="Asia/Ho_Chi_Minh",
            regular_open="09:00",
            regular_close="15:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="VND",
            country="Vietnam",
            city="Ho Chi Minh City"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class NigeriaExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Nigerian Exchange Group (XNSA) holidays.

    Verified live 2026-09-06: ngxgroup.com/exchange/trade/becoming-an-
    investor/trading-holidays/ is real, static, server-rendered HTML with a
    clean two-column table and real holiday names. Includes Islamic
    holidays (Eidul-Fitr, Eid el-Kabir), footnoted by NGX itself as
    "dependent on public announcements from the Federal Government of
    Nigeria" -- mapped to `predicted=True`.

    KNOWN LIMITATION: at verification time the page displayed 2024 data,
    not 2026 -- unlike XCAI's confirmed ASP.NET postback-gating, there's no
    evidence this page is structurally stuck (it's a plain static table,
    not form-driven), so this is treated as the page simply not yet
    updated for the current year rather than a permanent blocker. Whoever
    runs this fetcher in production should verify it has picked up
    current-year data before trusting its output blindly.
    """

    ROW_DATE_RE = re.compile(
        r'([A-Z][a-z]+day),\s*([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})'
    )
    LUNAR_NAME_RE = re.compile(r'eid|ramadan', re.IGNORECASE)

    def __init__(self):
        super().__init__(
            mic="XNSA",
            name="Nigerian Exchange Group",
            source_url="https://ngxgroup.com/exchange/trade/becoming-an-investor/trading-holidays/",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        tables = soup.find_all('table')
        for table in tables:
            for row in table.find_all('tr')[1:]:
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue

                name = cells[0].get_text(strip=True)
                date_text = cells[1].get_text(strip=True)
                if not name or not date_text:
                    continue

                date_match = self.ROW_DATE_RE.search(date_text)
                if not date_match:
                    continue

                _, month_name, day, year = date_match.groups()
                try:
                    date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                except ValueError:
                    continue

                is_lunar = bool(self.LUNAR_NAME_RE.search(name))
                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name,
                    status="closed",
                    source_url=self.source_url,
                    predicted=True if (is_lunar and self._is_future(date_obj.strftime('%Y-%m-%d'))) else None
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Nigerian Exchange Group holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch NGX page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XNSA")

        data = ExchangeData(
            code="XNSA",
            mic="XNSA",
            name=self.name,
            timezone="Africa/Lagos",
            regular_open="09:30",
            regular_close="16:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="NGN",
            country="Nigeria",
            city="Lagos"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class BRVMFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for BRVM (Bourse Régionale des Valeurs Mobilières) holidays,
    registered under MIC XBRV.

    Verified live 2026-09-06: brvm.org/fr/jours-feries is real, static
    (Drupal 7), server-rendered HTML -- a single shared calendar table
    serving all 8 UEMOA/WAEMU member countries (Benin, Burkina Faso,
    Guinea-Bissau, Cote d'Ivoire, Mali, Niger, Senegal, Togo) under one
    exchange and one MIC, exactly matching the brief's hypothesis that a
    shared regional exchange would have a single source.

    Islamic holidays are footnoted "(*)" by BRVM itself as "Fete mobile a
    un jour pres" (a moveable feast, +/- one day) -- mapped to
    `predicted=True`. The page's intro sentence is a stale copy-paste
    artifact reading "l'annee 2023" while the actual table data is for
    2026 -- the year is read from each row's date, not from that
    sentence, so this doesn't affect parsing.
    """

    ROW_RE = re.compile(
        r'(\d{2})/(\d{2})/(\d{4})\s*(\(\*\))?\s*\|\s*(.+)'
    )

    def __init__(self):
        super().__init__(
            mic="XBRV",
            name="Bourse Regionale des Valeurs Mobilieres (BRVM)",
            source_url="https://www.brvm.org/fr/jours-feries",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        tables = soup.find_all('table')
        for table in tables:
            for row in table.find_all('tr'):
                cells = row.find_all(['td', 'th'])
                if len(cells) < 2:
                    continue

                date_text = cells[0].get_text(" ", strip=True)
                name_text = cells[1].get_text(" ", strip=True)

                date_match = re.match(r'(\d{2})/(\d{2})/(\d{4})\s*(\(\*\))?', date_text)
                if not date_match or not name_text:
                    continue

                day, month, year, star = date_match.groups()
                try:
                    date_obj = datetime.strptime(f"{day}/{month}/{year}", "%d/%m/%Y")
                except ValueError:
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name_text,
                    status="closed",
                    source_url=self.source_url,
                    predicted=bool(star) and self._is_future(date_obj.strftime('%Y-%m-%d'))
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch BRVM (regional, 8-country) holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch BRVM page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XBRV")

        data = ExchangeData(
            code="XBRV",
            mic="XBRV",
            name=self.name,
            timezone="Africa/Abidjan",
            regular_open="09:45",
            regular_close="14:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="XOF",
            country="Cote d'Ivoire (regional: 8 UEMOA countries)",
            city="Abidjan"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class ColomboFetcher(PDFFetcher):
    # Source publishes approximately every 120 days.
    MAX_AGE_DAYS = 120

    """
    Fetcher for Colombo Stock Exchange (XCOL) holidays.

    Verified live 2026-09-06: CSE's official circular, hosted on
    cdn.cse.lk, is a real, clean, single-column, text-extractable PDF.
    Format: "Month | Date(ordinal) Weekday | Holiday Name" grouped by
    month heading, with some months listing multiple holidays where a
    second holiday's row omits its own date (shares the prior line's
    date) -- confirmed in the real document (May 1st: "May Day" AND
    "Vesak Full Moon Poya Day" both fall on the same date).

    Real content includes both Buddhist Poya (full moon) holidays --
    Sri Lanka's distinctive monthly lunar-calendar closures -- and Islamic
    holidays (Id-Ul-Allah, Milad-Un-Nabi), the latter mapped to
    `predicted=True` since Islamic dates are moon-sighting dependent; Poya
    days are NOT marked predicted since they follow a precisely computable
    (not sighting-dependent) full-moon calendar.

    KNOWN LIMITATION: annual circular, unpredictable URL (a hashed upload
    path) -- same maintenance pattern as other PDF-based fetchers here.

    FIXED (live health check regression, root cause confirmed via
    web_fetch against the exact same PDF URL, which is unchanged and still
    the correct current circular): the extracted PDF text now has the
    month name and the FIRST date of that month on the SAME line --
    e.g. "January 01st Thursday CSE Customary Holiday" -- rather than the
    month appearing alone on its own line as originally assumed (a
    subsequent same-month row like "15th Thursday Tamil Thai Pongal Day"
    still appears on its own line with no month prefix). Since the old
    `MONTH_HEADING_RE` only matched a line that was ENTIRELY just a month
    name, it never matched "January 01st Thursday...", so `current_month`
    was never set, and every row -- including later same-month rows that
    WOULD otherwise have matched the date pattern -- was skipped by the
    `current_month is None` guard. This may be a genuine change in this
    circular's internal PDF layout, or natural non-determinism in
    PDF-to-text line-wrapping between extractions; either way, the parser
    now handles month name and date appearing on the same line OR on
    separate lines, rather than assuming only one layout.
    """

    MONTH_HEADING_RE = re.compile(
        r'^(January|February|March|April|May|June|July|August|September|October|November|December)$'
    )
    # Optionally captures a leading month name on the SAME line as the
    # date (e.g. "January 01st Thursday CSE Customary Holiday"); the month
    # group is None for continuation rows that don't repeat the month
    # (e.g. "15th Thursday Tamil Thai Pongal Day").
    ROW_RE = re.compile(
        r'^(?:(January|February|March|April|May|June|July|August|September|October|November|December)\s+)?'
        r'(\d{1,2})[a-z]{2}\s+[A-Z][a-z]+day\s+(.+)$'
    )
    ISLAMIC_NAME_RE = re.compile(r'id-ul|milad|hadji|ramadan', re.IGNORECASE)

    def __init__(self):
        super().__init__(
            mic="XCOL",
            name="Colombo Stock Exchange",
            source_url="https://cdn.cse.lk/cmt/upload_report_file/QMEnyQ5BhnLphDgA_22Oct2025113922GMT_1761133162860.pdf",
            rate_limit=2.0
        )

    def parse_html(self, text: str) -> List[HolidayEntry]:
        """Parses PDF-extracted text (see PDFFetcher)."""
        if not text:
            return []

        year_match = re.search(r'HOLIDAYS FOR (\d{4})', text)
        if not year_match:
            return []
        year = int(year_match.group(1))

        holidays = []
        current_month = None
        last_date = None

        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue

            if re.match(r'^Yours faithfully', line, re.IGNORECASE):
                # End of the circular's substantive content -- the
                # signatory's name/title below this point must not be
                # swept in as a continuation line for the last holiday.
                break

            if self.MONTH_HEADING_RE.match(line):
                # Month appears alone on its own line (no date on the same
                # line) -- still supported alongside the same-line case
                # below.
                current_month = line
                last_date = None
                continue

            row_match = self.ROW_RE.match(line)
            if row_match:
                month_prefix, day, name = row_match.groups()
                if month_prefix:
                    current_month = month_prefix
                if not current_month:
                    continue  # a date row before any month context -- skip
                try:
                    date_obj = datetime.strptime(f"{current_month} {day} {year}", "%B %d %Y")
                except ValueError:
                    continue
                last_date = date_obj
            elif current_month and last_date:
                # A continuation line: another holiday on the same date as
                # the previous row (e.g. "Vesak Full Moon Poya Day" with no
                # date of its own, following "May Day" on May 1st)
                name = line
                date_obj = last_date
            else:
                continue

            name = name.strip()
            if not name:
                continue

            is_islamic = bool(self.ISLAMIC_NAME_RE.search(name))
            holidays.append(HolidayEntry(
                date=date_obj.strftime('%Y-%m-%d'),
                name=name,
                status="closed",
                source_url=self.source_url,
                predicted=True if (is_islamic and self._is_future(date_obj.strftime('%Y-%m-%d'))) else None
            ))

        # Merge entries that land on the same date (confirmed in the real
        # data -- May Day and Vesak Full Moon Poya Day can coincide) into a
        # single HolidayEntry with a combined name. ExchangeData.validate()
        # rejects duplicate dates outright, and changing that core
        # constraint would ripple into every other fetcher and the schema
        # itself -- merging here is the conservative fix, and it's also
        # arguably more correct: a calendar consumer wants one entry per
        # actual non-trading day, not two entries claiming the same date.
        by_date: Dict[str, HolidayEntry] = {}
        for h in holidays:
            if h.date in by_date:
                existing = by_date[h.date]
                combined_name = f"{existing.name} / {h.name}"
                by_date[h.date] = HolidayEntry(
                    date=h.date,
                    name=combined_name,
                    status="closed",
                    source_url=self.source_url,
                    predicted=(existing.predicted or h.predicted) if (existing.predicted is not None or h.predicted is not None) else None
                )
            else:
                by_date[h.date] = h

        return list(by_date.values())

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Colombo Stock Exchange holiday calendar"""
        pdf_bytes = self._make_binary_request()
        if not pdf_bytes:
            raise FetchError("Failed to fetch CSE circular PDF")

        text = self._extract_pdf_text(pdf_bytes)
        holidays = self.parse_html(text)
        if not holidays:
            raise ParseError("No holidays found for XCOL")

        data = ExchangeData(
            code="XCOL",
            mic="XCOL",
            name=self.name,
            timezone="Asia/Colombo",
            regular_open="09:30",
            regular_close="14:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="LKR",
            country="Sri Lanka",
            city="Colombo"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class GhanaExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Ghana Stock Exchange (XGSE) holidays.

    Verified live 2026-09-06: gse.com.gh/events/ is real, static WordPress
    HTML (found via direct site navigation after two search-based misses --
    the site's own "Events & Holidays" nav link, not indexed cleanly by
    search). Real table with names, including Islamic holidays (Eid-Ul-Fitr,
    Eid-Al-Adha, marked "***" by GSE itself: "Dates are subject to the
    visibility of the New Moon" -- mapped to predicted=True).

    HANDLES ALTERNATE-DATE ROWS: some rows list two possible dates separated
    by "/" (e.g. "Friday July 1st/3rd" for Republic Day, "Monday December
    26th/28th" for Boxing Day) because the holiday shifts to a different day
    depending on what weekday the base date falls on. The given weekday name
    is used to disambiguate: each candidate day is checked against the known
    year, and the one whose computed weekday matches the stated "Day" column
    is used. Confirmed against 2026 specifically: July 1 is a Wednesday and
    July 3 is a Friday, so "Friday July 1st/3rd" resolves to July 3.
    """

    YEAR_RE = re.compile(r'Public Holidays for the year\s+(\d{4})')
    ROW_RE = re.compile(
        r'^([A-Za-z]+)\s*\|\s*([A-Za-z]+)\s+(\d{1,2})\s*(?:st|nd|rd|th)?(?:/(\d{1,2})\s*(?:st|nd|rd|th)?)?\s*\|\s*(.+)$'
    )
    LUNAR_NAME_RE = re.compile(r'eid', re.IGNORECASE)
    MONTHS = ["January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"]

    def __init__(self):
        super().__init__(
            mic="XGSE",
            name="Ghana Stock Exchange",
            source_url="https://gse.com.gh/events/",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        page_text = soup.get_text(" ", strip=True)

        year_match = re.search(r'Public Holidays for the year (\d{4})', page_text)
        if not year_match:
            return []
        year = int(year_match.group(1))

        holidays = []
        tables = soup.find_all('table')
        for table in tables:
            for row in table.find_all('tr'):
                cells = row.find_all(['td', 'th'])
                if len(cells) < 3:
                    continue

                weekday_text = cells[0].get_text(strip=True)
                date_text = cells[1].get_text(strip=True)
                name = cells[2].get_text(strip=True)

                if not name or '***' in date_text or weekday_text == '***':
                    # Eid dates aren't given a specific date on this page
                    # ("*** | *** | Eid-Ul-Fitr") -- skip rather than guess
                    continue

                # Parse "Month Day" or "Month Day1st/Day2nd" (alternate dates)
                date_match = re.match(
                    r'([A-Za-z]+)\s+(\d{1,2})\s*(?:st|nd|rd|th)?(?:/(\d{1,2})\s*(?:st|nd|rd|th)?)?',
                    date_text
                )
                if not date_match:
                    continue
                month_name, day1, day2 = date_match.groups()
                if month_name not in self.MONTHS:
                    continue

                candidates = [day1] + ([day2] if day2 else [])
                chosen_date = None
                for day in candidates:
                    try:
                        candidate_date = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                    except ValueError:
                        continue
                    if candidate_date.strftime('%A') == weekday_text or len(candidates) == 1:
                        chosen_date = candidate_date
                        break
                if chosen_date is None:
                    continue

                is_lunar = bool(self.LUNAR_NAME_RE.search(name))
                holidays.append(HolidayEntry(
                    date=chosen_date.strftime('%Y-%m-%d'),
                    name=name,
                    status="closed",
                    source_url=self.source_url,
                    predicted=True if (is_lunar and self._is_future(chosen_date.strftime('%Y-%m-%d'))) else None
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Ghana Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch GSE page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XGSE")

        data = ExchangeData(
            code="XGSE",
            mic="XGSE",
            name=self.name,
            timezone="Africa/Accra",
            regular_open="10:00",
            regular_close="15:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="GHS",
            country="Ghana",
            city="Accra"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class BermudaExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Bermuda Stock Exchange (XBDA) holidays.

    Verified live 2026-09-06: bsx.com/trading-hours-and-holidays is real,
    static (Drupal 11) HTML -- one of the cleanest sources in this entire
    registry, multi-year (2024-2027), transposed table format like NYSE's,
    real names, with a Christmas Eve early-close note ("2pm AST Close").
    """

    MONTHS = ["January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"]
    YEAR_RE = re.compile(r'^(20\d{2})$')
    DATE_RE = re.compile(
        r'([A-Z][a-z]+)\s+(\d{1,2})(?:\s+and\s+([A-Z][a-z]+)?\s*(\d{1,2}))?'
    )

    def __init__(self):
        super().__init__(
            mic="XBDA",
            name="Bermuda Stock Exchange",
            source_url="https://www.bsx.com/trading-hours-and-holidays",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        tables = soup.find_all('table')
        for table in tables:
            rows = table.find_all('tr')
            if not rows:
                continue
            header_cells = rows[0].find_all(['th', 'td'])
            headers = [c.get_text(strip=True) for c in header_cells]

            year_cols = []
            for idx, h in enumerate(headers):
                if self.YEAR_RE.match(h):
                    year_cols.append((idx, int(h)))
            if not year_cols:
                continue

            for row in rows[1:]:
                cells = row.find_all(['td', 'th'])
                if not cells:
                    continue
                name = cells[0].get_text(" ", strip=True)
                # Strip footnote markers and parenthetical asides for the name
                clean_name = re.sub(r'\*+', '', name)
                clean_name = re.sub(r'\([^)]*\)', '', clean_name).strip()
                if not clean_name:
                    continue

                for col_idx, year in year_cols:
                    if col_idx >= len(cells):
                        continue
                    date_text = cells[col_idx].get_text(" ", strip=True)
                    date_text_clean = re.sub(r'\*+', '', date_text)

                    for month_match in re.finditer(
                        r'([A-Z][a-z]+)\s+(\d{1,2})', date_text_clean
                    ):
                        month_name, day = month_match.groups()
                        if month_name not in self.MONTHS:
                            continue
                        try:
                            date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                        except ValueError:
                            continue

                        status = "early_close" if "AST Close" in name else "closed"
                        holidays.append(HolidayEntry(
                            date=date_obj.strftime('%Y-%m-%d'),
                            name=clean_name,
                            status=status,
                            source_url=self.source_url
                        ))

        # De-duplicate
        seen = set()
        deduped = []
        for h in holidays:
            key = (h.date, h.name)
            if key not in seen:
                seen.add(key)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Bermuda Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch BSX page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XBDA")

        data = ExchangeData(
            code="XBDA",
            mic="XBDA",
            name=self.name,
            timezone="Atlantic/Bermuda",
            regular_open="09:00",
            regular_close="16:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="BMD",
            country="Bermuda",
            city="Hamilton"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class CaymanExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Cayman Islands Stock Exchange (XCAY) holidays.

    Verified live 2026-09-06: csx.ky/aboutus/holidays.asp is real, static
    HTML with two full year sections (2025 and 2026) both present in the
    raw response. Format: "Weekday | Day(ordinal) Month | Holiday Name" per
    row, with anchor links (#2025, #2026) navigating within the same page
    rather than separate pages.
    """

    ROW_RE = re.compile(
        r'^([A-Za-z]+)\s*\|\s*(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]+)\s*\|\s*(.+)$'
    )
    MONTHS = ["January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"]

    def __init__(self):
        super().__init__(
            mic="XCAY",
            name="Cayman Islands Stock Exchange",
            source_url="https://www.csx.ky/aboutus/holidays.asp",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        # This page has two distinct year tables (2025, 2026) but no
        # explicit year heading immediately above each -- infer the year
        # from position (first table = earlier year based on anchor order)
        # is unreliable, so instead detect year via the first row's date:
        # if the date is Jan 1 and we haven't assigned a year yet, treat
        # tables in document order as consecutive years starting from
        # whatever year contains a January-1-on-the-correct-weekday match.
        # Simpler and more robust: this page's two tables are chronological
        # (current year first per site convention observed), determined by
        # checking which of two plausible years makes "New Year's Day"'s
        # given weekday correct.
        tables = soup.find_all('table')
        candidate_years = list(range(datetime.now().year - 1, datetime.now().year + 3))

        for table in tables:
            rows = table.find_all('tr')
            if not rows:
                continue

            first_row_cells = rows[0].find_all(['td', 'th'])
            if len(first_row_cells) < 3:
                continue
            first_weekday = first_row_cells[0].get_text(strip=True)
            first_date_text = first_row_cells[1].get_text(strip=True)
            day_match = re.match(r'(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]+)', first_date_text)
            if not day_match:
                continue
            day, month_name = day_match.groups()

            table_year = None
            for y in candidate_years:
                try:
                    d = datetime.strptime(f"{month_name} {day} {y}", "%B %d %Y")
                except ValueError:
                    continue
                if d.strftime('%A') == first_weekday:
                    table_year = y
                    break
            if table_year is None:
                continue

            for row in rows:
                cells = row.find_all(['td', 'th'])
                if len(cells) < 3:
                    continue
                weekday_text = cells[0].get_text(strip=True)
                date_text = cells[1].get_text(strip=True)
                name = cells[2].get_text(strip=True)

                day_match = re.match(r'(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]+)', date_text)
                if not day_match or not name:
                    continue
                day, month_name = day_match.groups()
                if month_name not in self.MONTHS:
                    continue

                try:
                    date_obj = datetime.strptime(f"{month_name} {day} {table_year}", "%B %d %Y")
                except ValueError:
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name,
                    status="closed",
                    source_url=self.source_url
                ))

        seen = set()
        deduped = []
        for h in holidays:
            key = (h.date, h.name)
            if key not in seen:
                seen.add(key)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Cayman Islands Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch CSX page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XCAY")

        data = ExchangeData(
            code="XCAY",
            mic="XCAY",
            name=self.name,
            timezone="America/Cayman",
            regular_open="07:05",
            regular_close="12:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="KYD",
            country="Cayman Islands",
            city="George Town"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class LuxembourgExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Luxembourg Stock Exchange (XLUX) holidays.

    Verified live 2026-09-06: luxse.com/trading/opening-hours-and-closing-days
    is real, static HTML, but genuinely sparse: only ONE closing day (25
    December, Christmas Day) and one "will not be closed despite being a
    public holiday" exception (23 June, National Day) were present in the
    raw response for 2026. This may accurately reflect LuxSE's actual
    calendar -- it's primarily an international bond/fund listing venue,
    not a high-volume retail equity market, and may genuinely observe far
    fewer closures than typical exchanges -- or the page may render
    additional entries client-side that weren't captured. NOT assumed to be
    complete; flagged explicitly rather than silently presented as
    equivalent in confidence to richer sources like XBDA or XMAL.
    """

    DAY_RE = re.compile(
        r'([A-Z][a-z]+)\s+(\d{1,2})\s+([A-Z][a-z]+)'  # "Friday 25 December"
    )
    MONTHS = {"January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"}

    def __init__(self):
        super().__init__(
            mic="XLUX",
            name="Luxembourg Stock Exchange",
            source_url="https://www.luxse.com/trading/opening-hours-and-closing-days",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        page_text = soup.get_text("\n", strip=True)

        year_match = re.search(r'Closing days\s+(\d{4})', page_text)
        if not year_match:
            return []
        year = int(year_match.group(1))

        # Only the section BEFORE the "will not be closed" sentence
        # represents real closures; everything after is exceptions
        # (exchange stays open) and must be excluded.
        exception_marker = re.search(
            r'which are public holidays, the Luxembourg Stock Exchange will not be closed',
            page_text
        )
        closures_section = page_text[:exception_marker.start()] if exception_marker else page_text

        holidays = []
        for match in self.DAY_RE.finditer(closures_section):
            weekday, day, month_name = match.groups()
            if month_name not in self.MONTHS:
                continue
            try:
                date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
            except ValueError:
                continue

            # Find the holiday name on the next line in the original text
            idx = page_text.find(match.group(0))
            after = page_text[idx + len(match.group(0)):idx + len(match.group(0)) + 60]
            name = after.strip().split('\n')[0].strip() or "Closing Day"

            holidays.append(HolidayEntry(
                date=date_obj.strftime('%Y-%m-%d'),
                name=name,
                status="closed",
                source_url=self.source_url,
                note="Source page lists very few closures (verified: only 1 for 2026) -- may be genuinely accurate for this listing-focused exchange, or may omit entries rendered client-side. Not confirmed complete."
            ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Luxembourg Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch LuxSE page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XLUX")

        data = ExchangeData(
            code="XLUX",
            mic="XLUX",
            name=self.name,
            timezone="Europe/Luxembourg",
            regular_open="09:00",
            regular_close="17:40",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="EUR",
            country="Luxembourg",
            city="Luxembourg"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class MaltaExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Malta Stock Exchange (XMAL) holidays.

    Verified live 2026-09-06: borzamalta.com.mt/trading is real, static
    HTML with a rich table (DATE | HOLIDAY | TRADING | SETTLEMENT) spanning
    late 2025 into 2026. The TRADING column explicitly distinguishes real
    closures ("Non-trading day") from foreign-holiday settlement-only
    notices ("Normal trading day", labeled "US Holiday" / "UK Holiday" /
    "US and UK Holiday") -- the same foreign-holiday-exclusion pattern seen
    in XTSE (Tier 4) and XBSP (Tier 6). Only "Non-trading day" rows are
    real MSE closures.
    """

    ROW_RE = re.compile(
        r'([A-Z][a-z]+)\s+(\d{1,2})\s+([A-Z][a-z]+)\s+(\d{4})'
    )
    MONTHS = {"January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"}

    def __init__(self):
        super().__init__(
            mic="XMAL",
            name="Malta Stock Exchange",
            source_url="https://www.borzamalta.com.mt/trading",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        holidays = []

        tables = soup.find_all('table')
        for table in tables:
            header_row = table.find('tr')
            if not header_row:
                continue
            headers = [c.get_text(strip=True).upper() for c in header_row.find_all(['th', 'td'])]
            if 'DATE' not in headers or 'TRADING' not in headers:
                continue
            date_idx = headers.index('DATE')
            holiday_idx = headers.index('HOLIDAY') if 'HOLIDAY' in headers else date_idx + 1
            trading_idx = headers.index('TRADING')

            for row in table.find_all('tr')[1:]:
                cells = row.find_all(['td', 'th'])
                if len(cells) <= max(date_idx, holiday_idx, trading_idx):
                    continue

                date_text = cells[date_idx].get_text(" ", strip=True)
                name = cells[holiday_idx].get_text(" ", strip=True)
                trading_status = cells[trading_idx].get_text(" ", strip=True)

                if 'non-trading' not in trading_status.lower():
                    continue  # foreign holiday, MSE trades normally

                date_match = self.ROW_RE.search(date_text)
                if not date_match or not name:
                    continue
                _, day, month_name, year = date_match.groups()
                if month_name not in self.MONTHS:
                    continue

                try:
                    date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                except ValueError:
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name,
                    status="closed",
                    source_url=self.source_url
                ))

        seen = set()
        deduped = []
        for h in holidays:
            key = (h.date, h.name)
            if key not in seen:
                seen.add(key)
                deduped.append(h)
        return deduped

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Malta Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch Malta Stock Exchange page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XMAL")

        data = ExchangeData(
            code="XMAL",
            mic="XMAL",
            name=self.name,
            timezone="Europe/Malta",
            regular_open="09:30",
            regular_close="15:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="EUR",
            country="Malta",
            city="Valletta"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class ZagrebExchangeFetcher(ExchangeFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Zagreb Stock Exchange (XZAG) holidays.

    Verified live 2026-09-06: zse.hr's "Trading calendar in 2026" news post
    is real, static HTML with a clean table, real names, single year
    (2026-specific news-post URL -- same annual-URL-update pattern as
    XMOS/XBUD/XWBO).
    """

    ROW_RE = re.compile(
        r'([A-Z][a-z]+)\s*\*{0,2}([A-Z][a-z]+)\s+(\d{1,2})[a-z]{2}\*{0,2}\s*(.+)'
    )
    MONTHS = {"January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December"}

    def __init__(self):
        super().__init__(
            mic="XZAG",
            name="Zagreb Stock Exchange",
            source_url="https://zse.hr/en/trading-calendar-in-2026/3260",
            rate_limit=2.0
        )

    def parse_html(self, html: str) -> List[HolidayEntry]:
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        page_text = soup.get_text(" ", strip=True)

        year_match = re.search(r'In\s+(\d{4}),\s+Zagreb Stock Exchange', page_text)
        if not year_match:
            return []
        year = int(year_match.group(1))

        holidays = []
        tables = soup.find_all('table')
        for table in tables:
            for row in table.find_all('tr'):
                cells = row.find_all(['td', 'th'])
                if len(cells) < 3:
                    continue

                date_text = cells[1].get_text(" ", strip=True)
                name = cells[2].get_text(" ", strip=True)

                date_match = re.search(r'([A-Za-z]+)\s+(\d{1,2})', date_text)
                if not date_match or not name:
                    continue
                month_name, day = date_match.groups()
                if month_name not in self.MONTHS:
                    continue

                try:
                    date_obj = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                except ValueError:
                    continue

                holidays.append(HolidayEntry(
                    date=date_obj.strftime('%Y-%m-%d'),
                    name=name,
                    status="closed",
                    source_url=self.source_url
                ))

        return holidays

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        """Fetch Zagreb Stock Exchange holiday calendar"""
        html = self._make_request()
        if not html:
            raise FetchError("Failed to fetch ZSE page")

        holidays = self.parse_html(html)
        if not holidays:
            raise ParseError("No holidays found for XZAG")

        data = ExchangeData(
            code="XZAG",
            mic="XZAG",
            name=self.name,
            timezone="Europe/Zagreb",
            regular_open="09:30",
            regular_close="16:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="EUR",
            country="Croatia",
            city="Zagreb"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class XISTFetcher(PDFFetcher):
    # Source publishes approximately every 400 days.
    MAX_AGE_DAYS = 400

    """
    Fetcher for Borsa Istanbul (XIST) holidays.

    Verified live 2026-10-01: borsaistanbul.com publishes one PDF per
    market segment (equity, debt-securities, precious-metals, derivatives).
    Only the equity PDF is used here. This corrects the 2026-09-04
    BLOCKED.md note, which described "four market-segment tables in one
    PDF" and a debt-securities table carrying US holidays (MLK,
    Thanksgiving). In fact the equity PDF is a separate file and
    contains only Turkish market closures.

    Extraction uses pdfplumber.extract_text(), not extract_tables():
    the equity PDF is a plain two-column list, and its text order is
    correct. The 2026-09-04 entry's "dates out of chronological order"
    observation was about the combined-document hypothesis, not the
    actual equity file.

    Year-specific URL: one PDF per year, named
    equity-market-{year}-holiday-schedule.pdf since 2023 (2023, 2024 and
    2026 checked 2026-11-19; 2021 used EquityMarket2021HolidaySchedule.pdf).
    fetch() tries the current year, then the next (the HKEX pattern):
    Borsa Istanbul announces the next year's schedule in December (the
    2026 set came with announcement 41625 of 2025-12-04), so in January the
    current-year file exists and in December both may. Holidays from every
    PDF found are merged. SourceMissingError (FAIL) is raised only when
    every candidate URL is gone (404/410 or robots.txt); a flaky response on
    any candidate with no PDF found is a FetchError and is retried. If the
    naming changes, every candidate 404s and the run FAILs, which is the
    signal to update URL_TEMPLATE.
    """

    URL_TEMPLATE = (
        "https://www.borsaistanbul.com/files/"
        "equity-market-{year}-holiday-schedule.pdf"
    )

    # Matches "1 January 2026 Wednesday" and "January 1, 2026" shapes.
    _LINE_RE = re.compile(
        r"(?P<day>\d{1,2})\s+(?P<month>[A-Z][a-z]+)\s+(?P<year>\d{4})"
        r"|"
        r"(?P<month2>[A-Z][a-z]+)\s+(?P<day2>\d{1,2}),?\s+(?P<year2>\d{4})",
    )

    _MONTHS = {
        "January": 1, "February": 2, "March": 3, "April": 4,
        "May": 5, "June": 6, "July": 7, "August": 8,
        "September": 9, "October": 10, "November": 11, "December": 12,
    }

    def __init__(self):
        super().__init__(
            mic="XIST",
            name="Borsa Istanbul",
            source_url=self.URL_TEMPLATE.format(year=self._current_year()),
            rate_limit=2.0,
        )

    @staticmethod
    def _current_year() -> int:
        return datetime.now().year

    def candidate_urls(self) -> List[str]:
        """The current year's PDF URL, then the next year's."""
        year = self._current_year()
        return [self.URL_TEMPLATE.format(year=y) for y in (year, year + 1)]

    def _extract_year(self, text: str) -> Optional[int]:
        """The equity PDF's own year comes from the heading
        'BORSA İSTANBUL A.Ş. EQUITY MARKET <YYYY> HOLIDAY SCHEDULE'.
        Fall back to the current year if the heading is reformatted."""
        m = re.search(r"EQUITY MARKET\s+(\d{4})", text)
        if m:
            return int(m.group(1))
        m = re.search(r"HOLIDAY SCHEDULE\s+(\d{4})", text)
        if m:
            return int(m.group(1))
        return None

    def parse_html(self, text: str) -> List[HolidayEntry]:
        """Parse PDF-extracted text. Filters to the PDF's own year:
        settlement notes mention adjacent years ('December 30, 2025 will
        take place on January 2, 2026') and those dates are not
        closures."""
        if not text:
            return []

        pdf_year = self._extract_year(text)
        if pdf_year is None:
            return []

        out: List[HolidayEntry] = []
        seen: set = set()
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            m = self._LINE_RE.search(line)
            if not m:
                continue

            if m.group("month"):
                month_name = m.group("month")
                day = int(m.group("day"))
                year = int(m.group("year"))
            else:
                month_name = m.group("month2")
                day = int(m.group("day2"))
                year = int(m.group("year2"))

            if month_name not in self._MONTHS:
                continue
            if year != pdf_year:
                continue
            try:
                d = datetime(year, self._MONTHS[month_name], day)
            except ValueError:
                continue
            iso = d.strftime("%Y-%m-%d")
            if iso in seen:
                continue
            seen.add(iso)

            # Name is the rest of the line after the date tokens.
            name = line
            for token in (month_name, str(day), str(year)):
                name = name.replace(token, " ", 1)
            name = re.sub(r"\s+", " ", name).strip(" ,-.")
            out.append(HolidayEntry(
                date=iso,
                name=name or "BIST Holiday",
                status="closed",
                source_url=self.source_url,
            ))

        out.sort(key=lambda h: h.date)
        return out

    @retry(max_attempts=3, delay=2.0, backoff=2.0, exceptions=(FetchError,))
    def fetch(self) -> Optional[ExchangeData]:
        urls = self.candidate_urls()
        found: List[str] = []
        gone: List[str] = []
        flaky: List[str] = []
        holidays: List[HolidayEntry] = []
        for url in urls:
            self.source_url = url
            pdf_bytes = self._make_binary_request()
            if not pdf_bytes:
                reason = self._source_missing_reason()
                if reason:
                    gone.append(f"{url} ({reason})")
                else:
                    flaky.append(f"{url} (request failed)")
                continue
            # borsaistanbul.com sometimes answers 200 with something that is
            # not a PDF (a challenge or error page). Without this check the
            # parser swallowed that as "no text" and the run died with a
            # ParseError ("No holidays found"), which reads as a changed
            # page. A response that is not a PDF is a flaky source, not a
            # parser problem.
            if not pdf_bytes.startswith(b"%PDF-"):
                flaky.append(
                    f"{url} (not a PDF (bytes={len(pdf_bytes)}, "
                    f"first_bytes={pdf_bytes[:20]!r}))"
                )
                continue
            found.append(url)
            holidays.extend(self.parse_html(self._extract_pdf_text(pdf_bytes)))

        if not found:
            if flaky:
                raise FetchError(
                    "Failed to fetch Borsa Istanbul equity PDF: "
                    + "; ".join(flaky + gone)
                )
            # Every candidate is gone: the naming changed or the PDFs moved,
            # which needs a code change, not a retry.
            raise SourceMissingError(
                "Borsa Istanbul equity PDF is gone for every candidate year: "
                + "; ".join(gone)
            )

        self.source_url = found[0]
        by_date = {}
        for h in holidays:
            by_date.setdefault(h.date, h)
        holidays = [by_date[d] for d in sorted(by_date)]
        if not holidays:
            raise ParseError("No holidays found for XIST")

        data = ExchangeData(
            code="XIST",
            mic="XIST",
            name=self.name,
            timezone="Europe/Istanbul",
            regular_open="10:00",
            regular_close="18:07",
            holidays=holidays,
            source_urls=found,
            currency="TRY",
            country="Turkey",
            city="Istanbul",
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class XSWXFetcher(ExchangeFetcher):
    """
    Fetcher for SIX Swiss Exchange (XSWX) trading holidays, read from the
    rendered DOM (tools/fetch_render.py, Playwright), not from the PDF.

    Source: the "Trading Holiday Calendar" tab (the default tab) of
    six-group.com's trading-currency-holiday-calendar page. A React
    component renders an h3 "Market Holidays of the Swiss Stock Exchange"
    followed by a ReactTable; each div.rt-tr row holds three div.rt-td
    cells: weekday, date (DD.MM.YYYY), holiday name. The page also has a
    "Currency Holiday Calendar" tab (national-bank holidays per currency);
    that tab is never read and never merged.

    Contract (ADR 0010 / fetch_render.py): if the page cannot be read the
    fetcher raises ParseError/FetchError with a reason that starts with
    "BLOCKED:". It never returns an empty or guessed holiday list. A row
    with a missing cell, an unparseable date, or a weekday that disagrees
    with its date is skipped and counted in ``last_note``.

    Known limit: the year selector (2026, 2027) is client-side, and
    render_js() does not expose the Playwright page, so only the default
    year is read. The gap is recorded in ``last_note``.

    Source of the DOM structure: reconnaissance extract of 2026-11-07
    (tests/fixtures/xswx_calendar.html). Not yet verified from CI.
    """

    # The page lists the current and the next year; assumed to change about
    # once a year (not measured).
    MAX_AGE_DAYS = 400

    TRADING_H3 = "Market Holidays of the Swiss Stock Exchange"
    TRADING_TAB = "Trading Holiday Calendar"
    WAIT_SELECTOR = "[class*=calendar]"
    DATE_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
    WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

    def __init__(self):
        super().__init__(
            mic="XSWX",
            name="SIX Swiss Exchange",
            source_url=("https://www.six-group.com/en/market-data/news-tools/"
                        "trading-currency-holiday-calendar.html"),
            rate_limit=2.0
        )
        self.last_note: str = ""
        self._render_error: str = ""

    @staticmethod
    def _fetch_render_module():
        try:
            import fetch_render
        except ImportError:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import fetch_render
        return fetch_render

    def _make_request(self) -> Optional[str]:
        """Render the page with Playwright (render_js), honoring robots.txt
        and the rate limiter like the other transports."""
        if not self._check_robots_allowed():
            self._render_error = "robots.txt disallows the page"
            logger.error(f"robots.txt disallows fetching {self.source_url} for {self.mic}")
            return None

        self.rate_limiter.wait_if_needed(self.mic)
        fr = self._fetch_render_module()
        try:
            html = fr.render_js(self.source_url, self.WAIT_SELECTOR, timeout=90)
        except fr.RenderTimeout as e:
            self._render_error = str(e)
            logger.error(f"{self.mic}: {e}")
            return None
        except Exception as e:  # Playwright missing, browser crash, network
            self._render_error = f"{type(e).__name__}: {e}"
            logger.error(f"{self.mic}: render failed: {self._render_error}")
            return None

        self.rate_limiter.mark_request(self.mic)
        self._record_manifest(html.encode("utf-8"), status="ok")
        return html

    def parse_html(self, html: str) -> List[HolidayEntry]:
        self.last_note = ""
        if not html or not html.strip():
            raise ParseError("BLOCKED: rendered page is empty")

        soup = BeautifulSoup(html, "html.parser")
        component = soup.select_one("div.six-dynamic__trading-and-settlement-calendar")
        if component is None:
            raise ParseError(
                "BLOCKED: the trading-and-settlement-calendar component is not "
                "in the rendered page; the page may have been restructured.")

        # The default tab must be the trading tab.
        checked = component.select_one("input[name=routing][checked]")
        if checked is not None and checked.parent is not None:
            tab = checked.parent.get_text(" ", strip=True)
            if tab != self.TRADING_TAB:
                raise ParseError(
                    f"BLOCKED: the default tab is {tab!r}, not "
                    f"{self.TRADING_TAB!r}; the page may have been restructured.")

        h3 = next((h for h in component.find_all("h3")
                   if h.get_text(" ", strip=True) == self.TRADING_H3), None)
        if h3 is None:
            raise ParseError(
                "BLOCKED: the Trading Holiday Calendar tab is not the default; "
                "the page may have been restructured.")

        container = h3.parent
        table = container.select_one("div.ReactTable") if container else None
        if table is None:
            raise ParseError("BLOCKED: no ReactTable follows the trading h3.")

        holidays: List[HolidayEntry] = []
        skipped = 0
        for row in table.select("div.rt-tbody div.rt-tr"):
            cells = row.find_all("div", class_="rt-td", recursive=False)
            if len(cells) < 3:
                skipped += 1
                continue
            weekday, date_text, name = (c.get_text(" ", strip=True) for c in cells[:3])
            m = self.DATE_RE.match(date_text)
            if not m or not name:
                skipped += 1
                continue
            day, month, year = (int(g) for g in m.groups())
            try:
                d = datetime(year, month, day)
            except ValueError:
                skipped += 1
                continue
            if self.WEEKDAYS[d.weekday()] != weekday:
                skipped += 1
                continue
            holidays.append(HolidayEntry(
                date=d.strftime("%Y-%m-%d"),
                name=name,
                status="closed",
                source_url=self.source_url
            ))

        if not holidays:
            raise ParseError("BLOCKED: the trading table has no readable rows.")

        notes = []
        if skipped:
            notes.append(f"{skipped} row(s) skipped (missing cell, bad date, or weekday mismatch)")
        loaded = {h.date[:4] for h in holidays}
        offered = [o.get("value", "").strip()
                   for o in component.select("select[name=Dropdown] option")]
        missing = sorted(y for y in offered if y and y not in loaded)
        if missing:
            notes.append(
                f"year(s) {', '.join(missing)} offered by the year selector but "
                f"not loaded: the selector is client-side and render_js() does "
                f"not expose the page")
        self.last_note = "; ".join(notes)
        return holidays

    def fetch(self) -> Optional[ExchangeData]:
        """Render and parse the XSWX Trading Holiday Calendar"""
        html = self._make_request()
        if not html:
            raise FetchError(
                f"BLOCKED: could not render the XSWX page"
                f"{': ' + self._render_error if self._render_error else ''}")

        holidays = self.parse_html(html)
        if self.last_note:
            logger.warning(f"XSWX: {self.last_note}")

        data = ExchangeData(
            code="XSWX",
            mic="XSWX",
            name=self.name,
            timezone="Europe/Zurich",
            regular_open="09:00",
            regular_close="17:30",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="CHF",
            country="Switzerland",
            city="Zurich"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class XBULFetcher(ExchangeFetcher):
    """
    Fetcher for the Bulgarian Stock Exchange (XBUL) non-trading days, read
    from the rendered DOM (tools/fetch_render.py, Playwright).

    Source: bse-sofia.bg/en/trading-calendar. A client-side component builds
    div.calendar: div#div_year_header holds the year; inside
    div#calendar_container, twelve div.months blocks each hold a div.name
    (the month) and a table whose tbody has 6 rows of 7 td cells, Monday
    first. A td whose class includes "holiday" is a non-trading day; its
    title attribute, when present, is the holiday name.

    Reading rules (the page marks every Saturday and Sunday "holiday"):
    - weekend cells are not recorded (weekends are already non-trading days;
      the registry has weekend_days [5, 6]); titled weekend holidays are
      listed in ``last_note``;
    - a weekday holiday cell without a title is recorded with the name
      "Holiday" (the source gives no name);
    - a titled cell that is not marked "holiday" is ambiguous and raises
      BLOCKED, as does anything that breaks the layout: no calendar div, no
      year, months not January to December in order, a row without 7 cells,
      a day that is not a date of that month, or a column that disagrees
      with the date's weekday.

    Only the year shown on the page is read. Not yet verified from CI; the
    DOM structure comes from the reconnaissance extract of 2026-11-08
    (tests/fixtures/xbul_calendar.html).
    """

    # The page shows a single year; assumed to change about once a year.
    MAX_AGE_DAYS = 400

    # Not "[class*=calendar]": that also matches the nav icon
    # <i class="icon-trading-calendar">, which is there before the calendar
    # renders, so the wait could return too early.
    WAIT_SELECTOR = "#calendar_container table"
    RENDER_TIMEOUT = 90
    MONTHS = ("January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December")

    def __init__(self):
        super().__init__(
            mic="XBUL",
            name="Bulgarian Stock Exchange",
            source_url="https://www.bse-sofia.bg/en/trading-calendar",
            rate_limit=2.0
        )
        self.last_note: str = ""
        self._render_error: str = ""

    @staticmethod
    def _fetch_render_module():
        try:
            import fetch_render
        except ImportError:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import fetch_render
        return fetch_render

    def _make_request(self) -> Optional[str]:
        """Render the page with Playwright (render_js), honoring robots.txt
        and the rate limiter like the other transports."""
        if not self._check_robots_allowed():
            self._render_error = "robots.txt disallows the page"
            logger.error(f"robots.txt disallows fetching {self.source_url} for {self.mic}")
            return None

        self.rate_limiter.wait_if_needed(self.mic)
        fr = self._fetch_render_module()
        try:
            html = fr.render_js(self.source_url, self.WAIT_SELECTOR,
                                timeout=self.RENDER_TIMEOUT)
        except fr.RenderTimeout as e:
            self._render_error = str(e)
            logger.error(f"{self.mic}: {e}")
            return None
        except Exception as e:  # Playwright missing, browser crash, network
            self._render_error = f"{type(e).__name__}: {e}"
            logger.error(f"{self.mic}: render failed: {self._render_error}")
            return None

        self.rate_limiter.mark_request(self.mic)
        self._record_manifest(html.encode("utf-8"), status="ok")
        return html

    def parse_html(self, html: str) -> List[HolidayEntry]:
        self.last_note = ""
        if not html or not html.strip():
            raise ParseError("BLOCKED: rendered page is empty")

        soup = BeautifulSoup(html, "html.parser")
        calendar_div = soup.select_one("div.calendar")
        if calendar_div is None:
            raise ParseError("BLOCKED: div.calendar is not in the rendered page; "
                             "the page may have been restructured.")

        header = calendar_div.select_one("#div_year_header")
        year_text = header.get_text(strip=True) if header is not None else ""
        if not re.fullmatch(r"\d{4}", year_text):
            raise ParseError(f"BLOCKED: the year header is missing or not a year "
                             f"({year_text!r}).")
        year = int(year_text)

        blocks = calendar_div.select("#calendar_container div.months")
        names = []
        for block in blocks:
            name_div = block.select_one("div.name")
            names.append(name_div.get_text(strip=True) if name_div is not None else "")
        if names != list(self.MONTHS):
            raise ParseError(f"BLOCKED: months are not January to December in "
                             f"order (got {names}).")

        holidays: List[HolidayEntry] = []
        weekend_titled: List[str] = []
        weekend_cells = 0
        untitled = 0
        for month, block in enumerate(blocks, start=1):
            table = block.find("table")
            rows = table.select("tbody tr") if table is not None else []
            if not rows:
                raise ParseError(f"BLOCKED: no table rows for {self.MONTHS[month - 1]}.")
            for row in rows:
                cells = row.find_all("td", recursive=False)
                if len(cells) != 7:
                    raise ParseError(f"BLOCKED: a {self.MONTHS[month - 1]} row has "
                                     f"{len(cells)} cells, not 7.")
                for column, cell in enumerate(cells):
                    text = cell.get_text(strip=True)
                    if not text:
                        continue
                    if not text.isdigit():
                        raise ParseError(f"BLOCKED: cell text {text!r} in "
                                         f"{self.MONTHS[month - 1]} is not a day.")
                    try:
                        day = datetime(year, month, int(text))
                    except ValueError:
                        raise ParseError(f"BLOCKED: {year}-{month:02d}-{text} is not a date.")
                    if day.weekday() != column:
                        raise ParseError(f"BLOCKED: {day:%Y-%m-%d} sits in column {column} "
                                         f"but is weekday {day.weekday()}.")

                    title = (cell.get("title") or "").strip()
                    is_holiday = "holiday" in (cell.get("class") or [])
                    if title and not is_holiday:
                        raise ParseError(f"BLOCKED: {day:%Y-%m-%d} has a title "
                                         f"({title!r}) but is not marked as a holiday.")
                    if not is_holiday:
                        continue
                    if day.weekday() >= 5:
                        weekend_cells += 1
                        if title:
                            weekend_titled.append(f"{day:%Y-%m-%d} {title}")
                        continue
                    if not title:
                        untitled += 1
                    holidays.append(HolidayEntry(
                        date=day.strftime("%Y-%m-%d"),
                        name=title or "Holiday",
                        status="closed",
                        source_url=self.source_url
                    ))

        if not holidays:
            raise ParseError("BLOCKED: the calendar has no weekday holidays.")

        notes = [f"only {year}, the year shown on the page, is read"]
        if untitled:
            notes.append(f"{untitled} weekday holiday cell(s) have no title and are "
                         f"recorded as 'Holiday'")
        if weekend_cells:
            notes.append(f"{weekend_cells} weekend cell(s) not recorded (weekends are "
                         f"already non-trading days)")
        if weekend_titled:
            notes.append("titled weekend holidays not recorded: " + "; ".join(weekend_titled))
        self.last_note = "; ".join(notes)
        return holidays

    def fetch(self) -> Optional[ExchangeData]:
        """Render and parse the XBUL trading calendar"""
        html = self._make_request()
        if not html:
            raise FetchError(
                f"BLOCKED: could not render the XBUL page"
                f"{': ' + self._render_error if self._render_error else ''}")

        holidays = self.parse_html(html)
        logger.warning(f"XBUL: {self.last_note}")

        data = ExchangeData(
            code="XBUL",
            mic="XBUL",
            name=self.name,
            timezone="Europe/Sofia",
            regular_open="09:30",
            regular_close="14:00",
            holidays=holidays,
            source_urls=[self.source_url],
            currency="EUR",
            country="Bulgaria",
            city="Sofia"
        )

        errors = data.validate()
        if errors:
            raise ValidationError(f"Invalid data: {', '.join(errors)}")

        return data


class ExchangeFetcherRegistry:
    """Registry of available exchange fetchers"""
    
    def __init__(self):
        self.fetchers: Dict[str, ExchangeFetcher] = {}
        self._register_default_fetchers()
    
    def _register_default_fetchers(self):
        """Register default fetchers"""
        self.register(NYSEFetcher())
        self.register(NASDAQFetcher())
        self.register(LSEFetcher())
        self.register(XETRFetcher())
        self.register(ASXFetcher())
        self.register(EuronextParisFetcher())
        self.register(EuronextAmsterdamFetcher())
        self.register(TokyoFetcher())
        self.register(SSEFetcher())
        self.register(SZSEFetcher())
        self.register(HKEXFetcher())
        # All 10 originally-scoped Tier 1 exchanges now have automated
        # fetchers as of 2026-08-27. See docs/fetcher_verification.md.

        # Tier 2 (regional hubs) -- only 3 of 10 verified buildable; see
        # docs/fetcher_verification.md and BLOCKED.md for the other 7
        # (XSES, XSWX, XKRX, XBOM, XNSE, XJKT blocked; XTAI unresolved).
        self.register(TSXFetcher())
        self.register(BMEMadridFetcher())
        self.register(SaudiExchangeFetcher())

        # Tier 3 (Gulf/EMEA) -- 3 of 10 verified buildable so far
        # (XDFM, XKUW, XMOS); see docs/fetcher_verification.md and
        # BLOCKED.md for the other 7 (XTAD, XBAH, DSMD, XCAI, XJSE, XIST
        # blocked; XMUS not yet verified).
        self.register(XDFMFetcher())
        self.register(BoursaKuwaitFetcher())
        self.register(MOEXFetcher())

        # Tier 4 (European smaller markets) -- 8 of 10 verified buildable
        # (XWBO, XWAR, XPRA, XBUD, XDUB, XBRU, XLIS, XOSL); XAMS already
        # registered above from Tier 1. Only XATH blocked (visual-grid PDF,
        # same problem as XSWX). See docs/fetcher_verification.md.
        self.register(ViennaFetcher())
        self.register(WarsawFetcher())
        self.register(PragueFetcher())
        self.register(BudapestFetcher())
        self.register(EuronextDublinFetcher())
        self.register(EuronextBrusselsFetcher())
        self.register(EuronextLisbonFetcher())
        self.register(EuronextOsloFetcher())

        # Tier 5 (Nordic/Baltic) -- 7 of 7 buildable via two shared
        # fetchers, confirming the "shared structure" hypothesis (like
        # Euronext in Tier 4). See docs/fetcher_verification.md.
        self.register(StockholmFetcher())
        self.register(HelsinkiFetcher())
        self.register(CopenhagenFetcher())
        self.register(IcelandFetcher())
        self.register(TallinnFetcher())
        self.register(RigaFetcher())
        self.register(VilniusFetcher())

        # Tier 6 (emerging markets) -- 3 of 10 verified buildable
        # (XBSP, XMEX, XBUE); 2 confirmed blocked (XSGO, XKLS); 5 not
        # verified within this round's budget (XBOG, XLIM, XPHS, XBKK,
        # XSTC). See docs/fetcher_verification.md and BLOCKED.md.
        self.register(B3BrazilFetcher())
        self.register(BMVMexicoFetcher())
        self.register(BymaArgentinaFetcher())

        # Tier 7 (Africa/South Asia) -- 4 of 9 verified buildable
        # (XNSA, XBRV, XCOL), plus XSTC resolving the one Tier 6 carryover
        # (XSTC/hsx.vn). 5 blocked (XTUN, XCAS, XKAR, XDHA) or unverified
        # (XNAI, XGSE). See docs/fetcher_verification.md and BLOCKED.md.
        self.register(HOSEVietnamFetcher())
        self.register(NigeriaExchangeFetcher())
        self.register(BRVMFetcher())
        self.register(ColomboFetcher())

        # Tier 8 (small/island markets), 2026-09-06 -- 6 of 8 verified
        # buildable (XBDA, XCAY, XLUX, XMAL, XZAG), plus XGSE resolving the
        # one Tier 7 carryover. 4 blocked (XBUL, XBEY, XNZE, XNAI). This is
        # the final tier -- see docs/fetcher_verification.md and BLOCKED.md.
        self.register(GhanaExchangeFetcher())
        self.register(BermudaExchangeFetcher())
        self.register(CaymanExchangeFetcher())
        self.register(LuxembourgExchangeFetcher())
        self.register(MaltaExchangeFetcher())
        self.register(ZagrebExchangeFetcher())

        # Tier 9 (PDF bucket), 2026-10-01 — XIST resolved via
        # (JSON endpoints) — XPHS resolved via PSE admin-ajax.
        # pdfplumber.extract_tables(). See BLOCKED.md.
        self.register(XISTFetcher())
        self.register(XSWXFetcher())
        self.register(XBULFetcher())

    def register(self, fetcher: ExchangeFetcher):
        """Register a fetcher"""
        self.fetchers[fetcher.mic] = fetcher
        logger.debug(f"Registered fetcher: {fetcher}")
    
    def get(self, mic: str) -> Optional[ExchangeFetcher]:
        """Get a fetcher by MIC code"""
        return self.fetchers.get(mic.upper())
    
    def list_available(self) -> List[str]:
        """List all available fetcher MICs"""
        return sorted(self.fetchers.keys())
    
    def __len__(self):
        return len(self.fetchers)
    
    def __iter__(self):
        return iter(self.fetchers.values())


# ── Session 4e2.3: what the automated updater may write (U1-U6, D1-D8) ──
#
# Maintainer rules of 2026-12-07. For an existing exchange file the updater
# writes ONLY holidays.explicit (D1); every other key, at top level and inside
# holidays, is copied unchanged from the current file. Per fetched row:
#   U1  same date, status and times as an existing explicit row -> nothing
#       (the existing row is kept byte for byte);
#   U2  an existing explicit row of a fetched year that the fetch lacks is kept
#       and reported "not on page";
#   U3  a date the registry already answers identically through a recurrence
#       rule adds no row ("covered by rule");
#   D4  a date on one of the exchange's weekend_days adds no row ("covered by
#       weekend");
#   D5  an early_close without early_close_time, or a delayed_open without
#       delayed_open_time, is refused (a fetcher defect);
#   U4  any other new row, or a row that differs in status or time, is written
#       as the fetcher gives it and flagged "needs evidence".
# D3: an exchange without a current file is reported only. D8: the fetchers
# listed in REPORT_ONLY_FETCHERS are report-only. D2: files are written in the
# repo's canonical form (canonical_exchange_json). U6: summary_markdown().

ROW_TIME_FIELDS = ("early_close_time", "delayed_open_time")

# D8 (2026-12-07): rows from these fetchers are listed in the PR body and never
# written, until each fetcher is fixed against a saved page.
REPORT_ONLY_FETCHERS = {
    "XIST": "reads settlement-date prose as closures (session 4e2.2, PR #21 triage)",
    "XSTC": "names rows 'From' from a date-range sentence (session 4e2.2, PR #21 triage)",
}


def canonical_exchange_json(data: Dict[str, Any]) -> str:
    """The repo's one serialisation of exchanges/*.json (D2): the form of
    tools/derive_confidence.py, tools/derive_verification.py and
    tools/migrate_sessions.py. A file read and re-serialised unchanged is
    byte-identical."""
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _row_key(row: Dict[str, Any]) -> Tuple[Any, ...]:
    """What U1 compares: status and the two time fields."""
    return (row.get("status", "closed"),) + tuple(row.get(f) for f in ROW_TIME_FIELDS)


def _row_defect(row: Dict[str, Any]) -> Optional[str]:
    """D5: a status that needs a time but has none."""
    status = row.get("status", "closed")
    if status == "early_close" and not row.get("early_close_time"):
        return "early_close without early_close_time"
    if status == "delayed_open" and not row.get("delayed_open_time"):
        return "delayed_open without delayed_open_time"
    return None


def _describe(row: Dict[str, Any]) -> str:
    times = " ".join(row[f] for f in ROW_TIME_FIELDS if row.get(f))
    status = row.get("status", "closed") + (f" {times}" if times else "")
    return f"{row.get('date')} {status} \"{row.get('name', '')}\""


@dataclass
class ExplicitPlan:
    """What one fetch may do to one exchange's holidays.explicit."""
    mic: str
    explicit: List[Dict[str, Any]] = field(default_factory=list)
    added: List[Dict[str, Any]] = field(default_factory=list)
    changed: List[Tuple[Dict[str, Any], Dict[str, Any]]] = field(default_factory=list)
    kept_not_on_page: List[Dict[str, Any]] = field(default_factory=list)
    covered_by_rule: List[Dict[str, Any]] = field(default_factory=list)
    covered_by_weekend: List[Dict[str, Any]] = field(default_factory=list)
    refused: List[Tuple[Dict[str, Any], str]] = field(default_factory=list)
    unchanged: int = 0
    report_only: Optional[str] = None

    @property
    def writes(self) -> bool:
        """True when the file would change. Never for a report-only fetcher."""
        return self.report_only is None and bool(self.added or self.changed)

    def lines(self) -> List[str]:
        """The U6 groups for this exchange, as Markdown list items."""
        out: List[str] = []
        flag = " (needs evidence)"
        if self.report_only:
            out.append(f"- **report only (D8)**: {self.report_only}; nothing below is written")
            flag = ""
        for row in self.added:
            out.append(f"- added{flag}: {_describe(row)} <{row.get('source_url', '')}>")
        for old, new in self.changed:
            out.append(f"- changed{flag}: {_describe(old)} -> {_describe(new)} <{new.get('source_url', '')}>")
        for row in self.kept_not_on_page:
            out.append(f"- kept (not on page): {_describe(row)}")
        for row in self.covered_by_rule:
            out.append(f"- covered by rule: {_describe(row)}")
        for row in self.covered_by_weekend:
            out.append(f"- covered by weekend: {_describe(row)}")
        for row, why in self.refused:
            out.append(f"- refused ({why}): {_describe(row)} <{row.get('source_url', '')}>")
        return out


def plan_explicit_update(mic: str, current: Dict[str, Any],
                         fetched_rows: List[Dict[str, Any]]) -> ExplicitPlan:
    """Apply U1-U4, D4, D5 and D8 to one exchange (see the block comment above).

    ``fetched_rows`` are row dicts (HolidayEntry.to_dict() output, or explicit
    rows taken from a file). The window is the set of years the fetched rows
    cover; explicit rows outside it are not looked at. The returned
    ``explicit`` is the current list with changed rows replaced in place and
    added rows inserted before the first later-dated row, so the order and
    bytes of every untouched row are kept.
    """
    plan = ExplicitPlan(mic=mic.upper(), report_only=REPORT_ONLY_FETCHERS.get(mic.upper()))
    holidays = current.get("holidays") or {}
    current_explicit = list(holidays.get("explicit") or [])
    by_date = {row.get("date"): i for i, row in enumerate(current_explicit)
               if isinstance(row, dict)}
    weekend = set(current.get("weekend_days", [5, 6]))

    try:
        from generate_dates import expand_exchange
        generated = {g["date"]: g for g in expand_exchange(current)}
    except (ImportError, ValueError, KeyError, TypeError):
        generated = {}

    seen: Dict[str, Dict[str, Any]] = {}
    window = set()
    explicit = list(current_explicit)
    for row in sorted(fetched_rows, key=lambda r: r.get("date", "")):
        date = row.get("date", "")
        window.add(date[:4])
        if date in seen:
            if _row_key(seen[date]) != _row_key(row):
                plan.refused.append((row, "two fetched rows for one date disagree"))
            continue
        seen[date] = row
        defect = _row_defect(row)
        if defect:
            plan.refused.append((row, f"fetcher defect: {defect}"))
            continue
        if date in by_date:
            existing = current_explicit[by_date[date]]
            if _row_key(existing) == _row_key(row):
                plan.unchanged += 1                       # U1
            else:
                plan.changed.append((existing, row))      # U4
            continue
        try:
            on_weekend = datetime.strptime(date, "%Y-%m-%d").weekday() in weekend
        except ValueError:
            plan.refused.append((row, "unreadable date"))
            continue
        if on_weekend:
            plan.covered_by_weekend.append(row)           # D4
        elif date in generated and _row_key(generated[date]) == _row_key(row):
            plan.covered_by_rule.append(row)              # U3
        else:
            plan.added.append(row)                        # U4

    fetched_dates = set(seen)
    plan.kept_not_on_page = [r for r in current_explicit
                             if isinstance(r, dict) and str(r.get("date", ""))[:4] in window
                             and r.get("date") not in fetched_dates]   # U2

    if plan.report_only is None:
        replace = {old.get("date"): new for old, new in plan.changed}
        explicit = [replace.get(r.get("date"), r) if isinstance(r, dict) else r
                    for r in current_explicit]
        for row in plan.added:
            pos = next((i for i, r in enumerate(explicit)
                        if isinstance(r, dict) and str(r.get("date", "")) > row["date"]),
                       len(explicit))
            explicit.insert(pos, row)
    plan.explicit = explicit
    return plan


def apply_explicit_plan(current: Dict[str, Any], plan: ExplicitPlan) -> Dict[str, Any]:
    """D1: a copy of the current file whose only difference is
    holidays.explicit. Every other key is the current file's own object."""
    out = dict(current)
    holidays = dict(current.get("holidays") or {})
    holidays["explicit"] = plan.explicit
    out["holidays"] = holidays
    return out


def summary_markdown(results: Dict[str, Tuple["FetchStatus", Optional[str]]],
                     plans: Dict[str, ExplicitPlan]) -> str:
    """U6: the PR body. Every exchange with something to say, grouped:
    added / changed / kept (not on page) / covered by rule / covered by
    weekend / refused, plus report-only (D8), new exchanges (D3) and
    failures."""
    out = ["## Automated exchange calendar update", "",
           "Written by `tools/update_from_exchange.py` under the maintainer's rules "
           "U1-U6 and D1-D8 (2026-12-07): only `holidays.explicit` is written; "
           "rows marked *needs evidence* must be checked against the exchange's "
           "own page before merging.", ""]
    written = sorted(m for m, p in plans.items() if p.writes)
    out.append(f"Files written: {', '.join(written) if written else 'none'}.")
    out.append("")
    for mic in sorted(set(results) | set(plans)):
        status, message = results.get(mic, (None, None))
        plan = plans.get(mic)
        lines = plan.lines() if plan else []
        if status is not None and status.value == "new_exchange":
            lines = [f"- new exchange: no file exists; nothing written (D3). {message or ''}".rstrip()]
        elif status is not None and status.value in ("failed", "validation_error",
                                                     "blocked_by_removal", "rate_limited"):
            lines = [f"- {status.value}: {message or ''}".rstrip()] + lines
        if not lines:
            continue
        out.append(f"### {mic}")
        out.extend(lines)
        out.append("")
    unchanged = sorted(m for m, (s, _) in results.items()
                       if s is not None and s.value == "unchanged"
                       and not (plans.get(m) and plans[m].lines()))
    if unchanged:
        out.append(f"Unchanged: {', '.join(unchanged)}.")
        out.append("")
    out += ["### Review checklist",
            "- [ ] Every *needs evidence* row checked against the exchange's page (saved and cited)",
            "- [ ] No key other than `holidays.explicit` changed in any file",
            "- [ ] Schema validation and tests pass on this branch", ""]
    return "\n".join(out)


class RegistryUpdater:
    """Updates the registry with fetched data"""
    
    def __init__(
        self,
        registry_dir: Path,
        cache_dir: Optional[Path] = None,
        use_cache: bool = True
    ):
        self.registry_dir = Path(registry_dir)
        self.exchanges_dir = self.registry_dir / "exchanges"
        self.exchanges_dir.mkdir(exist_ok=True)
        
        self.fetchers = ExchangeFetcherRegistry()
        self.transaction_manager = TransactionManager(self.registry_dir)
        
        if cache_dir is None:
            cache_dir = self.registry_dir / ".cache"
        self.cache_manager = CacheManager(cache_dir) if use_cache else None
        # 4e2.3: the ExplicitPlan of every exchange processed, for the U6 summary.
        self.plans: Dict[str, ExplicitPlan] = {}
    
    def load_current_exchange(self, mic: str) -> Optional[Dict[str, Any]]:
        """Load current exchange data from registry"""
        exchange_file = self.exchanges_dir / f"{mic.upper()}.json"
        if not exchange_file.exists():
            return None
        
        try:
            with open(exchange_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in {exchange_file}: {e}")
            return None
    
    def compare_holidays(
        self,
        current: Optional[Dict[str, Any]],
        fetched: ExchangeData,
        ) -> Tuple[bool, List[str]]:
        """
        (has_changes, human-readable lines) for one fetch, from
        plan_explicit_update (4e2.3, rules U1-U4, D4, D5, D8).

        has_changes is True only when the file would be written: a row added
        or changed (U4). Names, URLs and notes of rows that match on date,
        status and times are not changes (U1); rows the fetch lacks are kept
        (U2). A new exchange (no current file) reports "New exchange"; D3
        keeps it from being written.
        """
        if current is None:
            return True, [f"New exchange: {len(fetched.holidays)} holidays"]
        plan = plan_explicit_update(fetched.mic or fetched.code, current,
                                    [h.to_dict() for h in fetched.holidays])
        changes: List[str] = []
        if plan.report_only is None:
            if plan.added:
                dates = [r["date"] for r in plan.added]
                preview = ", ".join(dates[:5]) + ("..." if len(dates) > 5 else "")
                changes.append(f"Added {len(dates)} date(s): {preview}")
            if plan.changed:
                dates = [new["date"] for _, new in plan.changed]
                preview = ", ".join(dates[:5]) + ("..." if len(dates) > 5 else "")
                changes.append(f"Changed {len(dates)} date(s): {preview}")
        return plan.writes, changes

    def generate_exchange_json(
        self,
        data: ExchangeData,
        current: Optional[Dict[str, Any]] = None,
        ) -> Dict[str, Any]:
        """
        The on-disk exchange JSON for a successful fetch (4e2.3).

        D1: only holidays.explicit can differ from ``current``; every other
        key, at top level and inside holidays, is the current file's own
        value (code, name, mic, timezone, regular_hours, verification, note,
        confidence, country, country_code, fetcher_status, ...). Rows follow
        plan_explicit_update (U1-U4, D4, D5, D8). D3: there is no output for
        an exchange without a current file.

        Before 4e2.3 this rebuilt the file from a fixed key list, deleting
        every other key, and replaced the explicit rows of the fetched years
        with the fetched rows (session 4e2.2, PR #21).
        """
        if current is None:
            raise ValueError(
                f"{data.code}: no current file; a new exchange is reported only (D3)")
        plan = plan_explicit_update(data.mic or data.code, current,
                                    [h.to_dict() for h in data.holidays])
        return apply_explicit_plan(current, plan)

    def update_exchange(
        self,
        mic: str,
        dry_run: bool = False,
        force: bool = False
    ) -> Tuple[FetchStatus, Optional[str]]:
        """Update a single exchange"""
        mic = mic.upper()
        fetcher = self.fetchers.get(mic)
        
        if not fetcher:
            logger.warning(f"No fetcher available for {mic}")
            return FetchStatus.SKIPPED, None
        
        logger.info(f"Fetching data for {mic} ({fetcher.name})...")
        
        # Check cache first
        fetched_data = None
        if self.cache_manager and not force:
            fetched_data = self.cache_manager.get(mic, fetcher.source_url)
            if fetched_data:
                logger.debug(f"Using cached data for {mic}")
        
        # Fetch if not cached
        if not fetched_data:
            try:
                fetched_data = fetcher.fetch()
                if fetched_data and self.cache_manager:
                    self.cache_manager.set(mic, fetcher.source_url, fetched_data)
            except FetchError as e:
                logger.error(f"Failed to fetch {mic}: {e}")
                return FetchStatus.FAILED, str(e)
        
        if not fetched_data:
            logger.error(f"No data fetched for {mic}")
            return FetchStatus.FAILED, None
        
        # Validate fetched data
        errors = fetched_data.validate()
        if errors:
            logger.error(f"Validation errors for {mic}: {', '.join(errors)}")
            # Empty holiday list is a fetch failure, not a schema
            # violation. Under mirror semantics (Phase 1.1), writing an
            # empty explicit list would wipe the exchange's calendar.
            if not fetched_data.holidays:
                return FetchStatus.FAILED, "fetcher returned empty holiday list"
            return FetchStatus.VALIDATION_ERROR, "; ".join(errors)

        # Guard: an empty fetched holiday list under mirror semantics would
        # wipe the file. Treat as a fetch failure.
        if not fetched_data.holidays:
            logger.error(
                f"{mic}: fetcher returned no holidays; aborting to avoid "
                f"clobbering the existing file"
                )
            return FetchStatus.FAILED, "fetcher returned empty holiday list"

        # Compare with current
        current_data = self.load_current_exchange(mic)
        has_changes, change_details = self.compare_holidays(current_data, fetched_data)
        if current_data is not None:
            self.plans[mic] = plan_explicit_update(
                mic, current_data, [h.to_dict() for h in fetched_data.holidays])

        if current_data is None:
            # D3 (4e2.3): reported only; no file is created.
            status = FetchStatus.NEW_EXCHANGE
            message = (f"New exchange: {fetcher.name}; "
                       f"{len(fetched_data.holidays)} rows fetched, no file written (D3)")
        elif has_changes:
            status = FetchStatus.UPDATED
            message = "; ".join(change_details)
        else:
            status = FetchStatus.UNCHANGED
            message = "No changes detected"

        # v2.7.0: removal guard (ADR 0008). Applies only to UPDATED.
        # Runs against the merged output so preserved holidays are
        # correctly compared.
        if status == FetchStatus.UPDATED:
            from check_removed_entries import (
                diff_removals, has_removals, format_removals,
            )
            merged = apply_explicit_plan(current_data, self.plans[mic])
            removals = diff_removals({mic: current_data}, {mic: merged})
            if has_removals(removals):
                report = format_removals(removals)
                logger.error(f"{mic}: BLOCKED — update would remove entries:")
                for line in report.splitlines():
                    logger.error(f"  {line}")
                return FetchStatus.BLOCKED_BY_REMOVAL, report

        # Write if needed. 4e2.3: only UPDATED writes (D3: a new exchange is
        # reported only), only holidays.explicit differs (D1), and the file
        # is written in the repo's canonical form (D2).
        if status == FetchStatus.UPDATED:
            if not dry_run:
                backup = self.transaction_manager.create_backup(mic)
                if backup:
                    logger.debug(f"Created backup: {backup.name}")

                exchange_json = apply_explicit_plan(current_data, self.plans[mic])
                output_file = self.exchanges_dir / f"{mic.upper()}.json"

                try:
                    output_file.write_text(canonical_exchange_json(exchange_json),
                                           encoding="utf-8")
                    logger.info(f"Wrote {output_file}")
                except IOError as e:
                    logger.error(f"Failed to write {output_file}: {e}")
                    return FetchStatus.FAILED, str(e)
            else:
                logger.info(f"[DRY RUN] Would write {mic.upper()}.json")
        
        logger.info(f"{mic}: {status.value} - {message}")
        return status, message
    
    def update_all(
        self,
        dry_run: bool = False,
        force: bool = False,
        max_workers: int = 4
    ) -> Dict[str, Tuple[FetchStatus, Optional[str]]]:
        """Update all exchanges with concurrency"""
        results = {}
        fetchers_list = list(self.fetchers)  # List of ExchangeFetcher objects  # List of ExchangeFetcher objects
        
        if max_workers > 1 and len(fetchers_list) > 1:
            # Concurrent update
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(self.update_exchange, fetcher.mic, dry_run, force): fetcher.mic
                    for fetcher in fetchers_list
                }
                
                if HAS_TQDM:
                    with tqdm(total=len(futures), desc="Updating exchanges") as pbar:
                        for future in as_completed(futures):
                            mic = futures[future]
                            try:
                                results[mic] = future.result()
                            except Exception as e:
                                logger.error(f"Error updating {mic}: {e}")
                                results[mic] = (FetchStatus.FAILED, str(e))
                            pbar.update(1)
                            pbar.set_postfix_str(f"{mic}: {results[mic][0].value}")
                else:
                    for future in as_completed(futures):
                        mic = futures[future]
                        try:
                            results[mic] = future.result()
                        except Exception as e:
                            logger.error(f"Error updating {mic}: {e}")
                            results[mic] = (FetchStatus.FAILED, str(e))
        else:
            # Sequential update
            if HAS_TQDM:
                with tqdm(total=len(fetchers_list), desc="Updating exchanges") as pbar:
                    for fetcher in fetchers_list:
                        mic = fetcher.mic
                        results[mic] = self.update_exchange(mic, dry_run, force)
                        pbar.update(1)
                        pbar.set_postfix_str(f"{mic}: {results[mic][0].value}")
            else:
                for fetcher in fetchers_list:
                    mic = fetcher.mic
                    results[mic] = self.update_exchange(mic, dry_run, force)
        
        return results
    
    def print_summary(self, results: Dict[str, Tuple[FetchStatus, Optional[str]]]):
        """Print update summary"""
        logger.info(f"\n{'='*60}")
        logger.info("UPDATE SUMMARY")
        logger.info(f"{'='*60}")
        
        status_counts = {}
        for mic, (status, _) in results.items():
            status_counts[status] = status_counts.get(status, 0) + 1
        
        for status in FetchStatus:
            count = status_counts.get(status, 0)
            if count > 0:
                logger.info(f"  {status.value}: {count}")
        
        logger.info(f"\n{'='*60}")
        logger.info("DETAILS")
        logger.info(f"{'='*60}")
        
        for mic, (status, message) in sorted(results.items()):
            if message:
                logger.info(f"  {mic}: {message}")
        
        # Save results to file
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        results_file = self.registry_dir / "logs" / f"update_{timestamp}.json"
        results_file.parent.mkdir(exist_ok=True)
        
        serializable_results = {
            mic: {
                "status": status.value,
                "message": message
            }
            for mic, (status, message) in results.items()
        }
        
        with open(results_file, 'w') as f:
            json.dump(serializable_results, f, indent=2)
        
        logger.info(f"\nResults saved to {results_file}")

    def write_summary(self, results: Dict[str, Tuple[FetchStatus, Optional[str]]],
                      path: Optional[Path] = None) -> Path:
        """Write the U6 summary (the PR body) and return its path. Default:
        logs/update-summary.md (logs/ is git-ignored, so the PR action never
        commits it; .github/workflows/update-exchange.yml reads it as
        body-path)."""
        path = Path(path) if path else self.registry_dir / "logs" / "update-summary.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(summary_markdown(results, self.plans), encoding="utf-8")
        logger.info(f"Summary written to {path}")
        return path


def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(
        description="Update exchange calendar registry from official sources",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # List available fetchers
  %(prog)s --list-fetchers
  
  # Update a specific exchange (dry run)
  %(prog)s --exchange XNYS --dry-run
  
  # Update all exchanges
  %(prog)s --all
  
  # Force update (bypass cache)
  %(prog)s --exchange XNYS --force
  
  # Update with concurrency
  %(prog)s --all --workers 8
        """
    )
    
    parser.add_argument(
        '--exchange', '-e',
        help='Update a specific exchange (MIC code)'
    )
    parser.add_argument(
        '--all', '-a',
        help='Update all exchanges with available fetchers',
        action='store_true'
    )
    parser.add_argument(
        '--dry-run', '-d',
        help='Show what would be updated without writing files',
        action='store_true'
    )
    parser.add_argument(
        '--force', '-f',
        help='Force update (bypass cache)',
        action='store_true'
    )
    parser.add_argument(
        '--list-fetchers', '-l',
        help='List available exchange fetchers',
        action='store_true'
    )
    parser.add_argument(
        '--registry-dir',
        help='Path to registry directory',
        default='.'
    )
    parser.add_argument(
        '--workers', '-w',
        help='Number of concurrent workers',
        type=int,
        default=4
    )
    parser.add_argument(
        '--no-cache',
        help='Disable caching',
        action='store_true'
    )
    parser.add_argument(
        '--verbose', '-v',
        help='Verbose output',
        action='store_true'
    )
    parser.add_argument(
        '--summary-out',
        help='Where to write the U6 summary (default: logs/update-summary.md)',
        default=None
    )
    
    args = parser.parse_args()
    
    # Setup logging
    if args.verbose:
        logger.setLevel(logging.DEBUG)
    
    # Validate registry directory
    registry_dir = Path(args.registry_dir)
    if not registry_dir.exists():
        logger.error(f"Registry directory not found: {registry_dir}")
        sys.exit(1)
    
    # Create updater
    updater = RegistryUpdater(
        registry_dir,
        use_cache=not args.no_cache
    )
    
    # Handle commands
    if args.list_fetchers:
        logger.info("Available fetchers:")
        for mic in updater.fetchers.list_available():
            fetcher = updater.fetchers.get(mic)
            logger.info(f"  {mic}: {fetcher.name}")
        sys.exit(0)
    
    if args.exchange:
        mic = args.exchange.upper()
        status, message = updater.update_exchange(mic, args.dry_run, args.force)
        updater.write_summary({mic: (status, message)}, args.summary_out)
        if status in [FetchStatus.FAILED, FetchStatus.VALIDATION_ERROR]:
            sys.exit(1)
        if status == FetchStatus.BLOCKED_BY_REMOVAL:
            sys.exit(3)
    elif args.all:
        results = updater.update_all(
            args.dry_run,
            args.force,
            args.workers
        )
        updater.print_summary(results)
        updater.write_summary(results, args.summary_out)
        
        # Check for failures
        failures = sum(
            1 for status, _ in results.values()
            if status in [FetchStatus.FAILED, FetchStatus.VALIDATION_ERROR]
        )
        if failures > 0:
            logger.warning(f"{failures} exchanges failed to update")
            sys.exit(1)
        
        # v2.7.0: exit 3 if any exchange was blocked by the removal guard
        blocked = [m for m, (st, _) in results.items()
                   if st == FetchStatus.BLOCKED_BY_REMOVAL]
        if blocked:
            logger.error(
                f"{len(blocked)} exchange(s) blocked by removal guard: "
                f"{', '.join(sorted(blocked))}"
            )
            sys.exit(3)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()