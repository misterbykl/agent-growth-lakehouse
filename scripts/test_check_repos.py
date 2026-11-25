"""Tests for the repository ID check (issue #7). No network: the API is a fake.

Run from the repository root: uv run --project infra pytest scripts
"""

import io
import json
import sys
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_repos  # noqa: E402

ROW = {"repo_id": "846698999", "full_name": "aaif-goose/goose"}


def repo(full_name="aaif-goose/goose", stars=56988, archived=False):
    return {"full_name": full_name, "stargazers_count": stars, "archived": archived}


class Response(io.BytesIO):
    status = 200


def opener_returning(body):
    def opener(request, timeout):
        assert request.get_header("User-agent") == check_repos.USER_AGENT
        return Response(json.dumps(body).encode())

    return opener


def opener_failing(code, remaining=None):
    def opener(request, timeout):
        headers = Message()
        if remaining is not None:
            headers["X-RateLimit-Remaining"] = remaining
        raise urllib.error.HTTPError(request.full_url, code, "error", headers, None)

    return opener


def test_fetch_returns_status_and_repository():
    assert check_repos.fetch("846698999", opener_returning(repo())) == (200, repo())


def test_fetch_returns_404_for_a_deleted_repository():
    assert check_repos.fetch("1", opener_failing(404)) == (404, None)


def test_fetch_stops_on_rate_limit_instead_of_blaming_the_repository():
    with pytest.raises(check_repos.RateLimited):
        check_repos.fetch("1", opener_failing(403, remaining="0"))


def test_forbidden_without_rate_limit_is_a_repository_status():
    # For example a repository disabled by GitHub.
    assert check_repos.fetch("1", opener_failing(403, remaining="42")) == (403, None)


def test_repository_meeting_every_criterion_passes():
    assert check_repos.evaluate(ROW, 200, repo()) == []

def test_all_problems_are_reported_together():
    problems = check_repos.evaluate(ROW, 200, repo(archived=True, stars=10))
    assert len(problems) == 2


@pytest.mark.parametrize(
    "status, body",
    [
        (404, None),  # deleted, or deleted and recreated under a new ID (ADR-0003)
        (200, repo(archived=True)),
        (200, repo(stars=4999)),
    ],
)
def test_failures_are_reported(status, body):
    assert check_repos.evaluate(ROW, status, body) != []


def test_check_records_the_run_date_and_current_values():
    results = check_repos.check([ROW], fetcher=lambda repo_id: (200, repo()), pause=0)
    assert results[0]["checked_at"]
    assert results[0]["current_full_name"] == "aaif-goose/goose"
    assert results[0]["archived"] == "false"


def test_deleted_repository_is_recorded_not_crashed():
    # Runs the 404 through check(), where the problems are joined into one CSV cell.
    results = check_repos.check([ROW], fetcher=lambda repo_id: (404, None), pause=0)
    assert results[0]["problems"] == "HTTP 404"
    assert results[0]["current_full_name"] == ""
