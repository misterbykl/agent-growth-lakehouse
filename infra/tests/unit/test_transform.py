"""Tests for `transform` in the Glue job script, on a local Spark session (issue #9, ADR-0005).

Skipped unless PySpark is installed: `uv sync --group spark`, then `uv run pytest`.
The events are made up; each one checks one rule of the table design.
"""

from datetime import datetime, timezone

import pytest

pytest.importorskip("pyspark")

from dev.local_spark import REPOS_CSV, job_script  # noqa: E402
from infra.catalog import SCHEMA_FIELDS  # noqa: E402

load_events = job_script()

KEY = b"key-used-only-by-these-tests"
OPENCLAW = 1103012935  # tracked; owner `openclaw` in repos.csv
AUTOGPT = 614765452  # tracked; owner `Significant-Gravitas`
UNTRACKED = 1


def _event(event_id, event_type, repo_id, repo_name, login, actor_id=7, action=None, created_at="2025-12-02T10:15:00Z"):
    return {
        "id": str(event_id),
        "type": event_type,
        "actor": {"id": actor_id, "login": login},
        "repo": {"id": repo_id, "name": repo_name},
        "payload": {"action": action},
        "created_at": created_at,
    }


EVENTS = [
    # The name at the time of the event differs from the current owner in repos.csv.
    _event(101, "WatchEvent", OPENCLAW, "steipete/openclaw", "alice", actor_id=583231, action="started"),
    _event(102, "PushEvent", AUTOGPT, "Significant-Gravitas/AutoGPT", "dependabot[bot]", actor_id=49699333),
    _event(103, "WatchEvent", UNTRACKED, "someone/else", "bob", action="started"),
    # The same event in two hour files.
    _event(104, "PullRequestEvent", AUTOGPT, "Significant-Gravitas/AutoGPT", "carol", action="opened"),
    _event(104, "PullRequestEvent", AUTOGPT, "Significant-Gravitas/AutoGPT", "carol", action="opened"),
    # A missing user ID; it must not become the HMAC of the text "None".
    _event(105, "WatchEvent", OPENCLAW, "openclaw/openclaw", "dave", actor_id=None, action="started"),
]


@pytest.fixture(scope="module")
def batch(spark):
    raw = spark.createDataFrame(EVENTS, schema=load_events.raw_schema())
    # Read the way the job reads it: with a header, every column a string.
    repos = spark.read.option("header", True).csv(str(REPOS_CSV))
    result = load_events.transform(raw, repos, KEY)
    return result, {row["event_id"]: row for row in result.collect()}


def test_columns_are_the_table_columns_in_order(batch):
    result, _ = batch
    assert result.columns == [name for _, name, _, _ in SCHEMA_FIELDS]


def test_column_types_match_the_table(batch):
    result, _ = batch
    types = dict(result.dtypes)
    assert types["event_id"] == "bigint"
    assert types["repo_id"] == "bigint"
    assert types["is_bot"] == "boolean"
    # Spark's timestamp is written to Iceberg as timestamptz.
    assert types["created_at"] == "timestamp"


def test_only_tracked_repositories_are_kept(batch):
    _, rows = batch
    assert set(rows) == {101, 102, 104, 105}


def test_duplicate_events_are_loaded_once(batch):
    result, _ = batch
    assert result.filter("event_id = 104").count() == 1


def test_repo_owner_comes_from_repos_csv(batch):
    _, rows = batch
    assert rows[101]["repo_owner"] == "openclaw"
    # repo_name keeps the name at the time of the event.
    assert rows[101]["repo_name"] == "steipete/openclaw"
    assert rows[102]["repo_owner"] == "Significant-Gravitas"


def test_actor_key_is_the_hmac_of_the_user_id(batch):
    _, rows = batch
    assert rows[101]["actor_key"] == load_events.pseudonymise(KEY, 583231)


def test_missing_user_id_gives_no_actor_key(batch):
    # Null, so the NOT NULL column rejects the row when it is written; the run fails loudly.
    _, rows = batch
    assert rows[105]["actor_key"] is None


def test_bots_are_flagged_by_login(batch):
    _, rows = batch
    assert rows[102]["is_bot"] is True
    assert rows[101]["is_bot"] is False


def test_action_is_null_when_the_event_has_none(batch):
    _, rows = batch
    assert rows[102]["action"] is None
    assert rows[104]["action"] == "opened"


def test_created_at_is_read_as_utc(batch):
    # Compared as seconds since the epoch, computed by Spark: collect() would turn the timestamp
    # into a datetime in this machine's time zone, not in the session's.
    result, _ = batch
    seconds = result.filter("event_id = 101").selectExpr("unix_timestamp(created_at) AS s").first()["s"]
    assert seconds == int(datetime(2025, 12, 2, 10, 15, tzinfo=timezone.utc).timestamp())
