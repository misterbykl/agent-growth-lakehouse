"""Tests for the pull request count script (issue #10). No network: the API is a fake.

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

import fetch_pr_counts  # noqa: E402

ROWS = [{"repo_id": "846698999", "full_name": "aaif-goose/goose"}]
NOVEMBER = [("2025-11", "2025-11-01", "2025-11-30")]
NOW = 1_800_000_000.0


def headers(**values):
    message = Message()
    for name, value in values.items():
        message[name.replace("_", "-")] = value
    return message


def response(total_count=236, incomplete=False):
    return {"total_count": total_count, "incomplete_results": incomplete, "items": []}


def test_window_has_twelve_months_with_their_last_days():
    windows = fetch_pr_counts.month_windows()
    assert len(windows) == 12
    assert windows[0] == ("2025-11", "2025-11-01", "2025-11-30")
    assert windows[3] == ("2026-02", "2026-02-01", "2026-02-28")
    assert windows[-1] == ("2026-10", "2026-10-01", "2026-10-31")


def test_search_asks_for_pull_requests_created_in_the_month():
    url = fetch_pr_counts.search_url("aaif-goose/goose", "2025-11-01", "2025-11-30")
    assert "repo%3Aaaif-goose/goose%20is%3Apr%20created%3A2025-11-01..2025-11-30" in url
    assert url.endswith("&per_page=1")


def test_fetch_returns_the_response():
    def opener(request, timeout):
        assert request.get_header("User-agent") == fetch_pr_counts.USER_AGENT
        return io.BytesIO(json.dumps(response()).encode())

    assert fetch_pr_counts.fetch("https://example.invalid", opener)["total_count"] == 236


@pytest.mark.parametrize("code", [403, 429])
def test_fetch_raises_rate_limited_with_the_headers(code):
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "error", headers(Retry_After="30"), None)

    with pytest.raises(fetch_pr_counts.RateLimited) as error:
        fetch_pr_counts.fetch("https://example.invalid", opener)
    assert error.value.headers["Retry-After"] == "30"


def test_retry_after_is_the_time_to_wait():
    assert fetch_pr_counts.retry_delay(headers(Retry_After="30"), NOW) >= 30


def test_without_retry_after_the_wait_lasts_until_the_limit_resets():
    delay = fetch_pr_counts.retry_delay(headers(X_RateLimit_Remaining="0", X_RateLimit_Reset=str(int(NOW) + 42)), NOW)
    assert 42 <= delay <= 120


def test_reset_time_in_the_past_does_not_give_a_negative_wait():
    delay = fetch_pr_counts.retry_delay(headers(X_RateLimit_Remaining="0", X_RateLimit_Reset=str(int(NOW) - 5)), NOW)
    assert delay >= 0


def test_without_either_header_the_wait_is_at_least_a_minute():
    assert fetch_pr_counts.retry_delay(headers(), NOW) >= 60


def test_refused_request_is_sent_again_after_the_wait():
    answers = [fetch_pr_counts.RateLimited(headers(Retry_After="30")), response()]
    waits = []

    def fetcher(url):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    result = fetch_pr_counts.fetch_with_retry("https://example.invalid", fetcher, waits.append, lambda: NOW)
    assert result["total_count"] == 236
    assert len(waits) == 1


def test_request_refused_every_time_stops_the_run():
    def fetcher(url):
        raise fetch_pr_counts.RateLimited(headers(Retry_After="1"))

    with pytest.raises(fetch_pr_counts.RateLimited):
        fetch_pr_counts.fetch_with_retry("https://example.invalid", fetcher, lambda seconds: None, lambda: NOW)


def test_count_is_written_to_one_file_per_repository_and_month(tmp_path):
    problems = fetch_pr_counts.collect(ROWS, NOVEMBER, tmp_path, lambda url: response(), lambda seconds: None)
    record = json.loads((tmp_path / "846698999" / "2025-11.json").read_text())
    assert problems == []
    assert record["repo_id"] == 846698999
    assert record["month"] == "2025-11"
    assert record["pull_requests"] == 236
    # Only the count is kept: the search result itself names a pull request and its author.
    assert set(record) == {"repo_id", "full_name", "month", "pull_requests", "fetched_at"}


def test_existing_file_is_skipped_without_a_request(tmp_path):
    (tmp_path / "846698999").mkdir()
    (tmp_path / "846698999" / "2025-11.json").write_text("{}\n")

    def fetcher(url):
        raise AssertionError("no request expected")

    assert fetch_pr_counts.collect(ROWS, NOVEMBER, tmp_path, fetcher, lambda seconds: None) == []


def test_incomplete_result_is_reported_and_not_written(tmp_path):
    problems = fetch_pr_counts.collect(ROWS, NOVEMBER, tmp_path, lambda url: response(incomplete=True), lambda s: None)
    assert problems == ["aaif-goose/goose 2025-11: incomplete results"]
    assert not (tmp_path / "846698999" / "2025-11.json").exists()


def test_requests_are_spaced_by_the_pause(tmp_path):
    windows = fetch_pr_counts.month_windows("2025-11", "2026-01")
    waits = []
    fetch_pr_counts.collect(ROWS, windows, tmp_path, lambda url: response(), waits.append)
    assert waits == [fetch_pr_counts.PAUSE_SECONDS] * 2
