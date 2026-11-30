"""Tests for `merge` in the Glue job script, on a local Iceberg table (issue #9, ADR-0005).

Skipped unless PySpark is installed: `uv sync --group spark`, then `uv run pytest`.
Each test gets a new, empty table in a temporary directory, never the notebook's table.
"""

from datetime import datetime

import pytest

pytest.importorskip("pyspark")

from dev.local_spark import add_catalog, create_events_table, job_script  # noqa: E402
from infra.catalog import DATABASE_NAME, EVENTS_TABLE_NAME  # noqa: E402

load_events = job_script()

TEST_CATALOG = "merge_test"
TABLE = f"{TEST_CATALOG}.{DATABASE_NAME}.{EVENTS_TABLE_NAME}"


def _row(event_id, actor_login="alice", created_at=datetime(2025, 12, 2, 10, 0)):
    # The ten columns in table order, as transform returns them.
    return (event_id, "WatchEvent", "started", 614765452, "Significant-Gravitas/AutoGPT",
            "Significant-Gravitas", "k" * 64, actor_login, False, created_at)


@pytest.fixture
def table(spark, tmp_path):
    add_catalog(spark, TEST_CATALOG, tmp_path)
    create_events_table(spark, TABLE, replace=True)
    return TABLE


def _batch(spark, rows):
    # The schema is read from the table, so the batch has exactly the table's types.
    return spark.createDataFrame(rows, schema=spark.table(TABLE).schema)


def _count(spark, table):
    return spark.table(table).count()


def test_first_load_inserts_every_event(spark, table):
    load_events.merge(spark, _batch(spark, [_row(1), _row(2), _row(3)]), table)
    assert _count(spark, table) == 3


def test_loading_the_same_window_again_adds_nothing(spark, table):
    batch = _batch(spark, [_row(1), _row(2), _row(3)])
    load_events.merge(spark, batch, table)
    load_events.merge(spark, batch, table)
    assert _count(spark, table) == 3


def test_overlapping_window_adds_only_new_events(spark, table):
    load_events.merge(spark, _batch(spark, [_row(1), _row(2)]), table)
    load_events.merge(spark, _batch(spark, [_row(2), _row(3)]), table)
    assert sorted(r.event_id for r in spark.table(table).select("event_id").collect()) == [1, 2, 3]


def test_an_event_in_the_table_is_never_changed(spark, table):
    # Insert-only: a second copy of an event, even with other values, leaves the first in place.
    load_events.merge(spark, _batch(spark, [_row(1, actor_login="alice")]), table)
    load_events.merge(spark, _batch(spark, [_row(1, actor_login="changed")]), table)
    assert spark.table(table).first()["actor_login"] == "alice"


def test_event_that_shares_an_id_with_an_earlier_event_is_inserted(spark, table):
    # GH Archive reuses IDs (ADR-0006). The second batch's time range covers the first event, so
    # the merge sees it; it must still treat the two as different events.
    load_events.merge(spark, _batch(spark, [_row(1, actor_login="erin", created_at=datetime(2026, 1, 13, 13, 50))]), table)
    load_events.merge(
        spark,
        _batch(spark, [_row(2, created_at=datetime(2026, 1, 1, 0, 0)),
                       _row(1, actor_login="frank", created_at=datetime(2026, 3, 16, 8, 8))]),
        table,
    )
    logins = sorted(r.actor_login for r in spark.table(table).filter("event_id = 1").collect())
    assert logins == ["erin", "frank"]


def test_loading_events_that_share_an_id_again_adds_nothing(spark, table):
    batch = _batch(spark, [_row(1, actor_login="erin", created_at=datetime(2026, 1, 13, 13, 50)),
                           _row(1, actor_login="frank", created_at=datetime(2026, 3, 16, 8, 8))])
    load_events.merge(spark, batch, table)
    load_events.merge(spark, batch, table)
    assert _count(spark, table) == 2


def test_event_without_a_repository_fails_the_load(spark, table):
    # repo_id is a required column: a null stops the write, and nothing of the batch is loaded.
    from pyspark.sql import types as T

    nullable = T.StructType([T.StructField(f.name, f.dataType, True) for f in spark.table(TABLE).schema])
    without_repo = list(_row(2))
    without_repo[3] = None
    batch = spark.createDataFrame([_row(1), tuple(without_repo)], schema=nullable)
    with pytest.raises(Exception):
        load_events.merge(spark, batch, table)
    assert _count(spark, table) == 0


def test_merge_only_appends_files(spark, table):
    # With only WHEN NOT MATCHED, Iceberg writes new files and rewrites none, so every commit
    # is an append. A WHEN MATCHED clause would turn it into an overwrite.
    load_events.merge(spark, _batch(spark, [_row(1)]), table)
    load_events.merge(spark, _batch(spark, [_row(1), _row(2)]), table)
    operations = [r.operation for r in spark.sql(f"SELECT operation FROM {table}.snapshots").collect()]
    assert operations and set(operations) == {"append"}
