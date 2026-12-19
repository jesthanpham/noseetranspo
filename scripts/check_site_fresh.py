"""Fail if the live site has stopped updating.

Fetches <site>/data/summary.json and compares latest.service_date (the newest day the pipeline has
published, written by transit.export) with today's date in America/Toronto. Exits 0 if fresh, 1 with a
one-line reason otherwise: the file is missing, unreachable, malformed, or too old.

Standard library only, so the workflow needs no install step.

    python3 scripts/check_site_fresh.py https://noseetranspo.benzpham.workers.dev [--max-age-days 1]

Threshold. The daily pipeline runs at 06:17 or 07:17 Toronto and publishes yesterday, so a healthy site
has age 1 (today minus service_date) all day, and age 2 only in the minutes before the run finishes.
The check runs hours after the pipeline, so age 2 or more means today's run did not publish. One day of
slack on top of that would delay the alert by a day for little gain: a pipeline run that fails loudly
emails the owner anyway, and this check exists for the runs that fail silently.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Toronto")
MAX_AGE_DAYS = 1
SUMMARY_PATH = "/data/summary.json"
TIMEOUT_SECONDS = 20
ATTEMPTS = 3
HEADERS = {"User-Agent": "site-freshness-check"}  # Cloudflare answers 403 to Python's default agent


class SiteCheckError(Exception):
    """A reason the site can't be called fresh. The message is shown to the owner as is."""


def fetch(url: str, opener: Callable = urllib.request.urlopen, sleep: Callable = time.sleep) -> bytes:
    """GET the URL, retrying a network error or 5xx a couple of times. A 4xx (a missing file) is final."""
    last = "no attempt made"
    for attempt in range(ATTEMPTS):
        if attempt:
            sleep(5 * attempt)
        try:
            with opener(urllib.request.Request(url, headers=HEADERS), timeout=TIMEOUT_SECONDS) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code < 500:
                break
        except (urllib.error.URLError, OSError) as e:  # URLError, timeouts, connection resets
            last = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
    raise SiteCheckError(f"could not fetch {url}: {last}")


def service_date(body: bytes) -> date:
    try:
        summary = json.loads(body)
    except ValueError as e:  # includes UnicodeDecodeError
        raise SiteCheckError(f"summary.json is not valid JSON: {e}") from e
    latest = summary.get("latest") if isinstance(summary, dict) else None
    if not isinstance(latest, dict):
        raise SiteCheckError("summary.json has no 'latest' day: nothing has been published yet")
    raw = latest.get("service_date")
    try:
        return date.fromisoformat(raw[:10]) if isinstance(raw, str) and len(raw) == 10 else _bad(raw)
    except ValueError:
        return _bad(raw)


def _bad(raw):
    raise SiteCheckError(f"summary.json latest.service_date is not a YYYY-MM-DD date: {raw!r}")


def check(body: bytes, now: datetime, max_age_days: int = MAX_AGE_DAYS) -> str:
    """Return a one-line OK message, or raise SiteCheckError. `now` must be timezone-aware."""
    newest = service_date(body)
    today = now.astimezone(TZ).date()
    age = (today - newest).days
    if age < 0:
        raise SiteCheckError(f"newest service date {newest} is in the future (today is {today} in Toronto)")
    if age > max_age_days:
        raise SiteCheckError(
            f"site is stale: newest service date is {newest}, {age} days before today ({today}, "
            f"Toronto); the limit is {max_age_days}. The daily pipeline has not published since."
        )
    return f"site is fresh: newest service date {newest}, {age} day(s) before today ({today}, Toronto)"


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("site", help="site origin, e.g. https://example.workers.dev")
    parser.add_argument("--max-age-days", type=int, default=MAX_AGE_DAYS)
    args = parser.parse_args(argv)
    try:
        body = fetch(args.site.rstrip("/") + SUMMARY_PATH)
        print(check(body, now or datetime.now(UTC), args.max_age_days))
    except SiteCheckError as e:
        print(f"SITE CHECK FAILED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
