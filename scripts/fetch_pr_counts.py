"""Fetch the monthly number of pull requests opened in every tracked repository (issue #10, ADR-0002).

Run from the repository root, after scripts/check_repos.py has passed:

    python3 scripts/fetch_pr_counts.py

It sends one search request per repository and month to the GitHub API, unauthenticated, and
writes one small JSON file per request to data/github-api/. A file that already exists is
skipped, so an interrupted run can be started again. The files are the API side of the coverage
ratio: pull requests opened according to GH Archive, divided by this count.
"""

from __future__ import annotations

import calendar
import csv
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPOS_CSV = ROOT / "reference" / "repos.csv"
# Git-ignored. The files are uploaded to `reference/github-api/` in the bucket, outside the
# seven-day lifecycle of `raw/`.
OUT_DIR = ROOT / "data" / "github-api"

# The window of the backfill (ADR-0001), first and last month.
FIRST_MONTH = "2025-11"
LAST_MONTH = "2026-10"

# `per_page=1`: only `total_count` is used, the pull requests themselves are not needed.
SEARCH_URL = "https://api.github.com/search/issues?q={query}&per_page=1"
# GitHub's API rejects requests without a User-Agent.
USER_AGENT = "agent-growth-lakehouse-pr-counts"
# Unauthenticated search allows 10 requests per minute, so one every 6 seconds at most.
PAUSE_SECONDS = 6.5
# How often one request is tried again after the API refused it for the rate limit.
MAX_ATTEMPTS = 3
# GitHub recommends to wait at least one minute before retrying.
WAIT_SECONDS = 60
# Buffer in seconds to add extra time for clock skew.
BUFFER_OF_TIME_DIFFERENCE_IN_SECONDS = 2


class RateLimited(Exception):
    """The API refused the request with 403 or 429; `headers` say when to try again."""

    def __init__(self, headers) -> None:
        super().__init__("rate limit reached")
        self.headers = headers


def month_windows(first: str = FIRST_MONTH, last: str = LAST_MONTH) -> list[tuple[str, str, str]]:
    """Return (month, first day, last day) for every month from `first` to `last`."""
    year, month = (int(part) for part in first.split("-"))
    windows = []
    while f"{year:04d}-{month:02d}" <= last:
        days = calendar.monthrange(year, month)[1]
        windows.append((f"{year:04d}-{month:02d}", f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{days:02d}"))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return windows


def search_url(full_name: str, first_day: str, last_day: str) -> str:
    """Pull requests created in the repository between the two days, both included, in UTC."""
    query = f"repo:{full_name} is:pr created:{first_day}..{last_day}"
    return SEARCH_URL.format(query=urllib.parse.quote(query))


def fetch(url: str, opener=urllib.request.urlopen) -> dict:
    """Return the search response as JSON; raise RateLimited on 403 and 429."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    try:
        with opener(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (403, 429):
            raise RateLimited(error.headers) from error
        raise


def retry_delay(headers, now: float) -> float:
    """Return how many seconds to wait before the refused request is sent again.

    `headers` are the response headers of the 403 or 429; `now` is the current time in seconds
    since the epoch.
    """
    retry_after = headers.get("Retry-After")
    rate_limit_reset = headers.get("X-RateLimit-Reset")

    if retry_after:
        return int(retry_after) + BUFFER_OF_TIME_DIFFERENCE_IN_SECONDS

    if rate_limit_reset:
        return max(0, int(rate_limit_reset) - now) + BUFFER_OF_TIME_DIFFERENCE_IN_SECONDS

    return WAIT_SECONDS + BUFFER_OF_TIME_DIFFERENCE_IN_SECONDS


def fetch_with_retry(url: str, fetcher=fetch, sleep=time.sleep, now=time.time) -> dict:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return fetcher(url)
        except RateLimited as error:
            if attempt == MAX_ATTEMPTS:
                raise
            delay = retry_delay(error.headers, now())
            print(f"Rate limited; waiting {delay:.0f} seconds.", file=sys.stderr)
            sleep(delay)
    raise AssertionError("unreachable")


def collect(rows: list[dict], windows, out_dir: Path, fetcher=fetch_with_retry, sleep=time.sleep) -> list[str]:
    """Write the missing files and return a line for every request that gave no usable count."""
    problems = []
    requested = 0
    for row in rows:
        for month, first_day, last_day in windows:
            # The ID, not the name: the name of a repository can change (ADR-0003).
            path = out_dir / row["repo_id"] / f"{month}.json"
            if path.exists():
                continue
            if requested:
                sleep(PAUSE_SECONDS)
            requested += 1
            try:
                response = fetcher(search_url(row["full_name"], first_day, last_day))
            except urllib.error.HTTPError as error:
                problems.append(f"{row['full_name']} {month}: HTTP {error.code}")
                continue
            # The search timed out on GitHub's side and the count may be too low: ask again later.
            if response["incomplete_results"]:
                problems.append(f"{row['full_name']} {month}: incomplete results")
                continue
            record = {
                "repo_id": int(row["repo_id"]),
                "full_name": row["full_name"],
                "month": month,
                "pull_requests": response["total_count"],
                "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record) + "\n")
            print(f"{row['full_name']} {month}: {record['pull_requests']}")
    return problems


def main() -> int:
    with REPOS_CSV.open(newline="") as file:
        rows = list(csv.DictReader(file))
    try:
        problems = collect(rows, month_windows(), OUT_DIR)
    except RateLimited:
        print(f"Stopped: still rate limited after {MAX_ATTEMPTS} attempts. Run again later.", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"{len(problems)} requests without a count; files are in {OUT_DIR.relative_to(ROOT)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
