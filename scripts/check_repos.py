"""Check that every repository in reference/repos.csv still resolves by its ID (issue #7, ADR-0003).

Run from the repository root before the backfill and before the coverage script:

    python3 scripts/check_repos.py

It calls `GET /repositories/{id}` once per repository, unauthenticated, writes the result with
the date of the run to reference/repo-check.csv and exits with status 1 if any repository fails.
"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPOS_CSV = ROOT / "reference" / "repos.csv"
RESULT_CSV = ROOT / "reference" / "repo-check.csv"

API_URL = "https://api.github.com/repositories/{repo_id}"
# GitHub's API rejects requests without a User-Agent.
USER_AGENT = "agent-growth-lakehouse-repo-check"
MIN_STARS = 5000  # Selection criteria in reference/README.md.
# Unauthenticated clients get 60 requests per hour; 32 repositories fit, a pause keeps it polite.
PAUSE_SECONDS = 1.0

RESULT_COLUMNS = ["checked_at", "repo_id", "full_name", "status", "current_full_name", "stars", "archived", "problems"]


class RateLimited(Exception):
    """The API refused the request because of the rate limit; the check cannot continue."""


def fetch(repo_id: str, opener=urllib.request.urlopen) -> tuple[int, dict | None]:
    """Return the HTTP status and, for 200, the repository as JSON."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    # Optional. In GitHub Actions the runners share IP addresses, so the unauthenticated limit of
    # 60 requests per hour may already be used up; the workflow passes its own token.
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API_URL.format(repo_id=repo_id), headers=headers)
    try:
        with opener(request, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        # A rate limit says nothing about the repository, so it must not be reported as one.
        if error.code in (403, 429) and error.headers.get("X-RateLimit-Remaining") == "0":
            raise RateLimited(f"rate limit reached, resets at {error.headers.get('X-RateLimit-Reset')}") from error
        return error.code, None


def evaluate(row: dict, status: int, repo: dict | None) -> list[str]:
    """Problems found for one repository; an empty list means it passed.

    `row` is the line from repos.csv (strings). `repo` is the API response for status 200, else None;
    the fields used are `full_name`, `stargazers_count` and `archived`.
    """
    problems = []
    if status != 200:
        problems.append(f"HTTP {status}")
        return problems

    if repo["archived"]:
        problems.append("repo is archived")

    if repo["stargazers_count"] < MIN_STARS:
        problems.append(f"{repo['stargazers_count']} stars, below {MIN_STARS}")

    if repo["full_name"] != row["full_name"]:
        problems.append(f"renamed to {repo['full_name']}; update full_name before the coverage script")

    return problems


def check(rows: list[dict], fetcher=fetch, pause: float = PAUSE_SECONDS) -> list[dict]:
    checked_at = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    results = []
    for index, row in enumerate(rows):
        if index:
            time.sleep(pause)
        status, repo = fetcher(row["repo_id"])
        problems = evaluate(row, status, repo)
        results.append(
            {
                "checked_at": checked_at,
                "repo_id": row["repo_id"],
                "full_name": row["full_name"],
                "status": status,
                "current_full_name": repo["full_name"] if repo else "",
                "stars": repo["stargazers_count"] if repo else "",
                "archived": str(repo["archived"]).lower() if repo else "",
                "problems": "; ".join(problems),
            }
        )
    return results


def main() -> int:
    with REPOS_CSV.open(newline="") as file:
        rows = list(csv.DictReader(file))
    try:
        results = check(rows)
    except RateLimited as error:
        print(f"Stopped: {error}. Nothing was written.", file=sys.stderr)
        return 2

    with RESULT_CSV.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=RESULT_COLUMNS)
        writer.writeheader()
        writer.writerows(results)

    failed = [result for result in results if result["problems"]]
    for result in failed:
        print(f"{result['repo_id']} {result['full_name']}: {result['problems']}")
    print(f"{len(results) - len(failed)} of {len(results)} passed; written to {RESULT_CSV.relative_to(ROOT)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
