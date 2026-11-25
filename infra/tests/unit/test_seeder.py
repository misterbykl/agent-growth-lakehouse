"""Tests for the seeder function (issue #6). No AWS: SQS is a fake."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "functions" / "seeder"))

import seeder  # noqa: E402

parse = seeder.parse_hour


def test_hours_have_no_leading_zero():
    # Must match GH Archive's file names and the downloader's S3 keys.
    assert seeder.hours(parse("2025-11-01-0"), parse("2025-11-01-2")) == ["2025-11-01-0", "2025-11-01-1", "2025-11-01-2"]


def test_both_ends_are_included():
    assert seeder.hours(parse("2025-11-01-5"), parse("2025-11-01-5")) == ["2025-11-01-5"]


def test_one_day_is_24_hours_and_crosses_midnight():
    day = seeder.hours(parse("2025-11-01-12"), parse("2025-11-02-11"))
    assert len(day) == 24
    assert day[11:13] == ["2025-11-01-23", "2025-11-02-0"]


def test_full_window_is_8760_hours():
    # 2025-11-01 to 2026-10-31 has no 29 February: exactly the object count ADR-0004 expects.
    window = seeder.hours(parse("2025-11-01-0"), parse("2026-10-31-23"))
    assert len(window) == 8760
    assert len(set(window)) == 8760


class FakeSQS:
    def __init__(self, failing=()):
        self.calls = []
        self.failing = set(failing)

    def send_message_batch(self, QueueUrl, Entries):
        self.calls.append(Entries)
        return {"Failed": [{"Id": entry["Id"]} for entry in Entries if entry["MessageBody"] in self.failing]}


def test_messages_are_sent_in_batches_of_ten():
    sqs = FakeSQS()
    bodies = [f"2025-11-01-{hour}" for hour in range(24)]
    assert seeder.send_all(sqs, "url", bodies) == []
    assert [len(batch) for batch in sqs.calls] == [10, 10, 4]


def test_entries_rejected_inside_a_successful_batch_are_returned():
    sqs = FakeSQS(failing={"2025-11-01-13"})
    bodies = [f"2025-11-01-{hour}" for hour in range(24)]
    assert seeder.send_all(sqs, "url", bodies) == ["2025-11-01-13"]


def test_handler_fails_when_any_message_was_not_sent(monkeypatch):
    monkeypatch.setenv("QUEUE_URL", "url")
    monkeypatch.setattr(seeder, "_sqs", lambda: FakeSQS(failing={"2025-11-01-3"}))
    with pytest.raises(RuntimeError):
        seeder.handler({"start": "2025-11-01-0", "end": "2025-11-01-23"}, None)


@pytest.mark.parametrize(
    "payload",
    [
        {"start": "2025-11-02-0", "end": "2025-11-01-0"},  # end before start
        {"start": "2025-11-01-0", "end": "2026-11-01-0"},  # more than the full window
    ],
)
def test_handler_rejects_bad_ranges(monkeypatch, payload):
    monkeypatch.setenv("QUEUE_URL", "url")
    monkeypatch.setattr(seeder, "_sqs", lambda: FakeSQS())
    with pytest.raises(ValueError):
        seeder.handler(payload, None)
