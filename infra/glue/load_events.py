"""Load GH Archive hours from the raw layer into the Iceberg events table (issue #9, ADR-0005).

Runs as an AWS Glue 5.0 Spark job. Every run takes a window of hours, both included, in GH
Archive's format, the same as the seeder:

    --start 2025-12-02-0 --end 2025-12-02-23

Steps: read the window's files, keep the events of the repositories in `repos.csv`, compute the
ten table columns, and merge them into the table on `event_id` and `created_at`. Loading a window again adds only
the events that are not in the table yet.

The Glue and Spark libraries exist only on Glue workers. They are imported inside the functions
that use them, so the pure helpers here can be tested with pytest on any machine.
"""

from __future__ import annotations

import hashlib
import hmac
import sys
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession

HOUR_FORMAT = "%Y-%m-%d-%H"
MAX_HOURS = 8760  # The full window (ADR-0001); a larger range is a typo.
# Spark catalog name for the Glue Data Catalog through Iceberg's GlueCatalog.
CATALOG = "glue_catalog"

# The column order of the table (infra/catalog.py, ADR-0005). The batch is selected in this
# order, so a mismatch shows up as a clear error instead of a silent column swap.
TABLE_COLUMNS = [
    "event_id",
    "event_type",
    "action",
    "repo_id",
    "repo_name",
    "repo_owner",
    "actor_key",
    "actor_login",
    "is_bot",
    "created_at",
]
# Event types excluded from the silent drop of events without a repository. The star and pull
# request metrics rely on `repo.id` being present in every one of these events (ADR-0003), so
# one without it has to stop the run instead of disappearing in the join.
EXCLUDED_EVENT_TYPES = [
    "PullRequestEvent", "WatchEvent"
]


def parse_hour(value: str) -> datetime:
    # strptime accepts the hour with or without a leading zero.
    return datetime.strptime(value, HOUR_FORMAT)


def hour_keys(raw_prefix: str, start: datetime, end: datetime) -> list[str]:
    """S3 keys of every hour from start to end, both included (`raw/2025-12-02-0.json.gz`)."""
    if end < start:
        raise ValueError(f"end {end:%Y-%m-%d-%H} is before start {start:%Y-%m-%d-%H}")
    count = int((end - start) / timedelta(hours=1)) + 1
    if count > MAX_HOURS:
        raise ValueError(f"{count} hours is more than the full window of {MAX_HOURS}")
    # GH Archive writes the hour without a leading zero, and the downloader keeps its file names.
    return [
        f"{raw_prefix}{moment:%Y-%m-%d}-{moment.hour}.json.gz"
        for moment in (start + timedelta(hours=n) for n in range(count))
    ]


def pseudonymise(key: bytes, actor_id: int) -> str:
    """HMAC-SHA256 of the user ID as 64 hex characters (ADR-0005).

    The message is the ID in decimal. This encoding is part of the contract: changing it changes
    every `actor_key`, and the whole table would have to be loaded again.
    """
    return hmac.new(key, str(actor_id).encode("ascii"), hashlib.sha256).hexdigest()


def raw_schema():
    """The fields of a GH Archive event that the table needs.

    An explicit schema has two benefits over schema inference: Spark reads the files once instead
    of twice, and the large `payload` object is not parsed, except for `payload.action`.
    """
    from pyspark.sql import types as T

    return T.StructType(
        [
            # GH Archive writes the event ID as a string.
            T.StructField("id", T.StringType()),
            T.StructField("type", T.StringType()),
            T.StructField(
                "actor",
                T.StructType([T.StructField("id", T.LongType()), T.StructField("login", T.StringType())]),
            ),
            T.StructField(
                "repo",
                T.StructType([T.StructField("id", T.LongType()), T.StructField("name", T.StringType())]),
            ),
            T.StructField("payload", T.StructType([T.StructField("action", T.StringType())])),
            # ISO 8601 in UTC, for example "2025-12-02T00:00:00Z".
            T.StructField("created_at", T.StringType()),
        ]
    )


def transform(raw: DataFrame, repos: DataFrame, key: bytes) -> DataFrame:
    """Keep the tracked repositories' events and compute the ten table columns.

    `raw` has the columns of `raw_schema()`. `repos` is `reference/repos.csv` read with a header,
    so every column is a string (`repo_id`, `full_name`, ...). Returns the columns of
    TABLE_COLUMNS, with at most one row per `event_id` and `created_at`.

    A star or pull request event without a repository is kept with a null `repo_id`, so that
    writing the batch fails (see EXCLUDED_EVENT_TYPES).
    """
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    def actor_key(actor_id):
        if actor_id is None:
            return None
        return pseudonymise(key, actor_id)

    actor_key_udf = F.udf(actor_key, T.StringType())

    narrowed_repos = repos.select(F.col("repo_id").cast(T.LongType()),
                                  F.split(F.col("full_name"), "/")[0].alias("repo_owner"))

    # A left join followed by a filter: an inner join would drop an event without `repo.id`
    # without a trace. Kept are the events of a tracked repository and, for the types above, the
    # events that have no repository at all. Those get a null `repo_id`, which the required
    # column rejects when the batch is written, so the run fails.
    tracked = raw.join(F.broadcast(narrowed_repos), (raw.repo.id == narrowed_repos.repo_id), "left").where(
        narrowed_repos.repo_id.isNotNull() | (raw.repo.id.isNull() & raw.type.isin(EXCLUDED_EVENT_TYPES)))

    events = tracked.select(
        F.col("id").cast(T.LongType()).alias("event_id"),
        F.col("type").alias("event_type"),
        F.col("payload.action").alias("action"),
        F.col("repo_id"),
        F.col("repo_owner"),
        F.col("repo.name").alias("repo_name"),
        actor_key_udf(F.col("actor.id")).alias("actor_key"),
        F.col("actor.login").alias("actor_login"),
        F.col("actor.login").endswith("[bot]").alias("is_bot"),
        F.to_timestamp(F.col("created_at"), "yyyy-MM-dd'T'HH:mm:ssX").alias("created_at"))

    return events.dropDuplicates(['event_id', 'created_at']).select(*TABLE_COLUMNS)


def merge(spark: SparkSession, batch: DataFrame, table: str) -> None:
    """Insert the batch's events that are not in the table yet; never change an event in it.

    `table` is the full name, for example `glue_catalog.agent_growth_lakehouse.events`. `batch`
    has the table's columns in order (from `transform`). Loading a window again adds nothing.
    """
    from pyspark.sql import functions as F

    if batch.isEmpty():
        return

    batch.createOrReplaceTempView("temp_events_table")

    # The time bounds let Iceberg prune the target to the batch's months. They cannot split an
    # event from its copy: an event's created_at never changes.
    bounds = batch.agg(F.date_format(F.min("created_at"), "yyyy-MM-dd HH:mm:ss").alias("min_created_at"),
                       F.date_format(F.max("created_at"), "yyyy-MM-dd HH:mm:ss").alias("max_created_at")).first()
    min_created_at, max_created_at = bounds["min_created_at"], bounds["max_created_at"]
    spark.sql(
        f"""MERGE INTO {table} t USING temp_events_table e
        ON (t.event_id = e.event_id AND t.created_at = e.created_at
        AND t.created_at BETWEEN TIMESTAMP '{min_created_at}' AND TIMESTAMP '{max_created_at}')
        WHEN NOT MATCHED THEN INSERT *""")


def spark_session(warehouse: str) -> SparkSession:
    from pyspark.sql import SparkSession

    # Iceberg's Spark catalog backed by the Glue Data Catalog. The table already exists (created
    # by CloudFormation), so the warehouse path is only a default for tables created by Spark.
    return (
        SparkSession.builder.config(
            "spark.sql.extensions", "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions"
        )
        .config(f"spark.sql.catalog.{CATALOG}", "org.apache.iceberg.spark.SparkCatalog")
        .config(f"spark.sql.catalog.{CATALOG}.catalog-impl", "org.apache.iceberg.aws.glue.GlueCatalog")
        .config(f"spark.sql.catalog.{CATALOG}.io-impl", "org.apache.iceberg.aws.s3.S3FileIO")
        .config(f"spark.sql.catalog.{CATALOG}.warehouse", warehouse)
        # Spark's timestamps are read and written in UTC, whatever the worker's time zone.
        .config("spark.sql.session.timeZone", "UTC")
        .getOrCreate()
    )


def main() -> None:
    import boto3
    from awsglue.utils import getResolvedOptions

    args = getResolvedOptions(
        sys.argv,
        ["bucket", "raw_prefix", "repos_path", "secret_id", "warehouse", "database", "table", "start", "end"],
    )
    keys = hour_keys(args["raw_prefix"], parse_hour(args["start"]), parse_hour(args["end"]))
    paths = [f"s3://{args['bucket']}/{key}" for key in keys]

    # Read once, on the driver. The key is never printed or written anywhere.
    secret = boto3.client("secretsmanager").get_secret_value(SecretId=args["secret_id"])
    key = secret["SecretString"].encode("ascii")

    spark = spark_session(args["warehouse"])
    # A missing hour fails the run: a gap in the table should be a decision, not an accident.
    raw = spark.read.schema(raw_schema()).json(paths)
    repos = spark.read.option("header", True).csv(args["repos_path"])

    batch = transform(raw, repos, key).cache()
    table = f"{CATALOG}.{args['database']}.{args['table']}"
    print(f"window {args['start']} to {args['end']}: {len(paths)} files, {batch.count()} tracked events")

    merge(spark, batch, table)
    print(f"{table} now holds {spark.table(table).count()} events")


if __name__ == "__main__":
    main()
